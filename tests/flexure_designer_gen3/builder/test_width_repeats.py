"""Repeat comparisons on synthetic width-coupon records."""

from flexure_designer_gen3.builder.width_review import review_widths

from .test_width_review import sheet


def test_range_uses_complete_survivor_means_and_keeps_tied_ids():
    low = {"survived": "yes", "width_1_mm": 0.56, "width_2_mm": 0.58, "width_3_mm": 0.60}
    high = {"survived": "yes", "width_1_mm": 0.60, "width_2_mm": 0.61, "width_3_mm": 0.62}
    (group,) = review_widths(
        sheet(
            low,
            high | {"damage": "warp"},
            low | {"damage": "  "},
            high,
            {"survived": "yes", "width_1_mm": 0.50, "damage": "crack"},
            {"survived": "no", "damage": "lost"},
            low | {"survived": "", "damage": "burn"},
        )
    )["groups"]
    repeat = group["repeat_errors"]
    assert repeat["count"] == 4
    assert repeat["range_mm"] == [-0.02, 0.01]
    assert repeat["minimum_ids"] == ["L1", "L3"]
    assert repeat["maximum_ids"] == ["L2", "L4"]
    assert repeat["damaged_ids"] == ["L2"]
    assert len(group["specimens"]) == 7


def test_no_repeat_range_across_setups_or_with_incomplete_readings():
    row = {"survived": "yes", "width_1_mm": 0.6, "width_2_mm": 0.6, "width_3_mm": 0.6}
    groups = review_widths(
        sheet(
            row | {"setup": "A", "damage": "warp"},
            row | {"setup": "A", "width_3_mm": ""},
            row | {"setup": "B"},
            {"setup": "C"},
        )
    )["groups"]
    by_setup = {group["setup"]: group["repeat_errors"] for group in groups}
    assert {key: value["count"] for key, value in by_setup.items()} == {"A": 1, "B": 1, "C": 0}
    assert by_setup["A"]["damaged_ids"] == ["L1"]
    for repeat in by_setup.values():
        assert repeat["range_mm"] is None
        assert repeat["minimum_ids"] == repeat["maximum_ids"] == []


def test_identical_means_have_zero_spread_and_share_both_extremes():
    row = {"survived": "yes", "width_1_mm": 0.59, "width_2_mm": 0.60, "width_3_mm": 0.61}
    (group,) = review_widths(sheet(row, row))["groups"]
    repeat = group["repeat_errors"]
    assert repeat["range_mm"] == [0, 0]
    assert repeat["minimum_ids"] == repeat["maximum_ids"] == ["L1", "L2"]


def test_command_reports_range_and_damage_without_editing_sheet(tmp_path, capsys):
    import json

    from flexure_designer_gen3.cli import main

    low = {"survived": "yes", "width_1_mm": 0.56, "width_2_mm": 0.58, "width_3_mm": 0.60}
    high = {"survived": "yes", "width_1_mm": 0.60, "width_2_mm": 0.61, "width_3_mm": 0.62}
    path = tmp_path / "measurements.csv"
    data = sheet(low, high | {"damage": "warp"}, {}).getvalue().encode()
    path.write_bytes(data)
    args = ["review-widths", str(path)]
    assert main(args) == 0
    text = capsys.readouterr().out
    assert "across 2 specimens: -0.02 mm (L1) to +0.01 mm (L2)" in text
    assert "Included with damage notes: L2" in text
    assert "L3 | unrecorded" in text
    assert main([*args, "--json"]) == 0
    group = json.loads(capsys.readouterr().out)["groups"][0]
    assert group["repeat_errors"]["range_mm"] == [-0.02, 0.01]
    assert path.read_bytes() == data
