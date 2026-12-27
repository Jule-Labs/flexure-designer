import json
import sys
from dataclasses import replace

import pytest

from flexure_designer_gen3.builder.composition import composition_to_json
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
