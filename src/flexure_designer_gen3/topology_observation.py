"""Generate topology_observation.json from a Gen 3 archive."""
from __future__ import annotations

import datetime
import json
import math
from pathlib import Path

from flexure_designer_gen3.archive import ArchiveEntry, PareteArchive, Verdict
from flexure_designer_gen3.spec import FlexureProblemSpec

_ELIGIBLE_VERDICTS = {
    Verdict.LINEAR_EVALUATED,
    Verdict.ARCHITECTURAL_PASS,
    Verdict.POLISH_FAIL,
    Verdict.POLISH_REJECTED,
    Verdict.PARETO_SURVIVOR,
    Verdict.TRUE_PASS,
}

_KNOWN_FAMILIES = frozenset({
    "compound_only", "lever_then_compound", "stacked_compound",
    "compound_then_lever", "lever_then_lever", "parallel_blade",
    "folded_beam", "compound_parallelogram", "double_compound",
    "bridge", "lever",
})

_REJECTED_VERDICTS = {Verdict.REJECTED_TRIAGE, Verdict.REJECTED_GEOMETRY}


def _family_recognized(entry: ArchiveEntry) -> bool:
    return entry.family_id in _KNOWN_FAMILIES


def _load_path_present(entry: ArchiveEntry) -> bool:
    return entry.verdict not in _REJECTED_VERDICTS


def _output_kinematic_active(entry: ArchiveEntry) -> bool:
    v = entry.raw_metrics.get("output_y_mean", 0.0)
    return abs(v) > 1e-4


def _ratio_within_tolerance(entry: ArchiveEntry, spec: FlexureProblemSpec) -> bool:
    if not spec.motion_transforms:
        return False
    mt = spec.motion_transforms[0]
    key = f"transform_{mt.input_port}_to_{mt.output_port}_ratio"
    achieved = entry.raw_metrics.get(key, None)
    if achieved is None or math.isnan(achieved) or math.isinf(achieved):
        return False
    tol = mt.tolerance_pct / 100.0
    return abs(achieved - mt.ratio_input_to_output) / mt.ratio_input_to_output <= tol


def _stiff_plate_warning(entry: ArchiveEntry) -> bool:
    v = abs(entry.raw_metrics.get("output_y_mean", 1.0))
    sr = entry.composite_objectives.get("structural_risk", 1.0)
    return v < 1e-5 and sr < 0.1


def _build_narrative(entry: ArchiveEntry, spec: FlexureProblemSpec) -> str:
    parts = [entry.family_id]
    if spec.motion_transforms:
        mt = spec.motion_transforms[0]
        key = f"transform_{mt.input_port}_to_{mt.output_port}_ratio"
        achieved = entry.raw_metrics.get(key)
        target = mt.ratio_input_to_output
        if achieved is not None and not math.isnan(achieved) and not math.isinf(achieved):
            parts.append(f"ratio {achieved:.2f} vs target {target:.0f}")
    output_y = entry.raw_metrics.get("output_y_mean")
    if output_y is not None:
        parts.append(f"output displacement {output_y * 1e3:.4f} µm")
        if spec.motion_targets:
            target_mm = spec.motion_targets[0].target_mm
            parts.append(f"vs {target_mm * 1e3:.0f} µm target")
    return "; ".join(parts)


def _raw_metrics_subset(entry: ArchiveEntry, spec: FlexureProblemSpec) -> dict:
    subset = {}
    # Pre-polish (or only) snapshot
    v = entry.raw_metrics.get("output_y_mean")
    if v is not None:
        subset["output_y_mean"] = v
    if spec.motion_transforms:
        mt = spec.motion_transforms[0]
        key = f"transform_{mt.input_port}_to_{mt.output_port}_ratio"
        rv = entry.raw_metrics.get(key)
        if rv is not None:
            subset[key] = rv
        # Optional sign keys — include if present (forward-compatible with sign-honesty work)
        for suffix in ("signed_ratio", "sign_ok"):
            sk = f"transform_{mt.input_port}_to_{mt.output_port}_{suffix}"
            sv = entry.raw_metrics.get(sk)
            if sv is not None:
                subset[sk] = sv
    kq = entry.composite_objectives.get("kinematic_quality")
    if kq is not None:
        subset["kinematic_quality"] = kq
    # Post-polish snapshot — present for POLISH_REJECTED entries
    post_output = entry.raw_metrics.get("polish_rejected_output_y_mean")
    if post_output is not None:
        subset["polish_rejected_output_y_mean"] = post_output
    if spec.motion_transforms:
        mt = spec.motion_transforms[0]
        post_ratio_key = f"polish_rejected_transform_{mt.input_port}_to_{mt.output_port}_ratio"
        post_ratio = entry.raw_metrics.get(post_ratio_key)
        if post_ratio is not None:
            subset[post_ratio_key] = post_ratio
    post_kq = entry.raw_metrics.get("polish_rejected_kinematic_quality")
    if post_kq is not None:
        subset["polish_rejected_kinematic_quality"] = post_kq
    post_reason = entry.raw_metrics.get("polish_rejected_reason")
    if post_reason is not None:
        subset["polish_rejected_reason"] = post_reason
    return subset


def _build_classification(
    family_recognized: bool,
    load_path_present: bool,
    output_y_mean: float | None,
    ratio_achieved: float | None,
    structural_risk: float,
    spec: FlexureProblemSpec,
    narrative: str,
) -> dict:
    """Build a classification dict from pre-computed metric values."""
    output_kinematic_active = abs(output_y_mean) > 1e-4 if output_y_mean is not None else False
    if (
        ratio_achieved is not None
        and not math.isnan(ratio_achieved)
        and not math.isinf(ratio_achieved)
        and spec.motion_transforms
    ):
        mt = spec.motion_transforms[0]
        tol = mt.tolerance_pct / 100.0
        ratio_within_tolerance = (
            abs(ratio_achieved - mt.ratio_input_to_output) / mt.ratio_input_to_output <= tol
        )
    else:
        ratio_within_tolerance = False
    v_abs = abs(output_y_mean) if output_y_mean is not None else 1.0
    stiff_plate_warning = v_abs < 1e-5 and structural_risk < 0.1
    return {
        "family_recognized": family_recognized,
        "load_path_present": load_path_present,
        "output_kinematic_active": output_kinematic_active,
        "ratio_within_tolerance": ratio_within_tolerance,
        "stiff_plate_warning": stiff_plate_warning,
        "narrative": narrative,
    }


def _build_post_polish_narrative(
    entry: ArchiveEntry,
    spec: FlexureProblemSpec,
) -> str:
    """Build a narrative line for the post-polish state of a POLISH_REJECTED entry."""
    pre_ratio = None
    post_ratio = None
    pre_output = entry.raw_metrics.get("output_y_mean")
    post_output = entry.raw_metrics.get("polish_rejected_output_y_mean")
    if spec.motion_transforms:
        mt = spec.motion_transforms[0]
        pre_ratio = entry.raw_metrics.get(f"transform_{mt.input_port}_to_{mt.output_port}_ratio")
        post_ratio = entry.raw_metrics.get(
            f"polish_rejected_transform_{mt.input_port}_to_{mt.output_port}_ratio"
        )
    parts = []
    if pre_ratio is not None and post_ratio is not None:
        parts.append(f"polish moved ratio from {pre_ratio:.2f} to {post_ratio:.2f}")
    if pre_output is not None and post_output is not None:
        # output_y_mean is stored in mm; * 1e3 converts to µm.
        # Mirrors the pre-polish narrative; previously used * 1e6 which is mm -> nm.
        parts.append(
            f"output from {pre_output * 1e3:.4f} µm to {post_output * 1e3:.4f} µm"
        )
    return "; ".join(parts) if parts else "post-polish metrics unavailable"


def _render_architecture_if_needed(
    entry: ArchiveEntry,
    spec: FlexureProblemSpec,
    run_dir: Path,
) -> str | None:
    if not entry.candidate_dir:
        return None
    cand_dir = run_dir / entry.candidate_dir
    arch_json = cand_dir / "architecture.json"
    arch_png = cand_dir / "architecture.png"
    if not arch_json.exists():
        return None
    if arch_png.exists():
        return str(arch_png.relative_to(run_dir))
    try:
        import json as _json
        from flexure_designer_gen3.architecture import ArchitectureCandidate, FlexureEdge, RigidBodyNode
        from flexure_designer_gen3.spec import Region
        from flexure_designer_gen3.render import render_architecture_png

        payload = _json.loads(arch_json.read_text())
        bodies = []
        for b in payload["bodies"]:
            rh = b.get("region_hint")
            bodies.append(RigidBodyNode(
                name=b["name"], role=b["role"],
                region_hint=Region(**rh) if rh else None,
            ))
        flexures = []
        for f in payload["flexures"]:
            flexures.append(FlexureEdge(
                name=f["name"], source=f["source"], target=f["target"],
                family=f["family"], params=dict(f.get("params", {})),
            ))
        candidate = ArchitectureCandidate(
            family_id=payload["family_id"],
            bodies=tuple(bodies),
            flexures=tuple(flexures),
            symmetry=payload.get("symmetry", "x"),
            global_params=dict(payload.get("global_params", {})),
        )
        render_architecture_png(candidate, spec, arch_png)
        return str(arch_png.relative_to(run_dir))
    except Exception:
        return None


def _render_density_if_needed(
    entry: ArchiveEntry,
    run_dir: Path,
) -> tuple[str | None, str | None]:
    if not entry.candidate_dir:
        return None, None
    cand_dir = run_dir / entry.candidate_dir
    npy_path = cand_dir / "polished_density.npy"
    if not npy_path.exists():
        return None, None
    try:
        import numpy as np
        from flexure_designer_gen3.render import render_density_png, render_density_binary_png

        rho = np.load(str(npy_path))
        density_png_path = cand_dir / "density.png"
        binary_png_path = cand_dir / "binary.png"
        if not density_png_path.exists():
            render_density_png(rho, density_png_path)
        if not binary_png_path.exists():
            render_density_binary_png(rho, binary_png_path)
        return (
            str(density_png_path.relative_to(run_dir)),
            str(binary_png_path.relative_to(run_dir)),
        )
    except Exception:
        return None, None


def generate_topology_observation(
    archive: PareteArchive,
    spec: FlexureProblemSpec,
    top_n: int = 3,
) -> dict:
    """Generate a topology observation dict from a PareteArchive."""
    eligible = [e for e in archive.entries if e.verdict in _ELIGIBLE_VERDICTS]
    eligible_sorted = sorted(
        eligible,
        key=lambda e: e.composite_objectives.get("kinematic_quality", math.inf),
    )
    top = eligible_sorted[:top_n]

    spec_summary = {
        "name": spec.name,
        "target_ratio": (
            spec.motion_transforms[0].ratio_input_to_output
            if spec.motion_transforms else None
        ),
        "target_stroke_mm": (
            spec.motion_targets[0].target_mm
            if spec.motion_targets else None
        ),
        "ratio_tolerance_pct": (
            spec.motion_transforms[0].tolerance_pct
            if spec.motion_transforms else None
        ),
    }

    top_candidates = []
    for entry in top:
        arch_png_rel = _render_architecture_if_needed(entry, spec, archive.run_dir)
        density_png_rel, binary_png_rel = _render_density_if_needed(entry, archive.run_dir)

        artifact_paths: dict = {}
        if entry.candidate_dir:
            arch_json_rel = str(Path(entry.candidate_dir) / "architecture.json")
            artifact_paths["architecture_json"] = arch_json_rel
        if arch_png_rel:
            artifact_paths["architecture_png"] = arch_png_rel
        if density_png_rel:
            artifact_paths["density_png"] = density_png_rel
        if binary_png_rel:
            artifact_paths["binary_png"] = binary_png_rel

        # Pre-polish classification (always present)
        pre_ratio = None
        if spec.motion_transforms:
            mt = spec.motion_transforms[0]
            pre_ratio = entry.raw_metrics.get(
                f"transform_{mt.input_port}_to_{mt.output_port}_ratio"
            )
        classification = _build_classification(
            family_recognized=_family_recognized(entry),
            load_path_present=_load_path_present(entry),
            output_y_mean=entry.raw_metrics.get("output_y_mean"),
            ratio_achieved=pre_ratio,
            structural_risk=entry.composite_objectives.get("structural_risk", 1.0),
            spec=spec,
            narrative=_build_narrative(entry, spec),
        )

        candidate_dict: dict = {
            "candidate_id": entry.candidate_id,
            "family_id": entry.family_id,
            "verdict": entry.verdict.value,
            "composite_objectives": dict(entry.composite_objectives),
            "raw_metrics_subset": _raw_metrics_subset(entry, spec),
            "classification": classification,
            "artifact_paths": artifact_paths,
        }

        # Post-polish classification for POLISH_REJECTED entries
        if entry.verdict == Verdict.POLISH_REJECTED:
            post_output = entry.raw_metrics.get("polish_rejected_output_y_mean")
            post_ratio = None
            if spec.motion_transforms:
                mt = spec.motion_transforms[0]
                post_ratio = entry.raw_metrics.get(
                    f"polish_rejected_transform_{mt.input_port}_to_{mt.output_port}_ratio"
                )
            # structural_risk doesn't change with polish rejection
            post_classification = _build_classification(
                family_recognized=_family_recognized(entry),
                load_path_present=_load_path_present(entry),
                output_y_mean=post_output,
                ratio_achieved=post_ratio,
                structural_risk=entry.composite_objectives.get("structural_risk", 1.0),
                spec=spec,
                narrative=_build_post_polish_narrative(entry, spec),
            )
            candidate_dict["post_polish_classification"] = post_classification

        top_candidates.append(candidate_dict)

    return {
        "schema_version": 1,
        "generated_at": datetime.datetime.now(datetime.UTC).isoformat().replace("+00:00", "Z"),
        "spec_summary": spec_summary,
        "top_candidates": top_candidates,
    }
