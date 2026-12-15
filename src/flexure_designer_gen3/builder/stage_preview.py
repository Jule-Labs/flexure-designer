"""Linear stage motion for Freeform copies with an embedded piezo drive."""

from math import dist

from .fe_preview import _chord_transform, _port_positions_for_module
from .freeform_tune import prepare
from .registry import MODULE_REGISTRY, resolve_model
from .stage_profile_beam import profiled_beam
from .stage_search import _evaluate, body_transforms


def _rigid(spec, center, dx, dy, angle):
    """Transform local displacements to the displayed fixed-face orientation."""
    cx, cy = spec.world(*center)
    mx, my = spec.world(center[0] + dx, center[1] + dy)
    if spec.fixed in ("left", "top"):
        angle = -angle

    def move(x, y):
        return mx + x - cx - angle * (y - cy), my + y - cy + angle * (x - cx)

    return move


def _module_motion(spec, layout, solved, displacement):
    transforms = body_transforms(solved, displacement)
    motion = {
        "stage_" + name.replace(" ", "_"): _rigid(spec, *fit[1:])
        for name, fit in zip(solved.bodies, transforms, strict=True)
    }
    rest, delta = {}, {}
    for node in solved.model.nodes:
        x, y = spec.world(node.x_mm, node.y_mm)
        u, v = displacement[node.name]
        mx, my = spec.world(node.x_mm + u, node.y_mm + v)
        rest[node.name] = (x, y)
        delta[node.name] = (mx - x, my - y)

    # Profiled links have extra beam stations. Walk each physical web up to
    # its original endpoint, in the same order used by to_composition().
    elements = iter(e for e in solved.model.elements if e.family == "web")
    for number, (_, end, *_) in enumerate(layout.web_paths(spec.depth), 1):
        chain = []
        for element in elements:
            chain.append((element.name, element.node_a, element.node_b))
            if rest[element.node_b] == spec.world(*end):
                break
        else:
            raise ValueError("The beam stations do not match the linked flexures.")
        motion[f"stage_web_{number}"] = _chord_transform(chain, rest, delta)
    return motion, delta


def _part(module, motion):
    key = module.instance_id
    if module.module_id == "rigid_island" or key.endswith(("_a", "_b", "_center")):
        key = key.rsplit("_", 1)[0]
    move = motion[key]
    render = resolve_model(MODULE_REGISTRY[module.module_id].geometry_model)
    rings = render(module.parameters, module.x_mm, module.y_mm, module.rotation_deg)["outline"]
    ports = _port_positions_for_module(module)
    for port in ports:
        port["deformed_x_mm"], port["deformed_y_mm"] = move(port["world_x_mm"], port["world_y_mm"])
    return {
        "instance_id": module.instance_id,
        "module_id": module.module_id,
        "deformed_outline_world": [[move(x, y) for x, y in ring] for ring in rings],
        "port_positions": ports,
    }


def _stacks(spec, layout, delta, reading):
    for index, stack in enumerate(layout.actuators or (layout,)):
        if layout.actuators:
            corners = stack.corners
            sample = reading["stacks"][index]
        else:
            x, y, right, top = layout.stack
            corners = ((x, y), (right, y), (right, top), (x, top))
            sample = reading
        # Both ends can move. A footprint follows the two solved pad translations.
        ends = (stack.drive, stack.reaction)
        yield {
            "corners": [spec.world(*point) for point in corners],
            "offsets": [
                delta[min(ends, key=lambda node: dist(point, layout.position(node)))]
                for point in corners
            ],
            "extension_mm": sample["input_mm"],
            "force_n": sample["force"],
        }


def piezo_preview(request, pattern):
    """Solve once at rated free stroke. The client scales this linear response."""
    if not request.source or request.source.spec.drive != "piezo":
        raise ValueError("Choose a linked piezo stage.")
    spec = request.source.spec
    composition, model, values = prepare(request, pattern)
    _, layout = model.sized(values)
    solved = profiled_beam(layout, spec.depth) if model.profile else layout
    result = _evaluate(spec, solved, nonlinear=False)
    motion, delta = _module_motion(spec, layout, solved, result["displacement"])
    travel = result["travel_mm"]
    side = max((sample["dx"] for sample in result["samples"]), key=abs)
    horizontal = spec.fixed in ("left", "right")
    return {
        "preview_model": "piezo_beam",
        "audit_badge": "preview-caveat",
        "warnings": ["Linear piezo beam estimate"],
        "output_displacement_mm": travel,
        "rail_offset_mm": delta[solved.model.output_port],
        "drive_offset_mm": delta[solved.drive],
        "gain_output_over_input": travel / spec.stroke,
        "parasitic_x_mm": 0 if horizontal else side,
        "parasitic_y_mm": side if horizontal else 0,
        "stacks": list(_stacks(spec, layout, delta, result)),
        "per_module": [_part(part, motion) for part in composition.modules],
    }
