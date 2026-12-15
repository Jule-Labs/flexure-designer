"""Six-direction stiffness at a design's reference anchor (spec §2).

Beam / linear / isotropic fidelity: the in-plane 3×3 block comes from the 2D
Euler-Bernoulli frame (authoritative: it knows pivot moment springs); the
out-of-plane columns come from the linear 3D-frame lift in oop_frame.py.
"""
from __future__ import annotations
from dataclasses import dataclass, asdict
from typing import Any
import numpy as np
from flexure_designer_gen3.builder.lowering import lower_composition_to_model
from flexure_designer_gen3.nonlinear_linear_solve import solve_linear_frame
from flexure_designer_gen3.nonlinear_compiler import get_pivot_moment_springs
from flexure_designer_gen3.builder.oop_frame import _solve_3d, _fixed_dofs_3d, _resolve_nu

# A diagonal compliance below this magnitude (or non-finite, or <= 0) is not
# a trustworthy stiffness — it's the fingerprint of a near-singular/degenerate
# submatrix (e.g. a numerically starved DOF), not a genuinely infinite
# stiffness. Treated as NaN rather than inf so it can never silently pass a
# ">= min_ratio" gate (see check_function_tag).
_MIN_USABLE_COMPLIANCE = 1e-15

AXES = ("x", "y", "z", "rx", "ry", "rz")
TRANSLATIONS, ROTATIONS = ("x", "y", "z"), ("rx", "ry", "rz")
FIDELITY = "beam-linear-isotropic"
_2D_TO_6 = {0: 0, 1: 1, 2: 5}        # 2D dof (ux, uy, rz) -> 6-dof index
_TAGS_WITHOUT_EXPECTATION = ("spring", "reducer", "stage_xy", "stage_rot", "bistable")

@dataclass(frozen=True)
class StiffnessMap:
    reference: str
    reference_node: str
    travel_axis: str
    compliance: tuple[tuple[float, ...], ...]
    k: dict[str, float]
    ratio_to_travel: dict[str, float]
    softest_axis: str
    cross_coupling_in_plane: tuple[tuple[float, ...], ...]
    fidelity: str = FIDELITY
    notes: tuple[str, ...] = ()
    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

@dataclass(frozen=True)
class FunctionCheck:
    ok: bool
    tag: str
    failing: tuple[str, ...]
    notes: tuple[str, ...]

def _family(axis: str) -> tuple[str, ...]:
    return TRANSLATIONS if axis in TRANSLATIONS else ROTATIONS

def _reference_anchor(comp, reference: str):
    if reference not in ("output", "input"):
        raise ValueError(f"reference must be 'output' or 'input', got {reference!r}")
    anchors = [a for a in comp.anchors if a.role == reference]
    if not anchors:
        raise ValueError(f"composition has no {reference} anchor")
    return anchors[0]

def stiffness_map(comp, *, reference: str = "output", travel_axis: str | None = None) -> StiffnessMap:
    anchor = _reference_anchor(comp, reference)
    lo = lower_composition_to_model(comp)
    node = (lo.output_dof if reference == "output" else lo.input_dof)[0]
    if not node:
        raise ValueError(f"{reference} anchor did not resolve to a model node")
    if travel_axis is None:
        travel_axis = anchor.motion_axis if reference == "output" else anchor.force_axis
    if travel_axis not in AXES:
        raise ValueError(f"travel_axis must be one of {AXES}, got {travel_axis!r}")
    C = np.zeros((6, 6))
    springs = get_pivot_moment_springs(lo.model)
    # in-plane columns (Fx, Fy, Mz) from the 2D frame
    for col2d, col6 in _2D_TO_6.items():
        load = [0.0, 0.0, 0.0]; load[col2d] = 1.0
        res = solve_linear_frame(lo.model, loads={node: tuple(load)}, fixed_dofs=lo.fixed_dofs,
                                 moment_springs=springs)
        dm = res.dof_map[node]
        for row2d, row6 in _2D_TO_6.items():
            C[row6, col6] = float(res.displacements_mm[dm[row2d]])
    # out-of-plane columns (Fz, Mx, My) from the 3D lift. nu is resolved from
    # the composition's dominant material (same resolution oop_frame.py's
    # verify_out_of_plane uses) rather than hardcoding spring-steel's 0.3 —
    # PLA (nu=0.36) previously got wrong torsional terms by several percent.
    nu = _resolve_nu(comp)
    fixed3d = _fixed_dofs_3d(lo.fixed_dofs)
    for col6 in (2, 3, 4):
        load6 = [0.0] * 6; load6[col6] = 1.0
        u, dm3 = _solve_3d(lo.model, fixed3d, {node: tuple(load6)}, nu)
        base = dm3[node]
        for row6 in range(6):
            C[row6, col6] = float(u[base + row6])

    # k[ax] = 1/C[ax,ax], EXCEPT a diagonal compliance that is not finite, is
    # <= 0, or is smaller in magnitude than _MIN_USABLE_COMPLIANCE yields
    # k = nan (never inf): near-zero/negative/NaN diagonals are the signature
    # of a degenerate submatrix, not a genuinely infinite stiffness, and an
    # inf value used to be able to sail through a ">= min_ratio" gate
    # undetected (reviewer finding).
    k: dict[str, float] = {}
    bad_axis_notes: list[str] = []
    for i, ax in enumerate(AXES):
        c = C[i, i]
        if np.isfinite(c) and c >= _MIN_USABLE_COMPLIANCE:
            k[ax] = 1.0 / c
        else:
            k[ax] = float("nan")
            bad_axis_notes.append(
                f"axis {ax!r}: diagonal compliance C[{ax},{ax}]={c!r} is not usable "
                f"(non-finite, <= 0, or < {_MIN_USABLE_COMPLIANCE:g}); k[{ax!r}] set to nan"
            )

    fam = _family(travel_axis)
    kt = k[travel_axis]
    # A ratio is nan whenever EITHER side of it is unusable: the travel-axis
    # k (kt) not finite/positive, or the off-axis k itself not finite.
    ratios = {
        ax: (k[ax] / kt if np.isfinite(kt) and kt > 0 and np.isfinite(k[ax]) else float("nan"))
        for ax in fam if ax != travel_axis
    }

    # softest_axis is computed over FINITE k only, so a bad (nan) diagonal
    # can never be reported as "the softest axis" nor silently win a min()
    # comparison against nan.
    finite_fam = [ax for ax in fam if np.isfinite(k[ax])]
    if finite_fam:
        softest = min(finite_fam, key=lambda ax: k[ax])
    else:
        softest = travel_axis
        bad_axis_notes.append(
            f"no finite k in axis family {fam!r}; softest_axis defaulted to "
            f"travel_axis {travel_axis!r}"
        )

    ip = [0, 1, 5]
    cc = tuple(tuple(abs(C[i, j]) / max(np.sqrt(abs(C[i, i] * C[j, j])), 1e-15) for j in ip) for i in ip)
    notes = tuple(bad_axis_notes) + (() if softest == travel_axis else (
        f"softest axis is {softest!r}, not the travel axis {travel_axis!r}",))
    return StiffnessMap(reference=reference, reference_node=node, travel_axis=travel_axis,
                        compliance=tuple(tuple(float(v) for v in row) for row in C), k=k,
                        ratio_to_travel=ratios, softest_axis=softest,
                        cross_coupling_in_plane=cc, notes=notes)

def check_function_tag(smap: StiffnessMap, tag: str, *, min_ratio: float = 20.0) -> FunctionCheck:
    if tag in _TAGS_WITHOUT_EXPECTATION:
        return FunctionCheck(True, tag, (), ("no stiffness-map expectation for this tag",))
    if tag == "guide":
        if smap.travel_axis not in TRANSLATIONS:
            return FunctionCheck(False, tag, (smap.travel_axis,), ("a guide's travel axis must be a translation",))
    elif tag == "pivot":
        if smap.travel_axis not in ROTATIONS:
            return FunctionCheck(False, tag, (smap.travel_axis,), ("a pivot's travel axis must be a rotation",))
    else:
        raise ValueError(f"unknown function tag {tag!r}")
    # A non-finite ratio (nan or inf) ALWAYS fails, regardless of the ">="
    # comparison below: `inf >= min_ratio` is True (would otherwise sail
    # through the gate undetected — the reviewer-reported bug), and NaN
    # comparisons are silently False either way. Check finiteness explicitly
    # first so both failure shapes are caught the same way.
    failing = tuple(
        ax for ax, r in smap.ratio_to_travel.items()
        if not np.isfinite(r) or not (r >= min_ratio)
    )
    notes = tuple(
        (f"{ax}: ratio not finite (k_{ax}/k_travel = {smap.ratio_to_travel[ax]!r})"
         if not np.isfinite(smap.ratio_to_travel[ax])
         else f"k_{ax}/k_travel = {smap.ratio_to_travel[ax]:.2f} < {min_ratio}")
        for ax in failing
    )
    return FunctionCheck(not failing, tag, failing, notes)
