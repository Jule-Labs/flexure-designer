"""Create and edit Freeform compositions outside the builder page (issue #63).

Every edit returns a composition in the builder's file format: the
``composition_to_dict`` form that ``/api/builder/validate`` reads and the
builder's "Load JSON" opens. Each result goes through the same parser as the
builder routes and must survive a second parse unchanged. It must also pass the
checks that ``freeform-project.js`` applies when the builder opens a project.

The edits mirror the builder page:

* a new module takes the catalog defaults (``placeModule()``) and the design's
  flexure material (``freeformMaterial.inherit()``);
* removing a module removes its connections and its group memberships
  (``removeModule()``);
* a join is two ports, or a port and an anchor, at the same point. Connecting
  moves one module so that its port lands exactly on the other end, the
  same exact-coincidence rewrite as the builder's snap (spec section 5.1).

Parameters outside a module's range are allowed, as in the builder's number
field, and reported as notes. The engineering checks stay in
``/api/builder/validate``. An edit only changes geometry.

This module adds no mechanics.
"""

from __future__ import annotations

import copy
import json
import math
import re
from typing import Any

from flexure_designer_gen3.builder.composition import (
    composition_from_dict,
    composition_to_dict,
)
from flexure_designer_gen3.builder.connectivity import (
    build_connectivity_graph,
    resolve_all_port_worlds,
)
from flexure_designer_gen3.builder.materials import COMPLIANT_MODULE_IDS, find_material
from flexure_designer_gen3.builder.registry import MODULE_REGISTRY

# Keys of the builder's saved composition. The last two are written by "Save JSON"
# and kept as they are: the interfaces brief and the tuning settings.
_KEYS = {
    "schema_version",
    "kind",
    "envelope",
    "anchors",
    "modules",
    "connections",
    "groups",
    "mounting_holes",
    "label",
    "snap_tolerance_mm",
    "input_stroke_tolerance_frac",
    "user_materials",
}
_CARRIED = ("interface_brief", "flexure_tuning")
# validId() in freeform-project.js.
_VALID_ID = re.compile(r"[A-Za-z0-9_.:-]+")
# New instance ids must not contain "." because a port reference is "<instance>.<port>".
_INSTANCE_ID = re.compile(r"[A-Za-z0-9_:-]+")
_PARAM_TEXT = re.compile(r"[A-Za-z0-9_. -]+")
# Names on Object.prototype, which validId() refuses.
_JS_PROTOTYPE = frozenset(
    {
        "constructor",
        "__defineGetter__",
        "__defineSetter__",
        "hasOwnProperty",
        "__lookupGetter__",
        "__lookupSetter__",
        "isPrototypeOf",
        "propertyIsEnumerable",
        "toString",
        "valueOf",
        "__proto__",
        "toLocaleString",
    }
)
# The builder's join tolerance: audit.py builds its graph with snap_tol_mm=0.05.
JOIN_TOL_MM = 0.05


class EditError(ValueError):
    """An edit was refused. The message says why and what to change."""


def _valid_id(value: Any) -> bool:
    return (
        isinstance(value, str)
        and _VALID_ID.fullmatch(value) is not None
        and value not in _JS_PROTOTYPE
    )


def _finite(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value)


def check_builder_file(data: dict[str, Any]) -> None:
    """The checks of checkComposition() in static/freeform-project.js, with messages."""
    envelope = data.get("envelope")
    if not isinstance(envelope, dict) or not all(
        _finite(envelope.get(k)) and envelope[k] > 0 for k in ("width_mm", "height_mm")
    ):
        raise EditError("envelope needs a positive width_mm and height_mm.")
    for key in ("snap_tolerance_mm", "input_stroke_tolerance_frac"):
        if data.get(key) is not None and not _finite(data[key]):
            raise EditError(f"{key} must be a finite number.")
    for module in data.get("modules", []):
        name = module.get("instance_id")
        if not _valid_id(name) or not _valid_id(module.get("module_id")):
            raise EditError(f"Module {name!r}: ids may use letters, digits, _ . : and - only.")
        for key in ("x_mm", "y_mm", "rotation_deg"):
            if not _finite(module.get(key)):
                raise EditError(f"Module {name}: {key} must be a finite number.")
        for key, value in module.get("parameters", {}).items():
            if not _valid_id(key):
                raise EditError(f"Module {name}: parameter name {key!r} is not allowed.")
            if not (_finite(value) or (isinstance(value, str) and _PARAM_TEXT.fullmatch(value))):
                raise EditError(f"Module {name}: {key} must be a finite number.")
        for point in module.get("extra_snap_points", []):
            if not _valid_id(point.get("id")) or not all(
                _finite(point.get(k)) for k in ("local_x_mm", "local_y_mm")
            ):
                raise EditError(f"Module {name}: invalid extra snap point {point!r}.")
    for anchor in data.get("anchors", []):
        name = anchor.get("id")
        if not _valid_id(name):
            raise EditError(f"Anchor {name!r}: ids may use letters, digits, _ . : and - only.")
        if anchor.get("role") not in ("mount", "input", "output"):
            raise EditError(f"Anchor {name}: role must be mount, input or output.")
        if not all(_finite(anchor.get(k)) for k in ("x_mm", "y_mm")):
            raise EditError(f"Anchor {name}: x_mm and y_mm must be finite numbers.")
        for key in ("force_axis", "motion_axis"):
            if anchor.get(key) not in (None, "x", "y"):
                raise EditError(f"Anchor {name}: {key} must be x or y.")
        for key in ("max_stroke_mm", "force_n", "parasitic_budget_mm"):
            if anchor.get(key) is not None and not _finite(anchor[key]):
                raise EditError(f"Anchor {name}: {key} must be a finite number.")
    for connection in data.get("connections", []):
        via = connection.get("via_connector_instance")
        if not all(_valid_id(connection.get(k)) for k in ("from_endpoint", "to_endpoint")) or (
            via is not None and not _valid_id(via)
        ):
            raise EditError(f"Invalid connection {connection!r}.")
    for group in data.get("groups", []):
        if not _valid_id(group.get("id")) or not all(
            _valid_id(i) for i in group.get("instance_ids", [])
        ):
            raise EditError(f"Invalid group {group.get('id')!r}.")
    for hole in data.get("mounting_holes", []):
        if not _valid_id(hole.get("id")) or not all(_finite(hole.get(k)) for k in ("x_mm", "y_mm")):
            raise EditError(f"Invalid mounting hole {hole.get('id')!r}.")


def canonical(data: Any) -> dict[str, Any]:
    """Parse a composition as the builder routes do and return its saved form.

    Raises EditError for anything the routes or the builder page would refuse,
    or that would not survive a second load unchanged."""
    if not isinstance(data, dict):
        raise EditError("A composition is a JSON object.")
    unknown = sorted(set(data) - _KEYS - set(_CARRIED))
    if unknown:
        raise EditError(f"Unknown composition keys: {', '.join(unknown)}.")
    if not isinstance(data.get("modules", []), list) or not isinstance(
        data.get("anchors", []), list
    ):
        raise EditError("modules and anchors must be lists.")
    ids = [m.get("instance_id") for m in data.get("modules", []) if isinstance(m, dict)]
    duplicate = sorted({i for i in ids if ids.count(i) > 1})
    if duplicate:
        raise EditError(f"Duplicate module instance_id: {', '.join(map(str, duplicate))}.")
    anchors = [a.get("id") for a in data.get("anchors", []) if isinstance(a, dict)]
    clash = sorted({str(a) for a in anchors if anchors.count(a) > 1 or a in ids})
    if clash:
        raise EditError(f"Duplicate anchor id: {', '.join(clash)}.")
    try:
        out = composition_to_dict(composition_from_dict(data))
    except KeyError as exc:
        raise EditError(f"invalid composition: missing {exc}") from exc
    except (TypeError, ValueError, AttributeError) as exc:
        raise EditError(f"invalid composition: {exc}") from exc
    check_builder_file(out)
    if composition_to_dict(composition_from_dict(out)) != out:
        raise EditError("The composition does not load unchanged in the builder.")
    for key in _CARRIED:
        if data.get(key) is not None:
            out[key] = copy.deepcopy(data[key])
    return out


def geometry_key(data: dict[str, Any]) -> str:
    """geometryKey() in static/freeform-project.js.

    The builder keeps a validation current while this key is unchanged: names,
    groups and stored material definitions do not count."""
    skip = {"label", "groups", "modules", "schema_version", "kind", "user_materials", *_CARRIED}
    geometry = {k: v for k, v in data.items() if k not in skip}
    geometry["modules"] = [
        {k: v for k, v in m.items() if k != "label"} for m in data.get("modules", [])
    ]
    return json.dumps(_js_numbers(geometry), sort_keys=True, separators=(",", ":"))


def _js_numbers(value: Any) -> Any:
    """JSON numbers as JavaScript sees them: 8 and 8.0 are the same value."""
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, dict):
        return {k: _js_numbers(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_js_numbers(v) for v in value]
    return value


def catalog_entry(module_id: str) -> Any:
    entry = MODULE_REGISTRY.get(module_id)
    if entry is None:
        raise EditError(
            f"Unknown module {module_id!r}. Choose one of: {', '.join(sorted(MODULE_REGISTRY))}."
        )
    return entry


def _material_ids(modules: list[dict[str, Any]]) -> list[str]:
    """used() in static/freeform-material.js."""
    return sorted(
        {
            m["parameters"].get("material", "spring_steel")
            for m in modules
            if m["module_id"] in COMPLIANT_MODULE_IDS or "material" in m["parameters"]
        }
    )


def _parameters(
    entry: Any, given: dict[str, Any], data: dict[str, Any], instance_id: str
) -> tuple[dict[str, Any], list[str]]:
    """Check parameter names and values. Returns them with notes on range and band."""
    specs = {p.name: p for p in entry.parameters}
    out: dict[str, Any] = {}
    notes: list[str] = []
    for name, value in given.items():
        if name == "material" and entry.id in COMPLIANT_MODULE_IDS:
            user = {d.get("id") for d in data.get("user_materials") or []}
            if not isinstance(value, str) or (find_material(value) is None and value not in user):
                raise EditError(
                    f"{instance_id}: unknown material {value!r}. list_families lists the "
                    "materials; a user material needs its definition in user_materials."
                )
            out[name] = value
            continue
        spec = specs.get(name)
        if spec is None:
            allowed = list(specs) + (["material"] if entry.id in COMPLIANT_MODULE_IDS else [])
            raise EditError(
                f"{instance_id}: {entry.id} has no parameter {name!r}. "
                f"Parameters: {', '.join(allowed)}."
            )
        if not _finite(value):
            raise EditError(f"{instance_id}: {name} must be a finite number ({spec.units}).")
        out[name] = float(value)
        low, high = spec.validated_band
        if not spec.min <= value <= spec.max:
            notes.append(
                f"{instance_id}.{name} = {value:g} {spec.units} is outside the module range "
                f"{spec.min:g}–{spec.max:g} {spec.units}."
            )
        elif not low <= value <= high:
            notes.append(
                f"{instance_id}.{name} = {value:g} {spec.units} is outside the validated band "
                f"{low:g}–{high:g} {spec.units}."
            )
    return out, notes


def _check_flags(mirror_x: Any, sign_flip: Any, label: Any) -> None:
    if not isinstance(mirror_x, bool) or not isinstance(sign_flip, bool):
        raise EditError("mirror_x and sign_flip must be true or false.")
    if label is not None and not isinstance(label, str):
        raise EditError("label must be text or null.")


def _next_instance_id(data: dict[str, Any], module_id: str) -> str:
    """`${module_id}_${n}` as placeModule(), numbered like nextSerial() on load."""
    taken = {m["instance_id"] for m in data["modules"]} | {a["id"] for a in data["anchors"]}
    serial = 1
    for name in taken:
        tail = re.search(r"_(\d+)$", name)
        if tail:
            serial = max(serial, int(tail.group(1)) + 1)
    return f"{module_id}_{serial}"


def _module(data: dict[str, Any], instance_id: str) -> dict[str, Any]:
    for m in data["modules"]:
        if m["instance_id"] == instance_id:
            return m
    names = ", ".join(m["instance_id"] for m in data["modules"]) or "none"
    raise EditError(f"No module {instance_id!r}. Modules: {names}.")


def add_module(
    data: dict[str, Any],
    module_id: str,
    x_mm: float,
    y_mm: float,
    *,
    rotation_deg: float = 0.0,
    parameters: dict[str, Any] | None = None,
    instance_id: str | None = None,
    mirror_x: bool = False,
    sign_flip: bool = False,
    label: str | None = None,
) -> tuple[dict[str, Any], str, list[str]]:
    """Place a catalog module. Returns (composition, instance id, notes)."""
    entry = catalog_entry(module_id)
    _check_flags(mirror_x, sign_flip, label)
    data = copy.deepcopy(data)
    if instance_id is None:
        instance_id = _next_instance_id(data, module_id)
    elif not isinstance(instance_id, str) or not _INSTANCE_ID.fullmatch(instance_id):
        raise EditError("instance_id may use letters, digits, _ : and - only (no dot).")
    taken = {m["instance_id"] for m in data["modules"]} | {a["id"] for a in data["anchors"]}
    if instance_id in taken:
        raise EditError(f"{instance_id!r} is already used in this composition.")
    params = {p.name: p.default for p in entry.parameters}
    used = _material_ids(data["modules"])
    if module_id in COMPLIANT_MODULE_IDS and len(used) == 1 and used[0] != "spring_steel":
        params["material"] = used[0]
    changed, notes = _parameters(entry, parameters or {}, data, instance_id)
    params.update(changed)
    for key, value in (("x_mm", x_mm), ("y_mm", y_mm), ("rotation_deg", rotation_deg)):
        if not _finite(value):
            raise EditError(f"{key} must be a finite number.")
    data["modules"].append(
        {
            "instance_id": instance_id,
            "module_id": module_id,
            "x_mm": x_mm,
            "y_mm": y_mm,
            "rotation_deg": rotation_deg,
            "parameters": params,
            "sign_flip": sign_flip,
            "mirror_x": mirror_x,
            "label": label,
            "extra_snap_points": [],
        }
    )
    return canonical(data), instance_id, notes


def update_module(
    data: dict[str, Any], instance_id: str, changes: dict[str, Any]
) -> tuple[dict[str, Any], list[str]]:
    """Move, rotate, mirror, rename or change parameters of one module.

    ``changes`` holds only the fields to change. Parameters merge into the
    current ones."""
    data = copy.deepcopy(data)
    module = _module(data, instance_id)
    allowed = {"x_mm", "y_mm", "rotation_deg", "parameters", "mirror_x", "sign_flip", "label"}
    unknown = sorted(set(changes) - allowed)
    if unknown:
        fields = ", ".join(sorted(allowed))
        raise EditError(f"Cannot change {', '.join(unknown)}. Fields: {fields}.")
    notes: list[str] = []
    for key, value in changes.items():
        if key == "parameters":
            entry = catalog_entry(module["module_id"])
            checked, notes = _parameters(entry, value, data, instance_id)
            module["parameters"] = {**module["parameters"], **checked}
        elif key in ("x_mm", "y_mm", "rotation_deg"):
            if not _finite(value):
                raise EditError(f"{key} must be a finite number.")
            module[key] = value
        else:
            module[key] = value
    _check_flags(module["mirror_x"], module["sign_flip"], module["label"])
    return canonical(data), notes


def remove_module(data: dict[str, Any], instance_id: str) -> dict[str, Any]:
    """removeModule() in the builder: also drops its connections and group places."""
    data = copy.deepcopy(data)
    _module(data, instance_id)
    data["modules"] = [m for m in data["modules"] if m["instance_id"] != instance_id]
    prefix = instance_id + "."
    data["connections"] = [
        c
        for c in data["connections"]
        if not c["from_endpoint"].startswith(prefix)
        and not c["to_endpoint"].startswith(prefix)
        and c.get("via_connector_instance") != instance_id
    ]
    groups = []
    for g in data["groups"]:
        members = [i for i in g["instance_ids"] if i != instance_id]
        if len(members) >= 2:
            groups.append({**g, "instance_ids": members})
    data["groups"] = groups
    return canonical(data)


def endpoints(data: dict[str, Any]) -> dict[str, tuple[float, float]]:
    """World position of every port and anchor (mm), by reference."""
    return resolve_all_port_worlds(composition_from_dict(data))


def module_ports(data: dict[str, Any], instance_id: str) -> list[dict[str, Any]]:
    """The ports of one module with roles and world positions (mm)."""
    module = _module(data, instance_id)
    entry = catalog_entry(module["module_id"])
    where = endpoints(data)
    out = []
    for port in entry.ports:
        ref = f"{instance_id}.{port.id}"
        if ref in where:
            role = port.role.value if hasattr(port.role, "value") else port.role
            x, y = where[ref]
            out.append({"ref": ref, "role": role, "x_mm": round(x, 6), "y_mm": round(y, 6)})
    for point in module.get("extra_snap_points", []):
        ref = f"{instance_id}.{point['id']}"
        if ref in where:
            x, y = where[ref]
            out.append({"ref": ref, "role": "snap", "x_mm": round(x, 6), "y_mm": round(y, 6)})
    return out


def joins(data: dict[str, Any]) -> set[tuple[str, str]]:
    """Coincident pairs and recorded connections, as the audit's graph sees them."""
    graph = build_connectivity_graph(composition_from_dict(data), snap_tol_mm=JOIN_TOL_MM)
    return {(min(a, b), max(a, b)) for a, b in graph.edges if a.split(".")[0] != b.split(".")[0]}


def _ref(data: dict[str, Any], ref: str, where: dict[str, tuple[float, float]]) -> None:
    if ref in where:
        return
    if not isinstance(ref, str) or "." not in ref:
        anchors = ", ".join(a["id"] for a in data["anchors"]) or "none"
        raise EditError(
            f"No anchor {ref!r}. Anchors: {anchors}. A module port is '<instance_id>.<port_id>'."
        )
    instance_id = ref.split(".", 1)[0]
    module = _module(data, instance_id)
    ports = [p["ref"] for p in module_ports(data, module["instance_id"])]
    raise EditError(f"{instance_id} has no port {ref!r}. Ports: {', '.join(ports)}.")


def connect(
    data: dict[str, Any],
    from_endpoint: str,
    to_endpoint: str,
    *,
    move: str = "to",
    record: bool = False,
    via_connector_instance: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Join two ends. Returns (composition, what moved).

    move="to" translates the module of ``to_endpoint`` so that port lands exactly on
    ``from_endpoint``; move="from" the reverse; move="none" moves nothing, so the
    two ends must already meet. Rotation is kept. With ``record`` an explicit
    Connection record is added, which the audit follows from the module of
    ``from_endpoint`` to the module of ``to_endpoint``."""
    data = copy.deepcopy(data)
    if move not in ("to", "from", "none"):
        raise EditError("move must be to, from or none.")
    if from_endpoint == to_endpoint:
        raise EditError("A connection needs two different ends.")
    where = endpoints(data)
    for ref in (from_endpoint, to_endpoint):
        _ref(data, ref, where)
    if "." not in from_endpoint and "." not in to_endpoint:
        raise EditError("Both ends are anchors. Connect a module port to an anchor.")
    if from_endpoint.split(".")[0] == to_endpoint.split(".")[0]:
        raise EditError("Both ends belong to the same module.")
    moved = None
    if move != "none":
        mover, target = to_endpoint, from_endpoint
        if move == "from":
            mover, target = target, mover
        if "." not in mover:
            raise EditError(
                f"{mover} is an anchor and stays where it is. Move the module at the other "
                f"end instead (move={'from' if move == 'to' else 'to'})."
            )
        module = _module(data, mover.split(".", 1)[0])
        dx = where[target][0] - where[mover][0]
        dy = where[target][1] - where[mover][1]
        module["x_mm"] = module["x_mm"] + dx
        module["y_mm"] = module["y_mm"] + dy
        moved = {
            "instance_id": module["instance_id"],
            "dx_mm": round(dx, 6),
            "dy_mm": round(dy, 6),
        }
    if via_connector_instance is not None:
        connector = _module(data, via_connector_instance)
        if not catalog_entry(connector["module_id"]).is_connector:
            raise EditError(f"{via_connector_instance} is not a connector module.")
    if record or via_connector_instance is not None:
        if any(
            {c["from_endpoint"], c["to_endpoint"]} == {from_endpoint, to_endpoint}
            for c in data["connections"]
        ):
            raise EditError("These ends already have a connection record.")
        data["connections"].append(
            {
                "from_endpoint": from_endpoint,
                "to_endpoint": to_endpoint,
                "via_connector_instance": via_connector_instance,
            }
        )
    data = canonical(data)
    where = endpoints(data)
    (fx, fy), (tx, ty) = where[from_endpoint], where[to_endpoint]
    gap = math.hypot(fx - tx, fy - ty)
    # No schematic-only wires (spec section 5.1, Connection in composition.py).
    if gap > JOIN_TOL_MM and via_connector_instance is None:
        raise EditError(
            f"{from_endpoint} and {to_endpoint} are {gap:.3f} mm apart. Joined ends must "
            f"meet within {JOIN_TOL_MM} mm: use move=to or move=from, or a connector module."
        )
    return data, {"moved": moved, "gap_mm": round(gap, 6)}


def disconnect(data: dict[str, Any], from_endpoint: str, to_endpoint: str) -> dict[str, Any]:
    """Remove the connection record between two ends (either direction)."""
    data = copy.deepcopy(data)
    pair = {from_endpoint, to_endpoint}
    kept = [c for c in data["connections"] if {c["from_endpoint"], c["to_endpoint"]} != pair]
    if len(kept) == len(data["connections"]):
        joined = (min(from_endpoint, to_endpoint), max(from_endpoint, to_endpoint)) in joins(data)
        raise EditError(
            "There is no connection record between these ends."
            + (
                " They are joined because they meet. Move one module with "
                "freeform_update_module to separate them."
                if joined
                else ""
            )
        )
    data["connections"] = kept
    return canonical(data)


def blank(width_mm: float, height_mm: float, label: str = "") -> dict[str, Any]:
    """An empty composition, as the builder's Clear leaves it."""
    return canonical({"envelope": {"width_mm": width_mm, "height_mm": height_mm}, "label": label})


__all__ = [
    "JOIN_TOL_MM",
    "EditError",
    "add_module",
    "blank",
    "canonical",
    "check_builder_file",
    "connect",
    "disconnect",
    "endpoints",
    "geometry_key",
    "joins",
    "module_ports",
    "remove_module",
    "update_module",
]
