"""Tier-labeled multi-metric scorecard for verified composition-tree candidates.

Aggregates four metric modules into a single ``Scorecard`` dataclass attached to
each verified candidate.  Each section carries an explicit ``"tier"`` label so
downstream consumers know exactly what fidelity class the number belongs to.

Tier labels
-----------
  robustness/{regime}   → "screen-fidelity-monte-carlo"
  thermal               → "linear-fe"
  modal                 → "linear-fe-lumped-mass"
                          The modal section reports TWO variants:
                            free (top-level keys):   input arm unconstrained —
                              worst case (handling, assembly, actuator disengaged).
                            clamped ("input_clamped" sub-key):   input drive DOF
                              held fixed — operationally correct for a stiff
                              displacement-source actuator (motorized screw).
  out_of_plane          → "closed-form-proxy"  (module self-labels; we verify presence)

Design decisions
----------------
- Exception isolation: a failure in any one module is caught and recorded as
  ``{"error": str(exc)}`` for that section.  Broken metrics are data; they must
  not kill the whole scorecard.
- Works on any tree the screen accepts, including mirror nodes.
- ``scorecard_for_tree`` expands the tree exactly once via ``expand_tree``.
- ``ScorecardConfig.scorecard`` param on ``propose_screen_verify`` defaults to
  ``None`` for full backward compatibility (no scorecard → no "scorecard" key
  anywhere in run_report).

WLI ground-truth defaults
--------------------------
  payload_kg = 0.5          — 0.5 kg WLI head on the output stage
  robustness_regimes        — ("wire_edm", "fdm")  (the user's fabrication path)
  robustness_samples = 30   — ~0.4 s per regime per candidate at screen fidelity
  alpha_per_k = 12e-6       — spring steel thermal expansion coefficient
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from flexure_designer_gen3.builder.tree import Leaf, Node, expand_tree
from flexure_designer_gen3.builder.tree_screen import ScreenSpec


# ---------------------------------------------------------------------------
# ScorecardConfig
# ---------------------------------------------------------------------------


@dataclass
class ScorecardConfig:
    """Configuration for scorecard computation.

    Parameters
    ----------
    payload_kg
        Payload mass in kg for modal and out-of-plane analyses.
        Default 0.5 kg (WLI head).
    robustness_regimes
        Fabrication regimes to run Monte Carlo robustness for.
        Default ("wire_edm", "fdm") — the user's fabrication sequence.
    robustness_samples
        Monte Carlo sample count per regime.  Default 30 (~0.4 s/candidate/regime
        at screen fidelity).
    robustness_seed
        numpy.random.RandomState seed for reproducible robustness samples.
    alpha_per_k
        Coefficient of thermal expansion (1/K) for thermal drift analysis.
        Default 12e-6 (spring steel / hardened stainless).
    run_robustness
        Enable/disable the Monte Carlo robustness section.
    run_thermal
        Enable/disable the thermal drift section.
    run_modal
        Enable/disable the modal (first resonance) section.
    run_out_of_plane
        Enable/disable the out-of-plane proxy section.
    """

    payload_kg: float = 0.5
    robustness_regimes: tuple[str, ...] = ("wire_edm", "fdm")
    robustness_samples: int = 30
    robustness_seed: int = 0
    alpha_per_k: float = 12e-6
    run_robustness: bool = True
    run_thermal: bool = True
    run_modal: bool = True
    run_out_of_plane: bool = True


# ---------------------------------------------------------------------------
# Scorecard
# ---------------------------------------------------------------------------


@dataclass
class Scorecard:
    """Multi-metric scorecard for one verified composition-tree candidate.

    Each section is a dict produced by the corresponding module's ``to_dict()``
    method (or ``{"error": str}`` on exception).

    Sections
    --------
    robustness
        Keys are regime names (e.g. "wire_edm", "fdm"); values are
        ``RobustnessReport.to_dict()`` extended with
        ``"tier": "screen-fidelity-monte-carlo"``.
    thermal
        ``ThermalReport.to_dict()`` extended with ``"tier": "linear-fe"``.
    modal
        ``ModalResult.to_dict()`` extended with ``"tier": "linear-fe-lumped-mass"``.
    out_of_plane
        ``OutOfPlaneReport.to_dict()``.  The ``"tier"`` key is already
        present in the module's output ("closed-form-proxy"); we verify it is
        present but do NOT re-wrap.
    wall_time_s
        Total wall time for this scorecard (all enabled sections).
    """

    robustness: dict[str, Any] = field(default_factory=dict)
    thermal: dict[str, Any] = field(default_factory=dict)
    modal: dict[str, Any] = field(default_factory=dict)
    out_of_plane: dict[str, Any] = field(default_factory=dict)
    wall_time_s: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable representation of the scorecard."""
        return {
            "robustness": self.robustness,
            "thermal": self.thermal,
            "modal": self.modal,
            "out_of_plane": self.out_of_plane,
            "wall_time_s": self.wall_time_s,
        }


# ---------------------------------------------------------------------------
# Core: scorecard_for_tree
# ---------------------------------------------------------------------------


def scorecard_for_tree(
    tree: "Leaf | Node",
    screen_spec: ScreenSpec,
    config: ScorecardConfig,
) -> Scorecard:
    """Compute a tier-labeled scorecard for *tree*.

    Expands *tree* once via ``expand_tree`` and then runs each enabled module in
    order.  A module exception is caught and stored as ``{"error": str(exc)}``
    so a partial failure never kills the whole scorecard.

    Parameters
    ----------
    tree
        A composition tree (Leaf or Node).  Must pass ``expand_tree`` — same
        constraint as ``screen_tree``.
    screen_spec
        The same ScreenSpec used for screening this tree.  Forwarded to
        ``robustness_report`` so the robustness Monte Carlo uses consistent gates.
    config
        ``ScorecardConfig`` instance controlling which sections to run and their
        parameters.

    Returns
    -------
    Scorecard
        Populated scorecard.  ``wall_time_s`` records the total time spent
        running all enabled sections.
    """
    import time

    t0 = time.perf_counter()

    # Expand tree once — reused by all sections that need a Composition.
    try:
        comp = expand_tree(tree)
    except Exception as exc:
        # Can't expand → return an error scorecard.
        return Scorecard(
            robustness={"error": f"expand_tree failed: {exc}"},
            thermal={"error": "expand_tree failed (see robustness.error)"},
            modal={"error": "expand_tree failed (see robustness.error)"},
            out_of_plane={"error": "expand_tree failed (see robustness.error)"},
            wall_time_s=time.perf_counter() - t0,
        )

    # --- Robustness (Monte Carlo, screen fidelity) ---
    robustness_section: dict[str, Any] = {}
    if config.run_robustness:
        from flexure_designer_gen3.builder.tree_robustness import robustness_report  # noqa: PLC0415

        for regime in config.robustness_regimes:
            try:
                rpt = robustness_report(
                    tree,
                    screen_spec,
                    regime=regime,
                    n_samples=config.robustness_samples,
                    seed=config.robustness_seed,
                )
                section_dict = rpt.to_dict()
                section_dict["tier"] = "screen-fidelity-monte-carlo"
                robustness_section[regime] = section_dict
            except Exception as exc:
                robustness_section[regime] = {"error": str(exc)}

    # --- Thermal drift (linear FE) ---
    thermal_section: dict[str, Any] = {}
    if config.run_thermal:
        from flexure_designer_gen3.builder.thermal import thermal_drift_report  # noqa: PLC0415

        try:
            rpt = thermal_drift_report(comp, alpha_per_k=config.alpha_per_k)
            section_dict = rpt.to_dict()
            section_dict["tier"] = "linear-fe"
            thermal_section = section_dict
        except Exception as exc:
            thermal_section = {"error": str(exc)}

    # --- Modal (lumped-mass, linear FE) ---
    modal_section: dict[str, Any] = {}
    if config.run_modal:
        from flexure_designer_gen3.modal import first_mode_hz  # noqa: PLC0415

        try:
            result = first_mode_hz(comp, payload_kg=config.payload_kg)
            section_dict = result.to_dict()
            section_dict["tier"] = "linear-fe-lumped-mass"
            # Clamped variant: input drive DOF held fixed (motorized screw in operation).
            try:
                clamped_result = first_mode_hz(
                    comp, payload_kg=config.payload_kg, clamp_input=True
                )
                section_dict["input_clamped"] = clamped_result.to_dict()
            except Exception as clamp_exc:
                section_dict["input_clamped"] = {"error": str(clamp_exc)}
            modal_section = section_dict
        except Exception as exc:
            modal_section = {"error": str(exc)}

    # --- Out-of-plane stiffness proxy (closed-form) ---
    oop_section: dict[str, Any] = {}
    if config.run_out_of_plane:
        from flexure_designer_gen3.builder.out_of_plane import composition_out_of_plane_report  # noqa: PLC0415

        try:
            rpt = composition_out_of_plane_report(comp, payload_kg=config.payload_kg)
            section_dict = rpt.to_dict()
            # Verify the module self-labels its tier; if missing, add it defensively.
            if "tier" not in section_dict:
                section_dict["tier"] = "closed-form-proxy"
            oop_section = section_dict
        except Exception as exc:
            oop_section = {"error": str(exc)}

    wall_time_s = time.perf_counter() - t0

    return Scorecard(
        robustness=robustness_section,
        thermal=thermal_section,
        modal=modal_section,
        out_of_plane=oop_section,
        wall_time_s=wall_time_s,
    )


# ---------------------------------------------------------------------------
# Compact summary table helpers (used by run_report.md and CLI)
# ---------------------------------------------------------------------------


def _extract_scorecard_summary(sc_dict: dict[str, Any]) -> dict[str, Any]:
    """Extract compact summary values from a Scorecard.to_dict() output.

    Returns
    -------
    dict with keys:
      first_mode_hz          — first natural frequency (Hz) or None  [free, input unconstrained]
      first_mode_clamped_hz  — first natural frequency (Hz) or None  [clamped, input held fixed]
      gravity_sag_mm         — worst-blade gravity sag (mm) or None
      drift_nm_per_k         — uniform thermal drift in nm/K (= mm/K × 1e6) or None
      edm_survival_frac      — wire-EDM Monte Carlo survival fraction or None
      edm_ratio_p95          — wire-EDM 95th-percentile ratio error vs nominal or None
      weakest_oop_ratio      — weakest out-of-plane stiffness ratio or None
    """

    def _safe(d: dict, *keys: str) -> Any:
        """Descend through nested dicts; return None if any key is absent or error."""
        if not isinstance(d, dict) or "error" in d:
            return None
        for k in keys:
            if k not in d:
                return None
            d = d[k]
        return d

    modal = sc_dict.get("modal", {})
    freqs = _safe(modal, "frequencies_hz")
    first_hz = freqs[0] if isinstance(freqs, list) and freqs else None

    # Clamped variant: nested under modal["input_clamped"].
    clamped_sub = modal.get("input_clamped", {}) if isinstance(modal, dict) else {}
    clamped_freqs = _safe(clamped_sub, "frequencies_hz")
    first_clamped_hz = (
        clamped_freqs[0] if isinstance(clamped_freqs, list) and clamped_freqs else None
    )

    oop = sc_dict.get("out_of_plane", {})
    sag_mm = _safe(oop, "gravity_sag_mm")

    thermal = sc_dict.get("thermal", {})
    drift_mm_per_k = _safe(thermal, "output_drift_uniform_mm_per_k")
    drift_nm_per_k = drift_mm_per_k * 1e6 if drift_mm_per_k is not None else None

    robustness = sc_dict.get("robustness", {})
    edm = robustness.get("wire_edm", {}) if isinstance(robustness, dict) else {}
    edm_survival = _safe(edm, "survival_frac")
    edm_p95 = _safe(edm, "ratio_p95_abs_err_vs_nominal")
    weakest_oop = _safe(oop, "weakest_ratio")

    return {
        "first_mode_hz": first_hz,
        "first_mode_clamped_hz": first_clamped_hz,
        "gravity_sag_mm": sag_mm,
        "drift_nm_per_k": drift_nm_per_k,
        "edm_survival_frac": edm_survival,
        "edm_ratio_p95": edm_p95,
        "weakest_oop_ratio": weakest_oop,
    }


def build_scorecard_table_md(candidates: list[dict[str, Any]]) -> str:
    """Build a Markdown scorecard table from run_report candidates list.

    Only candidates that carry a ``"scorecard"`` key are included.  Returns
    an empty string when no candidates have scorecards.

    Tier labels appear in the header row.

    Parameters
    ----------
    candidates
        The ``"candidates"`` list from a ``run_report.json`` dict.

    Returns
    -------
    str
        Markdown table (may be empty string if no scorecards present).
    """
    scored = [c for c in candidates if c.get("scorecard") is not None]
    if not scored:
        return ""

    lines: list[str] = []
    lines.append("## Scorecard (secondary metrics)")
    lines.append("")
    lines.append(
        "| # | "
        "first_mode_hz [linear-fe-lumped-mass, input free] | "
        "first_mode_clamped_hz [linear-fe-lumped-mass, input held] | "
        "gravity_sag_mm [closed-form-proxy] | "
        "drift_nm/K [linear-fe] | "
        "EDM survival_frac [screen-fidelity-mc] | "
        "EDM ratio_p95 [screen-fidelity-mc] | "
        "weakest_oop_ratio [closed-form-proxy] |"
    )
    lines.append("|---|---|---|---|---|---|---|---|")

    for i, cand in enumerate(candidates):
        sc = cand.get("scorecard")
        if sc is None:
            continue
        s = _extract_scorecard_summary(sc)

        def _fmt(v: Any, precision: int = 3) -> str:
            if v is None:
                return "—"
            if isinstance(v, float):
                return f"{v:.{precision}g}"
            return str(v)

        lines.append(
            f"| {i + 1} | "
            f"{_fmt(s['first_mode_hz'], 4)} | "
            f"{_fmt(s['first_mode_clamped_hz'], 4)} | "
            f"{_fmt(s['gravity_sag_mm'], 3)} | "
            f"{_fmt(s['drift_nm_per_k'], 3)} | "
            f"{_fmt(s['edm_survival_frac'], 3)} | "
            f"{_fmt(s['edm_ratio_p95'], 3)} | "
            f"{_fmt(s['weakest_oop_ratio'], 3)} |"
        )

    lines.append("")
    return "\n".join(lines)
