"""Load and evaluate docs/formulas/flexure_formulas.json, and compare it with Flexure Designer.

The JSON file is a list of published closed-form flexure formulas in SI units. Each entry has a
Python expression that uses only names from :mod:`math` and the entry's own variables. This
module checks the file, evaluates the worked examples, and runs independent cross-checks
against the Flexure Designer solvers (beam frame, linearized buckling, co-rotational frame
and the quadratic plate mesh).

Run ``uv run python scripts/flexure_formulas.py`` for the agreement table, or
``--markdown`` for the same table as Markdown.
"""

from __future__ import annotations

import argparse
import ast
import functools
import json
import math
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
DATA_PATH = REPO_ROOT / "docs" / "formulas" / "flexure_formulas.json"

MATH_NAMES = {k: getattr(math, k) for k in dir(math) if not k.startswith("_")}
REQUIRED_KEYS = (
    "id",
    "name",
    "quantity",
    "element",
    "expression",
    "variables",
    "assumptions",
    "accuracy",
    "source",
    "example",
)
_ALLOWED_NODES = (
    ast.Expression,
    ast.BinOp,
    ast.UnaryOp,
    ast.Call,
    ast.Name,
    ast.Load,
    ast.Constant,
    ast.Add,
    ast.Sub,
    ast.Mult,
    ast.Div,
    ast.Pow,
    ast.USub,
    ast.UAdd,
)
# ``validity`` strings may also compare and combine with ``and``.
_VALIDITY_NODES = _ALLOWED_NODES + (
    ast.Compare,
    ast.Lt,
    ast.LtE,
    ast.Gt,
    ast.GtE,
    ast.BoolOp,
    ast.And,
)


# ---------------------------------------------------------------------------
# Loading and evaluation
# ---------------------------------------------------------------------------


def load(path: Path = DATA_PATH) -> dict[str, Any]:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def formulas(path: Path = DATA_PATH) -> dict[str, dict[str, Any]]:
    return {f["id"]: f for f in load(path)["formulas"]}


def expression_names(expression: str, allowed: tuple[type, ...] = _ALLOWED_NODES) -> set[str]:
    """Names used by ``expression``; ValueError for anything but arithmetic and math calls."""
    tree = ast.parse(expression, mode="eval")
    names: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, allowed):
            raise ValueError(f"{type(node).__name__} is not allowed in {expression!r}")
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.func.id not in MATH_NAMES:
                raise ValueError(f"only math functions may be called in {expression!r}")
            if node.keywords:
                raise ValueError(f"keyword arguments are not allowed in {expression!r}")
        if isinstance(node, ast.Name):
            names.add(node.id)
    return names


def evaluate(entry: Mapping[str, Any], inputs: Mapping[str, float]) -> float:
    """Evaluate one formula with SI inputs."""
    expr = entry["expression"]
    free = expression_names(expr) - MATH_NAMES.keys()
    missing = free - inputs.keys()
    if missing:
        raise KeyError(f"{entry['id']}: missing inputs {sorted(missing)}")
    scope = {**MATH_NAMES, **{k: float(v) for k, v in inputs.items() if k in free}}
    return float(eval(compile(expr, entry["id"], "eval"), {"__builtins__": {}}, scope))


def in_validity(entry: Mapping[str, Any], inputs: Mapping[str, float]) -> bool:
    """True when ``inputs`` satisfy the entry's ``validity`` condition (or it has none)."""
    cond = entry.get("validity")
    if not cond:
        return True
    expression_names(cond, _VALIDITY_NODES)
    scope = {**MATH_NAMES, **{k: float(v) for k, v in inputs.items()}}
    return bool(eval(compile(cond, entry["id"] + ".validity", "eval"), {"__builtins__": {}}, scope))


def validate(data: Mapping[str, Any]) -> list[str]:
    """Return a list of schema problems (empty when the file is consistent)."""
    problems: list[str] = []
    seen: set[str] = set()
    for f in data.get("formulas", []):
        fid = f.get("id", "?")
        for key in REQUIRED_KEYS:
            if key not in f:
                problems.append(f"{fid}: missing {key}")
        if fid in seen:
            problems.append(f"{fid}: duplicate id")
        seen.add(fid)
        try:
            used = expression_names(f.get("expression", "")) - MATH_NAMES.keys()
        except (SyntaxError, ValueError) as exc:
            problems.append(f"{fid}: {exc}")
            continue
        declared = set(f.get("variables", {}))
        shadowed = declared & MATH_NAMES.keys()
        if shadowed:
            problems.append(f"{fid}: variables {sorted(shadowed)} shadow math names")
        if used != declared - shadowed:
            problems.append(
                f"{fid}: expression uses {sorted(used)} but declares {sorted(declared)}"
            )
        for name, var in f.get("variables", {}).items():
            for key in ("meaning", "unit", "range"):
                if key not in var:
                    problems.append(f"{fid}.{name}: missing {key}")
        src = f.get("source", {})
        for key in ("citation", "equation", "page"):
            if not src.get(key):
                problems.append(f"{fid}: source.{key} is empty")
        if f.get("validity"):
            try:
                extra = (
                    expression_names(f["validity"], _VALIDITY_NODES) - MATH_NAMES.keys() - declared
                )
            except (SyntaxError, ValueError) as exc:
                problems.append(f"{fid}: validity: {exc}")
                extra = set()
            if extra:
                problems.append(f"{fid}: validity uses undeclared {sorted(extra)}")
        acc = f.get("accuracy", {})
        if not acc.get("text") or "max_rel_error" not in acc:
            problems.append(f"{fid}: accuracy needs text and max_rel_error (null when not stated)")
        ex = f.get("example", {})
        if set(ex.get("inputs", {})) != declared:
            problems.append(f"{fid}: example inputs do not match the variables")
        elif not in_validity(f, ex["inputs"]):
            problems.append(f"{fid}: example is outside the validity condition")
        for name, value in ex.get("inputs", {}).items():
            lo, hi = f["variables"].get(name, {}).get("range", [None, None])
            if (lo is not None and value < lo) or (hi is not None and value > hi):
                problems.append(f"{fid}: example {name}={value} is outside {lo}..{hi}")
    return problems


def example_error(entry: Mapping[str, Any]) -> float:
    ex = entry["example"]
    got = evaluate(entry, ex["inputs"])
    return abs(got - ex["expected"]) / abs(ex["expected"])


# ---------------------------------------------------------------------------
# Flexure Designer measurements (millimetre, newton, MPa internally)
# ---------------------------------------------------------------------------


def _frame_model(module_id: str, params: Mapping[str, Any]):
    import flexure_designer_gen3.builder  # noqa: F401  (registers the modules)
    from flexure_designer_gen3.builder.registry import resolve_model
    from flexure_designer_gen3.nonlinear import NonlinearModel

    frag = resolve_model(f"{module_id}.analysis")(dict(params), instance_id="ref")
    ports = {t.port_id: t.node_name for t in frag.port_terminals}
    first = frag.nodes[0].name
    model = NonlinearModel(
        nodes=frag.nodes,
        elements=frag.elements,
        input_port=first,
        output_port=first,
        motion_transforms=(),
        witness_motion_transforms=(),
        mode="parametric",
        model_warnings=(),
    )
    return model, ports


def _dof(result, node: str, k: int) -> float:
    return float(result.displacements_mm[result.dof_map[node][k]])


def fd_frame(
    module_id: str,
    params: Mapping[str, Any],
    loads: Mapping[str, tuple],
    fixed: list[tuple[str, int]],
    read: tuple[str, int],
) -> float:
    """Linear frame response of a builder module; ports are named, not node names."""
    from flexure_designer_gen3.nonlinear_linear_solve import solve_linear_frame

    model, ports = _frame_model(module_id, params)
    res = solve_linear_frame(
        model,
        loads={ports[p]: v for p, v in loads.items()},
        fixed_dofs=[(ports[p], k) for p, k in fixed],
    )
    return _dof(res, ports[read[0]], read[1])


def fd_frame_ratio(
    module_id: str,
    params: Mapping[str, Any],
    load_port: str,
    load: tuple,
    fixed: list[tuple[str, int]],
    num: tuple[str, int],
    den: tuple[str, int],
) -> float:
    from flexure_designer_gen3.nonlinear_linear_solve import solve_linear_frame

    model, ports = _frame_model(module_id, params)
    res = solve_linear_frame(
        model, loads={ports[load_port]: load}, fixed_dofs=[(ports[p], k) for p, k in fixed]
    )
    return _dof(res, ports[num[0]], num[1]) / _dof(res, ports[den[0]], den[1])


def fd_buckling(
    module_id: str,
    params: Mapping[str, Any],
    load_port: str,
    load: tuple,
    fixed: list[tuple[str, int]],
) -> float:
    from flexure_designer_gen3.buckling import compute_buckling_load_factor

    model, ports = _frame_model(module_id, params)
    res = compute_buckling_load_factor(
        model, {ports[load_port]: load}, [(ports[p], k) for p, k in fixed]
    )
    if res.load_factor is None:
        raise RuntimeError(res.notes)
    return float(res.load_factor) * math.hypot(*load[:2])


def fd_corotational(
    module_id: str,
    params: Mapping[str, Any],
    loads: Mapping[str, tuple],
    fixed: list[tuple[str, int]],
    read: list[tuple[str, int]],
) -> list[float]:
    from flexure_designer_gen3.nonlinear_corotational import solve_corotational

    model, ports = _frame_model(module_id, params)
    res = solve_corotational(
        model,
        loads={ports[p]: v for p, v in loads.items()},
        fixed_dofs=[(ports[p], k) for p, k in fixed],
    )
    if not res.converged:
        raise RuntimeError(res.failure_reason)
    return [_dof(res, ports[p], k) for p, k in read]


def fd_plate_rotation(
    polygon,
    x_fixed: float,
    x_loaded: float,
    E_gpa: float,
    nu: float,
    depth_mm: float,
    elements_across: float = 8.0,
) -> float:
    """Rotation per unit moment (rad per N*mm) of the part of ``polygon`` right of ``x_loaded``.

    Uses the builder's thickness-graded quadratic (T6) plane-stress mesh and stiffness. Nodes left
    of ``x_fixed`` are clamped. A pure moment is applied as tangential nodal forces on every node
    of the loaded block and the rotation is the least-squares rigid rotation of those nodes.
    """
    import numpy as np
    import scipy.sparse.linalg as spla

    from flexure_designer.analysis import PlaneStressMaterial
    from flexure_designer_gen3.builder.realized_mesh import (
        FlexureMeshSpec,
        assemble_stiffness,
        graded_mesh,
    )

    pts, conn = graded_mesh(
        polygon, FlexureMeshSpec(elements_across=elements_across, bulk_size_mm=0.5)
    )
    mat = PlaneStressMaterial(E_gpa, nu, depth_mm)
    K = assemble_stiffness(pts, conn, mat.D, depth_mm).tocsc()
    n = len(pts)
    fixed = np.where(pts[:, 0] <= x_fixed + 1e-9)[0]
    loaded = np.where(pts[:, 0] >= x_loaded - 1e-9)[0]
    d = pts[loaded] - pts[loaded].mean(axis=0)
    r2 = float((d**2).sum())
    f = np.zeros(2 * n)
    f[2 * loaded] = -d[:, 1] / r2
    f[2 * loaded + 1] = d[:, 0] / r2
    free = np.setdiff1d(np.arange(2 * n), np.concatenate([2 * fixed, 2 * fixed + 1]))
    u = np.zeros(2 * n)
    u[free] = spla.spsolve(K[free][:, free], f[free])
    ux, uy = u[2 * loaded], u[2 * loaded + 1]
    return float((d[:, 0] * (uy - uy.mean()) - d[:, 1] * (ux - ux.mean())).sum() / r2)


def circular_notch_polygon(r: float, t: float, block: float):
    """Right circular notch between two blocks, notch centred at x = r (mm)."""
    from shapely.geometry import Point, box

    h = 2 * r + t
    poly = box(-block, -h / 2, 2 * r + block, h / 2)
    for sign in (1, -1):
        poly = poly.difference(Point(r, sign * (r + t / 2)).buffer(r, quad_segs=96))
    return poly


def leaf_polygon(length: float, t: float, height: float, block: float):
    from shapely.geometry import box

    return (
        box(-block, -height / 2, 0, height / 2)
        .union(box(0, -t / 2, length, t / 2))
        .union(box(length, -height / 2, length + block, height / 2))
    )


# ---------------------------------------------------------------------------
# Cross-checks
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Check:
    formula: str
    label: str
    # SI inputs, or a callable when an input is itself a Flexure Designer result
    inputs: Mapping[str, float] | Callable[[], Mapping[str, float]]
    measure: Callable[[], float]  # Flexure Designer value converted to SI
    tolerance: float  # relative, see ``basis``
    basis: str  # where the tolerance comes from
    issue: str | None = None  # upstream issue when a disagreement is known


def run_check(check: Check, table: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    entry = table[check.formula]
    inputs = check.inputs() if callable(check.inputs) else check.inputs
    if not in_validity(entry, inputs):
        raise ValueError(f"{check.formula} / {check.label}: inputs are outside {entry['validity']}")
    expected = evaluate(entry, inputs)
    actual = check.measure()
    err = (actual - expected) / expected
    return {
        "formula": check.formula,
        "label": check.label,
        "formula_value": expected,
        "fd_value": actual,
        "rel_error": err,
        "tolerance": check.tolerance,
        "basis": check.basis,
        "ok": abs(err) <= check.tolerance,
        "issue": check.issue,
    }


# Flexure Designer works in mm, N and MPa; the formulas are SI.
_E_MPA = 200_000.0  # builder "spring_steel"
_E = _E_MPA * 1e6
_NU = 0.3
_DEPTH_MM = 10.0  # out-of-plane width of the plate models
_CLAMP = [("fixed_end", 0), ("fixed_end", 1), ("fixed_end", 2)]

# Tolerance bases (Yong et al. 2008, p. 66) for the circular-notch closed forms against plane FEA.
_YONG_BANDS = ((0.15, 0.05), (0.30, 0.10), (0.65, 0.192))


def _yong_band(t_over_r: float) -> float:
    return next(tol for limit, tol in _YONG_BANDS if t_over_r < limit + 1e-12)


def _hinge_moment(t: float, length: float) -> Callable[[], float]:
    params = {"notch_thickness_mm": t, "notch_length_mm": length, "out_of_plane_thickness_mm": 3.0}
    clamp = [("port_a", 0), ("port_a", 1), ("port_a", 2)]
    return lambda: (
        1e3 * fd_frame("notch_hinge", params, {"port_b": (0.0, 0.0, 1.0)}, clamp, ("port_b", 2))
    )


def _blade(length: float, t: float, load: tuple, fixed: list, k: int) -> Callable[[], float]:
    params = {"length_mm": length, "thickness_mm": t}
    return lambda: fd_frame(
        "fixed_guided_blade", params, {"guided_end": load}, fixed, ("guided_end", k)
    )


def _plate_circular(r: float, t: float) -> Callable[[], float]:
    poly = circular_notch_polygon(r, t, block=3 * r)
    return lambda: 1e3 * fd_plate_rotation(poly, 0.0, 2 * r, _E_MPA / 1e3, _NU, _DEPTH_MM)


def _plate_elliptical(a: float, b: float, t: float) -> Callable[[], float]:
    from shapely import affinity
    from shapely.geometry import Point, box

    h = 2 * b + t
    poly = box(-3 * a, -h / 2, 5 * a, h / 2)
    for sign in (1, -1):
        cut = affinity.scale(Point(a, sign * (b + t / 2)).buffer(1.0, quad_segs=96), a, b)
        poly = poly.difference(cut)
    return lambda: 1e3 * fd_plate_rotation(poly, 0.0, 2 * a, _E_MPA / 1e3, _NU, _DEPTH_MM)


def _plate_fillet(length: float, r: float, t: float) -> Callable[[], float]:
    from shapely.geometry import Point, box

    h = 2 * r + t
    blk = max(3 * r, 3.0)
    poly = box(-blk, -h / 2, length + blk, h / 2)
    for sign in (1, -1):
        y0 = sign * (t / 2 + r)
        cut = box(r, min(sign * t / 2, sign * h), length - r, max(sign * t / 2, sign * h))
        cut = cut.union(Point(r, y0).buffer(r, quad_segs=96))
        cut = cut.union(Point(length - r, y0).buffer(r, quad_segs=96))
        poly = poly.difference(cut)
    return lambda: 1e3 * fd_plate_rotation(poly, 0.0, length, _E_MPA / 1e3, _NU, _DEPTH_MM)


def _plate_leaf(length: float, t: float) -> Callable[[], float]:
    poly = leaf_polygon(length, t, height=max(8.0, 6 * t), block=6.0)
    return lambda: 1e3 * fd_plate_rotation(poly, 0.0, length, _E_MPA / 1e3, _NU, _DEPTH_MM)


def _plate_parallelogram(length: float, t: float, spacing: float) -> Callable[[], float]:
    def measure() -> float:
        import numpy as np
        import scipy.sparse.linalg as spla

        from flexure_designer.analysis import PlaneStressMaterial, parallel_double_blade_polygon
        from flexure_designer_gen3.builder.realized_mesh import (
            FlexureMeshSpec,
            assemble_stiffness,
            graded_mesh,
        )

        anchor, platform = 5.0, 5.0
        poly = parallel_double_blade_polygon(length, t, spacing, anchor, platform)
        pts, conn = graded_mesh(poly, FlexureMeshSpec(elements_across=8.0, bulk_size_mm=0.5))
        mat = PlaneStressMaterial(_E_MPA / 1e3, _NU, _DEPTH_MM)
        K = assemble_stiffness(pts, conn, mat.D, _DEPTH_MM).tocsc()
        n = len(pts)
        fixed = np.where(pts[:, 1] <= anchor + 1e-9)[0]
        loaded = np.where(pts[:, 1] >= anchor + length - 1e-9)[0]
        f = np.zeros(2 * n)
        f[2 * loaded] = 1.0 / len(loaded)
        free = np.setdiff1d(np.arange(2 * n), np.concatenate([2 * fixed, 2 * fixed + 1]))
        u = np.zeros(2 * n)
        u[free] = spla.spsolve(K[free][:, free], f[free])
        return 1e3 / float(u[2 * loaded].mean())  # N/mm -> N/m

    return measure


def _prb3r_fixed_guided(length: float, t: float) -> Callable[[], float]:
    def measure() -> float:
        from flexure_designer.prbm import legacy_prbm_fixed_guided_compliance

        ei = _E_MPA * 3.0 * t**3 / 12
        return 1e3 / legacy_prbm_fixed_guided_compliance(length_mm=length, EI_n_mm2=ei)

    return measure


def _prb2r_fixed_guided(length: float, t: float, force: float) -> Callable[[], float]:
    def measure() -> float:
        from flexure_designer.prbm import prbm_2r_fixed_guided

        ei = _E_MPA * 3.0 * t**3 / 12
        return 1e3 * force / prbm_2r_fixed_guided(length, ei, force).transverse_mm

    return measure


def _bcm_axial(length: float, t: float) -> Callable[[], float]:
    def measure() -> float:
        from flexure_designer.bcm import BcmBeam

        ei = _E_MPA * 3.0 * t**3 / 12
        ea = _E_MPA * 3.0 * t  # without EA_n BcmBeam treats the leaf as axially rigid
        return 1e-3 * float(
            BcmBeam(length_mm=length, EI_n_mm2=ei, EA_n=ea).physical_compliance_matrix()[1, 1]
        )

    return measure


def _prb1r_spring(length: float, t: float) -> Callable[[], float]:
    def measure() -> float:
        import numpy as np

        from flexure_designer.prbm import PrbBeamState, PrbModel

        model = PrbModel.prb_1r()
        ei = _E_MPA * 3.0 * t**3 / 12
        state = PrbBeamState(
            thetas=np.zeros(2),
            lengths=model.segments[:, 0] * length,
            theta0=0.0,
            length0=length,
            EI=ei,
            model=model,
        )
        return 1e-3 * float(state.k_thetas[1])

    return measure


def _tip_solve(length: float, t: float, force: float, guided: bool) -> Callable[[], list[float]]:
    """Cached co-rotational solve of a blade with a transverse end force; returns [ux, uy] in mm."""
    params = {"length_mm": length, "thickness_mm": t}
    fixed = [*_CLAMP, ("guided_end", 2)] if guided else _CLAMP

    @functools.cache
    def solve() -> list[float]:
        return fd_corotational(
            "fixed_guided_blade",
            params,
            {"guided_end": (0.0, force, 0.0)},
            fixed,
            [("guided_end", 0), ("guided_end", 1)],
        )

    return solve


def _cantilever_large(
    length: float, t: float, force: float
) -> tuple[Callable, Callable[[], float]]:
    """Tip x from FD's co-rotational solve; the formula gets FD's tip deflection as its input b."""
    solve = _tip_solve(length, t, force, guided=False)
    return (
        (lambda: {"l": length * 1e-3, "b": solve()[1] * 1e-3, "gamma_r": 0.8517}),
        (lambda: (length + solve()[0]) * 1e-3),
    )


def _parasitic(length: float, t: float, force: float) -> tuple[Callable, Callable[[], float]]:
    solve = _tip_solve(length, t, force, guided=True)
    return (lambda: {"Y": solve()[1] * 1e-3, "L": length * 1e-3}), (lambda: -solve()[0] * 1e-3)


def _audit_stress(length: float, t: float, stroke: float) -> Callable[[], float]:
    def measure() -> float:
        import flexure_designer_gen3.builder  # noqa: F401
        from flexure_designer_gen3.builder.registry import resolve_model

        res = resolve_model("fixed_guided_blade.audit")(
            {"length_mm": length, "thickness_mm": t}, target_output_stroke_mm=stroke
        )
        if not res.get("converged"):
            raise RuntimeError(res)
        return 1e6 * float(res["bending_stress_proxy_in_plane_mpa"])

    return measure


def _lever(r_in: float, r_out: float) -> Callable[[], float]:
    params = {"input_arm_mm": r_in, "output_arm_mm": r_out}
    clamp = [("base", 0), ("base", 1), ("base", 2)]
    return lambda: (
        -fd_frame_ratio(
            "lever", params, "input", (0.0, 1.0, 0.0), clamp, ("output", 1), ("input", 1)
        )
    )


# The legacy PRB-3R helper keeps its 11 % small-deflection offset for reproducibility.
LEGACY_ISSUE_PRBM = "2"


def checks() -> list[Check]:
    """Cross-checks against Flexure Designer (helpers take mm; ``inputs`` are SI)."""
    out: list[Check] = []
    exact = "beam theory, same assumptions as the formula; 1 % for discretisation"
    for t, length in ((0.4, 3.0), (0.25, 2.0), (1.0, 10.0)):
        out.append(
            Check(
                "leaf_hinge_rotation_compliance",
                f"notch_hinge module t={t} l={length} mm",
                {"E": _E, "w": 3e-3, "t": t * 1e-3, "l": length * 1e-3},
                _hinge_moment(t, length),
                0.01,
                "beam frame of the same model; its 'rigid' lugs are 1000x the notch",
            )
        )
    for length, t in ((5.0, 0.5), (10.0, 0.5), (10.0, 0.25)):
        out.append(
            Check(
                "leaf_hinge_rotation_compliance",
                f"plate mesh leaf l/t={length / t:.0f}",
                {"E": _E, "w": _DEPTH_MM * 1e-3, "t": t * 1e-3, "l": length * 1e-3},
                _plate_leaf(length, t),
                0.05,
                "no stated bound; allows root rotation in the blocks and shear",
            )
        )
    for length, t in ((30.0, 0.5), (12.0, 0.8)):
        out.append(
            Check(
                "leaf_hinge_deflection_compliance",
                f"fixed_guided_blade, tip free L={length}",
                {"E": _E, "w": 3e-3, "t": t * 1e-3, "l": length * 1e-3},
                lambda length=length, t=t: 1e-3 * _blade(length, t, (0.0, 1.0, 0.0), _CLAMP, 1)(),
                0.01,
                exact,
            )
        )
        out.append(
            Check(
                "leaf_hinge_axial_compliance",
                f"fixed_guided_blade axial L={length}",
                {"E": _E, "w": 3e-3, "t": t * 1e-3, "l": length * 1e-3},
                lambda length=length, t=t: 1e-3 * _blade(length, t, (1.0, 0.0, 0.0), _CLAMP, 0)(),
                0.01,
                exact,
            )
        )
    for r, t in ((5.0, 0.5), (4.0, 0.2), (2.0, 0.5), (2.0, 1.0)):
        inputs = {"E": _E, "w": _DEPTH_MM * 1e-3, "t": t * 1e-3, "r": r * 1e-3}
        band = _yong_band(t / r)
        label = f"plate mesh circular notch r={r} t={t} (t/r={t / r:.2f})"
        out.append(
            Check(
                "circular_notch_rotation_compliance",
                label,
                inputs,
                _plate_circular(r, t),
                band,
                "Yong et al. 2008 error band for this t/r",
            )
        )
        out.append(
            Check(
                "circular_notch_rotation_compliance_paros_weisbord",
                label,
                inputs,
                _plate_circular(r, t),
                band,
                "Yong et al. 2008 error band for this t/r",
            )
        )
        thin_tol = 0.05 if t / r <= 0.2 else (0.10 if t / r <= 0.5 else 0.12)
        out.append(
            Check(
                "circular_notch_rotation_compliance_thin",
                label,
                inputs,
                _plate_circular(r, t),
                thin_tol,
                "Yong et al. 2008: 5 % to t/r 0.2, 10 % at 0.5, 12 % at 0.65",
            )
        )
        if 0.07 < t / r <= 0.2:
            out.append(
                Check(
                    "circular_notch_rotation_compliance_tseytlin",
                    label,
                    {**inputs, "nu": _NU},
                    _plate_circular(r, t),
                    0.06,
                    "Yong et al. 2008: 6 % for t/r <= 0.23",
                )
            )
        if 0.35 <= t / r <= 0.6:
            out.append(
                Check(
                    "circular_notch_rotation_compliance_tseytlin_thick",
                    label,
                    {**inputs, "nu": _NU},
                    _plate_circular(r, t),
                    0.06,
                    "Yong et al. 2008: 6 % for 0.35 <= t/r < 0.65",
                )
            )
    for a, b, t in ((4.0, 1.5, 0.3), (6.0, 2.0, 0.5)):
        out.append(
            Check(
                "elliptical_notch_rotation_compliance",
                f"plate mesh ellipse a={a} b={b} t={t}",
                {"E": _E, "w": _DEPTH_MM * 1e-3, "t": t * 1e-3, "a": a * 1e-3, "b": b * 1e-3},
                _plate_elliptical(a, b, t),
                0.0261,
                "Lobontiu Table 3.7: up to 2.61 %",
            )
        )
    for length, r, t in ((8.0, 1.0, 0.3), (10.0, 2.0, 0.5)):
        out.append(
            Check(
                "corner_filleted_rotation_compliance",
                f"plate mesh fillet l={length} r={r} t={t}",
                {"E": _E, "w": _DEPTH_MM * 1e-3, "t": t * 1e-3, "l": length * 1e-3, "r": r * 1e-3},
                _plate_fillet(length, r, t),
                0.0572,
                "Lobontiu Table 3.10: up to 5.72 %",
            )
        )
    for length, t in ((30.0, 0.5), (20.0, 0.3)):
        k_in = {"E": _E, "w": 3e-3, "t": t * 1e-3, "L": length * 1e-3}
        out.append(
            Check(
                "fixed_guided_beam_stiffness",
                f"fixed_guided_blade L={length} t={t}",
                k_in,
                lambda length=length, t=t: (
                    1e3 / _blade(length, t, (0.0, 1.0, 0.0), [*_CLAMP, ("guided_end", 2)], 1)()
                ),
                0.01,
                exact,
            )
        )
        out.append(
            Check(
                "fixed_guided_beam_stiffness",
                f"legacy PRB-3R helper L={length} t={t}",
                k_in,
                _prb3r_fixed_guided(length, t),
                0.05,
                "5 % agreement asserted by the repository's own BCM-vs-PRBM test",
                issue=LEGACY_ISSUE_PRBM,
            )
        )
        out.append(
            Check(
                "fixed_guided_beam_stiffness",
                f"fixed-guided PRB-2R L={length} t={t}",
                k_in,
                _prb2r_fixed_guided(length, t, 0.01),
                1e-4,
                "the model's small-deflection limit is the formula; force 0.01 N",
            )
        )
        out.append(
            Check(
                "leaf_hinge_axial_compliance",
                f"legacy BCM matrix axial entry L={length}",
                {"E": _E, "w": 3e-3, "t": t * 1e-3, "l": length * 1e-3},
                _bcm_axial(length, t),
                0.01,
                exact,
            )
        )
        out.append(
            Check(
                "prbm_cantilever_stiffness",
                f"PRB-1R spring L={length}",
                {
                    "E": _E,
                    "w": 3e-3,
                    "t": t * 1e-3,
                    "l": length * 1e-3,
                    "gamma_r": 0.8517,
                    "K_Theta": 2.67617,
                },
                _prb1r_spring(length, t),
                1e-4,
                "same published constants (Table 5.1)",
            )
        )
    for stroke in (0.025, 0.1):
        out.append(
            Check(
                "fixed_guided_max_stress",
                f"fixed_guided_blade audit stroke={stroke} mm",
                {"E": _E, "t": 0.5e-3, "L": 0.03, "delta": stroke * 1e-3},
                _audit_stress(30.0, 0.5, stroke),
                0.02,
                "linear theory at a small stroke",
            )
        )
    for force in (1.5, 6.0, 15.0):
        inputs, measure = _cantilever_large(30.0, 0.5, force)
        out.append(
            Check(
                "prbm_cantilever_tip_x",
                f"co-rotational cantilever L=30 t=0.5 F={force} N",
                inputs,
                measure,
                0.007,
                "Howell: tip error < 0.5 % of l up to 64.3 deg (0.7 % of the tip x)",
            )
        )
    for force in (0.5, 2.0, 4.0):
        inputs, measure = _parasitic(30.0, 0.5, force)
        out.append(
            Check(
                "parallelogram_parasitic_axial_motion",
                f"co-rotational guided leaf L=30 t=0.5 F={force} N",
                inputs,
                measure,
                0.05,
                "Awtar et al.: within 5 % for Y <= 0.1 L",
            )
        )
    for length, t, spacing in ((20.0, 0.5, 10.0), (30.0, 1.0, 16.0)):
        out.append(
            Check(
                "parallelogram_transverse_stiffness",
                f"plate mesh parallel blades L={length} t={t}",
                {"E": _E, "w": _DEPTH_MM * 1e-3, "t": t * 1e-3, "L": length * 1e-3},
                _plate_parallelogram(length, t, spacing),
                0.05,
                "Awtar et al.: 5 %; allows root compliance",
            )
        )
    for length, t in ((30.0, 0.5), (20.0, 0.3)):
        params = {"length_mm": length, "thickness_mm": t}
        b_in = {"E": _E, "w": 3e-3, "t": t * 1e-3, "L": length * 1e-3}
        out.append(
            Check(
                "buckling_fixed_guided",
                f"fixed_guided_blade buckling L={length}",
                b_in,
                lambda params=params: fd_buckling(
                    "fixed_guided_blade",
                    params,
                    "guided_end",
                    (-1.0, 0.0, 0.0),
                    [*_CLAMP, ("guided_end", 2)],
                ),
                0.02,
                "classical theory; 2 % for 16 co-rotational segments",
            )
        )
        out.append(
            Check(
                "buckling_fixed_fixed",
                f"fixed_guided_blade, both ends clamped L={length}",
                b_in,
                lambda params=params: fd_buckling(
                    "fixed_guided_blade",
                    params,
                    "guided_end",
                    (-1.0, 0.0, 0.0),
                    [*_CLAMP, ("guided_end", 1), ("guided_end", 2)],
                ),
                0.02,
                "classical theory; 2 % for 16 co-rotational segments",
            )
        )
    for r_in, r_out in ((8.0, 24.0), (10.0, 50.0), (20.0, 20.0)):
        out.append(
            Check(
                "lever_displacement_ratio",
                f"lever module arms {r_in}/{r_out} mm",
                {"r_in": r_in * 1e-3, "r_out": r_out * 1e-3},
                _lever(r_in, r_out),
                0.02,
                "rigid-arm result; 2 % for hinge stretch and 1000x arms",
            )
        )
    return out


def report(markdown: bool = False) -> int:
    table = formulas()
    problems = validate(load())
    rows = [run_check(c, table) for c in checks()]
    if markdown:
        print("| Formula | Case | Unit | Formula value | Flexure Designer "
              "| Difference | Allowed | Basis |")
        print("|---|---|---|---|---|---|---|---|")
        for r in rows:
            note = f" (see #{r['issue']})" if r["issue"] else ""
            unit = table[r["formula"]]["quantity"]["unit"]
            print(
                f"| `{r['formula']}` | {r['label']} | {unit} | {r['formula_value']:.4g} | "
                f"{r['fd_value']:.4g} | {100 * r['rel_error']:+.1f} % | "
                f"{100 * r['tolerance']:.3g} % | {r['basis']}{note} |"
            )
    else:
        for r in rows:
            flag = "ok " if r["ok"] else ("KNOWN" if r["issue"] else "FAIL")
            print(
                f"{flag} {r['formula']:<40} {r['label']:<36} {100 * r['rel_error']:+7.2f} %"
                f"  (allowed {100 * r['tolerance']:.3g} %)"
            )
    for p in problems:
        print("schema:", p, file=sys.stderr)
    bad = [r for r in rows if not r["ok"] and not r["issue"]]
    return 1 if problems or bad else 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--markdown", action="store_true", help="print the agreement table as Markdown")
    args = p.parse_args(argv)
    return report(markdown=args.markdown)


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    raise SystemExit(main())
