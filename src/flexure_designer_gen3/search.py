"""pymoo NSGA-II adapter for Gen 3 architecture search.

Encoding strategy (v0):
- Each top-level family_id has its own parameter schema.
- Crossover happens only between candidates with the same family_id.
- A run starts a separate pymoo Problem per family_id, then merges
  archives. This avoids meaningless mixed-family crossover and matches
  the spec's mutation rules.
"""
from __future__ import annotations

import tempfile
from dataclasses import dataclass

import numpy as np

from flexure_designer_gen3.architecture import ArchitectureCandidate, FlexureEdge, RigidBodyNode


@dataclass(frozen=True)
class GenomeBundle:
    family_id: str
    parameter_keys: tuple[tuple[str, str], ...]  # (edge_name, param_name)
    parameter_values: tuple[float, ...]
    bodies: tuple[RigidBodyNode, ...]
    flexure_skeleton: tuple[tuple[str, str, str, str], ...]  # (edge_name, source, target, family)
    symmetry: str
    global_params: dict
    # Day 83 (Q49 b reviewer F1 + F2): per-edge frozen params not in genome
    # (factory-fixed; preserved at decode time so the candidate reconstructs
    # with full params). For edges with FlexureEdge.genome_active_params=None
    # (the default) this stays empty. For rigid couplers / inactive-param
    # cases it carries the values the genome encoder skipped.
    frozen_params: dict[str, dict[str, float]] = None  # type: ignore[assignment]
    # Day 84 (Q49 b reviewer F1 followup): per-edge genome_active_params
    # carried through the round-trip so decode_genome can reconstruct
    # FlexureEdges with their search-policy contract intact. Without this,
    # a reloaded canonical seed would silently re-enable mutation of the
    # 5 frozen rigid couplers + 2 inactive blade params.
    genome_active_params_by_edge: dict[str, tuple[str, ...] | None] = None  # type: ignore[assignment]
    # Q-CP-1 Option B (2026-05-14): per-edge polyline waypoints carried
    # through the genome round-trip. For non-rigid_link edges, value is
    # the empty tuple. For rigid_link edges, the factory-frozen polyline.
    edge_waypoints_by_name: dict[str, tuple[tuple[float, float], ...]] | None = None  # type: ignore[assignment]
    # Q-CP-1 Option B (2026-05-14): per-edge mirror_of attribute carried
    # through the genome round-trip. Decoder uses this to drive the
    # bilateral-mirror parameter copy (Task A6 helper).
    edge_mirror_of_by_name: dict[str, str | None] | None = None  # type: ignore[assignment]


def encode_genome(candidate: ArchitectureCandidate) -> GenomeBundle:
    keys: list[tuple[str, str]] = []
    values: list[float] = []
    frozen: dict[str, dict[str, float]] = {}
    active_params_by_edge: dict[str, tuple[str, ...] | None] = {}
    waypoints_by_edge: dict[str, tuple[tuple[float, float], ...]] = {}
    mirror_of_by_edge: dict[str, str | None] = {}
    for edge in candidate.flexures:
        active = edge.genome_active_params  # None | tuple[str, ...]
        active_params_by_edge[edge.name] = active
        for k, v in sorted(edge.params.items()):
            if active is None or k in active:
                # Searchable parameter — goes into the genome vector.
                keys.append((edge.name, k))
                values.append(float(v))
            else:
                # Frozen at factory time — carried separately so the
                # decoder can reconstruct the full FlexureEdge.params.
                frozen.setdefault(edge.name, {})[k] = float(v)
        # Q-CP-1 Option B: track the new metadata fields. Always populated
        # (defaults to () / None per FlexureEdge field defaults).
        waypoints_by_edge[edge.name] = edge.waypoints
        mirror_of_by_edge[edge.name] = edge.mirror_of
    skeleton = tuple(
        (e.name, e.source, e.target, e.family) for e in candidate.flexures
    )
    return GenomeBundle(
        family_id=candidate.family_id,
        parameter_keys=tuple(keys),
        parameter_values=tuple(values),
        bodies=candidate.bodies,
        flexure_skeleton=skeleton,
        symmetry=candidate.symmetry,
        global_params=dict(candidate.global_params),
        frozen_params=frozen,
        genome_active_params_by_edge=active_params_by_edge,
        edge_waypoints_by_name=waypoints_by_edge,
        edge_mirror_of_by_name=mirror_of_by_edge,
    )


def decode_genome(bundle: GenomeBundle) -> ArchitectureCandidate:
    params_by_edge: dict[str, dict[str, float]] = {}
    for (edge_name, k), v in zip(bundle.parameter_keys, bundle.parameter_values, strict=True):
        params_by_edge.setdefault(edge_name, {})[k] = v
    # Day 83: merge frozen params back into each edge so the decoder
    # produces a full-params candidate even when the genome skipped some.
    frozen = bundle.frozen_params or {}
    for edge_name, fparams in frozen.items():
        edge_params = params_by_edge.setdefault(edge_name, {})
        for k, v in fparams.items():
            if k not in edge_params:
                edge_params[k] = v
    # Day 84 (reviewer F1 followup): preserve genome_active_params per edge
    # so the reconstructed candidate carries the search-policy contract.
    active_by_edge = bundle.genome_active_params_by_edge or {}
    # Q-CP-1 Option B: restore per-edge polyline waypoints and mirror_of.
    # None-safe: legacy bundles (serialized before this task) carry None
    # for both fields; decode falls back to the FlexureEdge defaults.
    wpts_by_edge = bundle.edge_waypoints_by_name or {}
    mirror_by_edge = bundle.edge_mirror_of_by_name or {}
    flexures = tuple(
        FlexureEdge(
            name=name, source=source, target=target,
            family=family, params=params_by_edge.get(name, {}),
            genome_active_params=active_by_edge.get(name, None),
            waypoints=wpts_by_edge.get(name, ()),
            mirror_of=mirror_by_edge.get(name, None),
        )
        for name, source, target, family in bundle.flexure_skeleton
    )
    candidate = ArchitectureCandidate(
        family_id=bundle.family_id,
        bodies=bundle.bodies,
        flexures=flexures,
        symmetry=bundle.symmetry,
        global_params=bundle.global_params,
    )
    # Q-CP-1 Option B: clone primary→mirror params after decode.
    candidate = _apply_mirror_copy(candidate)
    return candidate


def _apply_mirror_copy(candidate: ArchitectureCandidate) -> ArchitectureCandidate:
    """Q-CP-1 Option B (2026-05-14): for every edge with mirror_of set,
    copy the named primary edge's active-parameter values onto this
    edge's params dict.

    Runs AFTER the standard decode pass so it sees the primary's
    realized values. No-op for candidates with no mirror edges.
    Idempotent: re-running on an already-copied candidate yields the
    same result.

    Raises ValueError if mirror_of names an edge not in
    candidate.flexures (defensive — guards against typos in factory
    code and stale archive JSON).
    """
    from dataclasses import replace as _dc_replace

    if not any(e.mirror_of is not None for e in candidate.flexures):
        return candidate
    edges_by_name = {e.name: e for e in candidate.flexures}
    new_flexures = []
    for edge in candidate.flexures:
        if edge.mirror_of is None:
            new_flexures.append(edge)
            continue
        primary = edges_by_name.get(edge.mirror_of)
        if primary is None:
            raise ValueError(
                f"edge '{edge.name}' has mirror_of='{edge.mirror_of}' "
                f"but no edge with that name exists in candidate.flexures"
            )
        # Copy each of the primary's active-parameter values onto the mirror.
        active = primary.genome_active_params or ()
        new_params = dict(edge.params)
        for param_name in active:
            new_params[param_name] = primary.params[param_name]
        new_flexures.append(_dc_replace(edge, params=new_params))
    return ArchitectureCandidate(
        family_id=candidate.family_id, bodies=candidate.bodies,
        flexures=tuple(new_flexures), symmetry=candidate.symmetry,
        global_params=candidate.global_params,
    )


def flatten_genome_for_pymoo(bundle: GenomeBundle) -> np.ndarray:
    return np.asarray(bundle.parameter_values, dtype=float)


def unflatten_genome_for_pymoo(
    flat: np.ndarray, family_id: str, parameter_keys: tuple[tuple[str, str], ...]
) -> GenomeBundle:
    # Returns an INCOMPLETE bundle — bodies and flexure_skeleton are empty placeholders.
    # Task 16 keeps the original bundle alongside so the full candidate can be
    # reconstructed. The incomplete bundle is sufficient for roundtrip value checks.
    return GenomeBundle(
        family_id=family_id,
        parameter_keys=parameter_keys,
        parameter_values=tuple(float(v) for v in flat),
        bodies=(),
        flexure_skeleton=(),
        symmetry="x",
        global_params={},
    )


# ---------------------------------------------------------------------------
# Task 16: pymoo NSGA-II loop (per-family)
# ---------------------------------------------------------------------------

from pathlib import Path  # noqa: E402  (after dataclass imports, before pymoo)

from dataclasses import asdict

from pymoo.algorithms.moo.nsga2 import NSGA2
from pymoo.core.problem import Problem
from pymoo.operators.sampling.rnd import FloatRandomSampling
from pymoo.optimize import minimize
from pymoo.termination import get_termination

from flexure_designer_gen3.archive import ArchiveEntry, PareteArchive, Verdict, write_candidate_artifacts  # noqa: E402
from flexure_designer_gen3.compiler import CompilationError, compile_candidate  # noqa: E402
from flexure_designer_gen3.evaluate import evaluate_linear_fea, score_composite_objectives  # noqa: E402
from flexure_designer_gen3.families import (  # noqa: E402
    build_composite_candidate,
    build_primitive_candidate,
    get_canonical_genome_active_params,
)
from flexure_designer_gen3.schemas import FAMILY_SCHEMAS, sample_default_params  # noqa: E402
from flexure_designer_gen3.spec import FlexureProblemSpec  # noqa: E402
from flexure_designer_gen3.triage import TriageVerdict, triage  # noqa: E402

# Day 98 P1-2: derive from the canonical architecture registry so adding a new
# family to COMPOSITE_FAMILIES in architecture.py automatically makes it
# searchable here. Pre-fix this was a hardcoded 6-element set that excluded
# bridge_amplifier and scott_russell; run_search_for_family("bridge_amplifier")
# fell through to the primitive path and raised ValueError.
from flexure_designer_gen3.architecture import COMPOSITE_FAMILIES as _ARCHITECTURE_COMPOSITE_FAMILIES  # noqa: E402

_COMPOSITE_FAMILY_IDS: frozenset[str] = frozenset(_ARCHITECTURE_COMPOSITE_FAMILIES)


class _SeededFloatSampling(FloatRandomSampling):
    """``FloatRandomSampling`` that pins a single genome into slot 0 of the
    initial population.

    The remaining ``n_samples - 1`` slots are drawn from the bounds-aware
    uniform distribution as in the parent class, so this is a strictly
    lowest-disruption seed injection: it does not alter the random
    sampling distribution for the rest of the first generation, and the
    seeded slot is clipped to ``[xl, xu]`` so an out-of-bounds canonical
    seed cannot violate the pymoo problem bounds.

    Used by ``run_search_for_family`` when ``seed_genome`` is provided
    (e.g. via the ``--lever-then-lever-seed-inject`` CLI flag in
    ``scripts/run_gen3_wli_v0.py``). Day 36 seed-injection experiment.
    """

    def __init__(self, seed_genome: np.ndarray):
        super().__init__()
        self._seed_genome = np.asarray(seed_genome, dtype=float)

    def _do(self, problem, n_samples, *args, random_state=None, **kwargs):
        X = super()._do(
            problem, n_samples, *args, random_state=random_state, **kwargs
        )
        if n_samples < 1:
            return X
        # Fail loudly on shape mismatch (Day 36 reviewer Finding 4): a silent
        # fallback to the random-sampling default would invisibly disable
        # seed injection on future seeded experiments.
        if self._seed_genome.shape[0] != X.shape[1]:
            raise ValueError(
                f"_SeededFloatSampling: seed genome length "
                f"{self._seed_genome.shape[0]} does not match problem genome "
                f"length {X.shape[1]}; seed injection cannot proceed silently."
            )
        xl, xu = problem.bounds()
        X[0] = np.clip(self._seed_genome, xl, xu)
        return X


class _MultiSeededFloatSampling(FloatRandomSampling):
    """Validated seeded-refinement sampler (Q41(c)) — production-ready as of
    Day 47 2026-05-09 after cohort + fresh-seed paired-control evidence on
    5 seeds {7, 11, 42, 99, 137} (see
    ``docs/experiments/2026-05-09-gen3-v1-day47-q41c-v04-cohort-refinement.md``).

    Unlike ``_SeededFloatSampling`` (which pins only slot 0 and lets the
    remaining slots sample uniformly), this class fills every slot from the
    seed matrix, making it appropriate for local refinement where the caller
    wants the search to start near a known good region rather than exploring
    the full parameter space in generation 0.

    This sampler injects exact seed candidates from a source archive before
    adding perturbed copies. The exact-seed preservation is by design: it
    guarantees the source basin transfers into the new RNG run, while the
    perturbed copies provide local refinement. Fresh-seed RNG cannot claim
    independent rediscovery — that is not the contract — but it does enrich
    the local population around the preserved seed.

    Algorithm:
    1. Validate seed_matrix.shape[1] == n_var (loud failure, mirrors
       _SeededFloatSampling's Day 36 contract).
    2. Tile seeds + Gaussian-perturbed copies to reach n_samples rows.
       Noise sigma = noise_pct / 100 * (xu - xl) per parameter.
    3. Clip all rows to [xl, xu].
    4. Shuffle so exact seeds are not always at low indices (avoids implicit
       first-generation bias in NSGA-II selection order).
    """

    def __init__(
        self,
        seed_matrix: np.ndarray,
        noise_pct: float = 10.0,
        rng: "np.random.Generator | None" = None,
    ):
        super().__init__()
        self._seed_matrix = np.asarray(seed_matrix, dtype=float)
        if self._seed_matrix.ndim != 2:
            raise ValueError(
                f"_MultiSeededFloatSampling: seed_matrix must be 2-D "
                f"(K, n_var), got shape {self._seed_matrix.shape}"
            )
        self._noise_pct = float(noise_pct)
        self._rng = rng if rng is not None else np.random.default_rng()

    def _do(self, problem, n_samples, *args, random_state=None, **kwargs):
        xl, xu = problem.bounds()
        xl = np.asarray(xl, dtype=float)
        xu = np.asarray(xu, dtype=float)
        n_var = xl.shape[0]
        k_seeds, seed_n_var = self._seed_matrix.shape

        if seed_n_var != n_var:
            raise ValueError(
                f"_MultiSeededFloatSampling: seed_matrix has {seed_n_var} "
                f"variables but problem has {n_var}; seed injection cannot "
                f"proceed silently."
            )

        sigma = self._noise_pct / 100.0 * (xu - xl)

        rows: list[np.ndarray] = []
        # First, include exact seeds (clipped to bounds)
        for i in range(k_seeds):
            rows.append(np.clip(self._seed_matrix[i], xl, xu))

        # Fill remaining slots with ε-perturbed copies, cycling through seeds
        remaining = n_samples - k_seeds
        if remaining > 0:
            for j in range(remaining):
                seed_row = self._seed_matrix[j % k_seeds]
                noise = self._rng.normal(0.0, sigma)
                perturbed = np.clip(seed_row + noise, xl, xu)
                rows.append(perturbed)

        X = np.stack(rows[:n_samples], axis=0)
        # Shuffle to avoid implicit selection-order bias from row position
        perm = self._rng.permutation(n_samples)
        return X[perm]


class _FamilyProblem(Problem):
    """pymoo Problem wrapper: evaluates a population of genomes for one family."""

    def __init__(self, spec: FlexureProblemSpec, family_id: str, base_bundle: GenomeBundle, run_dir: Path | None = None, use_finite_stroke_in_loop: bool = False, use_finite_stroke_stress_in_loop: bool = False, target_yield_mpa: float = 1200.0, stress_gate_ratio_floor: float = 50.0, stress_gate_penalty: float = 100.0, stress_gate_target_ratio: float = 100.0, stress_gate_target_shape_weight: float = 0.0):
        self.spec = spec
        self.family_id = family_id
        self.base_bundle = base_bundle
        self.run_dir = run_dir or Path(tempfile.gettempdir()) / "gen3_run"
        self.use_finite_stroke_in_loop = use_finite_stroke_in_loop
        self.use_finite_stroke_stress_in_loop = use_finite_stroke_stress_in_loop
        self.target_yield_mpa = target_yield_mpa
        self.stress_gate_ratio_floor = stress_gate_ratio_floor
        self.stress_gate_penalty = stress_gate_penalty
        self.stress_gate_target_ratio = stress_gate_target_ratio
        self.stress_gate_target_shape_weight = stress_gate_target_shape_weight
        lo: list[float] = []
        hi: list[float] = []
        for edge_name, param_name in base_bundle.parameter_keys:
            # Find the edge's primitive family from the skeleton
            edge_family = next(
                skel_family
                for skel_name, _src, _tgt, skel_family in base_bundle.flexure_skeleton
                if skel_name == edge_name
            )
            rng = FAMILY_SCHEMAS[edge_family][param_name]
            lo.append(rng.lo)
            hi.append(rng.hi)
        super().__init__(
            n_var=len(base_bundle.parameter_values),
            n_obj=3,
            xl=np.asarray(lo, dtype=float),
            xu=np.asarray(hi, dtype=float),
        )
        self.evaluations: list[ArchiveEntry] = []

    def _evaluate(self, X, out, *args, **kwargs):
        F = np.zeros((X.shape[0], 3))
        for i in range(X.shape[0]):
            bundle = GenomeBundle(
                family_id=self.base_bundle.family_id,
                parameter_keys=self.base_bundle.parameter_keys,
                parameter_values=tuple(float(v) for v in X[i]),
                bodies=self.base_bundle.bodies,
                flexure_skeleton=self.base_bundle.flexure_skeleton,
                symmetry=self.base_bundle.symmetry,
                global_params=self.base_bundle.global_params,
                frozen_params=self.base_bundle.frozen_params,
                # Day 85 (Day 84 reviewer F1): copy the search-policy map
                # alongside frozen_params so decode_genome can reconstruct
                # FlexureEdges with their genome_active_params intact and
                # the persisted architecture.json carries a non-null policy
                # on every edge. Without this, evaluated/persisted candidates
                # silently re-enable mutation of frozen rigid couplers on
                # the next reload.
                genome_active_params_by_edge=self.base_bundle.genome_active_params_by_edge,
                # Q-CP-1 Option B (2026-05-14): copy the per-edge polyline
                # + mirror metadata maps through so decode_genome
                # reconstructs FlexureEdges with their waypoints/mirror_of
                # intact and the persisted architecture.json carries
                # non-empty values on every Option B edge. Same drift-
                # prevention pattern as Day 85 F1 for
                # genome_active_params_by_edge.
                edge_waypoints_by_name=self.base_bundle.edge_waypoints_by_name,
                edge_mirror_of_by_name=self.base_bundle.edge_mirror_of_by_name,
            )
            eval_idx = len(self.evaluations)
            candidate_id = f"{self.family_id}_cand_{eval_idx:04d}"
            try:
                candidate = decode_genome(bundle)
                compiled = compile_candidate(self.spec, candidate)
            except (CompilationError, ValueError) as exc:
                F[i] = [1e9, 1e9, 1e9]
                self.evaluations.append(
                    ArchiveEntry(
                        candidate_id=candidate_id,
                        family_id=self.family_id,
                        verdict=Verdict.REJECTED_GEOMETRY,
                        composite_objectives={
                            "kinematic_quality": 1e9,
                            "structural_risk": 1e9,
                            "cost_compactness": 1e9,
                        },
                        raw_metrics={},
                        reason=str(exc),
                    )
                )
                continue
            tri = triage(self.spec, compiled)
            if tri.verdict == TriageVerdict.REJECT:
                F[i] = [1e9, 1e9, 1e9]
                self.evaluations.append(
                    ArchiveEntry(
                        candidate_id=candidate_id,
                        family_id=self.family_id,
                        verdict=Verdict.REJECTED_TRIAGE,
                        composite_objectives={
                            "kinematic_quality": 1e9,
                            "structural_risk": 1e9,
                            "cost_compactness": 1e9,
                        },
                        raw_metrics=dict(tri.metrics),
                        reason=tri.reason,
                    )
                )
                continue
            try:
                eval_result = evaluate_linear_fea(compiled, density_fill=0.4)

                # Track A: optional finite-stroke surrogate for top-level transform
                surrogate_payload = None
                surrogate_score_dict = None
                if self.use_finite_stroke_in_loop:
                    from flexure_designer_gen3.finite_stroke_surrogate import (
                        run_finite_stroke_surrogate,
                    )
                    surrogate_payload = run_finite_stroke_surrogate(self.spec, compiled)
                    surrogate_score_dict = surrogate_payload.to_score_dict(
                        self.spec.motion_transforms
                    )

                # Track B v0: optional finite-stroke stress scorer for structural_risk.
                # NOTE: when both Track A and Track B flags are ON, the H3/H4 solve
                # runs twice (once per scorer). This is a known wall-time inefficiency.
                # The shared-payload optimization is deferred per spec §6.4 reviewer F4.
                stress_scorer_payload = None
                stress_scorer_score_dict = None
                if self.use_finite_stroke_stress_in_loop:
                    from flexure_designer_gen3.finite_stroke_stress_scorer import (
                        run_finite_stroke_stress_scorer,
                    )
                    stress_scorer_payload = run_finite_stroke_stress_scorer(
                        self.spec, compiled,
                        target_yield_mpa=self.target_yield_mpa,
                    )
                    stress_scorer_score_dict = stress_scorer_payload.to_score_dict(
                        self.target_yield_mpa
                    )

                # Merge Track A and Track B score dicts into combined nonlinear dict
                # for score_composite_objectives.
                merged_nonlinear: dict | None = None
                if surrogate_score_dict is not None or stress_scorer_score_dict is not None:
                    merged_nonlinear = {}
                    if surrogate_score_dict is not None:
                        merged_nonlinear.update(surrogate_score_dict)
                    if stress_scorer_score_dict is not None:
                        merged_nonlinear.update(stress_scorer_score_dict)

                # Q46 α v0.1 / v0.2: add gate parameters to nonlinear dict for stress
                # objective gating. Only used if finite_stroke_stress_in_loop is ON.
                if self.use_finite_stroke_stress_in_loop and merged_nonlinear is None:
                    merged_nonlinear = {}
                if merged_nonlinear is not None and self.use_finite_stroke_stress_in_loop:
                    merged_nonlinear["stress_gate_ratio_floor"] = self.stress_gate_ratio_floor
                    merged_nonlinear["stress_gate_penalty"] = self.stress_gate_penalty
                    # Q46 α v0.2: target-shape bonus parameters (default 0.0 weight →
                    # v0.1 behaviour byte-identical when neither flag is passed).
                    merged_nonlinear["stress_gate_target_ratio"] = self.stress_gate_target_ratio
                    merged_nonlinear["stress_gate_target_shape_weight"] = self.stress_gate_target_shape_weight

                scores = score_composite_objectives(
                    self.spec, compiled, eval_result,
                    nonlinear=merged_nonlinear,
                )
                F[i] = [
                    scores["kinematic_quality"],
                    scores["structural_risk"],
                    scores["cost_compactness"],
                ]
                # Build architecture payload for persistence.
                # 2026-05-07 follow-up reviewer packet (Finding 1, P1):
                # use ``compiled.candidate`` (post lever-aware regeneration)
                # rather than the local ``candidate`` (pre-regeneration).
                # The compiler may have rebuilt body region_hints to match
                # mutated lever arms; persisting the pre-regeneration
                # genome would save a stale geometry that contradicts the
                # compiler_metadata block. The raw genome is still
                # available in-memory via ``candidate`` if any caller
                # specifically needs the pre-regenerated form.
                persisted = compiled.candidate
                arch_payload = {
                    "family_id": persisted.family_id,
                    "bodies": [asdict(b) for b in persisted.bodies],
                    "flexures": [asdict(f) for f in persisted.flexures],
                    "symmetry": persisted.symmetry,
                    "global_params": dict(persisted.global_params),
                    "compiler_metadata": dict(compiled.metadata),
                }
                # Write candidate artifacts to disk
                write_candidate_artifacts(
                    self.run_dir,
                    candidate_id,
                    architecture_payload=arch_payload,
                )
                raw_metrics = dict(eval_result.metrics)
                if surrogate_payload is not None:
                    raw_metrics["surrogate_reached"] = surrogate_payload.reached
                    raw_metrics["surrogate_converged"] = surrogate_payload.converged
                    raw_metrics["surrogate_finite_transform_ratio"] = surrogate_payload.finite_transform_ratio
                    raw_metrics["surrogate_finite_transform_signed_ratio"] = surrogate_payload.finite_transform_signed_ratio
                    raw_metrics["surrogate_finite_transform_sign_ok"] = surrogate_payload.finite_transform_sign_ok
                    raw_metrics["surrogate_n_steps_used"] = surrogate_payload.n_steps_used
                    raw_metrics["surrogate_max_abs_element_rotation_rad"] = surrogate_payload.max_abs_element_rotation_rad
                    raw_metrics["surrogate_max_abs_element_rotation_element_id"] = surrogate_payload.max_abs_element_rotation_element_id
                    raw_metrics["surrogate_max_abs_element_rotation_step"] = surrogate_payload.max_abs_element_rotation_step
                    raw_metrics["surrogate_max_abs_unwrapped_chord_rotation_rad"] = surrogate_payload.max_abs_unwrapped_chord_rotation_rad
                    raw_metrics["surrogate_max_abs_unwrapped_chord_rotation_element_id"] = surrogate_payload.max_abs_unwrapped_chord_rotation_element_id
                    raw_metrics["surrogate_max_abs_unwrapped_chord_rotation_step"] = surrogate_payload.max_abs_unwrapped_chord_rotation_step
                    raw_metrics["surrogate_max_abs_unwrapped_theta_bar_rad"] = surrogate_payload.max_abs_unwrapped_theta_bar_rad
                    raw_metrics["surrogate_max_abs_unwrapped_theta_bar_element_id"] = surrogate_payload.max_abs_unwrapped_theta_bar_element_id
                    raw_metrics["surrogate_max_abs_unwrapped_theta_bar_step"] = surrogate_payload.max_abs_unwrapped_theta_bar_step
                    raw_metrics["surrogate_q35_unwrapped_warn"] = surrogate_payload.q35_unwrapped_warn
                    raw_metrics["surrogate_arc_error_to_stroke_ratio"] = surrogate_payload.arc_error_to_stroke_ratio
                    raw_metrics["surrogate_stress_proxy_mpa"] = surrogate_payload.stress_proxy_mpa
                    raw_metrics["surrogate_bending_stress_proxy_in_plane_mpa"] = surrogate_payload.bending_stress_proxy_in_plane_mpa
                    raw_metrics["surrogate_failure_reason"] = surrogate_payload.failure_reason
                    raw_metrics["surrogate_wall_time_s"] = surrogate_payload.wall_time_s
                # Track B v0 stress scorer fields (present when flag ON, absent when OFF)
                if stress_scorer_payload is not None:
                    raw_metrics["stress_scorer_reached"] = stress_scorer_payload.reached
                    raw_metrics["stress_scorer_converged"] = stress_scorer_payload.converged
                    raw_metrics["stress_scorer_p99_bending_stress_proxy_mpa"] = stress_scorer_payload.p99_bending_stress_proxy_mpa
                    raw_metrics["stress_scorer_p95_bending_stress_proxy_mpa"] = stress_scorer_payload.p95_bending_stress_proxy_mpa
                    raw_metrics["stress_scorer_max_bending_stress_proxy_mpa"] = stress_scorer_payload.max_bending_stress_proxy_mpa
                    raw_metrics["stress_scorer_vol_frac_above_target"] = stress_scorer_payload.vol_frac_above_target
                    raw_metrics["stress_scorer_failure_reason"] = stress_scorer_payload.failure_reason
                    raw_metrics["stress_scorer_wall_time_s"] = stress_scorer_payload.wall_time_s
                    raw_metrics["target_yield_mpa"] = self.target_yield_mpa
                    # Q46 α v0.1 gating diagnostics
                    # Day 69 reviewer F1 (P2): use the spec-derived
                    # ``self.stress_gate_ratio_floor`` (which the
                    # composite-objective gate already uses) instead of
                    # the WLI-baked ``RATIO_FLOOR_DEFAULT`` constant.
                    # Pre-Day-69 the raw metric and the composite metric
                    # disagreed for any non-WLI template (e.g.
                    # parallel_guide_v0 with floor=0.5): composite said
                    # "gate passed" while raw said "fail at 50.0 floor".
                    # Persist the floor used so downstream audit scripts
                    # can read it directly off the archive.
                    raw_metrics["stress_scorer_signed_ratio"] = stress_scorer_payload.finite_transform_signed_ratio
                    raw_metrics["stress_scorer_gate_floor_used"] = self.stress_gate_ratio_floor
                    _sr = stress_scorer_payload.finite_transform_signed_ratio
                    _so = stress_scorer_payload.finite_transform_sign_ok
                    # Day 70 reviewer F1 (P2): raw gate now matches the
                    # composite gate's non-convergence semantic. Pre-Day-70
                    # the raw gate stored ``None`` when the scorer didn't
                    # converge while the composite stored ``False`` (and
                    # applied the hard penalty); the mismatch broke any
                    # audit script comparing raw vs composite booleans.
                    # Convergence + sign_ok + ratio details remain in
                    # ``stress_scorer_converged`` /
                    # ``stress_scorer_sign_ok`` / ``stress_scorer_failure_reason``
                    # for provenance.
                    raw_metrics["stress_scorer_gate_passed"] = bool(
                        stress_scorer_payload.converged
                        and _so is True
                        and _sr is not None
                        and abs(_sr) >= self.stress_gate_ratio_floor
                    )
                self.evaluations.append(
                    ArchiveEntry(
                        candidate_id=candidate_id,
                        family_id=self.family_id,
                        verdict=Verdict.LINEAR_EVALUATED,
                        composite_objectives=scores,
                        raw_metrics=raw_metrics,
                        reason="linear FEA evaluated; not yet architecture-thresholded",
                        candidate_dir=f"candidates/{candidate_id}",
                    )
                )
            except Exception as exc:
                F[i] = [1e9, 1e9, 1e9]
                self.evaluations.append(
                    ArchiveEntry(
                        candidate_id=candidate_id,
                        family_id=self.family_id,
                        verdict=Verdict.LINEAR_FAIL,
                        composite_objectives={
                            "kinematic_quality": 1e9,
                            "structural_risk": 1e9,
                            "cost_compactness": 1e9,
                        },
                        raw_metrics={},
                        reason=str(exc),
                    )
                )
        out["F"] = F


def run_search_for_family(
    spec: FlexureProblemSpec,
    family_id: str,
    pop_size: int = 16,
    n_gen: int = 8,
    seed: int = 42,
    run_dir: Path | None = None,
    seed_genome: np.ndarray | None = None,
    use_finite_stroke_in_loop: bool = False,
    seeded_initial_population: "np.ndarray | None" = None,
    use_finite_stroke_stress_in_loop: bool = False,
    target_yield_mpa: float = 1200.0,
    stress_gate_ratio_floor: float = 50.0,
    stress_gate_penalty: float = 100.0,
    stress_gate_target_ratio: float = 100.0,
    stress_gate_target_shape_weight: float = 0.0,
    seeded_refinement_noise_pct: "float | None" = None,
    gen_callback: "object | None" = None,
) -> PareteArchive:
    """Run NSGA-II for a single family, return a PareteArchive of all evaluations.

    Composites use build_composite_candidate; primitives use
    build_primitive_candidate with default params.

    Parameters
    ----------
    seed_genome
        Optional flat parameter vector matching the family's
        ``base_bundle.parameter_values`` shape. When provided, slot 0 of
        the initial NSGA-II population is replaced with this genome
        (clipped to the schema-derived ``[xl, xu]`` bounds); the
        remaining ``pop_size - 1`` slots are sampled uniformly per
        ``FloatRandomSampling``. Day 36 seed-injection experiment hook.
    use_finite_stroke_in_loop
        When True, fire the nonlinear finite-stroke surrogate for every
        LINEAR_EVALUATED candidate and persist surrogate_* fields into
        raw_metrics. Default False preserves byte-identical behaviour to
        the pre-Track-A search loop.
    seeded_initial_population
        Q41(c) seeded local refinement (validated 2026-05-09 Day 46-48).
        Optional 2-D array of shape (K, n_var) where K is the number of
        exact seed rows (one per loaded candidate).  When provided,
        ``_MultiSeededFloatSampling`` fills the initial population with
        K exact seeds + ε-perturbed copies up to ``pop_size``.
        Takes priority over ``seed_genome`` when both are supplied.
        Use ``--seeded-local-refinement-from`` or ``--use-canonical-seed-pool``
        in the CLI driver to populate this.
    seeded_refinement_noise_pct
        Q41(c) Day 49 noise-plumbing fix (F1/P1).
        Gaussian noise sigma expressed as % of each parameter's [xl, xu]
        range, forwarded to ``_MultiSeededFloatSampling``.  When None,
        the sampler's constructor default (10 %) is used — preserves
        byte-identical behaviour for callers that don't use seeded
        refinement.
    use_finite_stroke_stress_in_loop
        When True, fire the Track B v0 finite-stroke stress scorer for every
        LINEAR_EVALUATED candidate and override structural_risk with the
        p99-based stress ratio. Default False (default-off per Q4=B spec §6.5;
        flip awaits paired-control evidence). Persists stress_scorer_* fields
        into raw_metrics.
    target_yield_mpa
        Yield threshold (MPa) used by the stress scorer. Default 1200.0
        (spring steel / 17-7 PH per Track B v0 spec §2). Persisted in
        raw_metrics as ``target_yield_mpa`` for provenance.
    stress_gate_ratio_floor
        Q46 α v0.1: kinematic ratio floor for the stress objective gate.
        Default 50.0. Forwarded to the stress scorer's gate logic.
    stress_gate_penalty
        Q46 α v0.1: penalty applied to below-gate candidates. Default 100.0.
        Forwarded to the stress scorer's gate logic.
    stress_gate_target_ratio
        Q46 α v0.2: ideal signed_ratio target for the target-shape bonus.
        Default 100.0 (WLI v0 100:1 reduction target). Within the gate,
        smaller |signed_ratio - target_ratio| / target_ratio decreases
        the shape penalty so near-target candidates are preferred.
    stress_gate_target_shape_weight
        Q46 α v0.2: weight of the target-shape penalty term. Default 0.0 →
        byte-identical to v0.1 behaviour (no shape preference).
    """
    if family_id in _COMPOSITE_FAMILY_IDS:
        seed_candidate = build_composite_candidate(family_id, spec=spec)
    else:
        seed_candidate = build_primitive_candidate(family_id, sample_default_params(family_id))
    base_bundle = encode_genome(seed_candidate)
    problem = _FamilyProblem(
        spec, family_id, base_bundle,
        run_dir=run_dir,
        use_finite_stroke_in_loop=use_finite_stroke_in_loop,
        use_finite_stroke_stress_in_loop=use_finite_stroke_stress_in_loop,
        target_yield_mpa=target_yield_mpa,
        stress_gate_ratio_floor=stress_gate_ratio_floor,
        stress_gate_penalty=stress_gate_penalty,
        stress_gate_target_ratio=stress_gate_target_ratio,
        stress_gate_target_shape_weight=stress_gate_target_shape_weight,
    )
    if seeded_initial_population is not None:
        # Q41(c) Day 49 noise-plumbing fix: pass user-specified noise through.
        # When seeded_refinement_noise_pct is None, fall back to sampler default.
        _sampler_kwargs: dict = {}
        if seeded_refinement_noise_pct is not None:
            _sampler_kwargs["noise_pct"] = seeded_refinement_noise_pct
        sampling = _MultiSeededFloatSampling(seeded_initial_population, **_sampler_kwargs)
        algorithm = NSGA2(
            pop_size=pop_size,
            eliminate_duplicates=True,
            sampling=sampling,
        )
    elif seed_genome is not None:
        sampling = _SeededFloatSampling(seed_genome)
        algorithm = NSGA2(
            pop_size=pop_size,
            eliminate_duplicates=True,
            sampling=sampling,
        )
    else:
        algorithm = NSGA2(pop_size=pop_size, eliminate_duplicates=True)
    _minimize_kwargs: dict = {"seed": seed, "verbose": False}
    if gen_callback is not None:
        _minimize_kwargs["callback"] = gen_callback
    minimize(
        problem,
        algorithm,
        get_termination("n_gen", n_gen),
        **_minimize_kwargs,
    )
    return PareteArchive(
        run_dir=run_dir or Path(tempfile.gettempdir()) / "gen3_run",
        entries=problem.evaluations,
    )


def run_search_multi_family(
    spec: FlexureProblemSpec,
    family_ids: tuple[str, ...],
    pop_size: int = 16,
    n_gen: int = 8,
    seed: int = 42,
    run_dir: Path | None = None,
    seed_genomes: dict[str, np.ndarray] | None = None,
    use_finite_stroke_in_loop: bool = False,
    seeded_initial_populations: "dict[str, np.ndarray] | None" = None,
    use_finite_stroke_stress_in_loop: bool = False,
    target_yield_mpa: float = 1200.0,
    stress_gate_ratio_floor: float = 50.0,
    stress_gate_penalty: float = 100.0,
    stress_gate_target_ratio: float = 100.0,
    stress_gate_target_shape_weight: float = 0.0,
    seeded_refinement_noise_pct: "float | None" = None,
    gen_callback: "object | None" = None,
) -> PareteArchive:
    """Run NSGA-II per family, merge archives.

    Composite families with reduction targets like 100:1 must be in the
    list when spec.motion_transforms[0].ratio_input_to_output > ~10.

    Candidate IDs are already family-prefixed in _FamilyProblem._evaluate,
    so no rename loop is needed.

    Parameters
    ----------
    seed_genomes
        Optional mapping of ``family_id`` -> flat parameter vector. When
        a family's id is present, slot 0 of that family's initial
        population is replaced with the seed genome (Day 36
        seed-injection experiment hook). Families not present run with
        default uniform sampling.
    use_finite_stroke_in_loop
        When True, fire the nonlinear finite-stroke surrogate for every
        LINEAR_EVALUATED candidate in each family search and persist
        surrogate_* fields into raw_metrics. Forwarded to each
        run_search_for_family call. Default False.
    seeded_initial_populations
        Q41(c) skeleton, not yet validated for production.
        Optional mapping of ``family_id`` -> 2-D seed matrix (K, n_var).
        When a family has a matrix here, ``_MultiSeededFloatSampling``
        fills its initial population with K exact seeds + ε-perturbed
        copies. Takes priority over ``seed_genomes`` for any family
        present in both dicts. Families absent from both dicts use
        default uniform sampling.
    use_finite_stroke_stress_in_loop
        When True, fire the Track B v0 finite-stroke stress scorer for every
        LINEAR_EVALUATED candidate and override structural_risk with the
        p99-based stress ratio. Forwarded to each run_search_for_family call.
        Default False.
    target_yield_mpa
        Yield threshold forwarded to the stress scorer. Default 1200.0.
    stress_gate_ratio_floor
        Q46 α v0.1: kinematic ratio floor for the stress objective gate.
        Default 50.0. Forwarded to each run_search_for_family call.
    stress_gate_penalty
        Q46 α v0.1: penalty applied to below-gate candidates. Default 100.0.
        Forwarded to each run_search_for_family call.
    stress_gate_target_ratio
        Q46 α v0.2: ideal signed_ratio target for the target-shape bonus.
        Default 100.0. Forwarded to each run_search_for_family call.
    stress_gate_target_shape_weight
        Q46 α v0.2: weight of the target-shape penalty term. Default 0.0 →
        v0.1 behaviour. Forwarded to each run_search_for_family call.
    seeded_refinement_noise_pct
        Q41(c) Day 49 noise-plumbing fix (F1/P1). Forwarded to each
        run_search_for_family call. See that function's docstring for
        semantics. When None, sampler default (10 %) is used.
    """
    all_entries: list[ArchiveEntry] = []
    seed_genomes = seed_genomes or {}
    seeded_initial_populations = seeded_initial_populations or {}
    for fam in family_ids:
        sub = run_search_for_family(
            spec=spec, family_id=fam, pop_size=pop_size,
            n_gen=n_gen, seed=seed, run_dir=run_dir,
            seed_genome=seed_genomes.get(fam),
            use_finite_stroke_in_loop=use_finite_stroke_in_loop,
            seeded_initial_population=seeded_initial_populations.get(fam),
            use_finite_stroke_stress_in_loop=use_finite_stroke_stress_in_loop,
            target_yield_mpa=target_yield_mpa,
            stress_gate_ratio_floor=stress_gate_ratio_floor,
            stress_gate_penalty=stress_gate_penalty,
            stress_gate_target_ratio=stress_gate_target_ratio,
            stress_gate_target_shape_weight=stress_gate_target_shape_weight,
            seeded_refinement_noise_pct=seeded_refinement_noise_pct,
            gen_callback=gen_callback,
        )
        all_entries.extend(sub.entries)
    return PareteArchive(
        run_dir=run_dir or Path(tempfile.gettempdir()) / "gen3_run", entries=all_entries
    )


# ---------------------------------------------------------------------------
# Post-search polish (v1 priority #4)
# ---------------------------------------------------------------------------

import json as _json  # noqa: E402  (late import to avoid polluting module-level namespace)


def _pareto_front(entries: list[ArchiveEntry]) -> list[ArchiveEntry]:
    """Return non-dominated subset, minimising on (kinematic_quality, structural_risk, cost_compactness).

    P dominates Q if P[i] <= Q[i] for all i AND P[i] < Q[i] for at least one i.
    Entries without composite_objectives are skipped.
    """
    eligible = [
        e for e in entries
        if e.composite_objectives
        and "kinematic_quality" in e.composite_objectives
    ]
    if not eligible:
        return []

    def obj_vec(e: ArchiveEntry) -> tuple[float, float, float]:
        co = e.composite_objectives
        return (
            co["kinematic_quality"],
            co["structural_risk"],
            co["cost_compactness"],
        )

    non_dominated: list[ArchiveEntry] = []
    for candidate in eligible:
        pv = obj_vec(candidate)
        dominated = False
        for other in eligible:
            if other is candidate:
                continue
            ov = obj_vec(other)
            # other dominates candidate if other <= candidate on all and < on at least one
            if all(ov[i] <= pv[i] for i in range(3)) and any(ov[i] < pv[i] for i in range(3)):
                dominated = True
                break
        if not dominated:
            non_dominated.append(candidate)
    return non_dominated


# Polish acceptance rule (v1 #22, Option 3 from Q33).
# More contract-aware than scalar AND but NOT strictly more conservative:
# can accept cases AND would reject when one composite worsens within tolerance
# while another improves. Transform_violation is a protected guard, not a
# Pareto trade-off (WLI 100:1 reduction is the core mechanism contract).
_OBJECTIVE_KEYS: tuple[str, ...] = (
    "kinematic_quality",
    "structural_risk",
    "cost_compactness",
)
# Default acceptance thresholds (WLI project-era magic numbers, now caller-overridable)
_REL_EPS_DEFAULT: float = 0.01
_ABS_EPS_DEFAULT: dict[str, float] = {
    "kinematic_quality": 1e-4,
    "structural_risk": 1e-4,
    "cost_compactness": 1e-4,
}
_SCALE_FLOORS_DEFAULT: dict[str, float] = {
    "kinematic_quality": 1.0,
    "structural_risk": 0.1,
    "cost_compactness": 0.1,
}
_TRANSFORM_EPS: float = 1e-6


def _composite_eps(
    obj_key: str,
    pre_value: float,
    rel_eps: float = _REL_EPS_DEFAULT,
    abs_eps: dict[str, float] | None = None,
    scale_floors: dict[str, float] | None = None,
) -> float:
    if abs_eps is None:
        abs_eps = _ABS_EPS_DEFAULT
    if scale_floors is None:
        scale_floors = _SCALE_FLOORS_DEFAULT
    return max(
        abs_eps[obj_key],
        rel_eps * max(abs(pre_value), scale_floors[obj_key]),
    )


def _acceptance_decision(
    pre_objectives: dict[str, float],
    post_objectives: dict[str, float],
    pre_transform_violation: float,
    post_transform_violation: float,
    rel_eps: float = _REL_EPS_DEFAULT,
    abs_eps: dict[str, float] | None = None,
    scale_floors: dict[str, float] | None = None,
) -> tuple[bool, str, dict]:
    """Decide whether to replace an archive entry with the polished result.

    Returns (accept, reason, diagnostics). Diagnostics fields:
      - polish_accept_improved_objectives: list of obj_key strings that improved beyond eps
      - polish_accept_worsened_objectives: list of obj_key strings that worsened beyond eps
      - polish_accept_eps_<obj>: the computed eps for each composite
      - polish_accept_pre_<obj> / polish_accept_post_<obj>: raw pre/post values
      - polish_accept_pre_transform_violation / polish_accept_post_transform_violation
    """
    if abs_eps is None:
        abs_eps = _ABS_EPS_DEFAULT
    if scale_floors is None:
        scale_floors = _SCALE_FLOORS_DEFAULT

    diag: dict = {}
    for obj in _OBJECTIVE_KEYS:
        pre = pre_objectives.get(obj, 0.0)
        post = post_objectives.get(obj, 0.0)
        diag[f"polish_accept_pre_{obj}"] = pre
        diag[f"polish_accept_post_{obj}"] = post
        diag[f"polish_accept_eps_{obj}"] = _composite_eps(obj, pre, rel_eps, abs_eps, scale_floors)
    diag["polish_accept_pre_transform_violation"] = pre_transform_violation
    diag["polish_accept_post_transform_violation"] = post_transform_violation
    diag["polish_accept_transform_eps"] = _TRANSFORM_EPS

    transform_ok = post_transform_violation <= pre_transform_violation + _TRANSFORM_EPS
    if not transform_ok:
        diag["polish_accept_improved_objectives"] = []
        diag["polish_accept_worsened_objectives"] = []
        reason = (
            f"transform_violation worsened from {pre_transform_violation:.4f} "
            f"to {post_transform_violation:.4f} (eps={_TRANSFORM_EPS:.0e})"
        )
        return False, reason, diag

    improved: list[str] = []
    worsened: list[str] = []
    for obj in _OBJECTIVE_KEYS:
        pre = pre_objectives.get(obj, 0.0)
        post = post_objectives.get(obj, 0.0)
        eps = _composite_eps(obj, pre, rel_eps, abs_eps, scale_floors)
        if post < pre - eps:
            improved.append(obj)
        if post > pre + eps:
            worsened.append(obj)
    diag["polish_accept_improved_objectives"] = improved
    diag["polish_accept_worsened_objectives"] = worsened

    if worsened:
        reason = (
            "composite(s) worsened beyond tolerance: "
            + ", ".join(
                f"{o} pre={pre_objectives.get(o, 0.0):.4f} "
                f"post={post_objectives.get(o, 0.0):.4f} "
                f"eps={_composite_eps(o, pre_objectives.get(o, 0.0)):.4f}"
                for o in worsened
            )
        )
        return False, reason, diag

    if not improved:
        reason = "Pareto-equal polish (no composite improved beyond eps)"
        return False, reason, diag

    reason = (
        "Pareto-progress accepted: improved="
        + ",".join(improved)
        + (f"; within-eps on {','.join(set(_OBJECTIVE_KEYS) - set(improved))}" if set(_OBJECTIVE_KEYS) - set(improved) else "")
    )
    return True, reason, diag


def _load_architecture_candidate(arch_json_path: Path) -> "ArchitectureCandidate":
    """Reconstruct an ArchitectureCandidate from a persisted architecture.json.

    Inverse of the asdict + json.dumps serialisation in _evaluate.
    Handles nested RigidBodyNode (with optional region_hint) and FlexureEdge.
    """
    from flexure_designer_gen3.spec import Region

    payload = _json.loads(arch_json_path.read_text())

    # Reconstruct bodies
    bodies_raw = payload["bodies"]
    bodies: list[RigidBodyNode] = []
    for b in bodies_raw:
        rh = b.get("region_hint")
        region_hint = Region(**rh) if rh is not None else None
        bodies.append(
            RigidBodyNode(
                name=b["name"],
                role=b["role"],
                region_hint=region_hint,
            )
        )

    # Reconstruct flexures
    flexures_raw = payload["flexures"]
    flexures: list[FlexureEdge] = []
    for f in flexures_raw:
        # Day 84 (reviewer F1 followup): read genome_active_params from
        # the artifact if present, default None for backward compat with
        # pre-Day-83 archives. Convert list -> tuple to match the dataclass
        # contract (Mapping/sequence types in JSON come back as list).
        gap_raw = f.get("genome_active_params", None)
        if gap_raw is None:
            # Day 98 retroactive review P1-C: pre-fix archives lack
            # genome_active_params on parallel_blade flexures (written as null).
            # Re-apply the factory's canonical policy here so reloaded seeds
            # carry the same lock as freshly-spawned candidates.
            gap = get_canonical_genome_active_params(payload["family_id"], f["name"])
        else:
            gap = tuple(gap_raw)
        # Q-CP-1 Option B (2026-05-14): read waypoints and mirror_of from
        # the artifact if present; default to the FlexureEdge field defaults
        # for backward compat with archives written before this task.
        wpts_raw = f.get("waypoints", [])
        waypoints = tuple(tuple(pt) for pt in wpts_raw) if wpts_raw else ()
        mirror_of = f.get("mirror_of", None)
        flexures.append(
            FlexureEdge(
                name=f["name"],
                source=f["source"],
                target=f["target"],
                family=f["family"],
                params=dict(f.get("params", {})),
                genome_active_params=gap,
                waypoints=waypoints,
                mirror_of=mirror_of,
            )
        )

    candidate = ArchitectureCandidate(
        family_id=payload["family_id"],
        bodies=tuple(bodies),
        flexures=tuple(flexures),
        symmetry=payload.get("symmetry", "x"),
        global_params=dict(payload.get("global_params", {})),
    )
    # Q-CP-1 Option B (2026-05-14): for legacy archives written before
    # FlexureEdge.mirror_of existed, stamp the mirror relation from the
    # canonical policy so the subsequent _apply_mirror_copy can clone
    # primary → mirror params instead of silently no-op'ing.
    from dataclasses import replace as _dc_replace
    from flexure_designer_gen3.families import get_canonical_mirror_pairs

    mirror_pairs = get_canonical_mirror_pairs(candidate.family_id)
    if mirror_pairs:
        edges_by_name = {e.name: e for e in candidate.flexures}
        stamped = []
        for edge in candidate.flexures:
            new_mirror = edge.mirror_of
            for primary_name, mirror_name in mirror_pairs:
                if (edge.name == mirror_name
                        and edge.mirror_of is None
                        and primary_name in edges_by_name):
                    new_mirror = primary_name
                    break
            if new_mirror == edge.mirror_of:
                stamped.append(edge)
            else:
                stamped.append(_dc_replace(edge, mirror_of=new_mirror))
        candidate = ArchitectureCandidate(
            family_id=candidate.family_id,
            bodies=candidate.bodies,
            flexures=tuple(stamped),
            symmetry=candidate.symmetry,
            global_params=candidate.global_params,
        )
    # Q-CP-1 Option B: clone primary→mirror params after deserialization.
    candidate = _apply_mirror_copy(candidate)
    return candidate


def polish_top_n(
    archive: PareteArchive,
    spec: FlexureProblemSpec,
    n: int = 5,
    n_iters_per_stage: int = 20,
    max_stage: int = 3,
    seed: int = 42,
    rel_eps: float = _REL_EPS_DEFAULT,
    abs_eps: dict[str, float] | None = None,
    scale_floors: dict[str, float] | None = None,
    kinematic_quality_pass_threshold: float = 1.0,
) -> PareteArchive:
    """Polish the top-N Pareto-front candidates and update the archive in place.

    Pre-conditions: archive entries have non-empty candidate_dir (v1 #6 persistence).

    Steps per top-N candidate:
    1. Reconstruct ArchitectureCandidate from archive_dir/architecture.json
    2. Compile it
    3. Run polish_candidate
    4. Re-score with polished metrics
    5. Update entry in place: composite_objectives, raw_metrics (with polished_* keys),
       verdict (LINEAR_EVALUATED -> POLISH_FAIL or ARCHITECTURAL_PASS)

    Parameters for polish acceptance tuning (caller-overridable; defaults are WLI v0 magic numbers):
      - rel_eps: relative tolerance for objective improvement (default 0.01 = 1%)
      - abs_eps: dict of absolute tolerances per objective; None -> default WLI values
      - scale_floors: dict of scale-floor values per objective; None -> default WLI values
      - kinematic_quality_pass_threshold: kq value below which polish upgrades to ARCHITECTURAL_PASS
        (default 1.0, the historical WLI v0 cutoff; lower = stricter)

    Threshold for verdict upgrade:
        polished_kinematic_quality < kinematic_quality_pass_threshold -> ARCHITECTURAL_PASS
        polished_kinematic_quality >= kinematic_quality_pass_threshold -> POLISH_FAIL

    Empty front (all failed) emits zero polish runs and leaves archive unchanged.

    Returns the same archive (modified in place; returned for chaining convenience).
    """
    from flexure_designer_gen3.compiler import compile_candidate
    from flexure_designer_gen3.evaluate import EvaluationResult, score_composite_objectives, _add_transform_ratios
    from flexure_designer_gen3.polish import polish_candidate
    from flexure_designer_gen3.archive import write_candidate_artifacts

    # Select Pareto-front candidates from LINEAR_EVALUATED entries only
    linear_evals = [e for e in archive.entries if e.verdict == Verdict.LINEAR_EVALUATED]
    front = _pareto_front(linear_evals)

    if not front:
        print("polish_top_n: no Pareto-front candidates found; skipping polish.", flush=True)
        return archive

    # Select top-N by kinematic_quality (primary objective, lower = better)
    front_sorted = sorted(front, key=lambda e: e.composite_objectives["kinematic_quality"])
    to_polish = front_sorted[:n]

    print(
        f"polish_top_n: polishing {len(to_polish)} of {len(front)} Pareto-front candidates "
        f"(total LINEAR_EVALUATED: {len(linear_evals)})",
        flush=True,
    )

    # Build a mutable index into archive.entries so we can replace entries in-place
    entry_by_id: dict[str, int] = {e.candidate_id: i for i, e in enumerate(archive.entries)}

    for entry in to_polish:
        cid = entry.candidate_id
        print(f"  Polishing {cid} (kq={entry.composite_objectives['kinematic_quality']:.4f})", flush=True)

        # Locate architecture.json
        if not entry.candidate_dir:
            print(f"    Skipped {cid}: no candidate_dir in archive entry", flush=True)
            continue

        arch_json_path = archive.run_dir / entry.candidate_dir / "architecture.json"
        if not arch_json_path.exists():
            print(f"    Skipped {cid}: architecture.json not found at {arch_json_path}", flush=True)
            continue

        try:
            candidate = _load_architecture_candidate(arch_json_path)
            compiled = compile_candidate(spec, candidate)
        except Exception as exc:
            print(f"    Skipped {cid}: compile failed — {exc}", flush=True)
            continue

        try:
            polish_result = polish_candidate(
                compiled,
                n_iters_per_stage=n_iters_per_stage,
                max_stage=max_stage,
                seed=seed,
            )
        except Exception as exc:
            print(f"    Polish failed for {cid}: {exc}", flush=True)
            continue

        # Wrap polished metrics into an EvaluationResult so score_composite_objectives can use it
        raw_polish_metrics = dict(polish_result["metrics"])
        # Add transform ratios to the polished metrics (same enrichment as evaluate_linear_fea)
        raw_polish_metrics = _add_transform_ratios(raw_polish_metrics, spec, compiled)

        polished_eval = EvaluationResult(
            metrics=raw_polish_metrics,
            loss=float(polish_result.get("loss", 0.0)),
        )

        # Re-score composite objectives with polished metrics
        try:
            polished_scores = score_composite_objectives(spec, compiled, polished_eval, nonlinear=None)
        except Exception as exc:
            print(f"    Score failed for {cid}: {exc}", flush=True)
            continue

        polished_kq = polished_scores["kinematic_quality"]
        pre_kq = entry.composite_objectives["kinematic_quality"]

        # Compute transform violation before and after polish for the top-level transform.
        # Guards the WLI reduction contract; not a Pareto trade-off.
        import math as _math
        def _transform_violation(metrics: dict, mt) -> float:
            target_ratio = mt.ratio_input_to_output
            achieved_key = f"transform_{mt.input_port}_to_{mt.output_port}_ratio"
            achieved = metrics.get(achieved_key, _math.inf)
            tol = mt.tolerance_pct / 100.0
            if _math.isinf(achieved) or _math.isnan(achieved):
                return 1.0
            return max(0.0, abs(achieved - target_ratio) / target_ratio - tol)

        if spec.motion_transforms:
            top_mt = spec.motion_transforms[0]
            pre_transform_violation = _transform_violation(dict(entry.raw_metrics), top_mt)
            post_transform_violation = _transform_violation(raw_polish_metrics, top_mt)
        else:
            pre_transform_violation = 0.0
            post_transform_violation = 0.0

        accept, decision_reason, decision_diag = _acceptance_decision(
            pre_objectives=dict(entry.composite_objectives),
            post_objectives=dict(polished_scores),
            pre_transform_violation=pre_transform_violation,
            post_transform_violation=post_transform_violation,
            rel_eps=rel_eps,
            abs_eps=abs_eps,
            scale_floors=scale_floors,
        )

        # Always write the polished density so we can inspect what polish did.
        try:
            import numpy as _np
            cand_dir = archive.run_dir / entry.candidate_dir
            cand_dir.mkdir(parents=True, exist_ok=True)
            _np.save(str(cand_dir / "polished_density.npy"), polish_result["rho"])
        except Exception as exc:
            print(f"    Warning: could not save polished density for {cid}: {exc}", flush=True)

        if accept:
            # Determine updated verdict
            if polished_kq < kinematic_quality_pass_threshold:
                new_verdict = Verdict.ARCHITECTURAL_PASS
            else:
                new_verdict = Verdict.POLISH_FAIL

            # Build updated raw_metrics: original + polished_* keys + decision diagnostics
            updated_raw_metrics = dict(entry.raw_metrics)
            for k, v in raw_polish_metrics.items():
                updated_raw_metrics[f"polished_{k}"] = v
            updated_raw_metrics["polished_kinematic_quality"] = polished_kq
            updated_raw_metrics["polished_structural_risk"] = polished_scores["structural_risk"]
            updated_raw_metrics["polished_cost_compactness"] = polished_scores["cost_compactness"]
            updated_raw_metrics.update(decision_diag)
            updated_raw_metrics["polish_accept_decision_reason"] = decision_reason

            new_entry = ArchiveEntry(
                candidate_id=entry.candidate_id,
                family_id=entry.family_id,
                verdict=new_verdict,
                composite_objectives=polished_scores,
                raw_metrics=updated_raw_metrics,
                reason=f"polished; pre-polish kq={pre_kq:.4f}; {decision_reason}",
                candidate_dir=entry.candidate_dir,
            )
            archive.entries[entry_by_id[cid]] = new_entry
            print(
                f"    {cid}: {entry.verdict.value} -> {new_verdict.value} "
                f"(kq: {pre_kq:.4f} -> {polished_kq:.4f}; {decision_reason})",
                flush=True,
            )
        else:
            reject_reason = f"polished but rejected: {decision_reason}"
            updated_raw_metrics = dict(entry.raw_metrics)
            updated_raw_metrics["polish_rejected_kinematic_quality"] = polished_kq
            updated_raw_metrics["polish_rejected_structural_risk"] = polished_scores["structural_risk"]
            updated_raw_metrics["polish_rejected_cost_compactness"] = polished_scores["cost_compactness"]
            updated_raw_metrics["polish_rejected_output_y_mean"] = raw_polish_metrics.get("output_y_mean", float("nan"))
            if spec.motion_transforms:
                top_mt_local = spec.motion_transforms[0]
                updated_raw_metrics[f"polish_rejected_transform_{top_mt_local.input_port}_to_{top_mt_local.output_port}_ratio"] = (
                    raw_polish_metrics.get(f"transform_{top_mt_local.input_port}_to_{top_mt_local.output_port}_ratio", float("nan"))
                )
            updated_raw_metrics.update(decision_diag)
            updated_raw_metrics["polish_rejected_reason"] = reject_reason

            new_entry = ArchiveEntry(
                candidate_id=entry.candidate_id,
                family_id=entry.family_id,
                verdict=Verdict.POLISH_REJECTED,
                composite_objectives=entry.composite_objectives,
                raw_metrics=updated_raw_metrics,
                reason=entry.reason + f"; {reject_reason}",
                candidate_dir=entry.candidate_dir,
            )
            archive.entries[entry_by_id[cid]] = new_entry
            print(
                f"    {cid}: LINEAR_EVALUATED -> POLISH_REJECTED ({decision_reason})",
                flush=True,
            )

    return archive
