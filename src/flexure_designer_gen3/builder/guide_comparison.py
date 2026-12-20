"""Compare saved guide predictions with signed cycles from the #78 CSV template."""

from __future__ import annotations

import argparse
import csv
import io
import json
from itertools import pairwise
from math import isfinite
from pathlib import Path
from typing import Annotated, Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, StrictBool

Number = Annotated[float, Field(strict=True, allow_inf_nan=False)]
Positive = Annotated[Number, Field(gt=0)]
Identifier = Annotated[str, Field(min_length=1)]
BRANCHES = ("loading", "unloading")
HEADER = (
    "specimen_id",
    "brief_sha256",
    "fixture_id",
    "cycle",
    "branch",
    "input_mm",
    "output_mm",
    "input_force_N",
    "lateral_motion_mm",
)


class _Record(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    fixture_id: Identifier
    brief_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


class Prediction(_Record):
    blade_width_mm: Positive
    input_mm: list[Number] = Field(min_length=2)
    force_n: list[Number] = Field(min_length=2)


class GuideStudy(_Record):
    specimen_id: Identifier
    synthetic: StrictBool
    loading_direction: Literal["increasing", "decreasing"] = "increasing"
    stock: Identifier
    process: Identifier
    displacement_unit: Literal["mm"]
    force_unit: Literal["N"]
    resolution_mm: Positive
    resolution_n: Positive
    original: Prediction
    as_built: Prediction


def _read_cycles(study: GuideStudy, csv_text: str):
    reader = csv.DictReader(io.StringIO(csv_text.lstrip("\ufeff")))
    if tuple(reader.fieldnames or ()) != HEADER:
        raise ValueError("Expected the guide CSV columns in mm and N")
    cycles = {}
    for row in reader:
        line = f"CSV line {reader.line_num}"
        if None in row or None in row.values():
            raise ValueError(f"{line}: wrong column count")
        for key in ("specimen_id", "fixture_id", "brief_sha256"):
            if row[key] != getattr(study, key):
                raise ValueError(f"{line}: {key} differs from the study")
        cycle, branch = row["cycle"].strip(), row["branch"].strip()
        if not cycle or branch not in BRANCHES:
            raise ValueError(f"{line}: expected a cycle ID and loading or unloading")
        try:
            x, force = float(row["input_mm"]), float(row["input_force_N"])
            if not (isfinite(x) and isfinite(force)):
                raise ValueError
        except ValueError as exc:
            raise ValueError(f"{line}: expected finite displacement and force") from exc
        record = cycles.setdefault(cycle, {key: [] for key in BRANCHES})
        if branch == "loading" and record["unloading"]:
            raise ValueError(f"{line}: loading resumed after unloading in cycle {cycle}")
        record[branch].append((x, force))
    if not cycles:
        raise ValueError("No measured cycles")
    return cycles


def _compare(predictions, measured, grid):
    def interpolate(samples):
        x, y = zip(*samples, strict=True)
        return np.interp(grid, x, y)

    values = {key: interpolate(samples) for key, samples in measured.items()}
    curves = np.stack(list(values.values()))
    mean = curves.mean(axis=0)
    result = {
        "input_mm": grid.tolist(),
        "mean_n": mean.tolist(),
        "cycles_n": {key: y.tolist() for key, y in values.items()},
        "max_spread_n": float(np.ptp(curves, axis=0).max()) if len(values) > 1 else None,
    }
    for key, samples in predictions.items():
        prediction = interpolate(samples)
        # The difference is linear between union knots, so extrema occur at knots.
        error = mean - prediction
        result[f"{key}_n"] = prediction.tolist()
        result[f"{key}_error_n"] = error.tolist()
        result[f"{key}_max_error_n"] = float(np.abs(error).max())
    return result


def compare_guide(study_dict: dict, csv_text: str) -> dict:
    """Compare every trace on one common interval without extrapolation or fitting."""
    study = GuideStudy.model_validate(study_dict)
    predictions = {}
    for name in ("original", "as_built"):
        model = getattr(study, name)
        if model.fixture_id != study.fixture_id or model.brief_sha256 != study.brief_sha256:
            raise ValueError(f"{name}: fixture or brief differs from the study")
        if len(model.input_mm) != len(model.force_n) or any(
            x >= y for x, y in pairwise(model.input_mm)
        ):
            raise ValueError(f"{name}: expected paired forces and increasing displacements")
        predictions[name] = list(zip(model.input_mm, model.force_n, strict=True))

    cycles = _read_cycles(study, csv_text)
    series = list(predictions.values())
    for cycle, record in cycles.items():
        for branch, samples in record.items():
            if (branch == "unloading") == (study.loading_direction == "increasing"):
                samples.reverse()
            if len(samples) < 2 or any(a[0] >= b[0] for a, b in pairwise(samples)):
                raise ValueError(f"Cycle {cycle}: missing or non-monotone {branch} samples")
            series.append(samples)

    lo = max(samples[0][0] for samples in series)
    hi = min(samples[-1][0] for samples in series)
    if lo >= hi:
        raise ValueError("No shared stroke with positive width")
    grid = np.array(sorted({x for samples in series for x, _ in samples if lo <= x <= hi}))
    return {
        **study.model_dump(),
        "shared_stroke_mm": [lo, hi],
        "branches": {
            name: _compare(predictions, {k: v[name] for k, v in cycles.items()}, grid)
            for name in BRANCHES
        },
    }


def main() -> None:
    from .guide_plot import render_svg

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("study", type=Path)
    parser.add_argument("measurements", type=Path)
    parser.add_argument("output", type=Path, help="New directory for report.json and curves.svg")
    args = parser.parse_args()
    try:
        report = compare_guide(
            json.loads(args.study.read_text(encoding="utf-8")),
            args.measurements.read_text(encoding="utf-8"),
        )
        svg = render_svg(report)
        data = json.dumps(report, indent=2, allow_nan=False)
        args.output.mkdir(parents=True, exist_ok=False)
        (args.output / "report.json").write_text(data + "\n", encoding="utf-8")
        (args.output / "curves.svg").write_text(svg, encoding="utf-8")
    except (ValueError, OSError, csv.Error) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
