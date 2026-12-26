"""Builder-level buckling margin verifier.

``verify_buckling(comp)`` lowers a :class:`~flexure_designer_gen3.builder.composition.Composition`
to its coupled ``NonlinearModel`` via
:func:`~flexure_designer_gen3.builder.lowering.lower_composition_to_model`, then calls
:func:`~flexure_designer_gen3.buckling.compute_buckling_load_factor` with the
scaled ``base_loads`` and ``fixed_dofs`` from the lowered model.

The result is a :class:`BucklingVerdict` — a frozen dataclass capturing:

- ``load_factor``: the linearized critical load factor λ (float or None).
- ``has_buckling_root``: True when a finite positive λ EXISTS (a buckling mode
  was found) — this is almost always True for any compressible structure and
  says NOTHING about safety at the operating point; read ``load_factor`` /
  ``safe_under_declared_load`` for that. (Renamed from ``buckles`` to avoid the
  misreading "this design buckles at the requested load".)
- ``safe_under_declared_load``: True iff the structure does NOT buckle at or below
  the declared load — i.e. verified tension OR ``λ >= 1``.
- ``buckling_load_n``: λ × |declared input load| (the absolute load in N at
  which buckling is predicted), or None when stable.
- ``stable``: True only for a verified negative spectrum (tension-dominated; K_g
  stabilises rather than destabilises — no buckling root exists for this load
  direction).
- ``n_nodes``: number of FE nodes in the lowered model.
- ``notes``: diagnostic tuple from the underlying solver.
- ``to_dict()``: JSON-safe dict (no Inf/NaN, Nones preserved as ``null``).

---

NON-CLAIMS (read before interpreting results)
--------------------------------------------
(a) **Beam/co-rotational fidelity only, NOT realized-continuum.**
    ``λ`` is computed from the BEAM-element geometric stiffness matrix, which
    captures Euler-column-style buckling of slender blade elements. It does NOT
    account for 2D continuum effects, local plate buckling, or stress
    concentrations.  ``verify_realized`` (the plane-stress FEA oracle) uses a
    linear plane-stress solve with no geometric stiffness term and therefore
    CANNOT see buckling at all — the two verifiers measure different things.

(b) **Linearized (bifurcation) threshold only, NOT a snap-through trace.**
    ``λ`` is the smallest positive eigenvalue of ``K_m φ = −λ K_g φ``: the
    *load scale factor at which the tangent stiffness first becomes singular*.
    This is the classic Euler buckling load — the *threshold for the onset of
    instability*.  Full post-buckle characterization (snap-through F–D trace,
    negative-stiffness regime, bistable equilibria) requires arc-length
    continuation (Riks method), which is separate from this verifier.
    The co-rotational load-controlled Newton-Raphson solver diverges at the
    limit point; it does not trace through it.

(c) **Safety margin interpretation**: ``load_factor = λ`` means the declared
    input load can be scaled λ× before the linearized buckling threshold is
    reached.  λ > 1 = the design is stable under the declared load (with margin
    λ − 1); λ < 1 = the declared load already exceeds the buckling load at beam
    fidelity (conservative warning, not necessarily a realized failure).

(d) **No pre-curved-beam primitive**: the builder catalog has no
    ``initial_curvature`` parameter on ``fixed_guided_blade`` or any other
    primitive.  A pre-arched bistable beam must be constructed directly as a
    ``NonlinearModel`` with offset nodes — it cannot be built via the builder
    catalog. This is a captured grammar limitation.

(e) **Reference direction**: a declared translational stroke uses the
    positive input axis. For a rotational input, the anchor magnitude is
    interpreted in N·mm and the translational stroke field is ignored.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from flexure_designer_gen3.buckling import BucklingResult, compute_buckling_load_factor
from flexure_designer_gen3.builder.composition import Composition
from flexure_designer_gen3.builder.lowering import LoweredModel, lower_composition_to_model
from flexure_designer_gen3.nonlinear_linear_solve import solve_linear_frame

__all__ = ["BucklingVerdict", "verify_buckling"]


@dataclass(frozen=True)
class BucklingVerdict:
    """Result of a builder-level buckling margin check.

    Attributes
    ----------
    load_factor
        Linearized critical load factor λ (beam/co-rotational fidelity).
        The structure buckles when the applied load reaches λ × reference_load.
        When absent, see status for the reason.
    has_buckling_root
        ``True`` iff ``load_factor`` is a finite positive number, i.e. a
        buckling root was found at beam fidelity.  ``False`` when stable or
        when lowering failed.
    buckling_load_n
        Absolute load magnitude at which buckling is predicted:
        ``load_factor × |declared_input_load_N|``.  ``None`` when
        ``load_factor`` is ``None`` or when no input load is declared.
    stable
        ``True`` only for a verified tension-dominated
        problem where K_g is positive semi-definite (adds stiffness).
    n_nodes
        Number of FE nodes in the lowered model (0 if lowering failed).
    notes
        Tuple of diagnostic strings from the underlying solver and this
        wrapper.
    """
    load_factor: float | None
    has_buckling_root: bool
    buckling_load_n: float | None
    stable: bool
    safe_under_declared_load: bool
    n_nodes: int
    notes: tuple[str, ...]
    status: str = "not_evaluated"
    reference_force_n: float | None = None
    reference_moment_n_mm: float | None = None
    buckling_moment_n_mm: float | None = None

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-safe dict.  No Inf/NaN values; None → ``None``."""

        def _safe(v: float | None) -> float | None:
            if v is None:
                return None
            if not math.isfinite(v):
                return None
            return v

        return {
            "status": self.status,
            "reference_force_n": _safe(self.reference_force_n),
            "reference_moment_n_mm": _safe(self.reference_moment_n_mm),
            "buckling_moment_n_mm": _safe(self.buckling_moment_n_mm),
            "load_factor": _safe(self.load_factor),
            "has_buckling_root": self.has_buckling_root,
            "buckling_load_n": _safe(self.buckling_load_n),
            "stable": self.stable,
            "safe_under_declared_load": self.safe_under_declared_load,
            "n_nodes": self.n_nodes,
            "notes": list(self.notes),
        }


def _reference_loads(
    comp: Composition, lowered: LoweredModel, moment_springs: list[Any]
) -> tuple[dict[str, tuple[float, float, float]], str]:
    """Scale the resolved input to its stroke, otherwise use its declared force."""
    anchor = next((a for a in comp.anchors if a.id == lowered.input_anchor_id), None)
    if anchor is None or not lowered.base_loads:
        return {}, "No resolved input."
    node, axis = lowered.input_dof
    if anchor.max_stroke_mm and axis in (0, 1):
        lin = solve_linear_frame(lowered.model, loads=lowered.base_loads,
                                 fixed_dofs=lowered.fixed_dofs, moment_springs=moment_springs)
        displacement = lin.displacements_mm[lin.dof_map[node][axis]]
        if not math.isfinite(displacement) or displacement <= 0:
            raise ValueError("No positive input compliance at the declared stroke")
        scale = abs(anchor.max_stroke_mm) / float(displacement)
        note = f"Linear force for {anchor.max_stroke_mm:g} mm input stroke."
    else:
        scale = anchor.force_n
        note = "Declared input magnitude applied on the input axis."
    if not math.isfinite(scale):
        raise ValueError("Nonfinite reference load")
    fx, fy, moment = lowered.base_loads[node]
    return {node: (scale * fx, scale * fy, scale * moment)}, note


def verify_buckling(
    comp: Composition,
    *,
    moment_springs: list[Any] | None = None,
) -> BucklingVerdict:
    """Compute the linearized buckling load factor for a builder composition.

    Procedure
    ---------
    1. Lower the composition via
       :func:`~flexure_designer_gen3.builder.lowering.lower_composition_to_model`.
    2. Call :func:`~flexure_designer_gen3.buckling.compute_buckling_load_factor`
       with scaled reference loads and the lowered model's ``fixed_dofs``.
    3. Wrap the result in a :class:`BucklingVerdict`.

    Parameters
    ----------
    comp
        A :class:`~flexure_designer_gen3.builder.composition.Composition`.
    moment_springs
        Optional list of pivot moment springs passed through to
        :func:`~flexure_designer_gen3.buckling.compute_buckling_load_factor`.
        Same schema as the underlying solver (``{"node": ..., "K_theta_N_mm_per_rad": ...}``).

    Returns
    -------
    BucklingVerdict

    Notes
    -----
    Fail-closed: if lowering fails (e.g. disconnected composition, unregistered
    module), returns a verdict with ``has_buckling_root=False``, ``load_factor=None``,
    and a descriptive note — it does NOT propagate the exception to the caller.
    This mirrors the fail-safe contract of the burial fix in ``lowering.py``.

    NON-CLAIMS: see module docstring.
    """
    # ---- Step 1: lower the composition ------------------------------------
    try:
        lowered = lower_composition_to_model(comp)
    except Exception as exc:
        return BucklingVerdict(
            load_factor=None,
            has_buckling_root=False,
            buckling_load_n=None,
            stable=False,
            safe_under_declared_load=False,
            n_nodes=0,
            notes=(
                f"Lowering failed: {exc}. "
                "verify_buckling cannot proceed without a valid FE model.",
            ),
        )

    model = lowered.model
    n_nodes = len(model.nodes)

    # ---- Step 2: compute buckling load factor ------------------------------
    try:
        if moment_springs is None:
            moment_springs = list(getattr(model, "pivot_moment_springs", ()))
        loads, reference_note = _reference_loads(comp, lowered, moment_springs)
        result: BucklingResult = compute_buckling_load_factor(
            model,
            loads=loads,
            fixed_dofs=lowered.fixed_dofs,
            moment_springs=moment_springs,
        )
    except Exception as exc:
        return BucklingVerdict(
            load_factor=None,
            has_buckling_root=False,
            buckling_load_n=None,
            stable=False,
            safe_under_declared_load=False,
            n_nodes=n_nodes,
            status="solver_failed",
            notes=(
                f"compute_buckling_load_factor failed: {exc}.",
            ),
        )

    # ---- Step 3: derive verdict fields ------------------------------------
    lf = result.load_factor
    has_buckling_root = lf is not None and math.isfinite(lf) and lf > 0.0
    stable = result.status == "tension_dominated"
    # Safe at the operating point iff it does NOT buckle at or below the declared
    # load: stable (no root) OR the critical factor is >= 1.
    safe_under_declared_load = stable or (lf is not None and lf >= 1.0)

    force = math.hypot(*(v for fx, fy, _ in loads.values() for v in (fx, fy)))
    moment = math.hypot(*(m for _, _, m in loads.values()))
    buckling_load_n = lf * force if lf is not None and force else None
    buckling_moment = lf * moment if lf is not None and moment else None

    # Collect notes: solver note + fidelity non-claims summary.
    fidelity_note = (
        "NON-CLAIMS: (a) λ is BEAM/co-rotational fidelity — verify_realized "
        "cannot see buckling (no geometric stiffness in plane-stress FEA). "
        "(b) This is the linearized bifurcation threshold, NOT a snap-through "
        "trace — full bistability needs arc-length continuation. "
        "(c) Safety margin interpretation: declared load can be scaled λ× "
        "before buckling threshold. (d) No pre-curved-beam primitive in the "
        "builder catalog. (e) Translational stroke assumes positive input direction."
    )
    notes_out = (result.notes, reference_note, fidelity_note)

    return BucklingVerdict(
        load_factor=lf,
        has_buckling_root=has_buckling_root,
        buckling_load_n=buckling_load_n,
        stable=stable,
        safe_under_declared_load=safe_under_declared_load,
        n_nodes=n_nodes,
        notes=notes_out,
        status=result.status,
        reference_force_n=force,
        reference_moment_n_mm=moment,
        buckling_moment_n_mm=buckling_moment,
    )
