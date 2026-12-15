"""Exercise the shared-budget search on real slotted geometry with a fake solver."""

from collections import Counter

from shapely import from_wkb

from flexure_designer_gen3.builder.stage_competition import rivals
from flexure_designer_gen3.builder.stage_evolution import topology
from flexure_designer_gen3.builder.stage_explore import explore, explore_rivals
from flexure_designer_gen3.builder.stage_interfaces import StageInterfaces, contacts
from flexure_designer_gen3.builder.stage_layout import build
from flexure_designer_gen3.builder.stage_optimize import StockVariant, _geometry, _passing
from flexure_designer_gen3.builder.stage_stock import StockProfile

from .test_stage_optimize import SOURCE, SPEC, _fake_solve


def test_spreads_screening_before_joint_sizing_and_recipes_replay():
    calls = []

    def solve(spec, pattern, profile, quick):
        calls.append((pattern, profile, quick))
        result = _fake_solve(spec, pattern, profile, quick)
        if pattern.nested:
            result["plate"]["force"] *= 0.4
            result["plate"]["spread"] *= 1.4
        return result

    alternatives = explore_rivals(SPEC, SOURCE, [])
    events = list(explore(SPEC, SOURCE, 0.25, "force", alternatives, solve=solve))
    result = events[-1]["result"]
    baseline = rivals(SPEC, SOURCE, [])
    n = len(baseline)
    assert result["budget"] == {"screening": 9 + 3 * n, "refined": 3 + min(n, 3)}
    attempted = Counter("screening" if quick else "refined" for _, _, quick in calls)
    assert result["solves"] == attempted
    assert all(attempted[k] <= v for k, v in result["budget"].items())
    assert [event["done"] for event in events[:-1]] == list(range(len(result["trials"])))
    assert calls[0] == (SOURCE, StockProfile(), False)
    screening = [(p, v) for p, v, quick in calls if quick]
    assert [p for p, _ in screening[: n + 1]] == [SOURCE, *baseline.values()]
    assert any(
        p not in baseline.values() and p != SOURCE and v != StockProfile() for p, v in screening
    )
    assert {topology(p) for p, _ in screening} == {
        topology(p) for p in (SOURCE, *baseline.values())
    }

    rebuilt = explore_rivals(SPEC, SOURCE, [])
    assert rebuilt == alternatives
    option = result["options"][result["recommended"]]
    assert rebuilt[option["variant"]["layout"]].nested
    assert result["control"] != result["recommended"]
    assert _passing(result["options"][result["control"]])
    outlines = set()
    for finalist in result["options"]:
        if not _passing(finalist):
            continue
        variant = StockVariant.model_validate(finalist["variant"])
        pattern = rebuilt[variant.layout] if variant.layout else SOURCE
        _, shape = _geometry(SPEC, pattern, variant, 0.25)
        outlines.add(from_wkb(shape).normalize().wkb)
        assert (pattern, variant.profile, False) in calls
    assert len(outlines) == sum(bool(_passing(o)) for o in result["options"])


def test_fixed_contacts_and_direction_hold_and_unknown_meshes_cannot_win():
    interface = StageInterfaces(mode="fixed", contacts=contacts(SPEC, build(SPEC, SOURCE)))
    spec = SPEC.model_copy(
        update={
            "orientation": "fixed",
            "stack_angle": SOURCE.stack_angle,
            "crank_direction": "outward",
            "guidance": "straight",
            "interfaces": interface,
        }
    )

    def solve(spec, pattern, profile, quick):
        assert pattern.outward and not pattern.nested and pattern.stack_angle == SOURCE.stack_angle
        assert contacts(spec, build(spec, pattern)) == interface.contacts
        result = _fake_solve(spec, pattern, profile, quick)
        if not quick and (pattern != SOURCE or profile != StockProfile()):
            result["plate"]["rotation"] *= 10
            result["unresolved"] = ["motion clearance"]
        return result

    events = list(
        explore(spec, SOURCE, 0.25, "rotation", explore_rivals(spec, SOURCE, []), solve=solve)
    )
    result = events[-1]["result"]
    assert result["recommended"] == result["control"] == 0
    assert len(result["options"]) > 1
    assert any(t["reason"] == "motion clearance" for t in result["trials"])
    assert any(t["status"] == "Inconclusive" for t in result["trials"])


def test_drawing_and_solver_rejections_are_recorded():
    def solve(spec, pattern, profile, quick):
        raise TimeoutError("plate timed out")

    alternatives = explore_rivals(SPEC, SOURCE, [])
    result = list(explore(SPEC, SOURCE, 0.25, "rotation", alternatives, solve=solve))[-1]["result"]
    assert result["recommended"] is None
    assert result["screened"] == 0
    assert any(t["reason"] == "plate timed out" for t in result["trials"])
    assert all(t["reason"] for t in result["trials"])
    rejected = list(explore(SPEC, SOURCE, 2, "rotation", alternatives, solve=_fake_solve))[-1][
        "result"
    ]
    assert rejected["solves"]["screening"] == 0
    assert rejected["recommended"] is None
    assert any(t["status"] == "Drawing flagged" for t in rejected["trials"])
