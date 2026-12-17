"""Render the material left between the pivot slots using the solved beam field."""

from math import cos, hypot, radians, sin

from .modules.cross_spring_pivot import _local_solid, _p, _pad_y


def pivot_preview(module, owned, rest, displacement, rotation):
    """Sample both edges of each leaf and move the two pads as rigid sections."""
    params = module.parameters
    pad_edge = _pad_y(params) - _p(params)["blade_width_mm"]
    theta = radians(module.rotation_deg or 0)
    c, s = cos(theta), sin(theta)
    pads = {}
    leaves = []
    for name, a, b in owned:
        if name.endswith("_port_ground"):
            pads[-1] = b
        elif name.endswith("_port_body"):
            pads[1] = b
        else:
            leaves.append((a, b))
    if len(pads) != 2 or not leaves:
        return None

    def world(x, y):
        return module.x_mm + c * x - s * y, module.y_mm + s * x + c * y

    def at_node(node, x, y):
        # Linearized rotation keeps displacement proportional to the slider.
        nx, ny = rest[node]
        dx, dy = displacement[node]
        return x + dx - rotation[node] * (y - ny), y + dy + rotation[node] * (x - nx)

    def move(point):
        x, y = world(*point)
        if abs(point[1]) >= pad_edge - 1e-8:
            return at_node(pads[1 if point[1] > 0 else -1], x, y)

        # Interpolate translations and section rotations along the closest leaf.
        def project(pair):
            a, b = pair
            ax, ay = rest[a]
            bx, by = rest[b]
            vx, vy = bx - ax, by - ay
            t = ((x - ax) * vx + (y - ay) * vy) / (vx * vx + vy * vy)
            t = min(1.0, max(0.0, t))
            return hypot(x - ax - t * vx, y - ay - t * vy), t, a, b

        _, t, a, b = min(map(project, leaves))
        ax, ay = at_node(a, x, y)
        bx, by = at_node(b, x, y)
        return ax + t * (bx - ax), ay + t * (by - ay)

    def sample(ring):
        points = []
        for (x, y), (u, v) in zip(ring.coords, list(ring.coords)[1:], strict=False):
            # Keep straight pad edges intact. Sample the diagonal leaf edges.
            steps = 12 if abs(x - u) > 1e-8 and abs(y - v) > 1e-8 else 1
            points.extend((x + (u - x) * i / steps, y + (v - y) * i / steps) for i in range(steps))
        return points + points[:1]

    solid = _local_solid(params)
    parts = getattr(solid, "geoms", [solid])
    result = {}
    for key, rings in (
        ("outline", [p.exterior for p in parts]),
        ("holes", [ring for p in parts for ring in p.interiors]),
    ):
        local = [sample(ring) for ring in rings]
        result[key] = [[world(*p) for p in ring] for ring in local]
        result["deformed_" + key] = [[move(p) for p in ring] for ring in local]
    return result
