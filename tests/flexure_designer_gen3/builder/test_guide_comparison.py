"""Synthetic and validation cases for the #78 guide comparison."""

from __future__ import annotations

import copy
import csv
import json
from pathlib import Path

import pytest

from flexure_designer_gen3.builder.guide_comparison import compare_guide

EXAMPLES = Path(__file__).resolve().parents[3] / "examples"
STUDY = json.loads((EXAMPLES / "guide-comparison-synthetic.json").read_text())
CSV = (EXAMPLES / "guide-comparison-synthetic.csv").read_text()


def test_synthetic_fixture_reports_signed_branches_and_cycle_spread():
    report = compare_guide(STUDY, CSV)
    assert report["synthetic"] is True
    assert report["specimen_id"] == "SYNTHETIC-01"
    loading = report["branches"]["loading"]
    assert loading["input_mm"] == pytest.approx([0, 0.25, 0.5, 0.75, 1])
    assert loading["original_n"] == pytest.approx([0, 0.25, 0.5, 0.75, 1])
    assert loading["as_built_n"] == pytest.approx([0, 0.275, 0.55, 0.825, 1.1])
    assert loading["mean_n"] == pytest.approx([0, 0.275, 0.55, 0.825, 1.1])
    assert loading["max_spread_n"] == pytest.approx(0.02)
    assert loading["original_max_error_n"] == pytest.approx(0.1)
    assert loading["as_built_max_error_n"] == pytest.approx(0)

    unloading = report["branches"]["unloading"]
    assert unloading["input_mm"] == pytest.approx([0, 0.25, 0.5, 0.75, 1])
    assert unloading["mean_n"] == pytest.approx([-0.02, 0.255, 0.53, 0.805, 1.08])
    assert unloading["original_max_error_n"] == pytest.approx(0.08)
    assert unloading["as_built_max_error_n"] == pytest.approx(0.02)
    assert unloading["as_built_error_n"] == pytest.approx([-0.02] * 5)
    assert unloading["max_spread_n"] == pytest.approx(0.02)


def test_one_cycle_has_no_cycle_spread():
    rows = list(csv.DictReader(CSV.splitlines()))
    text = "\n".join(
        [",".join(rows[0]), *[",".join(r[k] for k in rows[0]) for r in rows if r["cycle"] == "1"]]
    )
    report = compare_guide(STUDY, text)
    assert report["branches"]["loading"]["max_spread_n"] is None


def test_comparison_does_not_mutate_saved_study():
    before = copy.deepcopy(STUDY)
    compare_guide(STUDY, CSV)
    assert before == STUDY


@pytest.mark.parametrize("change", ["fixture", "brief", "units"])
def test_mismatched_metadata_is_rejected(change):
    study = copy.deepcopy(STUDY)
    text = CSV
    if change == "fixture":
        study["fixture_id"] = "other"
    elif change == "brief":
        study["brief_sha256"] = "0" * 64
    else:
        study["force_unit"] = "lbf"
    with pytest.raises(ValueError):
        compare_guide(study, text)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda rows: rows[0].__setitem__("input_force_N", "nan"),
        lambda rows: rows[1].__setitem__("input_mm", "0.00"),
        lambda rows: rows[0].__setitem__("fixture_id", "wrong"),
    ],
)
def test_bad_samples_are_rejected(mutate):
    rows = list(csv.DictReader(CSV.splitlines()))
    mutate(rows)
    text = ",".join(rows[0]) + "\n" + "\n".join(",".join(r[k] for k in rows[0]) for r in rows)
    with pytest.raises(ValueError):
        compare_guide(STUDY, text)


def test_incomplete_cycle_is_rejected():
    rows = list(csv.DictReader(CSV.splitlines()))
    rows = [r for r in rows if r["cycle"] != "1" or r["branch"] == "loading"]
    text = ",".join(rows[0]) + "\n" + "\n".join(",".join(r[k] for k in rows[0]) for r in rows)
    with pytest.raises(ValueError):
        compare_guide(STUDY, text)


def test_measured_range_is_clipped_to_common_prediction_interval():
    study = copy.deepcopy(STUDY)
    for name in ("original", "as_built"):
        study[name]["input_mm"] = [0.2, 0.8]
        study[name]["force_n"] = [0.2, 0.8]
    report = compare_guide(study, CSV)
    assert report["branches"]["loading"]["input_mm"] == pytest.approx([0.2, 0.25, 0.5, 0.75, 0.8])


def test_interpolates_missing_interior_sample_without_dropping_other_cycles():
    lines = CSV.splitlines()
    del lines[4]
    report = compare_guide(STUDY, "\n".join(lines))
    assert report["branches"]["loading"]["cycles_n"]["1"][3] == pytest.approx(0.815)


def test_disjoint_prediction_is_rejected():
    study = copy.deepcopy(STUDY)
    study["as_built"]["input_mm"] = [1, 2, 3]
    with pytest.raises(ValueError, match="shared stroke"):
        compare_guide(study, CSV)


def test_cli_preserves_inputs_and_writes_a_labelled_chart(monkeypatch, tmp_path):
    import sys
    from xml.etree import ElementTree

    from flexure_designer_gen3.builder.guide_comparison import main

    study = tmp_path / "study.json"
    data = tmp_path / "measurements.csv"
    output = tmp_path / "result"
    study.write_text(json.dumps(STUDY))
    data.write_text(CSV)
    monkeypatch.setattr(sys, "argv", ["guide_comparison", str(study), str(data), str(output)])
    main()
    report = json.loads((output / "report.json").read_text())
    assert report["original"] == STUDY["original"]
    assert report["as_built"] == STUDY["as_built"]
    svg = ElementTree.parse(output / "curves.svg").getroot()
    assert "SYNTHETIC" in "".join(svg.itertext())
    assert len(svg.findall(".//{http://www.w3.org/2000/svg}polyline")) == 10
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code != 0
    assert json.loads(study.read_text()) == STUDY
    assert data.read_text() == CSV


def test_negative_drive_preserves_force_and_displacement_signs():
    study = copy.deepcopy(STUDY)
    study["loading_direction"] = "decreasing"
    for name in ("original", "as_built"):
        for key in ("input_mm", "force_n"):
            study[name][key] = [-v for v in reversed(study[name][key])]
    rows = list(csv.DictReader(CSV.splitlines()))
    for row in rows:
        for key in ("input_mm", "input_force_N", "output_mm"):
            row[key] = str(-float(row[key]))
    text = ",".join(rows[0]) + "\n" + "\n".join(",".join(row.values()) for row in rows)
    report = compare_guide(study, text)
    assert report["shared_stroke_mm"] == [-1, 0]
    assert report["branches"]["loading"]["mean_n"][0] == pytest.approx(-1.1)
    assert report["branches"]["unloading"]["mean_n"][-1] == pytest.approx(0.02)


def test_narrow_axis_ticks_remain_distinct():
    from xml.etree import ElementTree

    from flexure_designer_gen3.builder.guide_plot import render_svg

    report = compare_guide(STUDY, CSV)
    for branch in report["branches"].values():
        for key in ("input_mm", "original_n", "as_built_n", "mean_n"):
            branch[key] = [1 + 0.004 * x for x in branch[key]]
        for cycle, values in branch["cycles_n"].items():
            branch["cycles_n"][cycle] = [1 + 0.004 * x for x in values]
    chart = ElementTree.fromstring(render_svg(report))
    for anchor in ("middle", "end"):
        ticks = [
            float(el.text)
            for el in chart.findall(".//{*}text")
            if el.get("font-size") == "11" and el.get("text-anchor") == anchor
        ]
        assert len(set(ticks[:5])) == 5
        assert ticks[:5] == ticks[5:10]
