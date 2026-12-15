"""Pareto archive — output artifact for Gen 3 runs."""
from __future__ import annotations

import enum
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path


class Verdict(str, enum.Enum):
    REJECTED_GEOMETRY = "REJECTED_GEOMETRY"
    REJECTED_TRIAGE = "REJECTED_TRIAGE"
    LINEAR_FAIL = "LINEAR_FAIL"
    LINEAR_EVALUATED = "LINEAR_EVALUATED"
    POLISH_FAIL = "POLISH_FAIL"
    POLISH_REJECTED = "POLISH_REJECTED"
    NONLINEAR_FAIL = "NONLINEAR_FAIL"
    ARCHITECTURAL_PASS = "ARCHITECTURAL_PASS"
    TRUE_PASS = "TRUE_PASS"
    PARETO_SURVIVOR = "PARETO_SURVIVOR"


@dataclass(frozen=True)
class ArchiveEntry:
    candidate_id: str
    family_id: str
    verdict: Verdict
    composite_objectives: dict
    raw_metrics: dict
    reason: str = ""
    candidate_dir: str = ""
    manufacturability_gate: dict | None = None

    def to_json(self) -> str:
        d = asdict(self)
        d["verdict"] = self.verdict.value
        return json.dumps(d, indent=2, sort_keys=True)


@dataclass
class PareteArchive:
    run_dir: Path
    entries: list[ArchiveEntry] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "run_dir": str(self.run_dir),
            "entries": [
                {**asdict(e), "verdict": e.verdict.value} for e in self.entries
            ],
        }


def write_archive(archive: PareteArchive) -> None:
    # Lazy import: the strict-JSON writer lives in the builder package whose
    # __init__ pulls in nonlinear, which imports this module — importing at
    # module load time would create a circular import.
    from flexure_designer_gen3.builder._json_strict import dumps_strict

    archive.run_dir.mkdir(parents=True, exist_ok=True)
    (archive.run_dir / "archive.json").write_text(
        dumps_strict(archive.to_dict(), indent=2, sort_keys=True)
    )
    write_summary(archive)


def write_summary(archive: PareteArchive) -> None:
    """Generate human-readable summary.md."""
    lines = ["# Gen 3 Run Summary", ""]
    by_verdict: dict[str, int] = {}
    for e in archive.entries:
        by_verdict[e.verdict.value] = by_verdict.get(e.verdict.value, 0) + 1
    lines.append("## Verdict counts")
    for v, n in sorted(by_verdict.items()):
        lines.append(f"- {v}: {n}")
    lines.append("")
    lines.append("## Pareto survivors")
    survivors = [e for e in archive.entries if e.verdict == Verdict.PARETO_SURVIVOR]
    for s in survivors:
        lines.append(f"- {s.candidate_id} ({s.family_id}): {s.composite_objectives}")
    (archive.run_dir / "summary.md").write_text("\n".join(lines))


def write_candidate_artifacts(
    run_dir: Path,
    candidate_id: str,
    architecture_payload: dict | None = None,
    triage_payload: dict | None = None,
    linear_metrics: dict | None = None,
    polish_metrics: dict | None = None,
    nonlinear_metrics: dict | None = None,
    notes: str | None = None,
) -> Path:
    """Write per-candidate artifacts to run_dir/candidates/<candidate_id>/.

    Creates the directory structure and writes each non-None payload to its
    corresponding JSON file. Returns the candidate directory path.
    """
    # Strict writer (NaN/Inf -> None): metrics payloads can carry non-finite
    # floats from a failed solve; permissive json.dumps would emit invalid JSON
    # (reviewer Part-3a-backend F2). Lazy import avoids the archive -> builder
    # -> nonlinear -> archive cycle (same as write_archive).
    from flexure_designer_gen3.builder._json_strict import dumps_strict  # noqa: PLC0415
    cand_dir = run_dir / "candidates" / candidate_id
    cand_dir.mkdir(parents=True, exist_ok=True)
    if architecture_payload is not None:
        (cand_dir / "architecture.json").write_text(dumps_strict(architecture_payload, indent=2))
    if triage_payload is not None:
        (cand_dir / "triage.json").write_text(dumps_strict(triage_payload, indent=2))
    if linear_metrics is not None:
        (cand_dir / "linear_metrics.json").write_text(dumps_strict(linear_metrics, indent=2))
    if polish_metrics is not None:
        (cand_dir / "polish_metrics.json").write_text(dumps_strict(polish_metrics, indent=2))
    if nonlinear_metrics is not None:
        (cand_dir / "nonlinear_metrics.json").write_text(dumps_strict(nonlinear_metrics, indent=2))
    if notes:
        (cand_dir / "notes.md").write_text(notes)
    return cand_dir
