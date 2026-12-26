"""Builder composition data model — JSON-serializable, no embedded callables.

Per spec §4.2: persisted composition stores model ID strings, never function
references. Functions resolve via MODULE_REGISTRY at runtime.

Per spec §5.1: snap is a geometry rewrite to exact-coincident coordinates;
saved positions store the snapped (exact) values, not the original drag pose.
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any, Literal

from flexure_designer_gen3 import size_limits
from flexure_designer_gen3.builder.user_materials import load_definitions, used_materials

logger = logging.getLogger(__name__)

AnchorRole = Literal["mount", "input", "output"]

# Ids come from design files that other people write, and they go into pages, file names and
# messages. Accept only a short plain token (issue #94). Labels stay free text. Keep equal to
# validId in static/freeform-project.js.
ID_PATTERN = re.compile(r"[A-Za-z0-9_.:-]{1,128}")


def _id(value: Any, what: str) -> str:
    if not isinstance(value, str) or not ID_PATTERN.fullmatch(value):
        raise ValueError(f"{what} {str(value)[:60]!r} is not allowed. Use up to 128 letters, "
                         "digits and the characters _ . : -")
    return value


@dataclass(frozen=True)
class EnvelopeRect:
    """The user's plate-envelope bounding rectangle (mm)."""

    width_mm: float
    height_mm: float


@dataclass(frozen=True)
class MountingHole:
    """A bolt hole placed on the generated frame (mm)."""

    id: str
    x_mm: float
    y_mm: float
    diameter_mm: float = 3.2


MountGround = Literal["frame", "bolted"]

# Default ligament (mm) between a bolt hole on a ground island and the island's edge. It is
# the ligament of the generated corner frame holes, a 3.2 mm hole centred in the 8 mm frame
# band (fabrication.default_mounting_holes): (8.0 - 3.2) / 2. A geometry default, not a
# fastener edge-distance rule; the user sets it per mount.
DEFAULT_BOLT_EDGE_MM = 2.4


@dataclass(frozen=True)
class Anchor:
    """A problem-spec anchor placed on the canvas.

    mount: ground constraint (fixed reference point).
    input: where the actuator pushes; carries force vector + max stroke.
    output: where motion is measured; carries motion-axis hint + parasitic budget.
    """

    id: str
    role: AnchorRole
    x_mm: float
    y_mm: float
    # role=input only:
    force_n: float = 0.0
    force_axis: Literal["x", "y"] = "y"  # +x or +y direction (sign flips via sign convention)
    max_stroke_mm: float = 0.0
    # role=output only:
    motion_axis: Literal["x", "y"] = "y"
    parasitic_budget_mm: float = 0.0
    # role=mount only:
    pin_dofs: tuple[Literal["x", "y", "rz"], ...] = ("x", "y", "rz")
    # role=mount only, slot plates (issue #28). "frame": the mount is grounded through the
    # plate frame (the historical behaviour). "bolted": the user chose to bolt the plate piece
    # around the mount to the base. Its holes are ``bolt_holes`` (world mm). The slot plate
    # keeps that piece only when every hole passes the geometry checks in
    # fabrication.refine_slot_plate; ``bolt_head_diameter_mm`` is the head or washer diameter
    # used for the clearance check (0 = not set, the island is then rejected) and
    # ``bolt_edge_mm`` the minimum ligament from a hole to the island edge.
    ground: MountGround = "frame"
    bolt_holes: tuple[MountingHole, ...] = ()
    bolt_head_diameter_mm: float = 0.0
    bolt_edge_mm: float = DEFAULT_BOLT_EDGE_MM


@dataclass(frozen=True)
class ModuleInstance:
    """A placed module instance on the canvas."""

    instance_id: str            # unique within the composition
    module_id: str              # key into MODULE_REGISTRY
    x_mm: float                 # world position of the module's local origin
    y_mm: float
    rotation_deg: float = 0.0   # CCW rotation about the module's local origin
    parameters: dict[str, float] = field(default_factory=dict)  # name -> value
    sign_flip: bool = False     # if True, flip the module's output sign at this instance
    mirror_x: bool = False      # if True, reflect the module in its local x-axis before world transform
    label: str | None = None    # optional user-visible name; None means use default display
    extra_snap_points: tuple[dict, ...] = ()
    # Each entry: {"id": "user_1", "local_x_mm": float, "local_y_mm": float}
    # Coords are in the module's local frame; world coords computed at runtime.


@dataclass(frozen=True)
class Group:
    """A named group of module instances — pure UX, no effect on audit/physics.

    Constraints (enforced at read time with warn-but-don't-crash semantics):
    - Each instance_id must refer to an existing ModuleInstance in the Composition.
    - An instance_id may appear in at most one group.
    - No nested groups (instance_ids must be module IDs, not group IDs).
    """

    id: str
    label: str
    instance_ids: tuple[str, ...]


@dataclass(frozen=True)
class Connection:
    """An explicit connection between two ports (or port-and-anchor).

    Most connections are implicit (geometric coincidence after snap rewrite).
    This type is for the explicit-connector case where a connector module is
    inserted between two non-coincident endpoints.

    Per spec §5.1: no schematic-only wires; a Connection record without a
    backing connector instance_id is invalid in normal mode.
    """

    from_endpoint: str          # "<instance_id>.<port_id>" or "<anchor_id>"
    to_endpoint: str            # same format
    via_connector_instance: str | None = None  # instance_id of a connector module


@dataclass(frozen=True)
class Composition:
    """The full composition graph: envelope + anchors + modules + connections + groups."""

    envelope: EnvelopeRect
    anchors: tuple[Anchor, ...] = ()
    modules: tuple[ModuleInstance, ...] = ()
    connections: tuple[Connection, ...] = ()
    groups: tuple[Group, ...] = ()
    mounting_holes: tuple[MountingHole, ...] = ()
    label: str = ""
    snap_tolerance_mm: float = 0.5
    input_stroke_tolerance_frac: float = 0.05  # ±5% of declared, per spec §5.6 cond 8


# ---------------------------------------------------------------------------
# JSON serialization. Tuples become lists; round-trip preserves all fields.
# ---------------------------------------------------------------------------

def _anchor_to_dict(a: Anchor) -> dict[str, Any]:
    d = {
        "id": a.id,
        "role": a.role,
        "x_mm": a.x_mm,
        "y_mm": a.y_mm,
        "force_n": a.force_n,
        "force_axis": a.force_axis,
        "max_stroke_mm": a.max_stroke_mm,
        "motion_axis": a.motion_axis,
        "parasitic_budget_mm": a.parasitic_budget_mm,
        "pin_dofs": list(a.pin_dofs),
    }
    # Written only for a non-default mount ground, so frame-grounded files stay byte-identical.
    if a.ground != "frame" or a.bolt_holes:
        d["ground"] = a.ground
        d["bolt_holes"] = [_mounting_hole_to_dict(h) for h in a.bolt_holes]
        d["bolt_head_diameter_mm"] = a.bolt_head_diameter_mm
        d["bolt_edge_mm"] = a.bolt_edge_mm
    return d


def _anchor_from_dict(d: dict[str, Any]) -> Anchor:
    ground = d.get("ground", "frame")
    if ground not in ("frame", "bolted"):
        raise ValueError(
            f"anchor {d.get('id')!r}: ground must be 'frame' or 'bolted', not {ground!r}")
    return Anchor(
        id=_id(d["id"], "anchor id"),
        role=_id(d["role"], "anchor role id"),
        x_mm=float(d["x_mm"]),
        y_mm=float(d["y_mm"]),
        force_n=float(d.get("force_n", 0.0)),
        force_axis=d.get("force_axis", "y"),
        max_stroke_mm=float(d.get("max_stroke_mm", 0.0)),
        motion_axis=d.get("motion_axis", "y"),
        parasitic_budget_mm=float(d.get("parasitic_budget_mm", 0.0)),
        pin_dofs=tuple(d.get("pin_dofs", ["x", "y", "rz"])),
        ground=ground,
        bolt_holes=tuple(_mounting_hole_from_dict(h) for h in d.get("bolt_holes", [])),
        bolt_head_diameter_mm=float(d.get("bolt_head_diameter_mm", 0.0)),
        bolt_edge_mm=float(d.get("bolt_edge_mm", DEFAULT_BOLT_EDGE_MM)),
    )


def _module_to_dict(m: ModuleInstance) -> dict[str, Any]:
    return {
        "instance_id": m.instance_id,
        "module_id": m.module_id,
        "x_mm": m.x_mm,
        "y_mm": m.y_mm,
        "rotation_deg": m.rotation_deg,
        "parameters": dict(m.parameters),
        "sign_flip": m.sign_flip,
        "mirror_x": m.mirror_x,
        "label": m.label,
        "extra_snap_points": [dict(sp) for sp in m.extra_snap_points],
    }


def _module_from_dict(d: dict[str, Any]) -> ModuleInstance:
    raw_esp = d.get("extra_snap_points", [])
    return ModuleInstance(
        instance_id=_id(d["instance_id"], "module id"),
        module_id=_id(d["module_id"], "module type id"),
        x_mm=float(d["x_mm"]),
        y_mm=float(d["y_mm"]),
        rotation_deg=float(d.get("rotation_deg", 0.0)),
        # String params (e.g. "material", written by with_material) must survive the
        # serialization boundary as-is -- only coerce values that AREN'T already strings
        # to float. Coercing every value crashes on `float("pla")` (final-review Important).
        parameters={k: (v if isinstance(v, str) else float(v))
                    for k, v in d.get("parameters", {}).items()},
        sign_flip=bool(d.get("sign_flip", False)),
        mirror_x=bool(d.get("mirror_x", False)),
        label=d.get("label", None),
        extra_snap_points=tuple(
            (
                {"id": _id(sp["id"], "snap point id"),
                 "local_x_mm": float(sp["local_x_mm"]),
                 "local_y_mm": float(sp["local_y_mm"]),
                 **({"region_id": _id(sp["region_id"], "region id")} if sp.get("region_id") is not None else {})}
            )
            for sp in raw_esp
        ),
    )


def _connection_to_dict(c: Connection) -> dict[str, Any]:
    return {
        "from_endpoint": c.from_endpoint,
        "to_endpoint": c.to_endpoint,
        "via_connector_instance": c.via_connector_instance,
    }


def _connection_from_dict(d: dict[str, Any]) -> Connection:
    via = d.get("via_connector_instance")
    return Connection(
        from_endpoint=_id(d["from_endpoint"], "connection endpoint id"),
        to_endpoint=_id(d["to_endpoint"], "connection endpoint id"),
        via_connector_instance=None if via is None else _id(via, "connector module id"),
    )


def _group_to_dict(g: Group) -> dict[str, Any]:
    return {
        "id": g.id,
        "label": g.label,
        "instance_ids": list(g.instance_ids),
    }


def _group_from_dict(d: dict[str, Any], known_instance_ids: set[str]) -> Group | None:
    """Deserialize a group dict.

    Skips instance_ids that don't exist in *known_instance_ids* (warns but
    doesn't crash — graceful degradation for stale / edited JSON).
    Returns None if after filtering no valid instance_ids remain (no empty
    groups allowed).
    """
    raw_ids: list[str] = d.get("instance_ids", [])
    valid_ids: list[str] = []
    for iid in raw_ids:
        if iid in known_instance_ids:
            valid_ids.append(iid)
        else:
            logger.warning(
                "Group %r references unknown instance_id %r — skipping that member.",
                d.get("id"),
                iid,
            )
    if not valid_ids:
        logger.warning("Group %r has no valid instance_ids after filtering; dropping group.", d.get("id"))
        return None
    return Group(
        id=_id(d["id"], "group id"),
        label=d.get("label", d["id"]),
        instance_ids=tuple(valid_ids),
    )


def _mounting_hole_to_dict(m: MountingHole) -> dict[str, Any]:
    return {"id": m.id, "x_mm": m.x_mm, "y_mm": m.y_mm, "diameter_mm": m.diameter_mm}


def _mounting_hole_from_dict(d: dict[str, Any]) -> MountingHole:
    return MountingHole(
        id=_id(d["id"], "hole id"),
        x_mm=float(d["x_mm"]),
        y_mm=float(d["y_mm"]),
        diameter_mm=float(d.get("diameter_mm", 3.2)),
    )


def composition_to_dict(c: Composition) -> dict[str, Any]:
    out = {
        "schema_version": 1,
        "kind": "builder_composition",
        "envelope": {"width_mm": c.envelope.width_mm, "height_mm": c.envelope.height_mm},
        "anchors": [_anchor_to_dict(a) for a in c.anchors],
        "modules": [_module_to_dict(m) for m in c.modules],
        "connections": [_connection_to_dict(x) for x in c.connections],
        "groups": [_group_to_dict(g) for g in c.groups],
        "mounting_holes": [_mounting_hole_to_dict(m) for m in c.mounting_holes],
        "label": c.label,
        "snap_tolerance_mm": c.snap_tolerance_mm,
        "input_stroke_tolerance_frac": c.input_stroke_tolerance_frac,
    }
    # Issue #45: a user-supplied material travels with the design. Other designs keep
    # their earlier form.
    user = used_materials(c)
    if user:
        out["user_materials"] = [m.definition() for m in user]
    return out


def _check_size(d: dict[str, Any]) -> None:
    """Refuse a composition larger than the size limits before any of it is built (#96)."""
    limits = size_limits.current()

    def items(container: dict[str, Any], key: str) -> list:
        value = container.get(key) or []
        if not isinstance(value, list):
            raise ValueError(f"{key} must be a list")
        return value

    problems = [
        limits.excess(name, len(items(d, key)), "composition has ")
        for name, key in (("max_modules", "modules"), ("max_anchors", "anchors"),
                          ("max_connections", "connections"), ("max_groups", "groups"),
                          ("max_mounting_holes", "mounting_holes"))
    ]
    for m in items(d, "modules"):
        if isinstance(m, dict):
            problems.append(limits.excess(
                "max_snap_points", len(items(m, "extra_snap_points")),
                f"module {m.get('instance_id')!r} has "))
    for a in items(d, "anchors"):
        if isinstance(a, dict):
            problems.append(limits.excess(
                "max_bolt_holes", len(items(a, "bolt_holes")), f"anchor {a.get('id')!r} has "))
    problems = [p for p in problems if p]
    if problems:
        raise ValueError("; ".join(problems))


def composition_from_dict(d: dict[str, Any]) -> Composition:
    _check_size(d)
    env_d = d["envelope"]
    modules = tuple(_module_from_dict(x) for x in d.get("modules", []))
    known_ids: set[str] = {m.instance_id for m in modules}
    load_definitions(d.get("user_materials"), modules)

    # Warn on duplicate group membership across groups.
    claimed: dict[str, str] = {}  # instance_id -> first group id that claimed it
    raw_groups = d.get("groups", [])
    valid_groups: list[Group] = []
    for gd in raw_groups:
        grp = _group_from_dict(gd, known_ids)
        if grp is None:
            continue
        deduped: list[str] = []
        for iid in grp.instance_ids:
            if iid in claimed:
                logger.warning(
                    "instance_id %r already belongs to group %r; ignoring duplicate membership in group %r.",
                    iid,
                    claimed[iid],
                    grp.id,
                )
            else:
                claimed[iid] = grp.id
                deduped.append(iid)
        if deduped:
            valid_groups.append(Group(id=grp.id, label=grp.label, instance_ids=tuple(deduped)))

    return Composition(
        envelope=EnvelopeRect(width_mm=float(env_d["width_mm"]), height_mm=float(env_d["height_mm"])),
        anchors=tuple(_anchor_from_dict(x) for x in d.get("anchors", [])),
        modules=modules,
        connections=tuple(_connection_from_dict(x) for x in d.get("connections", [])),
        groups=tuple(valid_groups),
        mounting_holes=tuple(_mounting_hole_from_dict(x) for x in d.get("mounting_holes", [])),
        label=d.get("label", ""),
        snap_tolerance_mm=float(d.get("snap_tolerance_mm", 0.5)),
        input_stroke_tolerance_frac=float(d.get("input_stroke_tolerance_frac", 0.05)),
    )


def composition_to_json(c: Composition) -> str:
    return json.dumps(composition_to_dict(c), allow_nan=False, indent=2, sort_keys=False)


def composition_from_json(text: str) -> Composition:
    return composition_from_dict(json.loads(text))
