"""External interfaces constrain all stage builds, including slotted stock."""

from dataclasses import replace
from math import hypot

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from shapely import box

from flexure_designer_gen3.builder.stage_interfaces import Contact, StageInterfaces, contacts
from flexure_designer_gen3.builder.stage_layout import StageSpec, build
from flexure_designer_gen3.builder.stage_search import identifier, search
from flexure_designer_gen3.builder.stage_stock import slotted
from flexure_designer_gen3.server import app

from .test_stage_profiles import CRANKS, _crank
from .test_stage_search import MIRROR


def _with(s, **settings):
    return StageSpec(**{**s.model_dump(), "interfaces": settings})


def _zone(x, y):
    return {"x": x, "y": y, "width": 1, "height": 1}


@pytest.mark.parametrize("face", ["bottom", "top", "left", "right"])
def test_locked_external_tip_and_keepouts_in_world_coordinates(face):
    width, height = (130, 52) if face in ("top", "bottom") else (52, 130)
    s = StageSpec(fixed=face, width=width, height=height)
    p = replace(MIRROR, family="single", link=0)
    x, y = s.world(54, 9)
    target = Contact(x=x, y=y)
    locked = _with(s, mode="fixed", contacts=[target])
    assert contacts(locked, build(locked, p)) == (target,)
    assert identifier(locked, p) != identifier(s, p)
    assert hash(locked) == hash(StageSpec.model_validate_json(locked.model_dump_json()))
    with pytest.raises(ValueError, match="keep-out"):
        build(_with(s, mode="fixed", contacts=[target], keepouts=[_zone(x, y)]), p)


def test_allowance_can_move_the_arm_away_from_an_obstruction():
    s = StageSpec(family="single")
    settings = {"contacts": [{"x": 69, "y": 8}], "keepouts": [_zone(69, 8)]}
    with pytest.raises(ValueError, match="keep-outs"):
        search(_with(s, mode="fixed", **settings))
    result, _ = search(_with(s, mode="bounded", dx=8, **settings))
    for item in result["candidates"]:
        (contact,) = item["contacts"]
        assert 0 < abs(contact["x"] - 69) <= 8 and contact["y"] == 8


def test_reproduces_evolved_pair_in_either_order_and_respects_both_seats():
    gain, p = CRANKS[0]
    spec, g = _crank(gain, p)
    s = spec.model_copy(update={"crank_direction": "auto"})
    pair = contacts(s, g)
    for c in pair:
        assert hypot(c.x - c.rx, c.y - c.ry) == pytest.approx(s.stack_length)
    lock = _with(s, mode="fixed", contacts=pair[::-1])
    result, _ = search(lock)
    for item in result["candidates"]:
        assert "Outward" in item["name"]
        for position, expected in zip(item["contacts"], pair, strict=True):
            assert position == pytest.approx(expected.model_dump(), abs=1e-6)
    with pytest.raises(ValueError, match="placement"):
        build(lock, replace(p, inset=0))
    c = pair[0]
    with pytest.raises(ValueError, match="keep-out"):
        build(_with(s, keepouts=[_zone((c.x + c.rx) / 2, (c.y + c.ry) / 2)]), p)


def test_angle_limit_and_stationary_seat_are_independent():
    target = Contact(x=40, y=40, rx=40, ry=10)
    spec = StageInterfaces(mode="bounded", dx=2, dy=2, angle=1, contacts=[target])
    assert spec.matches(Contact(x=41, y=40, rx=41, ry=10), target)
    assert not spec.matches(Contact(x=40, y=40, rx=41, ry=10), target)
    assert not spec.matches(Contact(x=40, y=40, rx=40, ry=7), target)


def test_slotted_stock_preserves_reserved_space_and_single_stack_rejected():
    s = StageSpec()
    g = build(s, MIRROR)
    region = box(7, 6, 8, 7)
    assert slotted(s, g).polygon.covers(region)
    empty = _with(s, keepouts=[_zone(7, 6)])
    assert slotted(empty, build(empty, MIRROR)).polygon.disjoint(region)
    stack = StageSpec(drive="piezo")
    g = build(stack, MIRROR)
    (c,) = contacts(stack, g)
    assert c.y - c.ry == pytest.approx(stack.stack_length)
    assert c.y != g.position(g.drive)[1]
    with pytest.raises(ValueError, match="keep-out"):
        build(_with(stack, keepouts=[_zone(c.x, c.ry + 2)]), MIRROR)


@pytest.mark.parametrize(
    "bad",
    [
        {"mode": "fixed"},
        {"contacts": [{"x": 13, "y": 3}]},
        {"mode": "fixed", "contacts": [{"x": 10, "y": 7, "rx": 2}]},
        {"mode": "bounded", "contacts": [{"x": 131, "y": 15}]},
        {"keepouts": [_zone(130, 20)]},
        {"keepouts": [_zone(1, 1)] * 9},
        {"dx": "2"},
    ],
)
def test_bad_constraints_rejected(bad):
    with pytest.raises(ValidationError):
        StageSpec(interfaces=bad)


def test_placement_previews_and_plan_round_trip():
    client = TestClient(app)
    options = client.post("/api/stage/interfaces", json={}).json()["options"]
    assert options and all(item["path"].startswith("M") for item in options)
    data = {"mode": "fixed", "contacts": options[0]["contacts"]}
    response = client.post("/api/stage/plan", json={"interfaces": data})
    assert response.json()["interfaces"]["contacts"] == data["contacts"]
    assert (
        client.post("/api/stage/plan", json={"drive": "piezo", "interfaces": data}).status_code
        == 422
    )
