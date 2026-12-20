"""Ids in a composition file are short plain tokens, never markup (issue #94)."""

import copy

import pytest
from fastapi.testclient import TestClient

from flexure_designer_gen3 import server
from flexure_designer_gen3.builder.composition import composition_from_dict

MARKUP = "<img src=x onerror=alert(1)>"


def design() -> dict:
    return {
        "envelope": {"width_mm": 100, "height_mm": 80},
        "modules": [{
            "instance_id": "bA", "module_id": "rigid_island", "x_mm": 40, "y_mm": 40,
            "parameters": {"width_mm": 20, "height_mm": 10},
            "extra_snap_points": [{"id": "user_1", "local_x_mm": 1, "local_y_mm": 2,
                                   "region_id": "body"}],
        }],
        "anchors": [{
            "id": "mount_1", "role": "mount", "x_mm": 40, "y_mm": 40, "ground": "bolted",
            "bolt_holes": [{"id": "mount_1_bolt_1", "x_mm": 40, "y_mm": 40}],
        }],
        "groups": [{"id": "group-1", "label": "Any <b>text</b>", "instance_ids": ["bA"]}],
        "connections": [{"from_endpoint": "bA.center", "to_endpoint": "mount_1"}],
        "mounting_holes": [{"id": "mh_0", "x_mm": 5, "y_mm": 5}],
    }


PATHS = [
    ("modules", 0, "instance_id"),
    ("modules", 0, "module_id"),
    ("modules", 0, "extra_snap_points", 0, "id"),
    ("modules", 0, "extra_snap_points", 0, "region_id"),
    ("anchors", 0, "id"),
    ("anchors", 0, "role"),
    ("anchors", 0, "bolt_holes", 0, "id"),
    ("groups", 0, "id"),
    ("connections", 0, "from_endpoint"),
    ("connections", 0, "to_endpoint"),
    ("connections", 0, "via_connector_instance"),
    ("mounting_holes", 0, "id"),
]


def with_value(path, value) -> dict:
    data = copy.deepcopy(design())
    target = data
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    return data


def test_plain_ids_load_and_labels_stay_free_text():
    comp = composition_from_dict(design())
    assert comp.modules[0].instance_id == "bA"
    assert comp.connections[0].from_endpoint == "bA.center"
    assert comp.groups[0].label == "Any <b>text</b>"


@pytest.mark.parametrize("path", PATHS, ids=lambda p: ".".join(map(str, p)))
def test_markup_in_an_id_is_refused(path):
    with pytest.raises(ValueError, match="id"):
        composition_from_dict(with_value(path, MARKUP))


@pytest.mark.parametrize("value", ["", "a b", "a'b", 'a"b', "a\n", "é", "x" * 129, 7, None])
def test_only_short_tokens_are_ids(value):
    with pytest.raises(ValueError, match="anchor id"):
        composition_from_dict(with_value(("anchors", 0, "id"), value))


def test_the_server_answers_400():
    client = TestClient(server.app)
    response = client.post("/api/builder/validate", json=with_value(("anchors", 0, "id"), MARKUP))
    assert response.status_code == 400
    assert "anchor id" in response.json()["detail"]
