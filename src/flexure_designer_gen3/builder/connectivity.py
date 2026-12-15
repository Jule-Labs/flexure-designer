"""Physical canvas connectivity graph for the Builder.

Per reviewer P1-A/P1-B: audit and PRBM must consume the SAME connectivity graph,
and that graph requires EXACT port coincidence — no proximity magic. The only place
proximity is used is as a UX affordance in `compute_snap_position`, which REWRITES
the placed module's world position to exact coincidence before saving.

Snap-tolerance contract
-----------------------
- Graph edges (coincident joins): snap_tol_mm defaults to 0.05 mm. This reflects
  machine tolerance for exact snapped geometry; it should never be inflated for
  rendering or UX reasons.
- Snap-on-drop UX: compute_snap_position uses a larger search radius (default 2.0 mm)
  as a cursor affordance, then rewrites world_x/world_y to exact coincidence. After
  the rewrite, the graph at 0.05 mm tolerance treats those ports as coincident.
- Connection records (explicit): always create graph edges regardless of distance,
  but a warning is emitted if the endpoints are not actually coincident at snap_tol_mm.

ConnectivityGraph
-----------------
nodes: dict mapping ref-string to (world_x, world_y)
  ref format: "<instance_id>.<port_id>" OR "<anchor_id>"
edges: list of (ref_a, ref_b) — undirected coincident joins
groundable_set: frozenset of all refs reachable from any mount anchor via edges

The graph is pure data (no callables). Build it with build_connectivity_graph().
"""
from __future__ import annotations

import inspect
import math
from dataclasses import dataclass, field
from typing import Any

from flexure_designer_gen3.builder.composition import Composition, ModuleInstance
from flexure_designer_gen3.builder.registry import MODULE_REGISTRY, resolve_model


# ---------------------------------------------------------------------------
# Data types
# ---------------------------------------------------------------------------

@dataclass
class ConnectivityGraph:
    """The port-and-anchor connectivity graph for a composition."""

    nodes: dict[str, tuple[float, float]]          # ref -> (world_x, world_y)
    edges: list[tuple[str, str]]                   # undirected coincident joins
    groundable_set: frozenset[str]                 # refs reachable from any mount anchor
    input_set: frozenset[str]                      # refs reachable from any input anchor
    connection_warnings: list[str] = field(default_factory=list)

    def neighbors(self, ref: str) -> list[str]:
        """All refs directly adjacent to ref in the graph."""
        result = []
        for a, b in self.edges:
            if a == ref:
                result.append(b)
            elif b == ref:
                result.append(a)
        return result

    def reachable_from(self, start_refs: set[str]) -> frozenset[str]:
        """BFS closure from start_refs through the edge set."""
        visited: set[str] = set()
        queue = list(start_refs & self.nodes.keys())
        while queue:
            r = queue.pop()
            if r in visited:
                continue
            visited.add(r)
            queue.extend(n for n in self.neighbors(r) if n not in visited)
        return frozenset(visited)


# ---------------------------------------------------------------------------
# Port world-coordinate resolution
# ---------------------------------------------------------------------------

def _port_world(
    inst: ModuleInstance,
    port_local_pos_model_key: str,
) -> tuple[float, float] | None:
    """Resolve a port's world coordinates for the given module instance.

    Returns (world_x, world_y) or None if resolution fails.

    Threads ``mirror_x`` to the port-position function when the function
    declares the parameter (only asymmetric modules like the lever need it;
    symmetric modules' port fns do not declare it and are unaffected).
    Uses the same inspect.signature-conditional pattern as lowering._fragment_for.
    """
    try:
        lpfn = resolve_model(port_local_pos_model_key)
        kwargs: dict = {}
        if "mirror_x" in inspect.signature(lpfn).parameters:
            kwargs["mirror_x"] = bool(getattr(inst, "mirror_x", False))
        lx, ly = lpfn(inst.parameters or {}, **kwargs)
    except Exception:
        return None
    theta = math.radians(float(getattr(inst, "rotation_deg", 0.0) or 0.0))
    c, s = math.cos(theta), math.sin(theta)
    wx = inst.x_mm + c * lx - s * ly
    wy = inst.y_mm + s * lx + c * ly
    return (wx, wy)


def resolve_all_port_worlds(
    comp: Composition,
) -> dict[str, tuple[float, float]]:
    """Return a dict mapping every ref (instance.port or anchor) to world coords.

    Refs for module ports: "<instance_id>.<port_id>"
    Refs for anchors: "<anchor_id>"
    """
    coords: dict[str, tuple[float, float]] = {}

    # Anchors.
    for a in comp.anchors:
        coords[a.id] = (a.x_mm, a.y_mm)

    # Module ports.
    for inst in comp.modules:
        if inst.module_id not in MODULE_REGISTRY:
            continue
        entry = MODULE_REGISTRY[inst.module_id]
        for port in entry.ports:
            ref = f"{inst.instance_id}.{port.id}"
            wp = _port_world(inst, port.local_position_model)
            if wp is not None:
                coords[ref] = wp

        # Extra (user-defined) snap points on this instance.
        # World coords: same rotation + translation as regular ports, but using
        # the snap point's stored local coordinates directly (no model lookup).
        theta = math.radians(float(getattr(inst, "rotation_deg", 0.0) or 0.0))
        c_t, s_t = math.cos(theta), math.sin(theta)
        for sp in getattr(inst, "extra_snap_points", ()):
            lx, ly = float(sp["local_x_mm"]), float(sp["local_y_mm"])
            wx = inst.x_mm + c_t * lx - s_t * ly
            wy = inst.y_mm + s_t * lx + c_t * ly
            ref = f"{inst.instance_id}.{sp['id']}"
            coords[ref] = (wx, wy)

    return coords


# ---------------------------------------------------------------------------
# Graph construction
# ---------------------------------------------------------------------------

def build_connectivity_graph(
    comp: Composition,
    snap_tol_mm: float = 0.05,
) -> ConnectivityGraph:
    """Build the connectivity graph for the composition.

    Edges are created from:
    1. Geometric coincidence: any two nodes whose world coords are within
       snap_tol_mm of each other (distance < snap_tol_mm, exclusive of
       self-pairs and port-to-own-anchor).
    2. Explicit Connection records: always create edges (the two endpoints
       are joined regardless of distance) but a warning is emitted if the
       actual world distance exceeds snap_tol_mm.

    Groundable set: closure of refs reachable from any mount-anchor node.
    Input set: closure of refs reachable from any input-anchor node.
    """
    nodes = resolve_all_port_worlds(comp)
    edges: list[tuple[str, str]] = []
    connection_warnings: list[str] = []

    # 1. Geometric coincidence edges (O(n^2), fine for builder sizes).
    ref_list = list(nodes.keys())
    tol2 = snap_tol_mm ** 2
    for i in range(len(ref_list)):
        for j in range(i + 1, len(ref_list)):
            ri, rj = ref_list[i], ref_list[j]
            xi, yi = nodes[ri]
            xj, yj = nodes[rj]
            d2 = (xi - xj) ** 2 + (yi - yj) ** 2
            if d2 < tol2:
                edges.append((ri, rj))

    # 1.5. Internal rigid-body edges.
    #
    # A rigid module instance (is_connector=True, or explicitly tagged as a
    # rigid body) behaves as a single kinematic unit: motion applied to any
    # one of its ports propagates instantaneously to ALL of its ports.  The
    # pure-geometric coincidence edges above don't capture this — two ports on
    # the same rigid island at different world positions have no coincidence
    # edge between them, so the BFS from the input anchor cannot traverse the
    # rigid body and modules attached to the far side appear as orphans.
    #
    # Fix: add an internal edge between every pair of ports that belong to the
    # SAME module instance AND that module is a rigid connector.
    #
    # TODO(V1-beta): Consider a richer tag ("rigid_body_class") on
    # ModuleCatalogEntry so that compliant primitives (fixed_guided_blade) are
    # excluded even if is_connector happens to be set.  For now,
    # is_connector=True is the correct tag for rigid_link_straight and
    # rigid_island; fixed_guided_blade has is_connector=False.
    existing_edge_set_internal: set[tuple[str, str]] = set()
    for inst in comp.modules:
        if inst.module_id not in MODULE_REGISTRY:
            continue
        entry = MODULE_REGISTRY[inst.module_id]
        if not entry.is_connector:
            continue
        # All port refs for this instance: catalog ports + extra snap points.
        inst_port_refs = [
            f"{inst.instance_id}.{p.id}"
            for p in entry.ports
            if f"{inst.instance_id}.{p.id}" in nodes
        ]
        # Extra snap point refs (user-defined; already populated into nodes above).
        for sp in getattr(inst, "extra_snap_points", ()):
            esp_ref = f"{inst.instance_id}.{sp['id']}"
            if esp_ref in nodes and esp_ref not in inst_port_refs:
                inst_port_refs.append(esp_ref)
        for pi in range(len(inst_port_refs)):
            for pj in range(pi + 1, len(inst_port_refs)):
                ra, rb = inst_port_refs[pi], inst_port_refs[pj]
                pair = (min(ra, rb), max(ra, rb))
                if pair not in existing_edge_set_internal:
                    edges.append((ra, rb))
                    existing_edge_set_internal.add(pair)

    # 1.5b. Region-level cliques for NON-connector primitives (attachable rigid regions).
    #
    # A mixed primitive (is_connector=False, e.g. notch_hinge) declares named rigid
    # regions; a user snap point placed on a region is co-rigid with that region's
    # declared ports ONLY — never the whole module. This connects a region's snap
    # points to its connects_to_ports (and to each other), without the module-wide
    # clique §1.5 would create. is_connector modules are handled by §1.5 above.
    for inst in comp.modules:
        if inst.module_id not in MODULE_REGISTRY:
            continue
        entry = MODULE_REGISTRY[inst.module_id]
        if entry.is_connector or not entry.attachable_regions:
            continue
        regions = {r.id: r for r in entry.attachable_regions}
        by_region: dict[str, list[str]] = {}
        for sp in getattr(inst, "extra_snap_points", ()):
            rid = sp.get("region_id")
            ref = f"{inst.instance_id}.{sp['id']}"
            if rid in regions and ref in nodes:
                by_region.setdefault(rid, []).append(ref)
        for rid, sp_refs in by_region.items():
            region = regions[rid]
            region_refs = [
                f"{inst.instance_id}.{pid}" for pid in region.connects_to_ports
                if f"{inst.instance_id}.{pid}" in nodes
            ] + sp_refs
            for pi in range(len(region_refs)):
                for pj in range(pi + 1, len(region_refs)):
                    ra, rb = region_refs[pi], region_refs[pj]
                    pair = (min(ra, rb), max(ra, rb))
                    if pair not in existing_edge_set_internal:
                        edges.append((ra, rb))
                        existing_edge_set_internal.add(pair)

    # 1.6. Transmission edges for compliant motion-transmitters (e.g. a lever,
    # or a fixed_guided_blade used as a coupler).
    #
    # A NON-connector module that carries motion from a DRIVEN port to an
    # output-role port must let the reachability BFS propagate THROUGH it;
    # otherwise a stage chained to its output (e.g. the guided output stage of a
    # precision reducer, or a second lever) is wrongly flagged an orphan. The
    # is_connector branch above links all ports of a rigid body; this covers
    # compliant transmitters, which are NOT rigid (the two ends move by different
    # amounts), so we add an edge only between a source port and an output port —
    # never a full rigid clique.
    #
    # Source ports are:
    #   - input-role ports (a lever's input arm), and
    #   - groundable ports that are NOT pinned to ground — i.e. a
    #     fixed_guided_blade whose fixed_end is DRIVEN by an upstream stage
    #     rather than snapped to a mount anchor (the blade acting as a coupler).
    #     A blade elastically couples its two ends, so a driven fixed_end
    #     transmits to the guided_end. A groundable port that IS coincident with a
    #     mount anchor is true ground: it does not move and therefore does not
    #     transmit, so we exclude it. This keeps grounded suspension blades (e.g.
    #     parallel_guide) unchanged — no spurious edge, groundable_set unaffected.
    mount_anchor_coords = [
        (a.x_mm, a.y_mm) for a in comp.anchors if a.role == "mount"
    ]

    def _coincident_with_mount(ref: str) -> bool:
        if ref not in nodes:
            return False
        x, y = nodes[ref]
        return any(
            (x - ax) ** 2 + (y - ay) ** 2 < tol2
            for ax, ay in mount_anchor_coords
        )

    for inst in comp.modules:
        if inst.module_id not in MODULE_REGISTRY:
            continue
        entry = MODULE_REGISTRY[inst.module_id]
        if entry.is_connector:
            continue  # already fully internally connected above
        in_refs: list[str] = []
        out_refs: list[str] = []
        for p in entry.ports:
            ref = f"{inst.instance_id}.{p.id}"
            if ref not in nodes:
                continue
            role = p.role.value if hasattr(p.role, "value") else p.role
            if role == "output":
                out_refs.append(ref)
            elif role == "input":
                in_refs.append(ref)
            elif p.groundable and not _coincident_with_mount(ref):
                # Groundable port driven as a coupler input (not pinned to ground).
                in_refs.append(ref)
        for ra in in_refs:
            for rb in out_refs:
                pair = (min(ra, rb), max(ra, rb))
                if pair not in existing_edge_set_internal:
                    edges.append((ra, rb))
                    existing_edge_set_internal.add(pair)

    # 2. Explicit Connection record edges.
    existing_edge_set = set(
        (min(a, b), max(a, b)) for a, b in edges
    )
    for conn in comp.connections:
        fe = conn.from_endpoint
        te = conn.to_endpoint
        pair = (min(fe, te), max(fe, te))
        if fe in nodes and te in nodes:
            fx, fy = nodes[fe]
            tx, ty = nodes[te]
            d = math.sqrt((fx - tx) ** 2 + (fy - ty) ** 2)
            if d > snap_tol_mm:
                connection_warnings.append(
                    f"Connection {fe!r} → {te!r}: endpoints not coincident "
                    f"(distance={d:.3f} mm, snap_tol={snap_tol_mm} mm). "
                    "Edge still added but geometry is physically gapped."
                )
            if pair not in existing_edge_set:
                edges.append((fe, te))
                existing_edge_set.add(pair)
        else:
            # One or both endpoints are unknown refs (e.g., unknown module_id).
            missing = [r for r in (fe, te) if r not in nodes]
            connection_warnings.append(
                f"Connection {fe!r} → {te!r}: unknown refs {missing} — edge skipped."
            )

    # Groundable set: closure from all mount anchors.
    mount_anchor_refs = {a.id for a in comp.anchors if a.role == "mount"}
    graph = ConnectivityGraph(
        nodes=nodes,
        edges=edges,
        groundable_set=frozenset(),   # filled below
        input_set=frozenset(),         # filled below
        connection_warnings=connection_warnings,
    )
    # Temporarily set groundable/input so reachable_from works.
    groundable = graph.reachable_from(mount_anchor_refs)
    input_anchor_refs = {a.id for a in comp.anchors if a.role == "input"}
    input_reachable = graph.reachable_from(input_anchor_refs)

    return ConnectivityGraph(
        nodes=nodes,
        edges=edges,
        groundable_set=groundable,
        input_set=input_reachable,
        connection_warnings=connection_warnings,
    )


# ---------------------------------------------------------------------------
# Connectivity checks for audit
# ---------------------------------------------------------------------------

def check_port_connectivity(
    comp: Composition,
    graph: ConnectivityGraph,
) -> tuple[list[str], list[str]]:
    """Return (issues, warnings) for connectivity requirements.

    Issues (block preview-valid):
    - No module port with a groundable role (mount/fixed_end/base) in the
      groundable_set — i.e., no module is physically attached to a mount anchor.
    - No module port reachable from an input anchor (kinematic chain has no source).
    - A module instance has NO ports in the input_set (orphan — not reachable
      from the kinematic source).

    Warnings:
    - Explicit connections with non-coincident endpoints (from graph.connection_warnings).
    """
    issues: list[str] = []
    warnings: list[str] = list(graph.connection_warnings)

    if not comp.modules:
        return issues, warnings

    # Check: at least one module has a groundable port in the groundable_set.
    GROUNDABLE_ROLES = {"mount"}
    any_module_grounded = False
    for inst in comp.modules:
        if inst.module_id not in MODULE_REGISTRY:
            continue
        entry = MODULE_REGISTRY[inst.module_id]
        for port in entry.ports:
            ref = f"{inst.instance_id}.{port.id}"
            if port.groundable and ref in graph.groundable_set:
                any_module_grounded = True
                break
        if any_module_grounded:
            break

    if not any_module_grounded:
        issues.append(
            "No module port with groundable=True is coincident with a mount anchor. "
            "Snap the fixed_end (or equivalent) of at least one module to a mount anchor."
        )

    # Check: at least one module port is reachable from an input anchor.
    any_module_driven = False
    for inst in comp.modules:
        if inst.module_id not in MODULE_REGISTRY:
            continue
        entry = MODULE_REGISTRY[inst.module_id]
        for port in entry.ports:
            ref = f"{inst.instance_id}.{port.id}"
            if ref in graph.input_set:
                any_module_driven = True
                break
        if any_module_driven:
            break

    if not any_module_driven:
        issues.append(
            "No module port is coincident with an input anchor. "
            "Snap the driven port of at least one module to an input anchor."
        )

    # Check: each module instance has at least one port in the input_set.
    # Modules with no ports in the input_set are orphans (animation source unknown).
    for inst in comp.modules:
        if inst.module_id not in MODULE_REGISTRY:
            continue
        entry = MODULE_REGISTRY[inst.module_id]
        inst_refs = [f"{inst.instance_id}.{p.id}" for p in entry.ports]
        if not any(ref in graph.input_set for ref in inst_refs):
            issues.append(
                f"Module {inst.instance_id!r} ({inst.module_id}): no port reachable "
                "from any input anchor — orphan module. It will not receive motion."
            )

    # Each output anchor must be coincident with (connected to) a module port; otherwise the
    # coupled audit silently falls back to measuring the input node (reviewer P1a).
    for a in comp.anchors:
        if a.role != "output":
            continue
        reachable = graph.reachable_from({a.id})
        if not any("." in ref for ref in reachable):   # "." marks a module-port ref vs an anchor ref
            issues.append(
                f"Output anchor {a.id!r} is not coincident with any module port — it measures "
                "nothing (the audit would otherwise fall back to the input). Snap the output "
                "anchor onto the port whose motion you want to read."
            )

    return issues, warnings


# ---------------------------------------------------------------------------
# Snap-on-drop: compute exact snapped position
# ---------------------------------------------------------------------------

def compute_biased_snap_position(
    comp: Composition,
    new_inst: Any,   # ModuleInstance-like dict or ModuleInstance
    bias_to_anchor_id: str,
) -> tuple[float, float] | None:
    """Compute a biased drop position so the new module snaps to a specific anchor.

    When placing a module via catalog click, if there are existing mount or input
    anchors in the composition, this function repositions the new module so that
    its first groundable port (or first input-role port as fallback) lands exactly
    on the target anchor, regardless of distance.

    Parameters
    ----------
    comp : Composition
        The current composition (NOT including new_inst).
    new_inst : ModuleInstance or dict
        The module being placed.
    bias_to_anchor_id : str
        The anchor ID to snap towards (must exist in comp.anchors).

    Returns
    -------
    (new_x_mm, new_y_mm) if a valid anchor was found and the module has a
    groundable or input-role port; None otherwise.
    """
    # Support both dataclass and dict-like new_inst.
    if hasattr(new_inst, "instance_id"):
        inst_id = new_inst.instance_id
        module_id = new_inst.module_id
        x_mm = float(new_inst.x_mm)
        y_mm = float(new_inst.y_mm)
        rotation_deg = float(getattr(new_inst, "rotation_deg", 0.0) or 0.0)
        parameters = dict(new_inst.parameters or {})
        mirror_x_val = bool(getattr(new_inst, "mirror_x", False))
    else:
        inst_id = new_inst["instance_id"]
        module_id = new_inst["module_id"]
        x_mm = float(new_inst["x_mm"])
        y_mm = float(new_inst["y_mm"])
        rotation_deg = float(new_inst.get("rotation_deg", 0.0) or 0.0)
        parameters = dict(new_inst.get("parameters", {}))
        mirror_x_val = bool(new_inst.get("mirror_x", False))

    if module_id not in MODULE_REGISTRY:
        return None

    # Find target anchor.
    target_anchor = None
    for a in comp.anchors:
        if a.id == bias_to_anchor_id:
            target_anchor = a
            break
    if target_anchor is None:
        return None

    # Find the first groundable port of the new module; fall back to first input-role port.
    entry = MODULE_REGISTRY[module_id]
    target_port = None
    for port in entry.ports:
        if port.groundable:
            target_port = port
            break
    if target_port is None:
        # Fall back to first input-role port.
        # port.role is a plain string (Literal["input","output","mount"]), not an enum.
        for port in entry.ports:
            role_val = port.role.value if hasattr(port.role, "value") else port.role
            if role_val == "input":
                target_port = port
                break
    if target_port is None:
        # Fallback to first port of any kind.
        if entry.ports:
            target_port = entry.ports[0]
        else:
            return None

    # Compute the local position of target_port.
    try:
        lpfn = resolve_model(target_port.local_position_model)
        _lkw: dict = {}
        if "mirror_x" in inspect.signature(lpfn).parameters:
            _lkw["mirror_x"] = mirror_x_val
        lx, ly = lpfn(parameters, **_lkw)
    except Exception:
        return None

    # Rotate the local offset to world coordinates.
    theta = math.radians(rotation_deg)
    c, s = math.cos(theta), math.sin(theta)
    local_offset_x = c * lx - s * ly
    local_offset_y = s * lx + c * ly

    # Compute the world position of target_port at current module position.
    port_world_x = x_mm + local_offset_x
    port_world_y = y_mm + local_offset_y

    # Offset needed to move target_port to the anchor.
    dx = target_anchor.x_mm - port_world_x
    dy = target_anchor.y_mm - port_world_y
    return (x_mm + dx, y_mm + dy)


def compute_snap_position(
    comp: Composition,
    new_inst: Any,   # ModuleInstance-like dict or ModuleInstance
    snap_search_radius_mm: float = 2.0,
    snap_tol_mm: float = 0.05,
) -> tuple[float, float] | None:
    """Compute the rewritten (world_x, world_y) for new_inst so that the closest
    candidate port pair is EXACTLY coincident.

    This is the UX snap affordance. Only call this during drop/drag-end;
    after the rewrite the graph at snap_tol_mm=0.05 treats the ports as coincident.

    Parameters
    ----------
    comp : Composition
        The current composition (NOT including new_inst — it hasn't been added yet,
        or has been added at its current position). If new_inst is already in comp,
        its ports are still used as the "placed" module (graph built before snap).
    new_inst : ModuleInstance or dict
        The module being placed. Must have instance_id, module_id, x_mm, y_mm,
        rotation_deg, parameters.
    snap_search_radius_mm : float
        UX search radius. If any candidate port pair is within this distance,
        the closest pair is chosen and the new module is rewritten to exact coincidence.
    snap_tol_mm : float
        Exact-coincidence tolerance. After rewrite, the pair will be at distance 0.

    Returns
    -------
    (new_x_mm, new_y_mm) if a snap was found; None if no candidate within radius.
    """
    # Support both dataclass and dict-like new_inst.
    if hasattr(new_inst, "instance_id"):
        inst_id = new_inst.instance_id
        module_id = new_inst.module_id
        x_mm = float(new_inst.x_mm)
        y_mm = float(new_inst.y_mm)
        rotation_deg = float(getattr(new_inst, "rotation_deg", 0.0) or 0.0)
        parameters = dict(new_inst.parameters or {})
        mirror_x_val = bool(getattr(new_inst, "mirror_x", False))
    else:
        inst_id = new_inst["instance_id"]
        module_id = new_inst["module_id"]
        x_mm = float(new_inst["x_mm"])
        y_mm = float(new_inst["y_mm"])
        rotation_deg = float(new_inst.get("rotation_deg", 0.0) or 0.0)
        parameters = dict(new_inst.get("parameters", {}))
        mirror_x_val = bool(new_inst.get("mirror_x", False))

    if module_id not in MODULE_REGISTRY:
        return None

    # Collect candidate ports of the new module (in its current world position).
    entry = MODULE_REGISTRY[module_id]
    new_ports: list[tuple[str, float, float]] = []  # (port_id, wx, wy)
    for port in entry.ports:
        try:
            lpfn = resolve_model(port.local_position_model)
            _snkw: dict = {}
            if "mirror_x" in inspect.signature(lpfn).parameters:
                _snkw["mirror_x"] = mirror_x_val
            lx, ly = lpfn(parameters, **_snkw)
        except Exception:
            continue
        theta = math.radians(rotation_deg)
        c, s = math.cos(theta), math.sin(theta)
        wx = x_mm + c * lx - s * ly
        wy = y_mm + s * lx + c * ly
        new_ports.append((port.id, wx, wy))

    if not new_ports:
        return None

    # Collect peer ports (anchors + other module ports).
    # Exclude the new_inst itself.
    peer_nodes: dict[str, tuple[float, float]] = {}
    for a in comp.anchors:
        peer_nodes[a.id] = (a.x_mm, a.y_mm)
    for inst in comp.modules:
        if inst.instance_id == inst_id:
            continue
        if inst.module_id not in MODULE_REGISTRY:
            continue
        peer_entry = MODULE_REGISTRY[inst.module_id]
        for port in peer_entry.ports:
            ref = f"{inst.instance_id}.{port.id}"
            wp = _port_world(inst, port.local_position_model)
            if wp is not None:
                peer_nodes[ref] = wp
        # Also include extra snap points on peer instances.
        theta_peer = math.radians(float(getattr(inst, "rotation_deg", 0.0) or 0.0))
        c_peer, s_peer = math.cos(theta_peer), math.sin(theta_peer)
        for sp in getattr(inst, "extra_snap_points", ()):
            sp_lx = float(sp["local_x_mm"])
            sp_ly = float(sp["local_y_mm"])
            sp_wx = inst.x_mm + c_peer * sp_lx - s_peer * sp_ly
            sp_wy = inst.y_mm + s_peer * sp_lx + c_peer * sp_ly
            peer_nodes[f"{inst.instance_id}.{sp['id']}"] = (sp_wx, sp_wy)

    # Find closest candidate pair within snap_search_radius_mm.
    best_dist = snap_search_radius_mm
    best_pair: tuple[tuple[str, float, float], tuple[str, tuple[float, float]]] | None = None

    for new_port_id, npx, npy in new_ports:
        for peer_ref, (ppx, ppy) in peer_nodes.items():
            d = math.sqrt((npx - ppx) ** 2 + (npy - ppy) ** 2)
            if d < best_dist:
                best_dist = d
                best_pair = ((new_port_id, npx, npy), (peer_ref, (ppx, ppy)))

    if best_pair is None:
        return None

    # Rewrite new module origin so the matched port pair is exactly coincident.
    (new_port_id, npx, npy), (peer_ref, (ppx, ppy)) = best_pair
    # Offset needed to move new_port to peer_port.
    dx = ppx - npx
    dy = ppy - npy
    return (x_mm + dx, y_mm + dy)


# ---------------------------------------------------------------------------
# PRBM traversal helpers (used by server.py PRBM endpoint)
# ---------------------------------------------------------------------------

def resolve_upstream_from_graph(
    comp: Composition,
    graph: ConnectivityGraph,
) -> dict[str, dict]:
    """For each module instance, determine its upstream source from the graph.

    Returns upstream: dict[instance_id, {kind, instance_id, port_id}]

    A module is "driven by input anchor" if any of its ports is in graph.input_set
    via a direct edge to an input anchor — this module is a head (no upstream module).
    A module is "driven by upstream module" if a peer module's output port is
    coincident (edge) with this module's input port.

    Only graph edges are consulted — NO proximity inflation.
    """
    # Build: for each module, what input-role ports does it have?
    # For the PRBM, "base" port = first mount/groundable port; "driven" port =
    # first non-mount port that receives motion.
    # We determine upstream by: does any peer module's output port share an
    # edge with any of this module's ports?

    # Map ref -> instance_id for module ports.
    ref_to_inst: dict[str, str] = {}
    ref_to_port: dict[str, str] = {}  # ref -> port_id
    for inst in comp.modules:
        if inst.module_id not in MODULE_REGISTRY:
            continue
        entry = MODULE_REGISTRY[inst.module_id]
        for port in entry.ports:
            ref = f"{inst.instance_id}.{port.id}"
            ref_to_inst[ref] = inst.instance_id
            ref_to_port[ref] = port.id

    # For each module, find output-role ports.
    output_refs: set[str] = set()
    for inst in comp.modules:
        if inst.module_id not in MODULE_REGISTRY:
            continue
        entry = MODULE_REGISTRY[inst.module_id]
        for port in entry.ports:
            if port.role == "output":
                ref = f"{inst.instance_id}.{port.id}"
                output_refs.add(ref)

    # Build upstream map.
    #
    # An upstream relationship A → B means "A's output port is physically
    # coincident with one of B's ports, and A ≠ B."
    #
    # Rule: we walk B's ports.  For each neighbor that is in output_refs
    # (i.e., is an output port of some module), if that neighbor belongs
    # to a DIFFERENT instance, that instance is B's upstream.
    #
    # Critical guard 1 (P1-B same-instance): skip neighbors that belong to
    # the same instance as B.  For is_connector=True modules (rigid_island,
    # rigid_link_straight) the graph has internal rigid-body edges between
    # all of the module's own ports.  Without this guard every port on the
    # island finds another island port in output_refs and sets itself as
    # its own upstream.
    #
    # Critical guard 2 (output-to-output): skip the case where B's own
    # current port is also an output port.  Two output ports at the same
    # world location (e.g. blade_lower.guided_end and island.port_s in a
    # compound-parallelogram) share a graph edge, and each appears in the
    # other's neighbor list.  If we allowed an output port to "receive" an
    # upstream signal we would create a false upstream for the upstream
    # module (blade_lower would list island as upstream, reversing the chain).
    # Upstream is only established when a NON-output port of B is adjacent
    # to an output port of a different instance.
    #
    # Exception to guard 2: for is_connector=True modules (rigid_island) ALL
    # ports are output-role by design — there are no input/mount ports to
    # walk.  For those modules, we relax guard 2 and allow output ports to
    # detect upstream, but we rely on guard 1 to exclude self-loops, and we
    # additionally require that the NEIGHBOR's port is on a module that is
    # NOT also is_connector=True (i.e., the upstream must be a compliant
    # primitive like fixed_guided_blade whose output feeds the island).
    upstream: dict[str, dict] = {}
    for inst in comp.modules:
        if inst.module_id not in MODULE_REGISTRY:
            continue
        entry = MODULE_REGISTRY[inst.module_id]
        is_connector = entry.is_connector

        for port in entry.ports:
            ref = f"{inst.instance_id}.{port.id}"
            port_role = port.role.value if hasattr(port.role, "value") else port.role
            is_output_port = (port_role == "output")

            # Guard 2: skip this port for upstream detection if it is an
            # output port AND this module has at least one non-output port.
            # (If ALL ports are output, like rigid_island, we must still walk
            # output ports — see exception above — but guard 1 prevents self-loops.)
            has_non_output = any(
                (p.role.value if hasattr(p.role, "value") else p.role) != "output"
                for p in entry.ports
            )
            if is_output_port and has_non_output:
                continue  # non-connector module with mixed roles: skip output ports

            # Look at neighbors of this ref.
            for neighbor in graph.neighbors(ref):
                if neighbor not in output_refs:
                    continue
                src_inst_id = ref_to_inst[neighbor]
                # Guard 1 (P1-B): skip same-instance neighbors (internal rigid-body
                # edges for is_connector=True modules).
                if src_inst_id == inst.instance_id:
                    continue
                # For is_connector modules (all-output ports), additionally require
                # that the upstream source is NOT also an is_connector module,
                # to avoid two connector modules pointing at each other as upstream.
                if is_connector:
                    src_entry = MODULE_REGISTRY.get(
                        next((m.module_id for m in comp.modules
                              if m.instance_id == src_inst_id), "")
                    )
                    if src_entry is not None and src_entry.is_connector:
                        continue  # connector-to-connector adjacency: skip

                src_port_id = ref_to_port[neighbor]
                if inst.instance_id not in upstream:
                    upstream[inst.instance_id] = {
                        "kind": "module_output",
                        "instance_id": src_inst_id,
                        "port_id": src_port_id,
                    }
                break

    return upstream
