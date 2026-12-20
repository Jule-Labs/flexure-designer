"""Dynamics & fatigue as first-class requirements.

Turns two metrics the tool already had into pass/fail engineering REQUIREMENTS:

- **Resonance** — the first natural frequency (`modal.first_mode_hz`) checked against a
  minimum-frequency target (a positioning stage that resonates inside its control bandwidth
  is unusable).
- **Fatigue LIFE** — estimated cycles-to-failure under a duty cycle (not just the binary
  endurance-limit ceiling the audit reported), via a Basquin log-linear S-N curve with a
  Soderberg mean-stress correction, checked against a required-life target. Flexures fail in
  fatigue; "max stress < yield" is not enough.

FIDELITY (honest): resonance is the linear lumped-mass FE first mode. Fatigue life uses
STANDARD S-N assumptions (low-cycle anchor at the composition's dominant material's yield
strength @ 1e3 cycles, `fatigue_50pct_mpa` @ 1e6 cycles from the SAME materials registry
`builder/materials.py` reads everywhere else, Soderberg correction) — an ESTIMATE, NOT
measured for the actual material/surface finish. Real S-N data would calibrate it (ties to
the sim-to-real loop). Peak stress is the linear bending proxy at the rated stroke.
If any participating flexure's material has no supported endurance value, there is no
life estimate for the design, whichever material is dominant; the stresses are still
reported, and ``fatigue_unavailable`` names those flexures.
Decisions: D3 in docs/experiments/2026-06-19-tool-maturation-overnight-plan.md.

Fail-closed: missing input / failed solve → the relevant field is None with a note; never raises.
"""
from __future__ import annotations

import math
from typing import Any

import numpy as np

from flexure_designer_gen3.builder.composition import Composition
from flexure_designer_gen3.builder.lowering import lower_composition_to_model
from flexure_designer_gen3.builder.materials import (
    MATERIALS,
    describe_fatigue_unavailable,
    dominant_material,
    fatigue_unavailable,
    material_props,
    modal_density,
    uses_user_material,
)
from flexure_designer_gen3.builder.plywood import (
    material_reports,
    plywood_materials,
    stock_problems,
)
from flexure_designer_gen3.modal import first_mode_hz
from flexure_designer_gen3.nonlinear_linear_solve import solve_linear_frame
from flexure_designer_gen3.nonlinear_stress_sampling import sample_element_stresses

# Spring-steel S-N anchors (MPa), used only as the last-resort fallback if a
# composition's dominant material can't be resolved at all (see
# _resolve_fatigue_material). The real per-material anchors come from the
# materials registry (builder/materials.py): yield_mpa and fatigue_50pct_mpa.
# Matches the validation-card material.
_FALLBACK_MATERIAL_NAME = "spring_steel"
_YIELD_MPA = 1500.0
_ENDURANCE_MPA = 750.0          # fatigue_50pct_mpa — endurance limit @ ~1e6 cycles
_N_LOW = 1.0e3                  # low-cycle anchor: ≈ yield strength holds to ~1e3 cycles
_N_ENDURANCE = 1.0e6           # endurance limit reached by ~1e6 cycles
_BLADE_MODULE_IDS = {"fixed_guided_blade", "notch_hinge"}


def _resolve_fatigue_material(
    comp: Composition,
) -> tuple[str, float | None, float | None]:
    """Return ``(material_name, yield_mpa, fatigue_50pct_mpa)`` for ``comp``.

    Resolved from the composition's dominant material (materials registry),
    previously hardcoded to spring-steel's 1500/750 MPa regardless of the
    composition's actual material (e.g. a PLA coupon was evaluated against
    steel anchors). Fails soft to spring_steel/1500/750 if the dominant
    material can't be resolved at all (dominant_material itself never
    raises — this only guards a genuinely unregistered name).

    With a user-supplied material (issue #45) the endurance value is None, so no
    life is estimated. An undefined user material raises instead of reading as steel.
    """
    if uses_user_material(comp):
        name = dominant_material(comp)
        return name, None if stock_problems(comp) else material_props(name).yield_mpa, None
    try:
        name = dominant_material(comp)
        mat = material_props(name)
        return name, mat.yield_mpa, mat.fatigue_50pct_mpa
    except Exception:  # noqa: BLE001 -- fail-soft: unresolved material -> spring steel
        return _FALLBACK_MATERIAL_NAME, _YIELD_MPA, _ENDURANCE_MPA


class _LinShim:
    def __init__(self, disp, dof_map):
        self.trajectory = [disp]
        self.dof_map = dof_map


def peak_bending_stress_mpa(comp: Composition, rated_stroke_mm: float) -> float | None:
    """Linear max member bending-stress proxy (MPa) at the rated input stroke."""
    try:
        lo = lower_composition_to_model(comp)
        if not lo.input_dof or not lo.input_dof[0]:
            return None
        res = solve_linear_frame(lo.model, loads=lo.base_loads, fixed_dofs=lo.fixed_dofs,
                                 moment_springs=getattr(lo.model, "pivot_moment_springs", ()))
        in_node, in_dof = lo.input_dof
        in_u = float(res.displacements_mm[res.dof_map[in_node][in_dof]])
        if abs(in_u) < 1e-12:
            return None
        scaled = res.displacements_mm * (rated_stroke_mm / in_u)
        samples = sample_element_stresses(lo.model, _LinShim(scaled, res.dof_map), 0)
        bends = [s.max_bending_stress_proxy_mpa for s in samples] if samples else []
        return max(bends) if bends else None
    except Exception:  # noqa: BLE001 — fail-closed
        return None


def resonance_hz(comp: Composition, *, payload_kg: float = 0.5,
                 density_kg_m3: float | None = None,
                 clamp_input: bool = False) -> float | None:
    """First natural frequency (Hz), payload as a point mass at the output. None on failure.

    density_kg_m3 controls the material density used for the structure's own lumped mass
    (default 7850 = spring steel, matching modal.py/first_mode_hz's default) — a lighter
    material (e.g. printed PLA) raises the resonant frequency for the same stiffness.

    With a user-supplied material (issue #45) the default is that material's density, and
    the result is None if it has none."""
    try:
        if density_kg_m3 is None:
            density_kg_m3 = modal_density(comp)
        if density_kg_m3 is None:
            return None
        r = first_mode_hz(comp, payload_kg=payload_kg, density_kg_m3=density_kg_m3,
                          clamp_input=clamp_input)
        f = list(getattr(r, "frequencies_hz", []) or [])
        return float(f[0]) if f else None
    except Exception:  # noqa: BLE001
        return None


def fatigue_life_cycles(
    comp: Composition,
    *,
    rated_stroke_mm: float,
    cycle_ratio_R: float = 0.0,
    yield_mpa: float | None = None,
    endurance_mpa: float | None = None,
) -> dict[str, Any]:
    """Estimated cycles-to-failure under a duty cycle. See module docstring for the model.

    cycle_ratio_R is the stress ratio σ_min/σ_max of the duty cycle (general):
      σ_max = σ_peak, σ_min = R·σ_max → σ_a = σ_peak·(1−R)/2, σ_m = σ_peak·(1+R)/2.
      R=0 = released (rest↔full stroke) [default]; R=−1 = fully reversed (±stroke); any
      intermediate value (e.g. −0.5) is handled by the same formula.
    yield_mpa / endurance_mpa default to None, meaning "infer from comp's dominant
    material" (materials registry yield_mpa / fatigue_50pct_mpa) rather than hardcoded
    spring-steel constants — pass an explicit value to override the inferred material.
    Returns {peak_stress_mpa, alt_stress_mpa, mean_stress_mpa, equiv_reversed_mpa,
             cycles, infinite, note, material, yield_mpa, endurance_mpa}.
    When the material has no supported endurance value (issue #22, or a user-supplied
    material, issue #45) and none is passed in, the stresses are still returned, with
    ``cycles`` None, ``infinite`` False and a note. A registry entry's reference data is in
    ``fatigue_basis`` and does not enter the calculation.
    """
    material_name, inferred_yield, inferred_endurance = _resolve_fatigue_material(comp)
    # Second review on #68: every participating flexure needs a supported endurance value,
    # not only the dominant material. One without makes the automatic life unavailable.
    blocked = fatigue_unavailable(comp)
    if blocked:
        inferred_endurance = None
    if yield_mpa is None:
        yield_mpa = inferred_yield
    if endurance_mpa is None:
        endurance_mpa = inferred_endurance
    out: dict[str, Any] = {
        "infinite": False, "cycles": None, "note": "",
        "material": material_name, "yield_mpa": yield_mpa, "endurance_mpa": endurance_mpa,
        "fatigue_unavailable": blocked,
    }
    if material_name in MATERIALS:
        # Issue #22: the registry's status, source and conditions for the fatigue value.
        out["fatigue_basis"] = MATERIALS[material_name].fatigue_basis()
    no_life = None
    if endurance_mpa is None:
        no_life = ("fatigue life unavailable: no supported endurance value for "
                   + (describe_fatigue_unavailable(blocked) if blocked else material_name))
    sp = peak_bending_stress_mpa(comp, rated_stroke_mm)
    if sp is None:
        out["note"] = "peak stress unavailable (no input / failed solve)"
        return out
    out["peak_stress_mpa"] = sp
    # general stress-ratio decomposition (covers R=0, R=-1, and intermediate ratios)
    sa = abs(sp * (1.0 - cycle_ratio_R) / 2.0)
    sm = sp * (1.0 + cycle_ratio_R) / 2.0
    out["alt_stress_mpa"], out["mean_stress_mpa"] = sa, sm
    if endurance_mpa is None and plywood_materials(comp):
        out["note"] = "fatigue life unavailable: no supported life model for plywood"
        return out
    if yield_mpa is None:
        # A user-supplied material without a yield stress or strain limit (issue #45).
        out["note"] = "; ".join(filter(None, (
            no_life or "fatigue life unavailable",
            "no yield stress, so no mean-stress correction")))
        return out
    # Soderberg mean-stress correction → equivalent fully-reversed alternating stress.
    # Compressive/zero mean stress gets no penalty (conventional: σ_ar = σ_a).
    if sm <= 0.0:
        sar = sa
    else:
        denom = 1.0 - sm / yield_mpa
        if denom <= 0.0:
            out["equiv_reversed_mpa"] = float("inf")
            out["cycles"] = None if no_life else 0.0
            out["note"] = "; ".join(filter(None, (
                no_life, "mean stress ≥ yield — static failure regime")))
            return out
        sar = sa / denom
    out["equiv_reversed_mpa"] = sar
    if no_life:
        # Issue #22: the stresses stand on their own; reference data gives no life.
        out["note"] = no_life
        return out
    if sar <= endurance_mpa:
        out["infinite"] = True
        out["note"] = "equivalent reversed stress ≤ endurance limit → effectively infinite life"
        return out
    if sar >= yield_mpa:
        out["cycles"] = _N_LOW
        out["note"] = "equivalent reversed stress ≥ yield → low-cycle (<~1e3)"
        return out
    # Basquin log-linear S-N between (yield, 1e3) and (endurance, 1e6)
    frac = (yield_mpa - sar) / (yield_mpa - endurance_mpa)
    log_n = math.log10(_N_LOW) + (math.log10(_N_ENDURANCE) - math.log10(_N_LOW)) * frac
    out["cycles"] = float(10.0 ** log_n)
    out["note"] = "ok"
    return out


def dynamics_fatigue_report(
    comp: Composition,
    *,
    payload_kg: float = 0.5,
    rated_stroke_mm: float | None = None,
    cycle_ratio_R: float = 0.0,
    spec: dict | None = None,
) -> dict[str, Any]:
    """Resonance + fatigue-life, each checked against a requirements spec.

    spec keys (all optional): ``min_resonance_hz``, ``min_fatigue_cycles``, ``payload_kg``,
    ``rated_input_stroke_mm``, ``cycle_ratio_R``. Returns the metrics + per-requirement
    pass/fail + a ``fidelity`` label. Fail-closed: missing metrics report None / not-checked.
    """
    spec = spec or {}
    payload_kg = float(spec.get("payload_kg", payload_kg))
    cycle_ratio_R = float(spec.get("cycle_ratio_R", cycle_ratio_R))
    if rated_stroke_mm is None:
        in_anchor = next((a for a in comp.anchors if a.role == "input"), None)
        rated_stroke_mm = float(spec.get("rated_input_stroke_mm",
                                         getattr(in_anchor, "max_stroke_mm", 0.0) or 1.0))

    f0 = resonance_hz(comp, payload_kg=payload_kg)
    fat = fatigue_life_cycles(comp, rated_stroke_mm=rated_stroke_mm, cycle_ratio_R=cycle_ratio_R)

    checks = {}
    if "min_resonance_hz" in spec and f0 is not None:
        checks["resonance"] = {"target_hz": spec["min_resonance_hz"], "value_hz": f0,
                               "pass": f0 >= spec["min_resonance_hz"]}
    if "min_fatigue_cycles" in spec and (fat.get("cycles") is not None or fat.get("infinite")):
        life = math.inf if fat.get("infinite") else fat["cycles"]
        checks["fatigue"] = {"target_cycles": spec["min_fatigue_cycles"], "cycles": (None if fat.get("infinite") else fat["cycles"]),
                             "infinite": fat.get("infinite", False),
                             "pass": life >= spec["min_fatigue_cycles"]}

    return {
        "ok": True,
        "resonance_hz": f0,
        "payload_kg": payload_kg,
        "fatigue": fat,
        "cycle_ratio_R": cycle_ratio_R,
        "rated_input_stroke_mm": rated_stroke_mm,
        "checks": checks,
        # User-supplied materials with their sources (issue #45).
        "user_materials": material_reports(comp),
        "fidelity": (
            ("EXPERIMENTAL isotropic plywood approximation; " if plywood_materials(comp) else "")
            + "linear modal with user-supplied material values; no fatigue-life estimate"
            if uses_user_material(comp) else
            "linear modal; no fatigue-life estimate (a flexure has no supported endurance "
            "value)" if fat.get("fatigue_unavailable") else
            "linear modal + material-registry S-N estimate (Soderberg); NOT measured"),
        "material": {
            "name": fat.get("material"),
            "yield_mpa": fat.get("yield_mpa"),
            "endurance_mpa": fat.get("endurance_mpa"),
        },
    }
