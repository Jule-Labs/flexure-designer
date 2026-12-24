"""Phase H — co-rotational beam-graph nonlinear verifier (skeleton, H0 scope).

H0 freezes the evidence contract before any solver math is written:

- Pinned artifact filenames (``ARTIFACT_FILENAMES``).
- Pinned solver constants (``SOLVER_CONSTANTS``) — written into per-run
  ``nonlinear_load_steps.json`` as run metadata, NOT used as hidden globals.
- Frozen dataclass skeletons: :class:`NonlinearNode`,
  :class:`CorotationalBeamElement`, :class:`NonlinearModel`.
- Skeletal artifact writers with required-field validation.
- Connectivity validator + a deliberately bad/disconnected fixture so failure
  semantics are exercised from day one.
- Candidate selection helper (mirroring the ``polish_top_n`` selection style)
  pinned for the Day 31 archive: 3 transform-improved POLISH_REJECTED entries
  (cand_0048, cand_0063, cand_0090) plus 1 best unpolished LINEAR_EVALUATED
  baseline.

Solver math, beam compiler, finite-stroke metrics, and orchestrator land in
H1 through H5 per ``docs/superpowers/plans/2026-05-07-phase-h-merged.md``.
"""
from __future__ import annotations

import csv
from flexure_designer._json_strict import dumps_strict
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from flexure_designer_gen3.archive import ArchiveEntry, PareteArchive, Verdict


# ---------------------------------------------------------------------------
# Pinned filenames
# ---------------------------------------------------------------------------

#: Frozen mapping of artifact key → filename. H0 contract: exactly these four.
ARTIFACT_FILENAMES: dict[str, str] = {
    "model": "nonlinear_model.json",
    "metrics": "nonlinear_metrics.json",
    "trajectory": "nonlinear_trajectory.csv",
    "load_steps": "nonlinear_load_steps.json",
}


# ---------------------------------------------------------------------------
# Pinned solver constants
# ---------------------------------------------------------------------------

#: Solver constants. These are written into per-run ``nonlinear_load_steps.json``
#: (and a subset onto ``nonlinear_metrics.json``) as run metadata, NOT used as
#: hidden module globals at solver call sites. The H3 solver accepts each value
#: as an explicit keyword argument.
SOLVER_CONSTANTS: dict[str, float | int] = {
    "tol_rel": 1e-4,
    "tol_abs": 1e-9,
    "max_iter": 50,
    "n_steps": 20,
    "line_search_max_backtrack": 4,
    # Noise-floor convergence acceptance (2026-06-12, WLI 2-DOF arc Phase 1).
    # Models with rigid stubs carry K-diag ratios ~1e6; the f_int evaluation
    # then has an eps-level cancellation plateau (~1e-6 N measured on the
    # mirrored guide) that no Newton step can descend below. When applied
    # loads are small (sub-Newton — exactly the dual-drive / compliant-guide
    # regime), tol_rel * ||f_ext|| lands UNDER that plateau and the solver
    # reported line-search-exhausted "divergence" at machine precision. A
    # step is instead accepted as converged-at-noise-floor when the Newton
    # correction is below displacement resolution (||delta||_inf <=
    # noise_floor_du_mm; 1e-9 mm = 1 pm, far below any precision claim in
    # this project) AND the residual is a small fraction of the
    # internal-force scale. Genuine near-mechanisms keep a large delta and
    # still fail honestly.
    # noise_floor_rel_fint is a loose safety belt, not the convergence test:
    # the Newton correction (displacement units) is the irreducibility
    # measure. A genuinely stuck-far state keeps a physically large delta;
    # a state whose delta is sub-picometer is converged to the model's
    # representable precision even if the force residual is a few percent
    # of the (tiny) applied loads. Measured plateaus: ~1e-6 N (mirrored
    # guide, rel ~2e-4) to ~1e-4 N (mirrored 100:1, rel ~2e-2).
    # The displacement criterion is two-sided: absolute (1 pm) for
    # near-zero states, OR relative to the current displacement magnitude
    # (the plateau's irreducible wander delta = K^-1 R_plateau grows with
    # the loaded state, so a fixed absolute floor under-accepts late
    # continuation steps). 1e-6 relative = solution determined to six
    # significant digits, finer than any number this project quotes.
    "noise_floor_du_mm": 1e-9,
    "noise_floor_du_rel": 1e-6,
    "noise_floor_rel_fint": 0.1,
    # Max consecutive line-search exhaustions tolerated while the residual
    # is plateau-like (within noise_floor_rel_fint of the force scale).
    # The strict-descent line search cannot descend a residual that is
    # already wandering at the FP plateau; accepting the best trial lets
    # the next Newton iteration expose the sub-pm delta that proves
    # convergence. Exhaustions with a LARGE relative residual (genuine
    # divergence) still fail immediately, as before.
    # 3 → 6 (2026-06-13): on the deduped mirrored 100:1, budget 3 produced a
    # NON-MONOTONIC convergence band (0.05/0.03/0.005 mm targets converged,
    # 0.02/0.01 failed) — a stall-budget cliff, not physics: at budget 6 the
    # recovered ratios slot exactly into the monotonic stroke trend
    # (−94.77 → −96.47 → −98.23 → −99.13) and budget 10 changes nothing.
    "noise_floor_max_stall_iters": 6,
}


# ---------------------------------------------------------------------------
# Dataclass skeletons (frozen — H0 contract)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class NonlinearNode:
    """A node in the beam graph.

    Internal length unit: mm. ``role`` is a free-form tag ("mount", "input",
    "output", "carrier", "pivot", ...). ``fixed`` flags fully-clamped boundary.
    Per-DOF Dirichlet BCs are applied separately by the H2/H3 solver.
    """
    name: str
    x_mm: float
    y_mm: float
    role: str
    fixed: bool


@dataclass(frozen=True)
class PivotMomentSpring:
    """A rotational moment spring grounded to earth at a pivot node.

    Phase H P1 #2 (2026-05-07 latest reviewer packet): the lever fulcrum
    physics — pivot moment spring + pivot translational grounding —
    previously lived in module-level side channels in
    ``nonlinear_compiler``. Saved ``nonlinear_model.json`` artifacts lost
    that data, so any downstream verifier loading the JSON saw a free-
    floating two-arm chain instead of a real lever. This dataclass
    promotes the moment-spring record into the persisted model so the
    fulcrum physics survives the round trip.

    Attributes
    ----------
    node_id:
        Name of the pivot node the spring is grounded to. Must reference a
        declared NonlinearNode; the H2/H3 solver wires the spring into the
        ``[theta_dof, theta_dof]`` slot of that node.
    K_theta:
        Rotational stiffness in N*mm/rad. Defined as
        ``K_theta = E * I_pivot / L_pivot`` per the H1 brief.
    pivot_length_mm:
        The ``L_pivot`` value used to compute ``K_theta``. The lever schema
        v0 lacks an explicit ``pivot_length_mm`` field; the H1 compiler
        applies a documented fallback recorded in
        ``pivot_length_source``.
    pivot_thickness_mm:
        ``t_pivot`` from the lever schema; ``I_pivot = h * t_pivot**3 / 12``
        is the in-plane bending inertia of the pivot strip.
    pivot_length_source:
        The fallback rule used when the lever schema does not carry an
        explicit ``pivot_length_mm`` field. Persisted so future readers
        can identify which rule produced the spring constant.
    """
    node_id: str
    K_theta: float
    pivot_length_mm: float
    pivot_thickness_mm: float
    pivot_length_source: str


@dataclass(frozen=True)
class PivotGroundedDof:
    """A pivot-node DOF pinned to zero (a true mechanical fulcrum).

    Phase H P1 #2: the lever-grammar fix grounds a pivot node's
    translational DOFs (``ux`` = dof_index 0, ``uy`` = dof_index 1) so the
    lever cannot float as a two-arm chain. The rotational DOF
    (``theta`` = dof_index 2) is left free and constrained by the matching
    :class:`PivotMomentSpring` record. Each grounded DOF is one row in
    ``NonlinearModel.pivot_grounded_dofs``.

    Attributes
    ----------
    node_id:
        Name of the pivot node whose DOF is grounded.
    dof_index:
        ``0`` for ux, ``1`` for uy, ``2`` for theta. The H1 compiler emits
        only ux/uy entries; theta is left to the spring.
    reason:
        Free-form explanation. The H1 compiler emits "lever pivot
        translation grounded; only theta is free" by default.
    """
    node_id: str
    dof_index: int
    reason: str


@dataclass(frozen=True)
class CorotationalBeamElement:
    """A single 2D co-rotational frame element.

    Internal units: mm (length, area side), mm² (area), mm⁴ (inertia), MPa (E).
    Section properties for in-plane flexure bending follow the pinned formula
    in the merged plan: ``A = n_blades * t * h`` and
    ``I_z = n_blades * h * t**3 / 12`` where ``t`` is in-plane blade thickness
    and ``h`` is plate thickness. See plan §"Section property formula".
    """
    name: str
    node_a: str
    node_b: str
    E_mpa: float
    area_mm2: float
    inertia_mm4: float
    length_mm: float
    family: str
    blade_count: int


@dataclass(frozen=True)
class NonlinearModel:
    """The compiled beam-graph model handed to the solver.

    ``mode`` is one of ``"parametric"`` (beam properties from architecture
    parameters only) or ``"density_calibrated"`` (adjusted from polished
    density). H0 supports the dataclass and JSON contract; the calibration
    helper itself lands in H1.
    """
    nodes: tuple[NonlinearNode, ...]
    elements: tuple[CorotationalBeamElement, ...]
    input_port: str
    output_port: str
    motion_transforms: tuple[dict, ...]
    witness_motion_transforms: tuple[dict, ...]
    mode: str
    model_warnings: tuple[str, ...]
    # Phase H P1 #2 schema bump (2026-05-07 reviewer packet): the lever
    # fulcrum physics now lives on the model itself, not on side channels.
    pivot_moment_springs: tuple["PivotMomentSpring", ...] = ()
    pivot_grounded_dofs: tuple["PivotGroundedDof", ...] = ()

    # ---- Serialization -------------------------------------------------

    def to_dict(self) -> dict:
        return {
            "nodes": [asdict(n) for n in self.nodes],
            "elements": [asdict(e) for e in self.elements],
            "input_port": self.input_port,
            "output_port": self.output_port,
            "motion_transforms": [dict(mt) for mt in self.motion_transforms],
            "witness_motion_transforms": [dict(mt) for mt in self.witness_motion_transforms],
            "mode": self.mode,
            "model_warnings": list(self.model_warnings),
            "pivot_moment_springs": [asdict(s) for s in self.pivot_moment_springs],
            "pivot_grounded_dofs": [asdict(g) for g in self.pivot_grounded_dofs],
        }

    @classmethod
    def from_dict(cls, payload: dict) -> "NonlinearModel":
        nodes = tuple(NonlinearNode(**n) for n in payload["nodes"])
        elements = tuple(CorotationalBeamElement(**e) for e in payload["elements"])
        # P1 #2 backward compat: pre-bump artifacts (e.g. Day 31 archive)
        # lack these fields; default to empty tuples so old JSONs still load.
        pivot_moment_springs = tuple(
            PivotMomentSpring(**s) for s in payload.get("pivot_moment_springs", [])
        )
        pivot_grounded_dofs = tuple(
            PivotGroundedDof(**g) for g in payload.get("pivot_grounded_dofs", [])
        )
        return cls(
            nodes=nodes,
            elements=elements,
            input_port=payload["input_port"],
            output_port=payload["output_port"],
            motion_transforms=tuple(dict(mt) for mt in payload.get("motion_transforms", [])),
            witness_motion_transforms=tuple(
                dict(mt) for mt in payload.get("witness_motion_transforms", [])
            ),
            mode=payload.get("mode", "parametric"),
            model_warnings=tuple(payload.get("model_warnings", [])),
            pivot_moment_springs=pivot_moment_springs,
            pivot_grounded_dofs=pivot_grounded_dofs,
        )


# ---------------------------------------------------------------------------
# Connectivity validator
# ---------------------------------------------------------------------------

def validate_connectivity(model: NonlinearModel) -> tuple[bool, str]:
    """Return ``(ok, diagnostic)`` for the given model.

    H0 contract: solver-adjacent code may rely on this returning a non-empty
    diagnostic instead of raising. A single connected component (over the
    undirected node-element graph) is required, AND every element's endpoint
    names must reference declared nodes, AND ``input_port`` / ``output_port``
    must reference declared nodes.
    """
    if not model.nodes:
        return False, "model has zero nodes"
    node_names = {n.name for n in model.nodes}

    # Element endpoint integrity
    for e in model.elements:
        if e.node_a not in node_names:
            return False, f"element {e.name!r} references undeclared node {e.node_a!r}"
        if e.node_b not in node_names:
            return False, f"element {e.name!r} references undeclared node {e.node_b!r}"

    # Port integrity
    if model.input_port not in node_names:
        return False, f"input_port {model.input_port!r} not in node list"
    if model.output_port not in node_names:
        return False, f"output_port {model.output_port!r} not in node list"

    # Single connected component (only if any elements exist; isolated nodes
    # without elements is a disconnect)
    if not model.elements:
        return False, "model has nodes but zero elements"

    adj: dict[str, set[str]] = {n: set() for n in node_names}
    for e in model.elements:
        adj[e.node_a].add(e.node_b)
        adj[e.node_b].add(e.node_a)

    # BFS from input_port
    seen = {model.input_port}
    stack = [model.input_port]
    while stack:
        cur = stack.pop()
        for nbr in adj[cur]:
            if nbr not in seen:
                seen.add(nbr)
                stack.append(nbr)

    missing = node_names - seen
    if missing:
        return False, (
            f"graph is disconnected: nodes {sorted(missing)} are not reachable "
            f"from input_port {model.input_port!r}"
        )

    return True, ""


# ---------------------------------------------------------------------------
# Skeletal artifact writers
# ---------------------------------------------------------------------------

# Required keys for each artifact. Values may be placeholder during H0; later
# phases fill them with real numbers. Validation here catches schema drift.
_REQUIRED_METRICS_KEYS = (
    "converged",
    "failure_reason",
    "mode",
    "n_steps_requested",
    "n_steps_converged",
    "nonlinear_arc_error_mm",
    "nonlinear_arc_error_to_stroke_ratio",
    "nonlinear_stress_proxy_mpa",
)

_REQUIRED_LOAD_STEPS_KEYS = ("steps",)

_REQUIRED_TRAJECTORY_COLUMNS = (
    "step",
    "input_x_mm",
    "input_y_mm",
    "output_x_mm",
    "output_y_mm",
    "residual_norm",
    "newton_iters",
)


def _ensure_dir(out_dir: Path) -> Path:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    return out_dir


def write_nonlinear_model(model: NonlinearModel, out_dir: Path | str) -> Path:
    """Serialise a NonlinearModel to ``<out_dir>/nonlinear_model.json``."""
    out_dir = _ensure_dir(Path(out_dir))
    target = out_dir / ARTIFACT_FILENAMES["model"]
    target.write_text(dumps_strict(model.to_dict(), indent=2, sort_keys=True))
    return target


def write_nonlinear_metrics(metrics: dict, out_dir: Path | str) -> Path:
    """Serialise the per-candidate metrics dict to ``nonlinear_metrics.json``.

    Validates required keys; raises :class:`ValueError` on schema drift. The
    record is what later phases (H4/H5) populate; H0 wires the contract.
    """
    missing = [k for k in _REQUIRED_METRICS_KEYS if k not in metrics]
    if missing:
        raise ValueError(
            f"nonlinear_metrics payload missing required keys: {missing}"
        )
    out_dir = _ensure_dir(Path(out_dir))
    target = out_dir / ARTIFACT_FILENAMES["metrics"]
    target.write_text(dumps_strict(metrics, indent=2, sort_keys=True))
    return target


def write_nonlinear_load_steps(payload: dict, out_dir: Path | str) -> Path:
    """Serialise the per-step solver record to ``nonlinear_load_steps.json``.

    The pinned solver constants are stamped onto the payload as
    ``solver_constants``. Validates required keys and raises
    :class:`ValueError` on schema drift.
    """
    missing = [k for k in _REQUIRED_LOAD_STEPS_KEYS if k not in payload]
    if missing:
        raise ValueError(
            f"nonlinear_load_steps payload missing required keys: {missing}"
        )
    out = dict(payload)
    out["solver_constants"] = dict(SOLVER_CONSTANTS)
    out_dir = _ensure_dir(Path(out_dir))
    target = out_dir / ARTIFACT_FILENAMES["load_steps"]
    target.write_text(dumps_strict(out, indent=2, sort_keys=True))
    return target


def write_nonlinear_trajectory(rows: list[dict], out_dir: Path | str) -> Path:
    """Serialise the trajectory to ``nonlinear_trajectory.csv``.

    Validates that every row has the required pinned columns. Raises
    :class:`ValueError` on schema drift.
    """
    for i, row in enumerate(rows):
        missing = [c for c in _REQUIRED_TRAJECTORY_COLUMNS if c not in row]
        if missing:
            raise ValueError(
                f"nonlinear_trajectory row {i} missing required columns: {missing}"
            )
    out_dir = _ensure_dir(Path(out_dir))
    target = out_dir / ARTIFACT_FILENAMES["trajectory"]
    with target.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(_REQUIRED_TRAJECTORY_COLUMNS))
        writer.writeheader()
        for row in rows:
            writer.writerow({c: row[c] for c in _REQUIRED_TRAJECTORY_COLUMNS})
    return target


# ---------------------------------------------------------------------------
# Candidate selection (H0: simplified rule pinned for Day 31 archive)
# ---------------------------------------------------------------------------

def select_for_nonlinear(
    archive: PareteArchive,
    *,
    n_top_polish_rejected: int = 3,
    eps: float = 1e-6,
) -> list[str]:
    """Return the ordered list of ``candidate_id`` to push through Phase H.

    Rule (H0 freeze, mirrors ``polish_top_n`` selection style; H5 will swap in
    the richer Pareto-aware version):

    1. All ``POLISH_REJECTED`` entries whose post-polish transform violation
       improved over pre-polish (``post < pre - eps``), capped at
       ``n_top_polish_rejected`` (sorted by violation reduction, largest
       improvement first; ties broken by ``candidate_id`` for determinism).
    2. Best unpolished ``LINEAR_EVALUATED`` baseline by
       ``composite_objectives['kinematic_quality']`` ascending (lower better);
       skipped if no LINEAR_EVALUATED entries exist.
    3. De-duplicated by ``candidate_id``, preserving order.

    The function does NOT mutate ``archive`` or any entry. It only reads.

    On the Day 31 archive (``runs_gen3/wli_v0/20260507T141935Z``) this
    resolves deterministically to ``cand_0048``, ``cand_0063``, ``cand_0090``
    (the three transform-improved POLISH_REJECTED entries) plus the best
    LINEAR_EVALUATED candidate by ``kinematic_quality``.
    """
    selected: list[str] = []

    # 1. Transform-improved POLISH_REJECTED entries
    pr_with_improvement: list[tuple[float, str]] = []
    for e in archive.entries:
        if e.verdict != Verdict.POLISH_REJECTED:
            continue
        pre = e.raw_metrics.get("polish_accept_pre_transform_violation")
        post = e.raw_metrics.get("polish_accept_post_transform_violation")
        if pre is None or post is None:
            continue
        if post < pre - eps:
            improvement = pre - post
            pr_with_improvement.append((improvement, e.candidate_id))
    # Sort: largest improvement first; tie-break by candidate_id ascending for determinism
    pr_with_improvement.sort(key=lambda t: (-t[0], t[1]))
    for _, cid in pr_with_improvement[:n_top_polish_rejected]:
        selected.append(cid)

    # 2. Best LINEAR_EVALUATED by kinematic_quality ascending
    le = [e for e in archive.entries if e.verdict == Verdict.LINEAR_EVALUATED]
    if le:
        def _kq(entry: ArchiveEntry) -> float:
            v = entry.composite_objectives.get("kinematic_quality")
            return float("inf") if v is None else float(v)
        best_le = min(le, key=lambda e: (_kq(e), e.candidate_id))
        selected.append(best_le.candidate_id)

    # 3. De-duplicate preserving order
    seen: set[str] = set()
    uniq: list[str] = []
    for cid in selected:
        if cid in seen:
            continue
        seen.add(cid)
        uniq.append(cid)
    return uniq
