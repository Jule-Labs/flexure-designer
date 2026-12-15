"""NEST operator: nest one flexure family inside another's moving body.

nest(outer, inner, host_body_id) places `inner` inside a moving body of `outer`,
re-grounds the inner to that body (its mounts become rigid attach points on the body
instead of world grounds), and returns one merged Composition.

Grounding-to-a-body needs no new physics: lowering grounds only via `mount` anchors
and merges fragments at coincident port terminals. So "ground the inner to the host
body" = drop the inner's mounts and add an `extra_snap_point` to the host at each
former mount location; the now-unpinned inner port merges into the host's FE node and
rides on the body. Full spec:
docs/superpowers/specs/2026-06-01-builder-nest-operator-design.md

Coupler geometry for mode='chained'
------------------------------------
Two paths are available:

  Hard-coded defaults (back-compat):
    coupler_len_mm defaults to _DEFAULT_COUPLER_LENGTH_MM (6.0 mm)
    coupler_t_mm defaults to _DEFAULT_COUPLER_THICKNESS_MM (0.2 mm)

  Explicit caller control:
    Pass float values directly; both length and thickness can be set
    independently via coupler_len_mm and coupler_t_mm.

  Stiffness-derived thickness (opt-in helper, NOT the default):
    Call derive_coupler_thickness_mm(outer, coupler_length_mm) to get a
    thickness whose axial stiffness E*A/L is ~30× the outer composition's
    output-stage stiffness k_out = F/u under a unit load.  The 30× factor
    is a starting heuristic: stiff enough in tension/compression to
    faithfully transmit the quasi-static force, soft enough in bending
    to decouple the outer's arc from the inner's input port.  Thread the
    return value in as coupler_t_mm if desired.
"""
from __future__ import annotations

import inspect
import math
from dataclasses import replace
from typing import Literal

from flexure_designer_gen3.builder.composition import Composition, EnvelopeRect, ModuleInstance
from flexure_designer_gen3.builder.registry import MODULE_REGISTRY, resolve_model

# ── Coupler hard-coded defaults (back-compat baseline) ───────────────────────
_DEFAULT_COUPLER_LENGTH_MM: float = 6.0
_DEFAULT_COUPLER_THICKNESS_MM: float = 0.2
# Axial-stiffness ratio target: coupler E*A/L ≈ _COUPLER_STIFFNESS_FACTOR × k_out.
# 30× is a heuristic: large enough to transmit force with <3% compliance error,
# small enough that the coupler's transverse bending stiffness (∝ t³) remains low
# relative to the outer's output stage (which is already thin).
_COUPLER_STIFFNESS_FACTOR: float = 30.0


def derive_coupler_thickness_mm(
    outer: Composition,
    coupler_length_mm: float = _DEFAULT_COUPLER_LENGTH_MM,
    *,
    out_of_plane_thickness_mm: float = 3.0,
    E_mpa: float = 200_000.0,
    stiffness_factor: float = _COUPLER_STIFFNESS_FACTOR,
) -> float:
    """Estimate a coupler thickness whose axial stiffness is ~`stiffness_factor` × k_out.

    k_out is measured by doing a linear solve on `outer` with a unit load at the
    output node and reading the output-axis displacement: k_out = F/u = 1/u_out.

    Coupler axial stiffness = E * A / L = E * (t * h) / L.
    Setting this equal to stiffness_factor * k_out and solving for t:

        t = stiffness_factor * k_out * L / (E * h)

    Parameters
    ----------
    outer:
        The outer Composition.  Must lower successfully and have a resolvable
        output anchor.
    coupler_length_mm:
        Intended coupler length (used for the A/L calculation). Defaults to
        the hardcoded nest() default (6.0 mm).
    out_of_plane_thickness_mm:
        Sheet-stock out-of-plane thickness h.  Defaults to 3.0 mm (the same
        value used by the coupler in _nest_chained).
    E_mpa:
        Young's modulus for the coupler material. Defaults to 200 GPa (spring
        steel, matching the fixed_guided_blade default).
    stiffness_factor:
        Axial stiffness multiple. Defaults to 30× (the module-level heuristic).

    Returns
    -------
    float
        Coupler thickness in mm, clamped to [0.05, 5.0] to stay within the
        fixed_guided_blade validated range.

    Notes
    -----
    This function does NOT change the nest() default.  It is a convenience
    helper for callers who want physics-informed coupler sizing, or for the
    search genome to use as a starting point.  To apply it::

        t = derive_coupler_thickness_mm(outer)
        result = nest(outer, inner, mode="chained", coupler_t_mm=t)
    """
    from flexure_designer_gen3.builder.lowering import lower_composition_to_model
    from flexure_designer_gen3.nonlinear_linear_solve import solve_linear_frame

    lo = lower_composition_to_model(outer)
    out_node, out_dof = lo.output_dof
    if not out_node:
        raise ValueError("outer composition has no resolvable output anchor; cannot derive k_out")

    res = solve_linear_frame(
        lo.model, loads=lo.base_loads, fixed_dofs=lo.fixed_dofs,
        moment_springs=getattr(lo.model, "pivot_moment_springs", ()),
    )
    u_out = res.displacements_mm[res.dof_map[out_node][out_dof]]
    if abs(u_out) < 1e-18:
        raise ValueError("outer output node does not deflect under unit input load; cannot derive k_out")

    k_out = 1.0 / abs(u_out)   # N/mm (base_loads is a unit load)
    h = out_of_plane_thickness_mm
    t = stiffness_factor * k_out * coupler_length_mm / (E_mpa * h)
    # Clamp to the blade's validated range.
    return max(0.05, min(5.0, t))


def _ground_centroid(inner: Composition) -> tuple[float, float]:
    mounts = [a for a in inner.anchors if a.role == "mount"]
    if not mounts:
        raise ValueError("inner has no mount anchors to re-ground")
    return (sum(a.x_mm for a in mounts) / len(mounts),
            sum(a.y_mm for a in mounts) / len(mounts))


def _rotate(px: float, py: float, cx: float, cy: float, deg: float) -> tuple[float, float]:
    th = math.radians(deg)
    c, s = math.cos(th), math.sin(th)
    dx, dy = px - cx, py - cy
    return (cx + c * dx - s * dy, cy + s * dx + c * dy)


def _place_inner(inner: Composition, *, pivot: tuple[float, float],
                 rot_deg: float, translate: tuple[float, float]) -> Composition:
    cx, cy = pivot
    tx, ty = translate

    def xf(px: float, py: float) -> tuple[float, float]:
        rx, ry = _rotate(px, py, cx, cy, rot_deg)
        return (rx + tx, ry + ty)

    new_mods = []
    for m in inner.modules:
        nx, ny = xf(m.x_mm, m.y_mm)
        new_mods.append(replace(m, x_mm=nx, y_mm=ny, rotation_deg=m.rotation_deg + rot_deg))
    new_ancs = []
    for a in inner.anchors:
        nx, ny = xf(a.x_mm, a.y_mm)
        new_ancs.append(replace(a, x_mm=nx, y_mm=ny))
    return replace(inner, modules=tuple(new_mods), anchors=tuple(new_ancs))


def _ns(prefix: str, ident: str) -> str:
    return f"{prefix}_{ident}"


def _namespace_inner(inner: Composition, prefix: str) -> Composition:
    def mod_ns(m):
        return replace(
            m, instance_id=_ns(prefix, m.instance_id),
            extra_snap_points=tuple({**sp, "id": _ns(prefix, sp["id"])}
                                    for sp in m.extra_snap_points))

    def ep_ns(ep: str) -> str:
        if "." in ep:
            inst, port = ep.split(".", 1)
            return f"{_ns(prefix, inst)}.{port}"
        return _ns(prefix, ep)

    def conn_ns(c):
        return replace(c, from_endpoint=ep_ns(c.from_endpoint), to_endpoint=ep_ns(c.to_endpoint),
                       via_connector_instance=(_ns(prefix, c.via_connector_instance)
                                               if c.via_connector_instance else None))

    def grp_ns(g):
        return replace(g, id=_ns(prefix, g.id),
                       instance_ids=tuple(_ns(prefix, i) for i in g.instance_ids))

    return replace(
        inner,
        modules=tuple(mod_ns(m) for m in inner.modules),
        anchors=tuple(replace(a, id=_ns(prefix, a.id)) for a in inner.anchors),
        connections=tuple(conn_ns(c) for c in inner.connections),
        groups=tuple(grp_ns(g) for g in inner.groups),
    )


def _host_supports_snap_points(host) -> bool:
    entry = MODULE_REGISTRY[host.module_id]
    analysis = resolve_model(entry.analysis_model)
    return "extra_snap_points" in inspect.signature(analysis).parameters


def _ground_inner_to_host(host, inner_placed: Composition):
    """Convert each inner mount to a host-local extra_snap_point; drop the mounts.

    Returns (updated_host, inner_without_mounts).
    """
    cx, cy = host.x_mm, host.y_mm
    th = math.radians(-host.rotation_deg)
    c, s = math.cos(th), math.sin(th)
    existing_ids = {sp["id"] for sp in host.extra_snap_points}
    new_snaps = []
    for a in inner_placed.anchors:
        if a.role != "mount":
            continue
        dx, dy = a.x_mm - cx, a.y_mm - cy
        lx, ly = c * dx - s * dy, s * dx + c * dy
        sid, base, k = f"snap_{a.id}", f"snap_{a.id}", 2
        while sid in existing_ids:
            sid = f"{base}_{k}"
            k += 1
        existing_ids.add(sid)
        new_snaps.append({"id": sid, "local_x_mm": lx, "local_y_mm": ly})
    updated_host = replace(host, extra_snap_points=host.extra_snap_points + tuple(new_snaps))
    inner_no_mounts = replace(
        inner_placed, anchors=tuple(a for a in inner_placed.anchors if a.role != "mount"))
    return updated_host, inner_no_mounts


def _single_anchor(comp: Composition, role: str, which: str):
    xs = [a for a in comp.anchors if a.role == role]
    if not xs:
        raise ValueError(f"{which} composition has no {role} anchor")
    if len(xs) > 1:
        raise ValueError(
            f"{which} composition has {len(xs)} {role} anchors; nest requires exactly one")
    return xs[0]


def _normalize_chained_coords(
    modules: tuple, anchors: tuple
) -> tuple[tuple, tuple]:
    """Rigidly translate modules and anchors so the minimum coordinate is >= 5.0 mm.

    Applied at the end of _nest_chained (all paths, including fold_deg=180 where
    coordinates can go negative after rotation).  Only translates when needed —
    when all coordinates are already >= 5.0 on both axes, no shift is applied.
    """
    all_x = [m.x_mm for m in modules] + [a.x_mm for a in anchors]
    all_y = [m.y_mm for m in modules] + [a.y_mm for a in anchors]
    min_x = min(all_x)
    min_y = min(all_y)
    dx = max(0.0, 5.0 - min_x)
    dy = max(0.0, 5.0 - min_y)
    if dx == 0.0 and dy == 0.0:
        return modules, anchors
    new_mods = tuple(replace(m, x_mm=m.x_mm + dx, y_mm=m.y_mm + dy) for m in modules)
    new_ancs = tuple(replace(a, x_mm=a.x_mm + dx, y_mm=a.y_mm + dy) for a in anchors)
    return new_mods, new_ancs


def _nest_chained(outer, inner, placement, input_from, output_from,
                  inner_prefix, coupler_len, coupler_t, fold_deg: float = 0.0,
                  lateral_offset_mm: float = 0.0):
    """Chain: couple the outer's output to the inner's input through a thin compliant
    coupler. Both stay world-grounded; the coupler (a thin fixed_guided_blade) transmits
    motion along the axis while bending off-axis to decouple the outer's arc.

    fold_deg=180 rotates the entire inner subtree 180° about the chain joint so it
    folds back over the upstream stage, halving footprint when clearance allows.
    The 180° rotation flips both input and output directions uniformly, leaving the
    displacement gain unchanged (physics fact: rotating a linear 2-port mechanism
    by 180° leaves its gain invariant).
    """
    if input_from is None:
        input_from = "outer"
    if output_from is None:
        output_from = "inner"
    if not any(a.role == "mount" for a in inner.anchors):
        raise ValueError("inner has no mount anchors to ground")
    outer_out = _single_anchor(outer, "output", "outer")
    inner_ns = _namespace_inner(inner, inner_prefix)
    inner_in = _single_anchor(inner_ns, "input", "inner")
    axis = outer_out.motion_axis
    if inner_in.force_axis != axis:
        raise ValueError(
            f"chained: outer output axis {axis!r} != inner input axis "
            f"{inner_in.force_axis!r}; use axis-matched recipes")
    ux, uy = (1.0, 0.0) if axis == "x" else (0.0, 1.0)
    # lateral_offset_mm shifts the inner PERPENDICULAR to the chain axis so a
    # downstream stage can clear the upstream body (a layout DOF, like fold_deg).
    # The coupler then runs diagonally from outer_out to the offset target; the
    # FE solves the angled blade truthfully (transmits along the chain, bends
    # off-axis).
    px_, py_ = -uy, ux
    target = (outer_out.x_mm + coupler_len * ux + lateral_offset_mm * px_,
              outer_out.y_mm + coupler_len * uy + lateral_offset_mm * py_)
    if placement is None:
        translate = (target[0] - inner_in.x_mm, target[1] - inner_in.y_mm)
        rot = fold_deg
    else:
        dx, dy, rot = placement
        translate = (dx, dy)
    inner_placed = _place_inner(inner_ns, pivot=(inner_in.x_mm, inner_in.y_mm),
                                rot_deg=rot, translate=translate)
    _cdx = target[0] - outer_out.x_mm
    _cdy = target[1] - outer_out.y_mm
    _clen = math.hypot(_cdx, _cdy)
    _crot = math.degrees(math.atan2(_cdy, _cdx))
    coupler = ModuleInstance(
        "coupler", "fixed_guided_blade", outer_out.x_mm, outer_out.y_mm,
        _crot,
        {"length_mm": _clen, "thickness_mm": coupler_t,
         "out_of_plane_thickness_mm": 3.0, "n_seg": 8}, label="coupler")
    modules_raw = outer.modules + (coupler,) + inner_placed.modules

    input_anchor = (_single_anchor(inner_placed, "input", "inner") if input_from == "inner"
                    else _single_anchor(outer, "input", "outer"))
    output_anchor = (_single_anchor(inner_placed, "output", "inner") if output_from == "inner"
                     else _single_anchor(outer, "output", "outer"))
    anchors_raw_list = [a for a in outer.anchors if a.role == "mount"]
    anchors_raw_list += [a for a in inner_placed.anchors if a.role == "mount"]
    anchors_raw_list += [input_anchor, output_anchor]
    anchors_raw = tuple(anchors_raw_list)

    # Normalize: shift all coordinates so min >= 5.0 mm on each axis.
    # This is always applied (no-op when coordinates are already >= 5.0) so that
    # fold_deg=180 designs that go negative are shifted back into positive territory.
    modules, anchors = _normalize_chained_coords(modules_raw, anchors_raw)

    pts = [(m.x_mm, m.y_mm) for m in modules] + [(a.x_mm, a.y_mm) for a in anchors]
    maxx = max(p[0] for p in pts) + 10.0
    maxy = max(p[1] for p in pts) + 10.0
    return Composition(
        envelope=EnvelopeRect(width_mm=max(maxx, outer.envelope.width_mm),
                              height_mm=max(maxy, outer.envelope.height_mm)),
        anchors=anchors,
        modules=modules,
        connections=outer.connections + inner_placed.connections,
        groups=outer.groups + inner_placed.groups,
        mounting_holes=outer.mounting_holes,
        label=f"chain({outer.label or '?'} → {inner.label or '?'})",
        snap_tolerance_mm=outer.snap_tolerance_mm,
        input_stroke_tolerance_frac=outer.input_stroke_tolerance_frac,
    )


def nest(
    outer: Composition,
    inner: Composition,
    host_body_id: str | None = None,
    *,
    mode: Literal["series", "chained"] = "series",
    placement: tuple[float, float, float] | None = None,
    input_from: Literal["outer", "inner"] | None = None,
    output_from: Literal["outer", "inner"] | None = None,
    inner_prefix: str = "in",
    coupler_len_mm: float = _DEFAULT_COUPLER_LENGTH_MM,
    coupler_t_mm: float = _DEFAULT_COUPLER_THICKNESS_MM,
    fold_deg: float = 0.0,
    lateral_offset_mm: float = 0.0,
) -> Composition:
    """Nest `inner` into `outer`.

    mode='series' grounds the inner to `host_body_id` (the moving body, auto-folded).
    mode='chained' couples the outer's output to the inner's input through a thin
    compliant coupler (axis-matched). See module docstring.

    Coupler geometry (mode='chained' only)
    ----------------------------------------
    ``coupler_len_mm`` sets the coupler length (default 6.0 mm).
    ``coupler_t_mm`` sets the coupler thickness (default 0.2 mm).

    **Physics-derived thickness** (opt-in, never the default):
        Call ``derive_coupler_thickness_mm(outer)`` to compute a thickness whose
        axial stiffness is ~30× k_out, then pass it as ``coupler_t_mm``.

    fold_deg : float
        Valid values: 0.0 (straight layout, default) or 180.0 (fold the inner subtree
        back over the outer stage).  Only meaningful for mode='chained'.
        - fold_deg=180 rotates the entire inner subtree 180° about the chain joint,
          halving the layout footprint when clearance allows.
        - The 180° rotation leaves the displacement gain unchanged (rotating a linear
          2-port mechanism by 180° flips both input and output uniformly).
        - Raises ValueError if fold_deg not in {0.0, 180.0}.
        - Raises ValueError if fold_deg != 0.0 with mode='series'.
    """
    if abs(lateral_offset_mm) > 50.0:
        raise ValueError(f"lateral_offset_mm out of range [-50, 50]: {lateral_offset_mm}")
    if lateral_offset_mm != 0.0 and mode != "chained":
        raise ValueError("lateral_offset_mm requires mode='chained'")
    if fold_deg not in (0.0, 180.0):
        raise ValueError(
            f"fold_deg must be 0.0 or 180.0, got {fold_deg!r}. "
            "Only 0° and 180° folds are supported in v1 (90/270 would change axis labels)."
        )
    if fold_deg != 0.0 and mode != "chained":
        raise ValueError(
            f"fold_deg={fold_deg!r} is only valid for mode='chained'; "
            f"got mode={mode!r}."
        )
    if mode == "chained":
        return _nest_chained(outer, inner, placement, input_from, output_from,
                             inner_prefix, coupler_len_mm, coupler_t_mm, fold_deg,
                             lateral_offset_mm)
    if mode != "series":
        raise ValueError(f"mode must be 'series' or 'chained', got {mode!r}")
    if input_from is None:
        input_from = "inner"
    if output_from is None:
        output_from = "inner"
    # 1. validate
    hosts = [m for m in outer.modules if m.instance_id == host_body_id]
    if not hosts:
        raise ValueError(
            f"host_body_id {host_body_id!r} not in outer; available: "
            f"{[m.instance_id for m in outer.modules]}")
    host = hosts[0]
    if not _host_supports_snap_points(host):
        raise ValueError(
            f"host module {host_body_id!r} (module_id {host.module_id!r}) does not "
            f"support nesting (its analysis model has no extra_snap_points parameter)")
    if not any(a.role == "mount" for a in inner.anchors):
        raise ValueError("inner has no mount anchors to re-ground")
    _single_anchor(inner if input_from == "inner" else outer, "input", input_from)
    _single_anchor(inner if output_from == "inner" else outer, "output", output_from)

    # 2. namespace inner
    inner_ns = _namespace_inner(inner, inner_prefix)

    # 3. place inner
    pivot = _ground_centroid(inner_ns)
    if placement is None:
        translate = (host.x_mm - pivot[0], host.y_mm - pivot[1])
        rot_deg = 180.0
    else:
        dx, dy, rot_deg = placement
        translate = (dx, dy)
    inner_placed = _place_inner(inner_ns, pivot=pivot, rot_deg=rot_deg, translate=translate)

    # 4. ground inner to host
    updated_host, inner_grounded = _ground_inner_to_host(host, inner_placed)

    # 5. merge + route
    modules = tuple(updated_host if m.instance_id == host_body_id else m
                    for m in outer.modules) + inner_grounded.modules

    input_anchor = (_single_anchor(inner_grounded, "input", "inner") if input_from == "inner"
                    else _single_anchor(outer, "input", "outer"))
    output_anchor = (_single_anchor(inner_grounded, "output", "inner") if output_from == "inner"
                     else _single_anchor(outer, "output", "outer"))

    anchors = [a for a in outer.anchors if a.role == "mount"]
    anchors.append(input_anchor)
    anchors.append(output_anchor)
    anchors = tuple(anchors)

    pts = [(m.x_mm, m.y_mm) for m in modules] + [(a.x_mm, a.y_mm) for a in anchors]
    maxx = max(p[0] for p in pts) + 10.0
    maxy = max(p[1] for p in pts) + 10.0

    return Composition(
        envelope=EnvelopeRect(width_mm=max(maxx, outer.envelope.width_mm),
                              height_mm=max(maxy, outer.envelope.height_mm)),
        anchors=anchors,
        modules=modules,
        connections=outer.connections + inner_grounded.connections,
        groups=outer.groups + inner_grounded.groups,
        mounting_holes=outer.mounting_holes,
        label=f"nest({outer.label or '?'} ⊃ {inner.label or '?'})",
        snap_tolerance_mm=outer.snap_tolerance_mm,
        input_stroke_tolerance_frac=outer.input_stroke_tolerance_frac,
    )
