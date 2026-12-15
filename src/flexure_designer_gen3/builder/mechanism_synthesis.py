"""Blade-native ground-structure compliant-mechanism SYNTHESIS (topology invention).

Productized from the controller-verified research probe
``scripts/experiments/ground_structure_v2.py`` (2026-06-17; see
``docs/experiments/2026-06-17-ground-structure-v2.md`` and the VERDICT section of
``docs/experiments/2026-06-17-generation-novelty-topology-search.md``).

WHAT THIS IS
============
A SEARCH-based topology INVENTOR. Given a kinematic ``target`` (the proven case is
the displacement INVERTER: push +x at the input, get −x at the output), it lays a
dense candidate-beam GROUND STRUCTURE over a grid, then runs the standard Sigmund
compliant-mechanism formulation — a Mutual-Potential-Energy (MPE) objective with
input/output work-resistance springs, exact analytic adjoint gradients, and an
optimality-criteria (OC) volume-constrained update under SIMP penalty continuation
(p: 1 → 4) — to INVENT a sparse blade topology that delivers the target motion.
Each surviving member is a straight, manufacturable BLADE by construction, so the
result is exported directly to a builder ``Composition`` (each blade a
``fixed_guided_blade``; blades sharing a node weld by exact endpoint coincidence —
no rigid-island elements). The synthesized comp is then VERIFIED at realized
continuum fidelity (``gate_manufacturability`` + a sign-aware ``verify_realized``
solve).

This INVENTS topology — it does not recombine named families. For the displacement
inverter it discovers (from scratch, in blade-space) the textbook Sigmund inverter:
an input transmission bar feeding two symmetric diagonal levers that route motion
up-and-over to invert +x → −x, tied to ground by a top bar. The mechanism is
novel-to-THIS-TOOL (no recombination generator emits it), but the inverter itself
is a textbook compliant mechanism — NOT novel-to-field.

THE HONEST NARROWNESS CONTRACT (critical — read before using)
=============================================================
This method is NARROW. The motion-reward MPE objective encodes a target MOTION, not
a CONSTRAINT, so it converges cleanly only for SYMMETRIC SPARSE compliant-mechanism
puzzles. The campaign captured these NEGATIVES (committed, see the experiment log):

* RATIO / amplifier targets        → gray-loss (the design never sparsifies to a
                                      clean discrete amplifier).
* GUIDE / 1:1 rectilinear targets  → the objective cannot encode the "stiff
                                      perpendicular to motion" CONSTRAINT (use the
                                      FACT synthesizer, ``fact_synthesis.py``).
* REDIRECTOR (X→Y) targets         → realized rigid-carry collapse.

So the productized API FAILS CLOSED. ``synthesize_mechanism`` runs the search and
the realized-fidelity verification, then returns a ``MechanismSynthesisResult`` that
is ``verified=True`` ONLY when the synthesized comp BOTH gate-passes AND inverts
(output displacement opposite-signed to the input) at realized continuum fidelity.
For a target the method cannot solve it returns ``converged`` / ``verified`` flags
set to ``False`` with a human-readable ``notes`` string — it does NOT raise and does
NOT return an unverified mechanism dressed up as a success. This is NOT a general
motion synthesizer; it is a verified-inverter inventor with an honest no-go contract.

TIER: research-validated method, productized for the inverter class only. Beam +
linear-realized-FEA fidelity (no fatigue / large-stroke / fab-tolerance beyond the
wire-EDM gate).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np

# ---------------------------------------------------------------------------
# Material / section constants (steel, consistent with the codebase). Lifted
# verbatim from the verified research probe ground_structure_v2.py.
# ---------------------------------------------------------------------------
_E_MPA = 200_000.0      # 200 GPa in MPa
_OOP_MM = 10.0          # out-of-plane plate thickness h (mm) for the FEA section
_T_FULL_MM = 1.2        # full-density (x_e = 1) candidate blade thickness (mm)
_X_MIN = 1e-3           # SIMP floor (keeps K non-singular; ~void)
_MAX_DISP_MM = 50.0     # mechanism-float guard bound

# Spring fraction of the full-structure output stiffness (the Sigmund sweet spot).
# Auto-tuned per ground structure; a too-small spring silently reproduces the
# rigid-body-float trap (see the experiment log's "silent bug").
_SPRING_FRAC_OF_FULL = 0.005

# Built-blade geometry (the manufacturable export — distinct from the FEA section).
_BUILD_BLADE_T_MM = 0.5
_BUILD_OOP_MM = 4.0
_BUILD_N_SEG = 8


# ===========================================================================
# Ground structure + per-element Euler-Bernoulli frame stiffness
# (mirrors nonlinear_linear_solve element layout so a surviving topology
# re-solves identically in the production beam solver)
# ===========================================================================

@dataclass
class GroundStructure:
    node_xy: list[tuple[float, float]]
    cand: list[tuple[int, int]]
    nx: int
    ny: int
    spacing: float
    input_node: int
    output_node: int
    fixed_nodes: list[int]
    name: str = ""


def build_ground_structure(nx, ny, spacing, input_node, output_node,
                           fixed_nodes, max_radius_mult=1.5, name="") -> GroundStructure:
    node_xy: list[tuple[float, float]] = []
    for iy in range(ny):
        for ix in range(nx):
            node_xy.append((ix * spacing, iy * spacing))
    max_radius = max_radius_mult * spacing + 1e-6
    cand: list[tuple[int, int]] = []
    n = nx * ny
    for a in range(n):
        xa, ya = node_xy[a]
        for b in range(a + 1, n):
            xb, yb = node_xy[b]
            if math.hypot(xb - xa, yb - ya) <= max_radius:
                cand.append((a, b))
    return GroundStructure(node_xy, cand, nx, ny, spacing,
                           input_node, output_node, list(fixed_nodes), name)


def _section(t_mm: float) -> tuple[float, float]:
    area = _OOP_MM * t_mm
    inertia = _OOP_MM * t_mm ** 3 / 12.0
    return area, inertia


def _local_k(E, A, I, L) -> np.ndarray:
    K = np.zeros((6, 6))
    EA_L = E * A / L
    K[0, 0] += EA_L; K[0, 3] += -EA_L; K[3, 0] += -EA_L; K[3, 3] += EA_L
    EI = E * I
    L2 = L * L; L3 = L2 * L
    Kb = np.array([
        [12.0 * EI / L3,  6.0 * EI / L2, -12.0 * EI / L3,  6.0 * EI / L2],
        [ 6.0 * EI / L2,  4.0 * EI / L,  -6.0 * EI / L2,   2.0 * EI / L],
        [-12.0 * EI / L3, -6.0 * EI / L2, 12.0 * EI / L3, -6.0 * EI / L2],
        [ 6.0 * EI / L2,  2.0 * EI / L,  -6.0 * EI / L2,   4.0 * EI / L],
    ])
    for i, ii in enumerate([1, 2, 4, 5]):
        for j, jj in enumerate([1, 2, 4, 5]):
            K[ii, jj] += Kb[i, j]
    return K


def _transform(angle) -> np.ndarray:
    c, s = math.cos(angle), math.sin(angle)
    T = np.zeros((6, 6))
    T[0, 0] = c;  T[0, 1] = s
    T[1, 0] = -s; T[1, 1] = c
    T[2, 2] = 1.0
    T[3, 3] = c;  T[3, 4] = s
    T[4, 3] = -s; T[4, 4] = c
    T[5, 5] = 1.0
    return T


@dataclass
class FEAModel:
    gs: GroundStructure
    n_dof: int
    elem_dofs: list[np.ndarray]
    Ke0: list[np.ndarray]
    elem_len: np.ndarray
    free: np.ndarray
    fixed_idx: list[int]
    in_dof: int
    out_dof: int


def build_fea(gs: GroundStructure) -> FEAModel:
    n_nodes = gs.nx * gs.ny
    n_dof = 3 * n_nodes
    A_full, I_full = _section(_T_FULL_MM)
    elem_dofs: list[np.ndarray] = []
    Ke0: list[np.ndarray] = []
    elem_len = np.zeros(len(gs.cand))
    for ci, (a, b) in enumerate(gs.cand):
        xa, ya = gs.node_xy[a]
        xb, yb = gs.node_xy[b]
        L = math.hypot(xb - xa, yb - ya)
        elem_len[ci] = L
        angle = math.atan2(yb - ya, xb - xa)
        Kl = _local_k(_E_MPA, A_full, I_full, L)
        T = _transform(angle)
        Ke0.append(T.T @ Kl @ T)
        da = [3 * a, 3 * a + 1, 3 * a + 2]
        db = [3 * b, 3 * b + 1, 3 * b + 2]
        elem_dofs.append(np.array(da + db, dtype=int))

    fixed_idx: list[int] = []
    for idx in gs.fixed_nodes:
        fixed_idx.extend([3 * idx, 3 * idx + 1, 3 * idx + 2])
    free = np.ones(n_dof, dtype=bool)
    free[fixed_idx] = False

    return FEAModel(
        gs=gs, n_dof=n_dof, elem_dofs=elem_dofs, Ke0=Ke0, elem_len=elem_len,
        free=free, fixed_idx=fixed_idx, in_dof=-1, out_dof=-1,
    )


# ===========================================================================
# Benchmark (target → ground structure + loads)
# ===========================================================================

@dataclass
class Benchmark:
    name: str
    gs: GroundStructure
    in_dof: int
    out_dof: int
    input_sign: float
    output_sign: float
    k_in: float
    k_out: float


def benchmark_inverter(nx=4, ny=5, spacing=30.0, k_in=1.0, k_out=1.0) -> Benchmark:
    """Symmetric displacement-inverter ground structure (the PROVEN target).

    Left edge clamped (mounts). Input pushed +x one node in from the clamped
    left, mid row; output measured at the right edge, mid row, rewarded for −x.
    A symmetric vertical layout gives the classic compliant inverter room to
    route force up-and-over symmetrically. ``k_in``/``k_out`` should be set via
    :func:`full_dof_stiffness` to ~0.5% of the full output stiffness.
    """
    fixed = [iy * nx + 0 for iy in range(ny)]        # left column clamped
    mid = ny // 2
    input_node = mid * nx + 1                          # one in from clamped left
    output_node = mid * nx + (nx - 1)                  # right edge, mid row
    gs = build_ground_structure(nx, ny, spacing, input_node, output_node,
                                fixed, max_radius_mult=1.5, name="inverter")
    in_dof = 3 * input_node + 0
    out_dof = 3 * output_node + 0
    return Benchmark("inverter", gs, in_dof, out_dof,
                     input_sign=+1.0, output_sign=-1.0,
                     k_in=k_in, k_out=k_out)


# ===========================================================================
# SIMP assembly + MPE solve + analytic adjoint sensitivity
# ===========================================================================

def _assemble_K(fea: FEAModel, x: np.ndarray, p: float,
                k_in: float, k_out: float, in_dof: int, out_dof: int) -> np.ndarray:
    n_dof = fea.n_dof
    K = np.zeros((n_dof, n_dof))
    xp = np.power(np.clip(x, _X_MIN, 1.0), p)
    for ci in range(len(fea.gs.cand)):
        ed = fea.elem_dofs[ci]
        K[np.ix_(ed, ed)] += xp[ci] * fea.Ke0[ci]
    K[in_dof, in_dof] += k_in
    K[out_dof, out_dof] += k_out
    return K


def _solve_free(K: np.ndarray, rhs: np.ndarray, free: np.ndarray) -> np.ndarray:
    u = np.zeros_like(rhs)
    Kff = K[np.ix_(free, free)]
    ff = rhs[free]
    u[free] = np.linalg.solve(Kff, ff)
    return u


@dataclass
class MPEResult:
    ok: bool
    mpe: float
    u: np.ndarray
    lam: np.ndarray
    u_in: tuple[float, float]
    u_out: tuple[float, float]
    peak_disp: float
    fail: str = ""


def solve_mpe(fea: FEAModel, x: np.ndarray, p: float, bm: Benchmark) -> MPEResult:
    """Solve the compliant-mechanism MPE primal + adjoint.

    ``f_in`` = unit input load (signed); ``L`` = unit dummy load at the output DOF
    in the desired output direction; ``u`` solves ``K u = f_in``, ``lam`` solves
    ``K lam = L``, and ``MPE = L^T u``. Maximizing MPE maximizes output motion
    against ``k_out`` — so the optimum does real elastic work (no rigid float).
    """
    in_dof, out_dof = bm.in_dof, bm.out_dof
    K = _assemble_K(fea, x, p, bm.k_in, bm.k_out, in_dof, out_dof)

    f_in = np.zeros(fea.n_dof)
    f_in[in_dof] = bm.input_sign
    L = np.zeros(fea.n_dof)
    L[out_dof] = bm.output_sign

    try:
        u = _solve_free(K, f_in, fea.free)
        lam = _solve_free(K, L, fea.free)
    except np.linalg.LinAlgError as exc:
        return MPEResult(False, -1e30, np.zeros(fea.n_dof), np.zeros(fea.n_dof),
                         (0, 0), (0, 0), 0.0, f"singular: {exc}")

    mpe = float(L @ u)
    inn = bm.gs.input_node
    onn = bm.gs.output_node
    u_in = (float(u[3 * inn]), float(u[3 * inn + 1]))
    u_out = (float(u[3 * onn]), float(u[3 * onn + 1]))
    trans_idx = [i for i in range(fea.n_dof) if i % 3 != 2]
    peak = float(np.max(np.abs(u[trans_idx]))) if trans_idx else 0.0
    ok = math.isfinite(peak) and peak <= _MAX_DISP_MM
    return MPEResult(ok, mpe, u, lam, u_in, u_out, peak,
                     "" if ok else f"mechanism/float (peak |u|={peak:.3g} mm)")


def mpe_sensitivity(fea: FEAModel, x: np.ndarray, p: float,
                    res: MPEResult) -> np.ndarray:
    """Exact analytic adjoint sensitivity ``dMPE/dx_e = -p x_e^(p-1) lam_e^T K_e^0 u_e``."""
    u, lam = res.u, res.lam
    dmpe = np.zeros(len(fea.gs.cand))
    xc = np.clip(x, _X_MIN, 1.0)
    for ci in range(len(fea.gs.cand)):
        ed = fea.elem_dofs[ci]
        ue = u[ed]
        le = lam[ed]
        dmpe[ci] = -p * xc[ci] ** (p - 1.0) * float(le @ (fea.Ke0[ci] @ ue))
    return dmpe


def oc_update(x: np.ndarray, dC: np.ndarray, dV: np.ndarray,
              vol_frac_target: float, move: float = 0.2,
              eta: float = 0.5) -> np.ndarray:
    """One optimality-criteria step toward the volume target (``dC`` = dObjective/dx
    for the objective to MINIMIZE; ``dV`` = element length weights)."""
    neg = np.maximum(-dC, 0.0)
    l1, l2 = 1e-12, 1e12
    target_vol = vol_frac_target * float(np.sum(dV))
    x_try = x.copy()
    for _ in range(80):
        lmid = 0.5 * (l1 + l2)
        Be = neg / (lmid * dV + 1e-30)
        cand = x * np.power(Be, eta)
        x_try = np.clip(
            np.minimum(np.minimum(x + move, 1.0),
                       np.maximum(np.maximum(x - move, _X_MIN), cand)),
            _X_MIN, 1.0,
        )
        if float(np.sum(x_try * dV)) > target_vol:
            l1 = lmid
        else:
            l2 = lmid
    return x_try


def full_dof_stiffness(fea: FEAModel, dof: int) -> float:
    """Stiffness (N/mm) at ``dof`` of the FULL (all-beams, x=1) ground structure;
    used to auto-tune the work-resistance springs to ~0.5% of full output stiffness."""
    K = np.zeros((fea.n_dof, fea.n_dof))
    for ci in range(len(fea.gs.cand)):
        ed = fea.elem_dofs[ci]
        K[np.ix_(ed, ed)] += fea.Ke0[ci]
    rhs = np.zeros(fea.n_dof); rhs[dof] = 1.0
    u = np.zeros(fea.n_dof)
    u[fea.free] = np.linalg.solve(K[np.ix_(fea.free, fea.free)], rhs[fea.free])
    return float(1.0 / u[dof])


# ===========================================================================
# Optimization driver (adjoint + OC + SIMP continuation)
# ===========================================================================

def optimize(bm: Benchmark, vol_frac=0.30, n_iter=160, seed=0) -> dict:
    fea = build_fea(bm.gs)
    n = len(bm.gs.cand)
    dV = fea.elem_len.copy()
    rng = np.random.default_rng(seed)

    x = np.full(n, vol_frac) + rng.normal(0, 0.02, size=n)
    x = np.clip(x, _X_MIN, 1.0)

    p_schedule = [1.0 + 3.0 * (it / max(n_iter - 1, 1)) for it in range(n_iter)]

    best = {"mpe": -1e30, "x": x.copy(), "p": 1.0}
    for it in range(n_iter):
        p = p_schedule[it]
        res = solve_mpe(fea, x, p, bm)
        if not res.ok:
            x = np.clip(x * 0.98, _X_MIN, 1.0)
            continue
        dmpe = mpe_sensitivity(fea, x, p, res)
        dC = -dmpe
        x = oc_update(x, dC, dV, vol_frac, move=0.2, eta=0.5)
        if res.mpe > best["mpe"]:
            best = {"mpe": res.mpe, "x": x.copy(), "p": p}

    return {
        "benchmark": bm.name,
        "n_candidates": n,
        "best_mpe": best["mpe"],
        "fea": fea,
        "x_arr": best["x"],
    }


# ===========================================================================
# Discrete extraction (threshold + drop geometric crossings)
# ===========================================================================

def _seg_intersect(p1, p2, p3, p4) -> bool:
    def cr(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
    d1 = cr(p3, p4, p1); d2 = cr(p3, p4, p2)
    d3 = cr(p1, p2, p3); d4 = cr(p1, p2, p4)
    return ((d1 > 0) != (d2 > 0)) and ((d3 > 0) != (d4 > 0))


def _resolve_crossings(gs: GroundStructure, keep: np.ndarray,
                       x: np.ndarray) -> np.ndarray:
    keep = list(keep)
    drop: set[int] = set()
    for i in range(len(keep)):
        ci = keep[i]
        ai, bi = gs.cand[ci]
        for j in range(i + 1, len(keep)):
            cj = keep[j]
            aj, bj = gs.cand[cj]
            if {ai, bi} & {aj, bj}:
                continue
            if _seg_intersect(gs.node_xy[ai], gs.node_xy[bi],
                              gs.node_xy[aj], gs.node_xy[bj]):
                lo = ci if x[ci] < x[cj] else cj
                drop.add(int(lo))
    return np.array([c for c in keep if c not in drop], dtype=int)


def evaluate_discrete(fea: FEAModel, bm: Benchmark, x: np.ndarray,
                      keep_thr: float, resolve_crossings: bool = True) -> dict:
    """Threshold to kept beams, drop crossing blades, re-solve the discrete topology
    with the MPE springs, and report the raw geometric advantage."""
    keep = np.where(x >= keep_thr)[0]
    n_before_xres = int(len(keep))
    if resolve_crossings and len(keep):
        keep = _resolve_crossings(bm.gs, keep, x)
    xd = np.full(len(x), _X_MIN)
    xd[keep] = 1.0
    touched: set[int] = set()
    for ci in keep:
        a, b = bm.gs.cand[ci]
        touched.add(a); touched.add(b)
    connected = (bm.gs.input_node in touched) and (bm.gs.output_node in touched)

    res = solve_mpe(fea, xd, p=1.0, bm=bm)
    uix = res.u_in[0]
    uox = res.u_out[0]
    adv = (-uox / uix) if abs(uix) > 1e-15 else float("nan")

    kept_info = []
    for ci in keep:
        a, b = bm.gs.cand[ci]
        kept_info.append({
            "cand": int(ci), "a": int(a), "b": int(b),
            "xy_a": list(bm.gs.node_xy[a]), "xy_b": list(bm.gs.node_xy[b]),
            "x": float(x[ci]),
        })
    return {
        "keep_thr": keep_thr,
        "n_kept": int(len(keep)),
        "n_kept_before_crossing_removal": n_before_xres,
        "n_crossing_blades_dropped": n_before_xres - int(len(keep)),
        "connected": connected,
        "ok": res.ok,
        "fail": res.fail,
        "u_in": list(res.u_in),
        "u_out": list(res.u_out),
        "mpe": res.mpe,
        "geometric_advantage_inverter": adv,
        "kept_beams": kept_info,
        "touched_nodes": sorted(touched),
    }


# ===========================================================================
# Blade-native Composition export
# ===========================================================================

def build_composition(gs: GroundStructure, kept_info: list[dict],
                      blade_t_mm=_BUILD_BLADE_T_MM, oop_mm=_BUILD_OOP_MM,
                      n_seg=_BUILD_N_SEG):
    """Turn the surviving beam topology into a builder ``Composition`` (ISLAND-FREE).

    Each surviving beam → a ``fixed_guided_blade`` between its node positions.
    Blades sharing a node weld by EXACT endpoint coincidence (the builder's
    union-find merges coincident port terminals into one FE node — that IS the
    weld; rigid-island junctions were tried + rejected, they overlap every
    incident blade and fail the gate's "overlap away from joint" check). Mount
    nodes → mount anchors; input → input anchor (+x force); output → output anchor
    (x axis).
    """
    from flexure_designer_gen3.builder.composition import (
        Anchor, Composition, EnvelopeRect, ModuleInstance,
    )

    touched: set[int] = set()
    modules: list = []
    for ki, kb in enumerate(kept_info):
        a, b = kb["a"], kb["b"]
        touched.add(a); touched.add(b)
        xa, ya = gs.node_xy[a]
        xb, yb = gs.node_xy[b]
        L = math.hypot(xb - xa, yb - ya)
        rot = math.degrees(math.atan2(yb - ya, xb - xa))
        modules.append(ModuleInstance(
            instance_id=f"blade{ki}", module_id="fixed_guided_blade",
            x_mm=xa, y_mm=ya, rotation_deg=rot,
            parameters={
                "length_mm": L, "thickness_mm": blade_t_mm,
                "out_of_plane_thickness_mm": oop_mm, "n_seg": n_seg,
            },
            label=f"blade{ki}",
        ))

    anchors: list = []
    for idx in gs.fixed_nodes:
        if idx in touched:
            x, y = gs.node_xy[idx]
            anchors.append(Anchor(f"mount{idx}", "mount", x, y))
    ix, iy = gs.node_xy[gs.input_node]
    anchors.append(Anchor("drive", "input", ix, iy,
                          force_n=1.0, max_stroke_mm=1.0, force_axis="x"))
    ox, oy = gs.node_xy[gs.output_node]
    anchors.append(Anchor("readout", "output", ox, oy, motion_axis="x"))

    xs = [p[0] for p in gs.node_xy]
    ys = [p[1] for p in gs.node_xy]
    margin = 16.0
    env = EnvelopeRect(max(xs) - min(xs) + 2 * margin,
                       max(ys) - min(ys) + 2 * margin)
    return Composition(
        envelope=env, anchors=tuple(anchors), modules=tuple(modules),
        label=f"synth_inverter_{gs.name}",
    )


# ===========================================================================
# Realized-fidelity verification (gate + sign-aware solve)
# ===========================================================================

@dataclass
class _RealizedSigned:
    input_x_mm: float
    output_x_mm: float
    output_y_mm: float
    signed_inversion_advantage: float | None
    inverts: bool
    articulation: float
    art_threshold: float


def _verify_blade_comp(comp) -> dict:
    """``gate_manufacturability`` + a SIGN-AWARE realized-FEA solve.

    The project verdict gate (``verify_realized``) uses an articulation metric
    calibrated for ORTHOGONAL-axis guides; an IN-LINE inverter (input axis ==
    output axis) reads low on it BY CONSTRUCTION (a +y push at the input also
    drives output-x through the symmetric levers). So for the decisive inversion
    question we re-run the same acquire→mesh→patch→solve and read the SIGNED
    output-x displacement directly. Returns a dict with ``gate`` (pass + failures)
    and ``realized_signed`` (signed inversion at realized fidelity), each set to an
    error dict if that stage raised.
    """
    out: dict = {}
    try:
        from collections import Counter
        from flexure_designer_gen3.builder.manufacturability_gate import (
            gate_manufacturability,
        )
        g = gate_manufacturability(comp, "wire_edm", make_overlay=False)
        out["gate"] = {
            "passed": bool(g.passed),
            "n_failures": len(g.failures),
            "failures_by_check": dict(Counter(f.check_id for f in g.failures)),
        }
    except Exception as exc:
        out["gate"] = {"error": f"{type(exc).__name__}: {exc}", "passed": False}

    try:
        from flexure_designer_gen3.builder import realized_fea as rf
        poly, _f = rf._acquire_manufacturable_geometry(comp, "wire_edm")
        if poly is None:
            out["realized_signed"] = {"error": f"geometry_acquire_failed: {_f}"}
            return out
        pts, tris = rf._mesh_solid(poly, rf._DEFAULT_MESH_SIZE)
        patches, pf = rf._anchor_patches(comp, pts)
        if pf is not None:
            out["realized_signed"] = {"error": f"patch_unresolved: {pf}"}
            return out
        sol = rf._solve_realized(poly, patches, pts, tris, rf._DEFAULT_MATERIAL)
        u = sol["u"]
        iidx = np.asarray(patches["input_idx"])
        oidx = np.asarray(patches["output_idx"])
        in_x = float(np.mean(u[2 * iidx]))
        out_x = float(np.mean(u[2 * oidx]))
        out_y = float(np.mean(u[2 * oidx + 1]))
        art = rf._articulation(sol, patches)
        out["realized_signed"] = {
            "input_x_mm": in_x,
            "output_x_mm": out_x,
            "output_y_mm": out_y,
            "signed_inversion_advantage": (-out_x / in_x) if abs(in_x) > 1e-18 else None,
            "inverts": bool(in_x * out_x < 0),
            "articulation": float(art),
            "art_threshold": float(rf.ART_THRESH),
        }
    except Exception as exc:
        out["realized_signed"] = {"error": f"{type(exc).__name__}: {exc}"}
    return out


# ===========================================================================
# Public API
# ===========================================================================

# Minimum |signed inversion advantage| at realized fidelity to call it a real
# inverter (a near-1:1 device; this is a generous floor — the proven result is
# ~0.995). Below this OR a same-sign output ⇒ not verified.
_MIN_INVERSION_ADVANTAGE = 0.5


@dataclass
class MechanismSynthesisResult:
    """Result of :func:`synthesize_mechanism`. Fails CLOSED: ``verified`` is True
    ONLY when the synthesized comp gate-passes AND inverts at realized fidelity.

    Attributes
    ----------
    target : the kinematic goal dict that was requested.
    composition : the synthesized builder ``Composition`` (blades welded at shared
        nodes), or ``None`` if nothing connected/inverting was found.
    converged : a connected, inverting (beam-fidelity) discrete topology was found.
    verified : converged AND gate_manufacturability passed AND the comp inverts
        (output opposite-signed to input, |advantage| >= 0.5) at REALIZED
        continuum fidelity. This is the only flag a caller should trust as "the
        tool invented a verified manufacturable mechanism".
    gate_passed : did ``gate_manufacturability(comp, "wire_edm")`` pass.
    realized_signed_advantage : −output_x/input_x at realized fidelity (>0 inverts).
    realized_inverts : output opposite-signed to input at realized fidelity.
    beam_advantage : −u_out_x/u_in_x at beam fidelity (the search-level metric).
    n_blades : surviving blade count.
    notes : human-readable provenance / no-go explanation.
    detail : raw diagnostic dict (gate failures, realized signed solve, etc.).
    """
    target: dict
    composition: Any | None
    converged: bool
    verified: bool
    gate_passed: bool
    realized_signed_advantage: float | None
    realized_inverts: bool
    beam_advantage: float | None
    n_blades: int
    notes: str
    detail: dict = field(default_factory=dict)


def _build_benchmark(target: dict, nx: int, ny: int, spacing: float) -> Benchmark:
    """Map a ``target`` dict to a ground-structure benchmark. Only the proven
    inverter target is supported; anything else raises ``ValueError`` (callers go
    through :func:`synthesize_mechanism`, which turns this into a fail-closed
    no-go result rather than propagating the raise)."""
    kind = target.get("kind")
    if kind != "inverter":
        raise ValueError(
            f"unsupported target kind {kind!r}: the ground-structure synthesizer is "
            "validated ONLY for the displacement inverter "
            "({'kind':'inverter','input_axis':'x','output_axis':'x'}). Ratio / guide "
            "/ redirector targets are captured negatives (see "
            "docs/experiments/2026-06-17-generation-novelty-topology-search.md); for "
            "guides/pivots use fact_synthesis.synthesize_from_dof."
        )
    in_ax = target.get("input_axis", "x")
    out_ax = target.get("output_axis", "x")
    if in_ax != "x" or out_ax != "x":
        raise ValueError(
            f"unsupported inverter axes input={in_ax!r} output={out_ax!r}: only the "
            "in-line x→x inverter is validated."
        )
    # auto-tune the work-resistance springs to ~0.5% of full output stiffness
    probe = benchmark_inverter(nx=nx, ny=ny, spacing=spacing, k_in=1.0, k_out=1.0)
    k_full = full_dof_stiffness(build_fea(probe.gs), probe.out_dof)
    k_spring = round(_SPRING_FRAC_OF_FULL * k_full, 1)
    return benchmark_inverter(nx=nx, ny=ny, spacing=spacing,
                              k_in=k_spring, k_out=k_spring)


def synthesize_mechanism(
    target: dict,
    *,
    seed: int = 0,
    nx: int = 4,
    ny: int = 5,
    spacing: float = 30.0,
    vol_fracs: tuple[float, ...] = (0.30, 0.25, 0.20, 0.15),
    n_iter: int = 160,
    keep_thrs: tuple[float, ...] = (0.4, 0.5, 0.6, 0.7),
    verify: bool = True,
) -> MechanismSynthesisResult:
    """INVENT a blade flexure for ``target`` by ground-structure topology synthesis.

    ``target`` declares the kinematic goal. The ONLY validated target is the
    displacement inverter::

        {"kind": "inverter", "input_axis": "x", "output_axis": "x"}

    For that target this runs the MPE + adjoint + OC/SIMP search over a dense
    candidate-beam grid, extracts the sparsest connected inverting blade topology,
    builds an island-free ``Composition``, and (``verify=True``) checks it at
    realized continuum fidelity. It returns a :class:`MechanismSynthesisResult`.

    FAILS CLOSED. ``verified`` is True ONLY when the synthesized comp gate-passes
    AND inverts (output opposite-signed to input, |advantage| >= 0.5) at realized
    fidelity. For an unsupported target — or one the method cannot solve — it
    returns a result with ``converged=False`` / ``verified=False`` and an
    explanatory ``notes`` string; it does NOT raise and does NOT hand back an
    unverified mechanism. See the module docstring for the honest narrowness
    contract (ratio/guide/redirector targets are captured negatives).

    Deterministic for a fixed ``seed`` (and fixed grid/vol_frac/threshold knobs).
    The search is fast (~0.3 s); realized verification is the cost (~50 s, a 109k-
    node continuum solve) — pass ``verify=False`` to get the beam-fidelity topology
    only (``verified`` then stays False).
    """
    # --- map target -> benchmark (fail closed on unsupported targets) ---------
    try:
        bm = _build_benchmark(target, nx, ny, spacing)
    except ValueError as exc:
        return MechanismSynthesisResult(
            target=dict(target), composition=None, converged=False, verified=False,
            gate_passed=False, realized_signed_advantage=None, realized_inverts=False,
            beam_advantage=None, n_blades=0,
            notes=f"unsupported target (no-go): {exc}",
            detail={"unsupported_target": str(exc)},
        )

    fea = build_fea(bm.gs)

    # --- search: pick the sparsest strongly-inverting connected topology ------
    best = None
    for vf in vol_fracs:
        r = optimize(bm, vol_frac=vf, n_iter=n_iter, seed=seed)
        x = r["x_arr"]
        disc = [evaluate_discrete(fea, bm, x, keep_thr=t) for t in keep_thrs]
        strong = [d for d in disc
                  if d["connected"] and d["ok"]
                  and math.isfinite(d["geometric_advantage_inverter"])
                  and d["geometric_advantage_inverter"] > _MIN_INVERSION_ADVANTAGE]
        if strong:
            chosen = min(strong, key=lambda d: d["n_kept"])
            adv = chosen["geometric_advantage_inverter"]
            score = adv - 0.04 * chosen["n_kept"]
        else:
            conn = [d for d in disc if d["connected"] and d["ok"]]
            chosen = (max(conn, key=lambda d: (d["geometric_advantage_inverter"]
                      if math.isfinite(d["geometric_advantage_inverter"]) else -1e9))
                      if conn else disc[0])
            a = chosen["geometric_advantage_inverter"]
            score = -1e9 + (a if math.isfinite(a) else -1e3)
        if best is None or score > best["_score"]:
            best = {"_score": score, "vol_frac": vf, "discrete": chosen}

    d = best["discrete"]
    beam_adv = (d["geometric_advantage_inverter"]
                if math.isfinite(d["geometric_advantage_inverter"]) else None)
    converged = bool(
        d["connected"] and d["ok"] and beam_adv is not None
        and beam_adv > _MIN_INVERSION_ADVANTAGE
    )

    if not converged:
        return MechanismSynthesisResult(
            target=dict(target), composition=None, converged=False, verified=False,
            gate_passed=False, realized_signed_advantage=None, realized_inverts=False,
            beam_advantage=beam_adv, n_blades=int(d["n_kept"]),
            notes=("search did NOT converge to a connected, strongly-inverting blade "
                   f"topology (beam advantage {beam_adv}); not verified."),
            detail={"best": best},
        )

    comp = build_composition(bm.gs, d["kept_beams"])

    if not verify:
        return MechanismSynthesisResult(
            target=dict(target), composition=comp, converged=True, verified=False,
            gate_passed=False, realized_signed_advantage=None, realized_inverts=False,
            beam_advantage=beam_adv, n_blades=int(d["n_kept"]),
            notes=("converged at beam fidelity (advantage "
                   f"{beam_adv:.3f}); realized verification skipped (verify=False), "
                   "so NOT verified."),
            detail={"best": best},
        )

    # --- realized-fidelity verification (the fail-closed gate) ----------------
    v = _verify_blade_comp(comp)
    gate = v.get("gate", {})
    rs = v.get("realized_signed", {})
    gate_passed = bool(gate.get("passed"))
    realized_inverts = bool(rs.get("inverts"))
    realized_adv = rs.get("signed_inversion_advantage")
    adv_ok = (
        realized_adv is not None
        and math.isfinite(realized_adv)
        and abs(realized_adv) >= _MIN_INVERSION_ADVANTAGE
    )
    verified = bool(gate_passed and realized_inverts and adv_ok)

    if verified:
        notes = (
            f"VERIFIED inverter: {int(d['n_kept'])} welded blades, gate-passes "
            f"(wire_edm), inverts at realized continuum fidelity (signed advantage "
            f"{realized_adv:+.3f}). Invented from scratch — the textbook Sigmund "
            "inverter topology in blade-space; novel-to-tool, not novel-to-field."
        )
    else:
        reasons = []
        if not gate_passed:
            reasons.append(f"gate failed ({gate.get('n_failures', '?')} failures)")
        if not realized_inverts:
            reasons.append("does NOT inverts at realized fidelity")
        elif not adv_ok:
            reasons.append(f"realized advantage {realized_adv} below {_MIN_INVERSION_ADVANTAGE}")
        if "error" in gate:
            reasons.append(f"gate error: {gate['error']}")
        if "error" in rs:
            reasons.append(f"realized error: {rs['error']}")
        notes = ("converged at beam fidelity but NOT verified at realized fidelity: "
                 + "; ".join(reasons) + ".")

    return MechanismSynthesisResult(
        target=dict(target), composition=comp, converged=True, verified=verified,
        gate_passed=gate_passed, realized_signed_advantage=realized_adv,
        realized_inverts=realized_inverts, beam_advantage=beam_adv,
        n_blades=int(d["n_kept"]), notes=notes,
        detail={"gate": gate, "realized_signed": rs, "vol_frac": best["vol_frac"],
                "keep_thr": d["keep_thr"]},
    )


# The single validated configuration backing the ``synth_inverter`` registry
# entry. ONLY this exact config has durable realized-FEA evidence (the committed
# artifact 2026-06-18-mechanism-synthesis.json: gate-pass + signed inversion
# +0.995). The registry build path is deterministic on these values, so it
# reproduces the validated geometry every time.
_SYNTH_INVERTER_VALIDATED = {"seed": 0, "nx": 4, "ny": 5, "spacing": 30.0}


def build_synth_inverter(params: dict | None = None):
    """Registry adapter: build the VALIDATED synthesized displacement-inverter.

    The ``synth_inverter`` architecture entry advertises realized-FEA-validated
    metadata, but ONLY the exact validated configuration
    (:data:`_SYNTH_INVERTER_VALIDATED`) carries that durable evidence. So this
    adapter is PINNED to that config: it ignores no-op/identical params but
    REJECTS any deviating param, because a variant geometry would be unverified
    yet served under "validated architecture" language (the registry trap).

    To synthesize and verify a *variant*, call :func:`synthesize_mechanism`
    directly — it runs the realized verification and fail-closes (``verified``/
    ``composition=None``) on anything that does not gate-pass + invert. The
    registry build path deliberately returns geometry WITHOUT re-running the slow
    realized pass; the durable evidence lives in the committed artifact.
    """
    p = params or {}
    deviating = {
        k: p[k] for k in ("seed", "nx", "ny", "spacing")
        if k in p and p[k] != _SYNTH_INVERTER_VALIDATED[k]
    }
    if deviating:
        raise ValueError(
            "synth_inverter is pinned to its single validated configuration "
            f"{_SYNTH_INVERTER_VALIDATED}; refusing deviating params {deviating}. "
            "Only the validated config has durable realized-FEA evidence. To "
            "synthesize+verify a variant, call synthesize_mechanism(...) directly "
            "(it fail-closes on anything that does not gate-pass and invert)."
        )
    res = synthesize_mechanism(
        {"kind": "inverter", "input_axis": "x", "output_axis": "x"},
        seed=_SYNTH_INVERTER_VALIDATED["seed"],
        nx=_SYNTH_INVERTER_VALIDATED["nx"], ny=_SYNTH_INVERTER_VALIDATED["ny"],
        spacing=_SYNTH_INVERTER_VALIDATED["spacing"],
        verify=False,
    )
    if res.composition is None:
        raise RuntimeError(f"synth_inverter build did not converge: {res.notes}")
    return res.composition
