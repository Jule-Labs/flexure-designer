"""Create and edit Freeform designs over MCP (issue #63).

The edits must give compositions that the builder opens unchanged, pass the
builder's own checks, and withdraw an earlier validation when the geometry changes.
"""

import json
import shutil
import subprocess
import threading
from pathlib import Path

import anyio
import pytest

pytest.importorskip("mcp")

from mcp import Client  # noqa: E402

from flexure_designer_gen3 import freeform_edit as ff  # noqa: E402
from flexure_designer_gen3 import mcp_server, server  # noqa: E402
from flexure_designer_gen3.builder.composition import (  # noqa: E402
    composition_from_dict,
    composition_to_dict,
)
from flexure_designer_gen3.builder.examples import get_example, list_examples  # noqa: E402
from flexure_designer_gen3.builder.registry import MODULE_REGISTRY  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
PROJECT_JS = ROOT / "src/flexure_designer_gen3/static/freeform-project.js"
EDIT_TOOLS = {
    "freeform_new",
    "freeform_get",
    "freeform_add_module",
    "freeform_update_module",
    "freeform_remove_module",
    "freeform_connect",
    "freeform_disconnect",
}


def example(example_id):
    return composition_to_dict(get_example(example_id))


def anchors_only(example_id):
    """The example's plate and anchors, without modules: what a user starts from."""
    return {**example(example_id), "modules": [], "label": "rebuilt"}


def session(script):
    async def main():
        async with Client(mcp_server.build_server()) as client:
            return await script(client)

    return anyio.run(main)


def _ok(result):
    assert not result.is_error, result.content[0].text
    data = result.structured_content
    assert data["caveat"] == mcp_server.CAVEAT
    assert {"tier", "status", "label", "detail"} <= set(data["validation"])
    return data


def _error(result):
    assert result.is_error
    text = result.content[0].text
    assert "Traceback" not in text
    return text


def opens_unchanged(composition):
    """The builder file format: the routes' parse gives the same dict back."""
    builder_part = {k: v for k, v in composition.items() if k not in ff._CARRIED}
    assert composition_to_dict(composition_from_dict(builder_part)) == builder_part
    assert builder_part["kind"] == "builder_composition"
    assert builder_part["schema_version"] == 1


# ---------------------------------------------------------------------------
# The edit functions
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("example_id", [e["id"] for e in list_examples()])
def test_examples_are_already_canonical(example_id):
    data = example(example_id)
    assert ff.canonical(data) == data


def test_canonical_keeps_the_saved_brief_and_tuning():
    data = {**example("parallel_guide"), "interface_brief": {"x": 1}, "flexure_tuning": {}}
    out = ff.canonical(data)
    assert out["interface_brief"] == {"x": 1} and out["flexure_tuning"] == {}
    # They are not geometry.
    assert ff.geometry_key(out) == ff.geometry_key(example("parallel_guide"))


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"widht": 3}, "Unknown composition keys: widht"),
        ({"envelope": {"width_mm": 0, "height_mm": 10}}, "positive width_mm"),
        ({"modules": "x"}, "modules and anchors must be lists"),
        ({"anchors": [{"id": "a", "role": "ground", "x_mm": 0, "y_mm": 0}]}, "role must be"),
        ({"anchors": [{"id": "a b", "role": "mount", "x_mm": 0, "y_mm": 0}]},
         "anchor id 'a b' is not allowed"),
        ({"anchors": [{"id": "toString", "role": "mount", "x_mm": 0, "y_mm": 0}]}, "ids may use"),
        ({"anchors": [{"role": "mount", "x_mm": 0, "y_mm": 0}]}, "missing 'id'"),
    ],
)
def test_canonical_refuses_what_the_builder_refuses(change, message):
    with pytest.raises(ff.EditError, match=message):
        ff.canonical({**example("single_blade_cantilever"), **change})


def test_duplicate_ids_are_refused():
    data = example("parallel_guide")
    data["modules"].append(dict(data["modules"][0]))
    with pytest.raises(ff.EditError, match="Duplicate module instance_id: left_blade"):
        ff.canonical(data)
    data = example("parallel_guide")
    data["anchors"][0]["id"] = "left_blade"
    with pytest.raises(ff.EditError, match="Duplicate anchor id: left_blade"):
        ff.canonical(data)


def test_add_module_uses_the_catalog_defaults():
    data = ff.blank(80, 60)
    out, first, notes = ff.add_module(data, "lever", 10, 20)
    entry = MODULE_REGISTRY["lever"]
    module = out["modules"][0]
    assert first == "lever_1" and notes == []
    assert module["parameters"] == {p.name: p.default for p in entry.parameters}
    assert (module["x_mm"], module["y_mm"], module["rotation_deg"]) == (10, 20, 0)
    out, second, _ = ff.add_module(out, "lever", 0, 0)
    assert second == "lever_2"
    opens_unchanged(out)


def test_new_flexure_takes_the_design_material():
    """freeformMaterial.inherit(): one material other than spring steel is copied."""
    data = ff.blank(80, 60)
    data, _, _ = ff.add_module(data, "fixed_guided_blade", 0, 0, parameters={"material": "pla"})
    data, second, _ = ff.add_module(data, "fixed_guided_blade", 10, 0)
    assert data["modules"][1]["parameters"]["material"] == "pla"
    with pytest.raises(ff.EditError, match="unknown material 'unobtainium'"):
        ff.add_module(data, "lever", 0, 0, parameters={"material": "unobtainium"})


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"module_id": "blade"}, "Unknown module 'blade'. Choose one of: "),
        ({"parameters": {"lenght_mm": 5}}, "has no parameter 'lenght_mm'. Parameters: length_mm"),
        ({"parameters": {"length_mm": "5"}}, "length_mm must be a finite number"),
        ({"parameters": {"length_mm": float("nan")}}, "length_mm must be a finite number"),
        ({"x_mm": float("inf")}, "x_mm must be a finite number"),
        ({"instance_id": "a.b"}, "no dot"),
        ({"instance_id": "base"}, "'base' is already used"),
        ({"label": 3}, "label must be text"),
    ],
)
def test_add_module_refuses_bad_input(kwargs, message):
    args = {"module_id": "fixed_guided_blade", "x_mm": 0, "y_mm": 0, **kwargs}
    data = anchors_only("single_blade_cantilever")
    module_id, x, y = args.pop("module_id"), args.pop("x_mm"), args.pop("y_mm")
    with pytest.raises(ff.EditError, match=message.replace(".", r"\.").replace("(", r"\(")):
        ff.add_module(data, module_id, x, y, **args)


def test_values_outside_the_range_are_noted_as_in_the_builder():
    """The builder's number field accepts any value; the range and band are shown."""
    data = ff.blank(80, 60)
    spec = {p.name: p for p in MODULE_REGISTRY["fixed_guided_blade"].parameters}["thickness_mm"]
    _, _, outside = ff.add_module(data, "fixed_guided_blade", 0, 0, parameters={"thickness_mm": 9})
    assert outside == [
        f"fixed_guided_blade_1.thickness_mm = 9 mm is outside the module range "
        f"{spec.min:g}–{spec.max:g} mm."
    ]
    low, high = spec.validated_band
    if low > spec.min:
        value = (spec.min + low) / 2
        _, _, band = ff.add_module(
            data, "fixed_guided_blade", 0, 0, parameters={"thickness_mm": value}
        )
        assert "outside the validated band" in band[0]


def test_update_module_merges_parameters():
    data = example("parallel_guide")
    out, notes = ff.update_module(
        data, "left_blade", {"parameters": {"thickness_mm": 0.6}, "x_mm": 11}
    )
    module = next(m for m in out["modules"] if m["instance_id"] == "left_blade")
    assert module["parameters"]["thickness_mm"] == 0.6
    assert module["parameters"]["length_mm"] == 20
    assert module["x_mm"] == 11 and notes == []
    with pytest.raises(ff.EditError, match="Cannot change module_id"):
        ff.update_module(data, "left_blade", {"module_id": "lever"})
    with pytest.raises(ff.EditError, match="No module 'nope'. Modules: left_blade"):
        ff.update_module(data, "nope", {"x_mm": 1})
    with pytest.raises(ff.EditError, match="mirror_x and sign_flip must be true or false"):
        ff.update_module(data, "left_blade", {"mirror_x": "yes"})


def test_remove_module_drops_its_records_and_groups():
    """removeModule(): connections that name it go, a group of one is dropped."""
    data = example("parallel_guide")
    data["groups"] = [
        {"id": "g1", "label": "blades", "instance_ids": ["left_blade", "right_blade"]}
    ]
    data["connections"] = [
        {"from_endpoint": "left_blade.guided_end", "to_endpoint": "moving_stage.port_w"},
        {"from_endpoint": "right_blade.guided_end", "to_endpoint": "moving_stage.port_e"},
    ]
    out = ff.remove_module(ff.canonical(data), "left_blade")
    assert [m["instance_id"] for m in out["modules"]] == ["right_blade", "moving_stage"]
    assert out["groups"] == []
    assert out["connections"] == [
        {
            "from_endpoint": "right_blade.guided_end",
            "to_endpoint": "moving_stage.port_e",
            "via_connector_instance": None,
        }
    ]


def test_connect_moves_one_module_exactly():
    data, blade, _ = ff.add_module(
        anchors_only("single_blade_cantilever"), "fixed_guided_blade", 3, 4
    )
    out, info = ff.connect(data, "base", f"{blade}.fixed_end")
    assert info == {"moved": {"instance_id": blade, "dx_mm": -3.0, "dy_mm": 16.0}, "gap_mm": 0.0}
    assert out["modules"][0]["x_mm"] == 0 and out["modules"][0]["y_mm"] == 20
    assert out["connections"] == []  # a join is the coincidence, as in the builder
    assert ("base", f"{blade}.fixed_end") in ff.joins(out)
    with pytest.raises(ff.EditError, match="base is an anchor and stays where it is"):
        ff.connect(data, f"{blade}.fixed_end", "base")
    recorded, _ = ff.connect(data, f"{blade}.fixed_end", "base", move="from", record=True)
    assert recorded["connections"][0]["from_endpoint"] == f"{blade}.fixed_end"
    with pytest.raises(ff.EditError, match="already have a connection record"):
        ff.connect(recorded, "base", f"{blade}.fixed_end", move="none", record=True)


@pytest.mark.parametrize(
    ("ends", "kwargs", "message"),
    [
        (("base", "blade.fixed_end"), {"move": "none"}, "are 20.000 mm apart"),
        (("base", "nowhere"), {}, "No anchor 'nowhere'. Anchors: base, drive, readout"),
        (("base", "blade.tip"), {}, "blade has no port 'blade.tip'. Ports: blade.fixed_end"),
        (("ghost.x", "base"), {}, "No module 'ghost'"),
        (("base", "drive"), {}, "Both ends are anchors"),
        (("blade.fixed_end", "blade.guided_end"), {}, "same module"),
        (("base", "base"), {}, "two different ends"),
        (("base", "blade.fixed_end"), {"via_connector_instance": "blade"}, "not a connector"),
    ],
)
def test_connect_refuses_bad_ends(ends, kwargs, message):
    data = anchors_only("single_blade_cantilever")
    data, _, _ = ff.add_module(data, "fixed_guided_blade", 0, 0, instance_id="blade")
    with pytest.raises(ff.EditError, match=message):
        ff.connect(data, *ends, **kwargs)


def test_disconnect_removes_records_only():
    data = example("single_blade_cantilever")
    joined, _ = ff.connect(data, "base", "blade.fixed_end", move="none", record=True)
    assert ff.disconnect(joined, "blade.fixed_end", "base")["connections"] == []
    with pytest.raises(ff.EditError, match="They are joined because they meet"):
        ff.disconnect(data, "base", "blade.fixed_end")
    with pytest.raises(ff.EditError, match="no connection record"):
        ff.disconnect(data, "drive", "blade.fixed_end")


def test_geometry_key_ignores_names_and_groups():
    data = example("parallel_guide")
    renamed, _ = ff.update_module(data, "left_blade", {"label": "other"})
    renamed["label"] = "renamed"
    renamed["groups"] = [{"id": "g", "label": "g", "instance_ids": ["left_blade", "right_blade"]}]
    assert ff.geometry_key(renamed) == ff.geometry_key(data)
    thicker, _ = ff.update_module(data, "left_blade", {"parameters": {"thickness_mm": 0.6}})
    assert ff.geometry_key(thicker) != ff.geometry_key(data)


# ---------------------------------------------------------------------------
# The MCP tools
# ---------------------------------------------------------------------------


def test_edit_tools_are_listed_and_described():
    async def script(client):
        tools = {t.name: t for t in (await client.list_tools()).tools}
        described = _ok(await client.call_tool("describe_brief", {}))
        families = _ok(await client.call_tool("list_families", {}))
        return tools, described, families

    tools, described, families = session(script)
    assert set(tools) >= EDIT_TOOLS
    assert all(tools[name].description for name in EDIT_TOOLS)
    assert set(families["freeform"]["tools"]) >= EDIT_TOOLS
    modules = {m["module_id"]: m for m in described["freeform"]["modules"]}
    assert set(modules) == set(MODULE_REGISTRY)
    blade = modules["fixed_guided_blade"]
    assert [p["id"] for p in blade["ports"]] == ["fixed_end", "guided_end"]
    length = next(p for p in blade["parameters"] if p["name"] == "length_mm")
    assert length["units"] == "mm" and length["default"] == 30


def test_freeform_new_from_each_source():
    async def script(client):
        made = [
            _ok(await client.call_tool("freeform_new", {"example_id": "parallel_guide"})),
            _ok(
                await client.call_tool(
                    "freeform_new", {"composition": anchors_only("parallel_guide")}
                )
            ),
            _ok(
                await client.call_tool(
                    "freeform_new", {"width_mm": 80, "height_mm": 60, "label": "plate"}
                )
            ),
        ]
        listed = _ok(await client.call_tool("freeform_get", {}))
        errors = [
            await client.call_tool("freeform_new", {}),
            await client.call_tool("freeform_new", {"example_id": "x", "width_mm": 3}),
            await client.call_tool("freeform_new", {"width_mm": 80}),
            await client.call_tool("freeform_new", {"example_id": "no_such"}),
            await client.call_tool("freeform_new", {"composition": {"modules": []}}),
        ]
        return made, listed, errors

    made, listed, errors = session(script)
    assert [m["design_id"] for m in made] == ["freeform-1", "freeform-2", "freeform-3"]
    assert made[0]["composition"] == example("parallel_guide")
    assert made[2]["composition"]["envelope"] == {"width_mm": 80, "height_mm": 60}
    assert made[2]["composition"]["label"] == "plate"
    for m in made:
        assert m["revision"] == 1 and m["validation"]["label"] == "Unchecked"
        assert m["builder_validation"]["state"] == "Awaiting validation"
        opens_unchanged(m["composition"])
    assert [d["modules"] for d in listed["designs"]] == [3, 0, 0]
    texts = [_error(e) for e in errors]
    assert "Give one of example_id" in texts[0] and "Give one of" in texts[1]
    assert "Give one of" in texts[2]
    assert "not found (HTTP 404)" in texts[3]
    assert "invalid composition: missing 'envelope'" in texts[4]


def test_each_edit_tool_reports_ports_joins_and_revision():
    async def script(client):
        new = _ok(
            await client.call_tool(
                "freeform_new", {"composition": anchors_only("single_blade_cantilever")}
            )
        )
        d = {"design_id": new["design_id"]}
        added = _ok(
            await client.call_tool(
                "freeform_add_module",
                {**d, "module_id": "fixed_guided_blade", "x_mm": 5, "y_mm": 5},
            )
        )
        connected = _ok(
            await client.call_tool(
                "freeform_connect",
                {**d, "from_endpoint": "base", "to_endpoint": "fixed_guided_blade_1.fixed_end"},
            )
        )
        updated = _ok(
            await client.call_tool(
                "freeform_update_module",
                {**d, "instance_id": "fixed_guided_blade_1", "parameters": {"length_mm": 25}},
            )
        )
        recorded = _ok(
            await client.call_tool(
                "freeform_connect",
                {
                    **d,
                    "from_endpoint": "base",
                    "to_endpoint": "fixed_guided_blade_1.fixed_end",
                    "move": "none",
                    "record": True,
                },
            )
        )
        dropped = _ok(
            await client.call_tool(
                "freeform_disconnect",
                {**d, "from_endpoint": "base", "to_endpoint": "fixed_guided_blade_1.fixed_end"},
            )
        )
        removed = _ok(
            await client.call_tool(
                "freeform_remove_module", {**d, "instance_id": "fixed_guided_blade_1"}
            )
        )
        got = _ok(await client.call_tool("freeform_get", d))
        return added, connected, updated, recorded, dropped, removed, got

    added, connected, updated, recorded, dropped, removed, got = session(script)
    assert [r["revision"] for r in (added, connected, updated, recorded, dropped, removed)] == [
        2,
        3,
        4,
        5,
        6,
        7,
    ]
    assert added["instance_id"] == "fixed_guided_blade_1"
    assert added["ports"][0] == {
        "ref": "fixed_guided_blade_1.fixed_end",
        "role": "mount",
        "x_mm": 5.0,
        "y_mm": 5.0,
    }
    assert connected["moved"] == {
        "instance_id": "fixed_guided_blade_1",
        "dx_mm": -5.0,
        "dy_mm": 15.0,
    }
    assert ["base", "fixed_guided_blade_1.fixed_end"] in connected["joins_added"]
    # Default length 30 mm reaches the drive and readout anchors at x = 30 mm.
    assert ["drive", "fixed_guided_blade_1.guided_end"] in connected["joins_added"]
    # Shortening the blade pulls its free end off those anchors.
    assert ["drive", "fixed_guided_blade_1.guided_end"] in updated["joins_removed"]
    assert len(recorded["composition"]["connections"]) == 1
    assert dropped["composition"]["connections"] == []
    assert removed["removed"] == "fixed_guided_blade_1"
    assert removed["composition"]["modules"] == []
    assert got["revision"] == 7 and got["ports"] == {}
    for result in (added, connected, updated, recorded, dropped, removed, got):
        opens_unchanged(result["composition"])
        assert result["validation"]["label"] == "Unchecked"


@pytest.mark.parametrize(
    ("tool", "arguments", "message"),
    [
        ("freeform_get", {"design_id": "freeform-9"}, "No design 'freeform-9'"),
        (
            "freeform_add_module",
            {"module_id": "blade", "x_mm": 0, "y_mm": 0},
            "Unknown module 'blade'",
        ),
        (
            "freeform_add_module",
            {"module_id": "lever", "x_mm": 0, "y_mm": 0, "parameters": {"arm": 3}},
            "lever has no parameter 'arm'",
        ),
        ("freeform_update_module", {"instance_id": "blade"}, "Give at least one field"),
        ("freeform_update_module", {"instance_id": "x", "x_mm": 1}, "No module 'x'"),
        ("freeform_update_module", {"instance_id": "blade", "x_mm": 0}, "changes nothing"),
        ("freeform_remove_module", {"instance_id": "x"}, "No module 'x'"),
        (
            "freeform_connect",
            {"from_endpoint": "base", "to_endpoint": "blade.tip"},
            "Ports: blade.fixed_end, blade.guided_end",
        ),
        (
            "freeform_disconnect",
            {"from_endpoint": "base", "to_endpoint": "blade.fixed_end"},
            "joined because they meet",
        ),
        (
            "freeform_update_module",
            {"instance_id": "blade", "x_mm": 1, "revision": 7},
            "is at revision 1, not 7",
        ),
    ],
)
def test_invalid_edits_are_clear_errors_and_change_nothing(tool, arguments, message):
    async def script(client):
        new = _ok(await client.call_tool("freeform_new", {"example_id": "single_blade_cantilever"}))
        refused = await client.call_tool(tool, {"design_id": new["design_id"], **arguments})
        after = _ok(await client.call_tool("freeform_get", {"design_id": new["design_id"]}))
        return new, refused, after

    new, refused, after = session(script)
    assert message in _error(refused)
    assert after["revision"] == 1 and after["composition"] == new["composition"]


def _rebuild_parallel_guide(client):
    """Build the parallel guide from its anchors with the edit tools."""

    async def call(tool, **arguments):
        return _ok(await client.call_tool(tool, {"design_id": "freeform-1", **arguments}))

    async def script():
        _ok(await client.call_tool("freeform_new", {"composition": anchors_only("parallel_guide")}))
        blade = {"module_id": "fixed_guided_blade", "rotation_deg": 90}
        params = {"length_mm": 20, "n_seg": 8}
        await call("freeform_add_module", **blade, x_mm=40, y_mm=40, parameters=params)
        await call("freeform_add_module", **blade, x_mm=50, y_mm=40, parameters=params)
        await call(
            "freeform_add_module",
            module_id="rigid_island",
            x_mm=0,
            y_mm=0,
            parameters={"width_mm": 20, "height_mm": 10},
        )
        await call(
            "freeform_connect", from_endpoint="baseA", to_endpoint="fixed_guided_blade_1.fixed_end"
        )
        await call(
            "freeform_connect", from_endpoint="baseB", to_endpoint="fixed_guided_blade_2.fixed_end"
        )
        return await call(
            "freeform_connect",
            from_endpoint="fixed_guided_blade_1.guided_end",
            to_endpoint="rigid_island_3.port_w",
        )

    return script()


def test_round_trip_create_edit_validate_and_open_in_the_builder():
    """M4 exit check: an edit of the geometry withdraws the earlier validation."""

    async def script(client):
        built = await _rebuild_parallel_guide(client)
        d = {"design_id": "freeform-1"}
        checked = _ok(await client.call_tool("validate_freeform", d))
        renamed = _ok(
            await client.call_tool(
                "freeform_update_module",
                {**d, "instance_id": "rigid_island_3", "label": "stage"},
            )
        )
        thicker = _ok(
            await client.call_tool(
                "freeform_update_module",
                {
                    **d,
                    "instance_id": "fixed_guided_blade_1",
                    "parameters": {"thickness_mm": 0.55},
                },
            )
        )
        got = _ok(await client.call_tool("freeform_get", d))
        rechecked = _ok(await client.call_tool("validate_freeform", d))
        return built, checked, renamed, thicker, got, rechecked

    built, checked, renamed, thicker, got, rechecked = session(script)
    # The last connect also brought the island's east port onto the right blade.
    assert ["fixed_guided_blade_2.guided_end", "rigid_island_3.port_e"] in built["joins_added"]
    composition = built["composition"]
    opens_unchanged(composition)
    target = example("parallel_guide")
    for mine, theirs in zip(composition["modules"], target["modules"], strict=True):
        assert {k: mine[k] for k in ("x_mm", "y_mm", "rotation_deg", "parameters")} == {
            k: theirs[k] for k in ("x_mm", "y_mm", "rotation_deg", "parameters")
        }
    # The same Validate as the builder, on the same body as the route.
    audit = server.builder_validate(composition)
    assert checked["audit"] == audit and audit["badge"] == "audit-valid"
    assert checked["validation"]["label"] == "Verified"
    assert checked["builder_validation"] == {
        "state": "Current geometry",
        "current": True,
        "verified": True,
        "last": {"revision": 7, "process": "wire_edm", "label": "Verified", "status": "pass"},
    }
    # A name is not geometry: the builder keeps the validation current.
    assert renamed["builder_validation"]["verified"] is True
    assert renamed["validation"]["label"] == "Verified"
    # A thickness edit is: the validation becomes historical and nothing is verified.
    for result in (thicker, got):
        assert result["builder_validation"]["state"] == "Historical · rerun validation"
        assert result["builder_validation"]["verified"] is False
        assert result["validation"]["label"] == "Unchecked"
        assert result["validation"]["status"] != "pass"
    assert rechecked["revision"] == 9 and rechecked["builder_validation"]["current"] is True
    assert got["joins"] and set(got["ports"]) == {
        "fixed_guided_blade_1",
        "fixed_guided_blade_2",
        "rigid_island_3",
    }


def test_validation_of_an_older_geometry_is_not_kept(monkeypatch):
    """An edit that lands while Validate runs: the result describes the old geometry."""
    started, release = threading.Event(), threading.Event()
    real = server._builder_audit

    def slow_audit(*args, **kwargs):
        started.set()
        release.wait(30)
        return real(*args, **kwargs)

    monkeypatch.setattr(server, "_builder_audit", slow_audit)

    async def script(client):
        new = _ok(await client.call_tool("freeform_new", {"example_id": "single_blade_cantilever"}))
        d = {"design_id": new["design_id"]}
        results = {}

        async def validate():
            results["checked"] = _ok(await client.call_tool("validate_freeform", d))

        async with anyio.create_task_group() as tg:
            tg.start_soon(validate)
            await anyio.to_thread.run_sync(started.wait, 30)
            results["edited"] = _ok(
                await client.call_tool(
                    "freeform_update_module",
                    {**d, "instance_id": "blade", "parameters": {"thickness_mm": 0.45}},
                )
            )
            release.set()
        results["got"] = _ok(await client.call_tool("freeform_get", d))
        return results

    results = session(script)
    assert results["checked"]["revision"] == 1
    assert results["checked"]["validation"]["label"] == "Verified"
    assert results["got"]["revision"] == 2
    assert results["got"]["builder_validation"]["state"] == "Awaiting validation"


def test_validate_freeform_takes_a_composition_or_a_design():
    async def script(client):
        return [
            await client.call_tool("validate_freeform", {}),
            await client.call_tool(
                "validate_freeform",
                {"design_id": "freeform-1", "composition": example("parallel_guide")},
            ),
            await client.call_tool("validate_freeform", {"design_id": "freeform-1"}),
        ]

    for refused in session(script)[:2]:
        assert "Give either a composition or a design_id" in _error(refused)
    assert "No design 'freeform-1'" in _error(session(script)[2])


# Resolve Node once: Windows cannot start a bare "node" from subprocess (WinError 2).
NODE = shutil.which("node")


@pytest.mark.skipif(NODE is None, reason="needs Node.js")
def test_the_builder_page_accepts_the_edited_composition():
    """Run checkComposition() and geometryKey() of freeform-project.js on the results."""

    async def script(client):
        built = await _rebuild_parallel_guide(client)
        renamed = _ok(
            await client.call_tool(
                "freeform_update_module",
                {"design_id": "freeform-1", "instance_id": "rigid_island_3", "label": "stage"},
            )
        )
        moved = _ok(
            await client.call_tool(
                "freeform_update_module",
                {"design_id": "freeform-1", "instance_id": "rigid_island_3", "y_mm": 26},
            )
        )
        return built["composition"], renamed["composition"], moved["composition"]

    built, renamed, moved = session(script)
    runner = """
const {readFileSync} = require("node:fs");
const vm = require("node:vm");
const source = readFileSync(process.argv[1], "utf8")
  .replace("return {register,", "return {checkComposition, register,");
const project = vm.runInThisContext(source + "\\nfreeformProject;");
const [built, renamed, moved] = JSON.parse(readFileSync(0, "utf8"));
for (const c of [built, renamed, moved]) project.checkComposition(c);
const key = project.geometryKey;
console.log(JSON.stringify([key(built) === key(renamed), key(built) === key(moved)]));
"""
    assert "return {register," in PROJECT_JS.read_text()
    done = subprocess.run(
        [NODE, "-e", runner, str(PROJECT_JS)],
        input=json.dumps([built, renamed, moved]),
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    # The builder's own key agrees with geometry_key(): a name is not geometry, a move is.
    assert json.loads(done.stdout) == [True, False]
    assert ff.geometry_key(built) == ff.geometry_key(renamed) != ff.geometry_key(moved)
