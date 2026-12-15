"""Automatic support placement, including the limits shown on the canvas."""

from itertools import product

import pytest
from fastapi.testclient import TestClient

from flexure_designer_gen3.builder.placement import PlacementRequest, placement
from flexure_designer_gen3.builder.point_layout import Point, Points, resolve_points
from flexure_designer_gen3.builder.supports import propose_supports
from flexure_designer_gen3.server import app

DEFAULT = {"axis": "y", "width": 130, "height": 52, "ratio": 15}


def _contains(zones, x, y):
    return any(z["x_min"] <= x <= z["x_max"] and z["y_min"] <= y <= z["y_max"] for z in zones)


def test_endpoint_blocks_only_bad_points_and_suggests_a_reachable_repair():
    client = TestClient(app)
    path = "/api/studio/placement"
    data = {**DEFAULT, "tool": "input"}
    assert client.post(path, json={**data, "tool": "a"}).status_code == 422
    assert client.post(path, json={**data, "ratio": "15"}).status_code == 422
    first = client.post(path, json=data).json()
    assert _contains(first["zones"], 39, 15)
    assert not _contains(first["zones"], 39, 14.99)
    data.update(tool="output", other={"x": 39, "y": 12})
    blocked = client.post(path, json=data).json()
    assert blocked["zones"] == []
    assert blocked["repair"] == {"role": "input", "x": 39, "y": 15}
    data["other"]["y"] = blocked["repair"]["y"]
    result = client.post(path, json=data).json()
    assert _contains(result["zones"], 13, 34)
    assert _contains(result["zones"], 39, 20.01)
    assert not _contains(result["zones"], 39, 20)
    # Straight arms can go closer to the edge than folded returns.
    assert _contains(result["zones"], 13, 39)
    assert not _contains(result["zones"], 39, 39)
    assert result["repair"] is None
    small = client.post(path, json={**data, "height": 25}).json()
    assert small["zones"] == [] and small["repair"] is None


@pytest.mark.parametrize("axis", ["x", "y"])
@pytest.mark.parametrize("reverse", [True, False])
def test_first_hinge_adapts_to_space_and_reports_the_correct_edge(axis, reverse):
    opts = {**DEFAULT, "axis": axis, "width": 52, "height": 52}

    def ports(distance):
        def port(u, v):
            v = 52 - v if reverse else v
            return Point(x=u, y=v) if axis == "y" else Point(x=v, y=u)

        drive, readout = port(33, distance), port(13, 34)
        return Points(a=drive, b=readout, input=drive, output=readout)

    for distance, hinge in [(15, 4), (16, 5), (19, 6)]:
        points = ports(distance)
        for proposal in propose_supports(points, **opts):
            assert proposal.input == points.input and proposal.output == points.output
            assert resolve_points(proposal, **opts).hinge1 == hinge
    with pytest.raises(ValueError) as error:
        propose_supports(ports(12), **opts)
    limit = "at most 37" if reverse else "at least 15"
    edge = {"x": ("left", "right"), "y": ("bottom", "top")}[axis][reverse]
    assert f"input {axis.upper()} to {limit} mm" in str(error.value)
    assert f"from the {edge} edge" in str(error.value)


def _corners(zones):
    for zone in zones:
        for i, j in product(("min", "max"), repeat=2):
            yield Point(x=zone["x_" + i], y=zone["y_" + j])


@pytest.mark.parametrize("axis", ["x", "y"])
@pytest.mark.parametrize("ratio", [1, 15])
@pytest.mark.parametrize("tool", ["input", "output"])
def test_both_placement_orders_leave_resolvable_second_points(axis, ratio, tool):
    other = "input" if tool == "output" else "output"
    for width, height in [(130, 52), (36.55, 35.55), (45, 38)]:
        options = {"axis": axis, "ratio": ratio, "width": width, "height": height}
        first = placement(PlacementRequest(**options, tool=tool))
        assert first["zones"]
        for a in _corners(first["zones"]):
            second = placement(PlacementRequest(**options, tool=other, other=a))
            assert second["zones"]
            for b in _corners(second["zones"]):
                if ratio == 1:
                    assert getattr(a, axis) == getattr(b, axis)
                points = Points(a=a, b=b, **{tool: a, other: b})
                proposals = propose_supports(points, **options)
                resolve_points(proposals[0], **options)
