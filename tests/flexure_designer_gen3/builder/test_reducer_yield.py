import json

import pytest

from flexure_designer_gen3.builder import reducer_yield as study


def test_only_four_nominal_widths_change():
    base = study.s6_reference_two_lever_guided(8)
    variant = study._variant(base, 0.38, 1)
    changed = [
        m.instance_id for m, old in zip(variant.modules, base.modules, strict=True) if m != old
    ]
    assert set(changed) == {"in_bA", "in_bB", "in_in_cA", "in_in_cB"}
    for m in variant.modules:
        if m.module_id == "fixed_guided_blade":
            assert m.parameters["thickness_mm"] == (0.38 if m.instance_id in changed else 0.4)
            assert m.parameters["out_of_plane_thickness_mm"] == 8
    assert next(a for a in variant.anchors if a.role == "input").max_stroke_mm == 1


@pytest.mark.parametrize("width", [0, -1, float("nan"), float("inf")])
def test_bad_width(width):
    with pytest.raises(ValueError, match="width"):
        study.compare([0.35, width])


def test_repeated_width_replays_and_keeps_fixed_brief():
    report = study.compare([0.35, 0.38, 0.35], samples=4, seed=17)
    json.dumps(report, allow_nan=False)
    first, wide, repeat = report["rows"]
    assert first == repeat
    assert first["analysis"]["nominal"] != wide["analysis"]["nominal"]
    for row in report["rows"]:
        analysis = row["analysis"]
        assert analysis["ok"] and analysis["n_samples"] == 4
        spec = analysis["spec"]
        assert spec["ratio_target"] == 100
        assert spec["ratio_tol_frac"] == pytest.approx(0.3)
        assert spec["max_stress_mpa"] == 750
        assert spec["max_parasitic_frac"] == 0.01
        assert spec["rated_input_stroke_mm"] == 1
    assert wide["analysis"]["fail_breakdown"].get("min_feature", 0) == 0
