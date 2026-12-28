import json
import sys
from dataclasses import replace

import pytest

from flexure_designer_gen3.builder.composition import Connection, composition_to_json
from flexure_designer_gen3.builder.design_bench.pilot_baselines import (
    s6_floating_stage_negative_example,
    s6_reference_two_lever_guided,
)
from flexure_designer_gen3.builder.reducer_families import main, same_family


def _renamed(comp):
    ids = {m.instance_id: f"renamed_{i}" for i, m in enumerate(comp.modules)}
    return replace(
        comp,
        modules=tuple(replace(m, instance_id=ids[m.instance_id]) for m in comp.modules),
        anchors=tuple(replace(a, id=f"renamed_anchor_{i}") for i, a in enumerate(comp.anchors)),
    )


def test_s6_family_ignores_depth_module_order_and_instance_ids():
    ref = s6_reference_two_lever_guided()
    assert same_family(ref, s6_reference_two_lever_guided(3.0))
    assert same_family(ref, replace(ref, modules=tuple(reversed(ref.modules))))
    assert same_family(ref, _renamed(ref))


def test_wider_blades_preserve_family_and_cli_groups_saved_design(tmp_path, monkeypatch, capsys):
    ref = s6_reference_two_lever_guided()
    wide = replace(
        ref,
        modules=tuple(
            replace(m, parameters={**m.parameters, "thickness_mm": 0.38})
            if m.instance_id in {"in_bA", "in_bB", "in_in_cA", "in_in_cB"}
            else m
            for m in ref.modules
        ),
    )
    assert wide != ref and same_family(ref, wide)
    path = tmp_path / "wide.json"
    path.write_text(composition_to_json(wide))
    monkeypatch.setattr(sys, "argv", ["reducer_families", str(path)])
    main()
    assert json.loads(capsys.readouterr().out)["families"] == [
        ["platform drive", str(path)],
        ["intermediate drive"],
    ]


def test_widening_platform_without_moving_readout_breaks_contact():
    ref = s6_reference_two_lever_guided()
    modules = tuple(
        replace(m, parameters={**m.parameters, "width_mm": m.parameters["width_mm"] + 2.0})
        if m.module_id == "rigid_island"
        and "width_mm" in m.parameters
        and m.parameters["width_mm"] == 26.0
        else m
        for m in ref.modules
    )
    assert modules != ref.modules
    assert not same_family(ref, replace(ref, modules=modules))


def test_floating_stage_is_different_family_even_with_same_module_counts():
    ref = s6_reference_two_lever_guided()
    floating = s6_floating_stage_negative_example()
    assert len(ref.modules) == len(floating.modules)
    assert same_family(ref, floating) is False


def test_changed_anchor_role_is_a_different_family():
    ref = s6_reference_two_lever_guided()
    anchors = tuple(replace(a, role="mount") if a.role == "output" else a for a in ref.anchors)
    assert same_family(ref, replace(ref, anchors=anchors)) is False


@pytest.mark.parametrize("kind", ["module", "anchor"])
def test_duplicate_ids_raise_value_error(kind):
    ref = s6_reference_two_lever_guided()
    if kind == "module":
        modules = ref.modules + (replace(ref.modules[0], instance_id=ref.modules[1].instance_id),)
        bad = replace(ref, modules=modules)
    else:
        anchors = ref.anchors + (replace(ref.anchors[0], id=ref.anchors[1].id),)
        bad = replace(ref, anchors=anchors)
    with pytest.raises(ValueError):
        same_family(ref, bad)


def test_swapping_second_lever_base_and_output_changes_family():
    ref = s6_reference_two_lever_guided()
    # Put the base anchor on the second lever's output and shift the downstream
    # chain so its coupler now meets the lever base.
    shifted_ids = {"coupler", "in_bA", "in_bB", "in_stage1", "in_in_cA", "in_in_cB", "in_in_stage2"}
    swapped = replace(
        ref,
        modules=tuple(
            replace(m, x_mm=m.x_mm - 4.2, y_mm=m.y_mm - 5.0) if m.instance_id in shifted_ids else m
            for m in ref.modules
        ),
        anchors=tuple(
            replace(a, x_mm=100.4, y_mm=31.0)
            if a.id == "in_base"
            else replace(a, x_mm=a.x_mm - 4.2, y_mm=a.y_mm - 5.0)
            if a.id in {"in_mA", "in_mB", "in_in_readout"}
            else a
            for a in ref.anchors
        ),
    )
    assert not same_family(ref, swapped)


def test_cli_reports_connectivity_issues_without_splitting_valid_tolerance(
    tmp_path, monkeypatch, capsys
):
    ref = s6_reference_two_lever_guided()
    within_tolerance = replace(
        ref,
        modules=tuple(
            replace(m, x_mm=m.x_mm + 0.04) if m.instance_id == "coupler" else m for m in ref.modules
        ),
    )
    outside_tolerance = replace(
        ref,
        modules=tuple(
            replace(m, x_mm=m.x_mm + 0.06) if m.instance_id == "coupler" else m for m in ref.modules
        ),
    )
    within_path = tmp_path / "within-tolerance.json"
    outside_path = tmp_path / "broken-connectivity.json"
    within_path.write_text(composition_to_json(within_tolerance))
    outside_path.write_text(composition_to_json(outside_tolerance))

    monkeypatch.setattr(sys, "argv", ["reducer_families", str(within_path), str(outside_path)])
    main()
    result = json.loads(capsys.readouterr().out)

    assert ["platform drive", str(within_path)] in result["families"]
    assert [str(outside_path)] in result["families"]
    assert ["intermediate drive"] in result["families"]
    assert result["connectivity_issues"][str(within_path)] == []
    assert result["connectivity_issues"][str(outside_path)]


@pytest.mark.parametrize("anchor_id", ["base", "in_base", "in_mA"])
def test_cli_reports_unattached_mount_after_anchor_moves_outside_tolerance(
    anchor_id, tmp_path, monkeypatch, capsys
):
    ref = s6_reference_two_lever_guided()
    within = replace(
        ref,
        anchors=tuple(
            replace(a, x_mm=a.x_mm + 0.04) if a.id == anchor_id else a for a in ref.anchors
        ),
    )
    outside = replace(
        ref,
        anchors=tuple(
            replace(a, x_mm=a.x_mm + 0.06) if a.id == anchor_id else a for a in ref.anchors
        ),
    )
    within_path, outside_path = tmp_path / "within.json", tmp_path / "outside.json"
    within_path.write_text(composition_to_json(within))
    outside_path.write_text(composition_to_json(outside))

    monkeypatch.setattr(sys, "argv", ["reducer_families", str(within_path), str(outside_path)])
    main()
    result = json.loads(capsys.readouterr().out)

    assert result["connectivity_issues"][str(within_path)] == []
    assert any(
        repr(anchor_id) in issue for issue in result["connectivity_issues"][str(outside_path)]
    )


def test_cli_keeps_explicit_gap_candidate_and_reports_its_warning(tmp_path, monkeypatch, capsys):
    ref = s6_reference_two_lever_guided()
    gapped = replace(
        ref,
        modules=tuple(
            replace(m, x_mm=m.x_mm + 0.06) if m.instance_id == "coupler" else m for m in ref.modules
        ),
        connections=(Connection("in_s.output", "coupler.fixed_end"),),
    )
    clean = tmp_path / "clean.json"
    clean.write_text(composition_to_json(ref))
    path = tmp_path / "gapped.json"
    path.write_text(composition_to_json(gapped))

    monkeypatch.setattr(sys, "argv", ["reducer_families", str(clean), str(path)])
    main()
    result = json.loads(capsys.readouterr().out)

    assert any(str(path) in family for family in result["families"])
    assert result["connectivity_issues"][str(clean)] == []
    assert any("not coincident" in issue for issue in result["connectivity_issues"][str(path)])


@pytest.mark.parametrize(("length", "detached"), [(13.94, True), (13.96, False)])
def test_cli_reports_fixed_guided_blade_end_outside_contact_tolerance(
    tmp_path, monkeypatch, capsys, length, detached
):
    ref = s6_reference_two_lever_guided()
    loose = replace(
        ref,
        modules=tuple(
            replace(m, parameters={**m.parameters, "length_mm": length})
            if m.instance_id == "in_in_cB"
            else m
            for m in ref.modules
        ),
    )
    path = tmp_path / "loose-guide-end.json"
    path.write_text(composition_to_json(loose))

    monkeypatch.setattr(sys, "argv", ["reducer_families", str(path)])
    main()
    result = json.loads(capsys.readouterr().out)

    assert any(
        "in_in_cB.guided_end" in issue and "another module or anchor" in issue
        for issue in result["connectivity_issues"][str(path)]
    ) is detached
