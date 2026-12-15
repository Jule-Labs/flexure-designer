"""Manufacturing-aware secondary polish — Phase 3 #18 (additive variant).

After the GA + CMA-ES find a feasible flexure, this module performs an
optional gradient-based polish that refines beam widths for the chosen
fabrication method.

Currently implemented: ``additive_mass_min`` — minimise printed mass
under a compliance-softening cap. The subtractive variant
(``subtractive_clearance_min``) is intentionally a no-op and queued as a
follow-up.

The math
========

For a feasible candidate's BCM graph with widths ``w = [w_1, ..., w_n]``::

    minimise   M(w) = rho * t * sum(w_i * L_i)
    subject to C(w) >= C_target           (compliance not too stiff)
               w_i  >= w_min              (printable web thickness)

Solved with a simple penalty method + backtracking-line-search gradient
descent. The compliance gradient comes from
``bcm_mechanism.bcm_compliance_gradient`` (closed-form adjoint, Phase 2
#12); the mass gradient is analytical (linear in w).

Important scope note
====================

This first pass is GRAPH-LEVEL. It returns a ``PolishReport`` with
optimised widths and predicted mass / compliance, but does NOT modify
the candidate geometry — the inverse mapping from graph beam widths to
slot widths in the cut-set (widening / narrowing the cuts that bound
each neck) is non-trivial and queued as a follow-up task.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import numpy as np

if TYPE_CHECKING:
    from flexure_designer.bcm_mechanism import BcmGraph
    from flexure_designer.encoding import Candidate
    from flexure_designer.spec import Spec


# ---------------------------------------------------------------------------
# Public report dataclass
# ---------------------------------------------------------------------------


@dataclass
class PolishReport:
    """Output of the additive mass-min polish."""

    skipped: bool = False
    reason: str | None = None
    iterations: int = 0
    converged: bool = False
    mass_before_kg: float = 0.0
    mass_after_kg: float = 0.0
    mass_reduction_pct: float = 0.0
    compliance_before: float = 0.0
    compliance_after: float = 0.0
    compliance_change_pct: float = 0.0
    min_width_hit_count: int = 0
    initial_widths_mm: list[float] = field(default_factory=list)
    optimized_widths_mm: list[float] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Graph helpers
# ---------------------------------------------------------------------------


def _graph_widths_mm(graph: "BcmGraph", spec: "Spec") -> list[float]:
    """Recover w_i for each beam from EA = E*t*w."""
    E_mpa = float(spec.plate.material.young_modulus_gpa) * 1000.0
    t_mm = float(spec.plate.thickness)
    if E_mpa <= 0 or t_mm <= 0:
        raise ValueError("spec.plate.material/thickness must be positive")
    return [float(b.EA_n / (E_mpa * t_mm)) for b in graph.beams]


def _set_graph_widths(
    graph: "BcmGraph", widths_mm: np.ndarray, spec: "Spec"
) -> "BcmGraph":
    """Return a new BcmGraph with EI/EA recomputed for the given widths."""
    import copy

    from flexure_designer.bcm_mechanism import BcmBeam2D

    E_mpa = float(spec.plate.material.young_modulus_gpa) * 1000.0
    t_mm = float(spec.plate.thickness)

    new_graph = copy.deepcopy(graph)
    new_beams = []
    for beam, w in zip(graph.beams, widths_mm, strict=False):
        w_f = float(max(w, 1e-6))
        I = t_mm * w_f ** 3 / 12.0
        A = t_mm * w_f
        new_beams.append(BcmBeam2D(
            node_a=beam.node_a, node_b=beam.node_b,
            length_mm=beam.length_mm, angle_rad=beam.angle_rad,
            EI_n_mm2=E_mpa * I, EA_n=E_mpa * A,
        ))
    new_graph.beams = new_beams
    return new_graph


def _find_node(graph: "BcmGraph", label: str) -> int | None:
    for i, n in enumerate(graph.nodes):
        if label in n.region_labels:
            return i
    return None


def _bc_indices(graph: "BcmGraph", spec: "Spec") -> tuple[int, int, int, int, int]:
    """Resolve (act_idx, ground_idx, out_idx, in_dof_idx, out_dof_idx).

    Mirrors ``bcm_evaluate_mechanism`` so the polish optimises the same
    compliance value the rest of the pipeline reports.
    """
    from flexure_designer.bcm_mechanism import _dof_index

    ground_idx = _find_node(graph, "fixed_mount")
    act_idx = _find_node(graph, "actuator_pad")
    out_idx = _find_node(graph, "moving_platform")
    if ground_idx is None or act_idx is None or out_idx is None:
        raise ValueError("polish: graph missing required region host bodies")

    intended_dof = spec.motion.intended_dof
    actuator_dof = spec.motion.actuator_dof or intended_dof
    in_dof_idx = _dof_index(actuator_dof)
    out_dof_idx = _dof_index(intended_dof)
    return act_idx, ground_idx, out_idx, in_dof_idx, out_dof_idx


# ---------------------------------------------------------------------------
# Mass + compliance evaluators
# ---------------------------------------------------------------------------


def _total_mass(
    graph: "BcmGraph",
    widths_mm: np.ndarray,
    rho_kg_m3: float,
    plate_thickness_mm: float,
) -> float:
    """Mass of all beams in kg.

    M = rho * t * sum(w_i * L_i) with rho in kg/m^3 and w*L*t in mm^3,
    so we multiply the mm^3 sum by 1e-9 to convert to m^3.
    """
    vol_mm3 = float(np.sum(widths_mm * np.array(
        [b.length_mm for b in graph.beams], dtype=float
    ))) * float(plate_thickness_mm)
    return float(rho_kg_m3 * vol_mm3 * 1e-9)


def _mass_gradient(
    graph: "BcmGraph", rho_kg_m3: float, plate_thickness_mm: float
) -> np.ndarray:
    """dM/dw_i = rho * t * L_i (kg / mm). Closed form."""
    Ls = np.array([b.length_mm for b in graph.beams], dtype=float)
    return rho_kg_m3 * plate_thickness_mm * Ls * 1e-9


def _fatigue_floor_widths(
    graph: "BcmGraph",
    u: np.ndarray,
    plate_thickness_mm: float,
    fatigue_endurance_mpa: float,
) -> np.ndarray:
    """Per-beam minimum width to satisfy the bending-stress fatigue cap.

    For an Euler-Bernoulli beam under transverse load, the peak bending
    stress at the surface fiber (c = w/2) is
    ``sigma = M·c/I = 6·M / (t·w^2)``. Setting ``sigma <= sigma_fatigue``
    and solving for ``w`` gives ``w >= sqrt(6·M / (t·sigma_fatigue))``.

    The displacement ``u`` is the BCM solution at the *seed* widths
    (i.e. before polish iteration begins). The fatigue floor is
    deliberately frozen at the seed point — letting it move during
    polish would couple ``w`` ↔ ``M(w)`` ↔ floor in a way that creates
    nonlinear chatter at the constraint boundary. As a static floor the
    fatigue lower bound is conservative: as widths shrink during polish,
    the actual moments shrink too (stiffer-elsewhere → less load on the
    softened beam), so the seed-time floor over-reserves a little width.
    """
    from flexure_designer.bcm_mechanism import compute_beam_moments

    moments = compute_beam_moments(graph, u)  # N·mm per beam
    denom = float(plate_thickness_mm) * float(fatigue_endurance_mpa)
    if denom <= 0.0:
        return np.zeros_like(moments)
    return np.sqrt(6.0 * moments / denom)


def _compliance_and_grad(
    graph: "BcmGraph",
    widths_mm: np.ndarray,
    spec: "Spec",
    bc: tuple[int, int, int, int, int],
) -> tuple[float, np.ndarray]:
    """Compute C(w) and dC/dw at the current widths."""
    from flexure_designer.bcm_mechanism import (
        bcm_compliance_gradient,
        solve_mechanism_compliance,
    )

    act_idx, ground_idx, out_idx, in_dof_idx, out_dof_idx = bc
    g_now = _set_graph_widths(graph, widths_mm, spec)

    C = solve_mechanism_compliance(
        g_now,
        force_node_idx=act_idx, force_dof=in_dof_idx, force_value=1.0,
        fixed_node_idx=ground_idx,
        output_node_idx=out_idx, output_dof=out_dof_idx,
    )
    grad = bcm_compliance_gradient(
        g_now,
        force_node_idx=act_idx, force_dof=in_dof_idx, force_value=1.0,
        fixed_node_idx=ground_idx,
        beam_widths_mm=widths_mm.tolist(),
        output_node_idx=out_idx, output_dof=out_dof_idx,
    )
    return float(C), grad


# ---------------------------------------------------------------------------
# Penalty-method gradient descent on the graph
# ---------------------------------------------------------------------------


def polish_graph_widths(
    graph: "BcmGraph",
    spec: "Spec",
    *,
    initial_widths_mm: list[float] | None = None,
    max_iterations: int = 200,
    compliance_softening_allowance: float = 0.10,
    grad_tol: float = 1e-6,
    step_tol: float = 1e-8,
    alpha_compliance: float = 1e8,
    beta_min_width: float = 1e3,
) -> PolishReport:
    """Lower-level entry point that polishes widths on a given BcmGraph.

    Useful both for the candidate-level wrapper and for tests that want
    to exercise the optimiser without the realize/parse plumbing.

    The compliance signal is the *output displacement at the moving-
    platform per unit input force* — same value used in
    ``bcm_evaluate_mechanism``. We constrain it to stay within a band
    [C_target_lo, C_target_hi] = [(1-a)*C0, (1+a)*C0] where ``a`` is
    ``compliance_softening_allowance``. The lower bound prevents over-
    stiffening (lost stroke); the upper bound prevents over-softening
    (over-travel + parasitic-ratio drift). Mass is pushed down by
    gradient descent; the ``beta_min_width`` penalty enforces
    w_i >= w_min as a stress proxy.

    Solves::

        min  M(w) + alpha * max(0, C_target_lo - C(w))^2
                  + alpha * max(0, C(w) - C_target_hi)^2
                  + beta  * sum max(0, w_min - w_i)^2

    The allowance is symmetric by design: a 10% softening allowance also
    permits up to a 10% stiffening swing. This keeps the polished
    mechanism's behaviour close to the GA / CMA-ES winner instead of
    drifting into a different operating regime just because mass is
    cheaper there.
    """
    if spec.plate.material.density_kg_m3 is None:
        return PolishReport(
            skipped=True,
            reason=(
                "Spec material is missing density_kg_m3 — cannot compute "
                "mass; polish skipped."
            ),
        )

    rho = float(spec.plate.material.density_kg_m3)
    t_mm = float(spec.plate.thickness)
    w_min_scalar = float(spec.fab.min_web_thickness)

    if initial_widths_mm is None:
        widths = np.array(_graph_widths_mm(graph, spec), dtype=float)
    else:
        widths = np.array(initial_widths_mm, dtype=float)
    if widths.size == 0 or len(graph.beams) == 0:
        return PolishReport(
            skipped=True,
            reason="Polish-graph: graph has no beams.",
        )

    bc = _bc_indices(graph, spec)
    C0, _ = _compliance_and_grad(graph, widths, spec, bc)

    # Per-beam minimum-width floor: combine the printable web threshold
    # with a fatigue-stress-driven lower bound. The fatigue floor uses
    # the BCM solution at seed widths and is frozen for the rest of the
    # polish (see ``_fatigue_floor_widths`` docstring for rationale).
    w_min_per_beam = np.full(len(graph.beams), w_min_scalar, dtype=float)
    fatigue_mpa = spec.plate.material.fatigue_endurance_mpa
    if fatigue_mpa is not None:
        from flexure_designer.bcm_mechanism import solve_mechanism
        act_idx, ground_idx, _out_idx, in_dof_idx, _out_dof_idx = bc
        try:
            g_seed = _set_graph_widths(graph, widths, spec)
            u_seed = solve_mechanism(
                g_seed,
                force_node_idx=act_idx, force_value=1.0,
                force_dof=in_dof_idx, fixed_node_idx=ground_idx,
            )
            fatigue_floor = _fatigue_floor_widths(
                g_seed, u_seed, t_mm, float(fatigue_mpa)
            )
            w_min_per_beam = np.maximum(w_min_per_beam, fatigue_floor)
        except Exception:
            # Falling back to the printable-web floor on solver error
            # keeps polish robust for parser noise / singular seeds.
            pass
    M0 = _total_mass(graph, widths, rho, t_mm)
    a = float(compliance_softening_allowance)
    C_target_lo = max(C0 * (1.0 - a), 1e-30)
    C_target_hi = C0 * (1.0 + a)

    dM_dw = _mass_gradient(graph, rho, t_mm)

    def objective(w: np.ndarray) -> tuple[float, np.ndarray, float]:
        """Return (penalised obj, dObj/dw, raw C)."""
        C, dC_dw = _compliance_and_grad(graph, w, spec, bc)
        # Mass term
        M = _total_mass(graph, w, rho, t_mm)
        f = M
        df = dM_dw.copy()
        # Compliance lower-bound penalty: violated when C < C_target_lo
        viol_lo = max(0.0, C_target_lo - C)
        if viol_lo > 0.0:
            f += alpha_compliance * viol_lo * viol_lo
            df += alpha_compliance * (-2.0) * viol_lo * dC_dw
        # Compliance upper-bound penalty: violated when C > C_target_hi
        viol_hi = max(0.0, C - C_target_hi)
        if viol_hi > 0.0:
            f += alpha_compliance * viol_hi * viol_hi
            df += alpha_compliance * 2.0 * viol_hi * dC_dw
        # Min-width penalty per beam (uses per-beam floor so fatigue
        # lower bound is enforced together with min_web_thickness).
        below = np.maximum(0.0, w_min_per_beam - w)
        if np.any(below > 0):
            f += beta_min_width * float(np.sum(below * below))
            # d/dw_i [(w_min - w_i)^2] = -2*(w_min - w_i) when below > 0,
            # else 0.
            df += beta_min_width * (-2.0) * below
        return float(f), df, C

    converged = False
    last_C = C0
    iteration = 0
    f_curr, g_curr, last_C = objective(widths)

    # initial step: take a fraction of the median mass-gradient magnitude
    step = 1.0
    if np.linalg.norm(g_curr) > 0:
        step = 0.5 * float(np.median(widths) / max(np.linalg.norm(g_curr), 1e-12))
    step = max(min(step, 10.0), 1e-6)

    f_prev = f_curr
    for iteration in range(1, max_iterations + 1):
        gnorm = float(np.linalg.norm(g_curr))
        if gnorm < grad_tol:
            converged = True
            break
        # Backtracking line search
        accepted = False
        s = step
        for _bt in range(30):
            w_try = widths - s * g_curr
            # Hard floor at half the per-beam minimum (or 1e-3 mm, whichever
            # is larger) to keep the solver away from singular K. Soft
            # penalty above pushes back to the per-beam minimum.
            hard_floor = np.maximum(0.5 * w_min_per_beam, 1e-3)
            w_try = np.maximum(w_try, hard_floor)
            try:
                f_try, g_try, C_try = objective(w_try)
            except Exception:
                f_try = float("inf")
                g_try = g_curr
                C_try = last_C
            # Armijo with c1=1e-4
            if f_try <= f_curr - 1e-4 * s * gnorm * gnorm:
                widths = w_try
                f_curr = f_try
                g_curr = g_try
                last_C = C_try
                accepted = True
                # Grow step a bit for next iter
                step = min(s * 1.5, 1e3)
                break
            s *= 0.5
        if not accepted:
            # No descent direction found; declare convergence.
            converged = True
            break
        if s < step_tol:
            converged = True
            break
        # Relative-objective convergence: objective barely moved.
        if abs(f_prev - f_curr) <= 1e-12 * (1.0 + abs(f_prev)):
            converged = True
            break
        f_prev = f_curr

    # Final values
    M_after = _total_mass(graph, widths, rho, t_mm)
    C_after = last_C
    initial_widths = _graph_widths_mm(graph, spec) if initial_widths_mm is None \
        else list(map(float, initial_widths_mm))

    return PolishReport(
        skipped=False,
        reason=None,
        iterations=iteration,
        converged=converged,
        mass_before_kg=M0,
        mass_after_kg=M_after,
        mass_reduction_pct=(
            100.0 * (M0 - M_after) / M0 if M0 > 0 else 0.0
        ),
        compliance_before=C0,
        compliance_after=C_after,
        compliance_change_pct=(
            100.0 * (C_after - C0) / C0 if C0 > 0 else 0.0
        ),
        min_width_hit_count=int(np.sum(widths <= w_min_per_beam + 1e-6)),
        initial_widths_mm=initial_widths,
        optimized_widths_mm=[float(w) for w in widths],
    )


# ---------------------------------------------------------------------------
# Candidate-level entry point
# ---------------------------------------------------------------------------


def polish_for_manufacturing(
    candidate: "Candidate",
    spec: "Spec",
    *,
    max_iterations: int = 100,
    compliance_softening_allowance: float = 0.10,
) -> PolishReport:
    """Graph-level mass-minimisation polish.

    Returns a ``PolishReport`` with predicted mass reduction and optimal
    widths, but does NOT modify the candidate geometry — the inverse-
    mapping from graph beam widths to candidate slot widths is queued
    as a follow-up. This keeps the first pass scope-contained.

    The polish is silently skipped (returns a ``skipped=True`` report)
    when:
    * ``spec.fab.polish_strategy`` is None or "subtractive_clearance_min"
    * ``spec.plate.material.density_kg_m3`` is None
    * The candidate's parsed BCM graph is degenerate
    """
    strategy = spec.fab.polish_strategy
    if strategy is None:
        return PolishReport(
            skipped=True,
            reason="No polish_strategy set on spec.fab.",
        )
    if strategy == "subtractive_clearance_min":
        return PolishReport(
            skipped=True,
            reason=(
                "subtractive_clearance_min strategy is queued as a "
                "future task — current polish is a no-op."
            ),
        )
    if strategy != "additive_mass_min":
        return PolishReport(
            skipped=True,
            reason=f"Unknown polish_strategy {strategy!r}.",
        )

    if spec.plate.material.density_kg_m3 is None:
        return PolishReport(
            skipped=True,
            reason=(
                "Spec material is missing density_kg_m3 — additive "
                "mass polish requires explicit material density."
            ),
        )

    from flexure_designer.bcm_mechanism import (
        DegenerateGraphError,
        bcm_graph_from_parsed,
    )
    from flexure_designer.geometry import realize_candidate
    from flexure_designer.topology import parse_topology

    try:
        poly = realize_candidate(candidate, spec)
        parsed = parse_topology(poly, spec)
        if not parsed.bodies or not parsed.necks:
            return PolishReport(
                skipped=True,
                reason="Polish: candidate parsed to a degenerate graph.",
            )
        graph = bcm_graph_from_parsed(parsed, spec)
    except DegenerateGraphError as exc:
        return PolishReport(
            skipped=True, reason=f"Polish: degenerate graph ({exc}).",
        )
    except Exception as exc:  # parser noise — never crash the GA
        return PolishReport(
            skipped=True, reason=f"Polish: parse/realize failed ({exc}).",
        )

    return polish_graph_widths(
        graph,
        spec,
        max_iterations=max_iterations,
        compliance_softening_allowance=compliance_softening_allowance,
    )


# ---------------------------------------------------------------------------
# Strategy dispatch (Phase 5 #density-polish — Task 8)
# ---------------------------------------------------------------------------


def dispatch_polish(
    candidate: "Candidate", spec: "Spec"
) -> "Candidate | PolishReport":
    """Route a polish call to the right strategy based on ``spec.fab.polish_strategy``.

    Returns:
      * a polished :class:`Candidate` for the ``"density_polish"`` strategy,
      * a :class:`PolishReport` for the graph-level ``"additive_mass_min"`` /
        ``"subtractive_clearance_min"`` strategies (current behaviour preserved),
      * a skipped ``PolishReport`` when no strategy is configured.

    The mixed return type is deliberate: the density polish modifies geometry
    (returning a refined candidate), while the older graph-level polish only
    reports predicted width changes without touching the candidate.
    """
    strategy = spec.fab.polish_strategy
    if strategy == "density_polish":
        from flexure_designer.density_polish import polish_density

        return polish_density(candidate, spec)
    if strategy == "density_mechanism":
        # Same code path as density_polish, but with the Sigmund-1997 mutual-
        # strain-energy compliant-mechanism objective. Selecting this strategy
        # by name (rather than via a sub-field on motion) keeps the YAML
        # self-describing.
        from flexure_designer.density_polish import polish_density

        return polish_density(candidate, spec, objective="mse")
    return polish_for_manufacturing(candidate, spec)
