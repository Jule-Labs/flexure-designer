"""MIRROR operator: reflect a composition about a vertical axis to produce a
symmetric twin that shares the primary's output stage.

mirror(comp, axis_x_mm=None) -> Composition

The returned composition contains:
  - Primary half: unchanged modules + anchors.
  - Twin half: every instance_id / anchor id prefixed "mir_"; modules reflected
    about axis_x (2·axis − ox, oy, 180 − θ); lever modules get mirror_x toggled.
  - Exactly one input anchor and one output anchor (from the primary half).
  - Mount anchors from BOTH halves (needed to ground both sides).
  - No anchor for the twin's input port (free-riding; see design sketch §4 / Q-MIR-1).

The twin's output port terminals land at world positions coincident with the
primary's output stage (within lowering._SNAP_TOL_MM). lowering.py's union-find
fuses those coincident terminals into one shared rigid output body — no extra
schema is needed.

Shared-module dedupe (v3, 2026-06-13)
--------------------------------------
When a module straddles the mirror axis (its reflected twin occupies the exact
same world space), the twin copy is DROPPED from the merged composition — it
represents SHARED structure (a single central stage that both mirror halves
drive).  A twin module is deduped when its port world-position SET bijectively
matches ANY primary module's port world-position set within
``lowering._SNAP_TOL_MM`` (0.05 mm), subject to matching module_id and
identical parameters dict.

Port correspondence is by POSITION SET (greedy bijective matching), NOT by
port id.  This catches cross-wise pairings: in a symmetric assembly, blade
bA at x0−d reflects to x0+d — coincident with primary blade bB, not with
bA itself.  The v2 port-id-based check missed this case, producing spurious
interference kills for symmetric guides.  Each primary may absorb at most one
twin (tracked via ``used_primary_ids``) to prevent degenerate many-to-one
dedupe.  The dropped modules' connections and mount anchors are also dropped
(the primary half already covers them).

The twin INPUT is never deduped (it is on the far side of the axis and can
never be coincident with the primary input).

Twin-input world position
--------------------------
The twin's input port is free-riding (un-anchored, un-grounded). Callers that
need the world position of the twin's input (e.g. to attach a second actuator
in a future multi-DOF composition) can compute it via the module-level helper::

    pos = mirror_twin_input_position(comp, axis_x_mm)

where `comp` is the PRIMARY (single-sided) composition before calling mirror(),
and `axis_x_mm` is the same axis value.  The return value is (x_mm, y_mm) in
world coordinates.

Design sketch: docs/superpowers/specs/2026-06-11-mirror-operator-design.md
"""
from __future__ import annotations

import copy
import inspect
import math
from dataclasses import replace

from flexure_designer_gen3.builder.composition import (
    Anchor,
    Composition,
    EnvelopeRect,
    ModuleInstance,
)
from flexure_designer_gen3.builder.lowering import _SNAP_TOL_MM

# ---------------------------------------------------------------------------
# Asymmetric module set — these need mirror_x toggled to achieve a true
# geometric reflection. Symmetric modules (blades, rigid_island, etc.) are
# left-right symmetric by construction and only need the placement reflection.
# ---------------------------------------------------------------------------

# Modules that are geometrically asymmetric in local-x and therefore require
# the mirror_x flag to be toggled so that _analysis/_geometry produce the true
# vertically-mirrored shape. This set is checked per ModuleInstance.module_id.
# Current members:
#   "lever" — input arm on local -x, output arm on local +x; not left-right
#             symmetric. The mirror_x flag in lever._analysis applies mx=-1
#             to all local x coords, swapping the arm sides correctly.
_ASYMMETRIC_MODULE_IDS: frozenset[str] = frozenset({"lever"})


# ---------------------------------------------------------------------------
# Port world-position helper (self-contained; does not import connectivity.py
# to avoid a circular import risk — mirrors the logic in connectivity._port_world)
# ---------------------------------------------------------------------------

def _module_port_world_positions(m: ModuleInstance) -> dict[str, tuple[float, float]]:
    """Return a dict {port_id: (world_x, world_y)} for all registered ports of *m*.

    Uses the MODULE_REGISTRY to enumerate ports and their local-position models.
    Threads ``mirror_x`` when the port-position function declares the parameter
    (same pattern as connectivity._port_world).

    Returns an empty dict if the module is not in the registry or if port
    resolution fails for a given port.
    """
    from flexure_designer_gen3.builder.registry import MODULE_REGISTRY, resolve_model  # noqa: PLC0415

    if m.module_id not in MODULE_REGISTRY:
        return {}

    entry = MODULE_REGISTRY[m.module_id]
    result: dict[str, tuple[float, float]] = {}
    theta = math.radians(float(getattr(m, "rotation_deg", 0.0) or 0.0))
    c, s = math.cos(theta), math.sin(theta)

    for port in entry.ports:
        try:
            lpfn = resolve_model(port.local_position_model)
            kwargs: dict = {}
            if "mirror_x" in inspect.signature(lpfn).parameters:
                kwargs["mirror_x"] = bool(getattr(m, "mirror_x", False))
            lx, ly = lpfn(m.parameters or {}, **kwargs)
        except Exception:
            continue  # skip unresolvable ports; they won't be matchable anyway
        wx = m.x_mm + c * lx - s * ly
        wy = m.y_mm + s * lx + c * ly
        result[port.id] = (wx, wy)

    return result


def _module_body_polygon(m: ModuleInstance):
    """Return a shapely Polygon for the rest-state outline of *m*, or None.

    Used as a FALLBACK coincidence criterion: two modules with the same
    module_id and parameters whose body polygons OVERLAP are treated as the
    same physical structural member (shared structure spanning the mirror axis).
    This fires when port positions do not coincide exactly (e.g. a guide blade
    whose stage is 2 mm off the mirror axis), but both blade bodies physically
    cross the axis and overlap, indicating they represent the same flexure blade
    driven from both sides.

    Imports shapely lazily (already a tree_screen.py dependency; guarded here
    to avoid a hard import in the module header).  Returns None on any failure.
    """
    try:
        import inspect as _inspect
        from shapely.geometry import Polygon as _Polygon
        from shapely.ops import unary_union as _unary_union
        from flexure_designer_gen3.builder.registry import MODULE_REGISTRY, resolve_model  # noqa: PLC0415

        if m.module_id not in MODULE_REGISTRY:
            return None
        entry = MODULE_REGISTRY[m.module_id]
        gfn = resolve_model(entry.geometry_model)
        rotation = float(getattr(m, "rotation_deg", 0.0) or 0.0)
        kwargs: dict = {"rotation_deg": rotation}
        if "mirror_x" in _inspect.signature(gfn).parameters:
            kwargs["mirror_x"] = bool(getattr(m, "mirror_x", False))
        polys = gfn(m.parameters or {}, m.x_mm, m.y_mm, **kwargs)
        rings = polys.get("outline", [])
        ps = []
        for ring in rings:
            if len(ring) < 3:
                continue
            p = _Polygon(list(ring))
            if p.is_valid and not p.is_empty:
                ps.append(p)
        if not ps:
            return None
        return _unary_union(ps)
    except Exception:
        return None


def _is_twin_coincident_with_primary(
    primary: ModuleInstance,
    twin: ModuleInstance,
    snap_tol: float = _SNAP_TOL_MM,
) -> bool:
    """Return True if *twin* is geometrically coincident with *primary*.

    Two-track coincidence test (v3, 2026-06-13):

    Track A — Port-position-set bijection (exact coincidence):
        The twin's world port *position set* bijectively matches the primary's
        world port position set within *snap_tol*, regardless of which port
        *id* each position belongs to.

        Rationale: in a symmetric assembly the twin of blade bA (at x0−d) lands
        at x0+d — coincident with primary blade bB, not with bA.  Matching by
        port-id therefore misses this cross-wise pair.  Matching by position set
        (greedy nearest-neighbor, bijective) catches it correctly.  This fires
        when a module exactly straddles the mirror axis or when two symmetric
        positions about the axis coincide exactly.

    Track B — Body-polygon overlap (shared-structure fallback):
        When Track A fails (port positions do not coincide exactly, e.g. because
        the guide stage is slightly off the mirror axis), the twin and primary
        body polygons are compared.  If they OVERLAP (non-zero intersection area)
        the twin is treated as shared structure: both mirror halves' copies of
        this blade physically cross the axis and together represent one shared
        flexure blade.  This fires for offset guide blades in a lever→guide
        chain where the stage is a few mm off-axis.

    Prerequisites for BOTH tracks:
      - module_id must match (same physical family).
      - parameters dict must match exactly (mirror copies parameters verbatim).

    Conservative: if either module has no resolvable ports (Track A) or no
    computable body polygon (Track B), returns False for that track.
    """
    if primary.module_id != twin.module_id:
        return False

    # Exact parameter equality (mirror copies parameters verbatim, so a true
    # coincident twin will always have identical parameters).
    if (primary.parameters or {}) != (twin.parameters or {}):
        return False

    # --- Track A: port-position-set bijection ---
    primary_ports = _module_port_world_positions(primary)
    twin_ports = _module_port_world_positions(twin)

    if primary_ports and twin_ports:
        tol2 = snap_tol ** 2
        primary_pts = list(primary_ports.values())
        twin_pts = list(twin_ports.values())

        if len(primary_pts) == len(twin_pts):
            used_primary: list[bool] = [False] * len(primary_pts)
            all_matched = True
            for tp in twin_pts:
                matched = False
                for i, pp in enumerate(primary_pts):
                    if not used_primary[i] and (pp[0]-tp[0])**2 + (pp[1]-tp[1])**2 <= tol2:
                        used_primary[i] = True
                        matched = True
                        break
                if not matched:
                    all_matched = False
                    break
            if all_matched:
                return True

    # --- Track B: body-polygon NEAR-IDENTITY (shared-structure fallback) ---
    # IoU >= 0.9, NOT mere intersection. "Any overlap" conflated CROSSING
    # members with SHARED members: a twin lever arm sweeping across the
    # primary's arm intersects in a small patch — that is an interference
    # candidate, not shared structure — and deduping it deleted the twin
    # INPUT module entirely (p10b: 38/48 'lowered model is not connected'
    # kills, twin stages stranded). Shared structure means the two bodies
    # occupy essentially the SAME region.
    primary_body = _module_body_polygon(primary)
    twin_body = _module_body_polygon(twin)
    if primary_body is not None and twin_body is not None:
        try:
            inter = primary_body.intersection(twin_body).area
            union = primary_body.union(twin_body).area
            if union > 0.0 and inter / union >= 0.9:
                return True
        except Exception:
            pass

    return False


def _default_axis(comp: Composition, primary_out) -> float:
    """Choose the default mirror axis for *comp*.

    The naive default (the output anchor's x) puts the axis at the output
    PORT — which for guides/compound parallelograms sits at the stage EDGE,
    half a stage-width off the assembly's symmetry plane. Reflections then
    land a few mm from their primaries: not coincident (no shared-stage
    dedupe) yet physically clashing (interference kill) — so no mirrored
    shared-stage design could ever pass the screen (p10b finding).

    Smarter default: if the OUTPUT MODULE (the module whose port carries the
    output anchor) is symmetric about its own body-centroid x — tested by
    reflecting a copy about that x and checking port-set BIJECTION (Track A
    only; Track B body-overlap is NOT used here because a rectangular lever
    body looks nearly self-symmetric under reflection about its own centroid,
    giving a spurious IoU≈0.96 that would wrong-classify the lever as
    symmetric) — AND the output module is NOT also the input-bearing module
    (a stage that carries both input and output is a "simple guide" fixture
    where the old output-anchor default is still correct; using the centroid
    would move the axis off the output port, breaking Step 8 because the
    never_dedupe guard prevents the shared stage from deduping), use the
    centroid x.  Otherwise fall back to the output anchor x exactly as
    before.

    An explicit ``axis_x_mm`` always bypasses this.

    Correction 2026-06-13: Track A only + input-bearing exclusion.
    """
    out_module = None
    for m in comp.modules:
        for _, (px, py) in _module_port_world_positions(m).items():
            if (px - primary_out.x_mm) ** 2 + (py - primary_out.y_mm) ** 2 <= 2.5 ** 2:
                out_module = m
                break
        if out_module is not None:
            break
    if out_module is None:
        return float(primary_out.x_mm)

    body = _module_body_polygon(out_module)
    if body is None:
        return float(primary_out.x_mm)
    cx = float(body.centroid.x)

    # Track A only: port-set bijection.  Do NOT use _is_twin_coincident_with_primary
    # here — that function also checks Track B (body IoU >= 0.9), which spuriously
    # returns True for asymmetric levers whose rectangular bodies nearly coincide
    # when reflected about their own centroid (IoU ≈ 0.96).
    reflected = _reflect_module(out_module, cx)
    out_ports = _module_port_world_positions(out_module)
    refl_ports = _module_port_world_positions(reflected)
    symmetric_by_ports = False
    if out_ports and refl_ports and len(out_ports) == len(refl_ports):
        tol2 = _SNAP_TOL_MM ** 2
        primary_pts = list(out_ports.values())
        twin_pts = list(refl_ports.values())
        used = [False] * len(primary_pts)
        all_matched = True
        for tp in twin_pts:
            matched = False
            for i, pp in enumerate(primary_pts):
                if not used[i] and (pp[0]-tp[0])**2+(pp[1]-tp[1])**2 <= tol2:
                    used[i] = True
                    matched = True
                    break
            if not matched:
                all_matched = False
                break
        symmetric_by_ports = all_matched

    if not symmetric_by_ports:
        return float(primary_out.x_mm)

    # Guard: if the output module is ALSO the input-bearing module (e.g. a
    # standalone guide stage that carries both the input port and output port),
    # the never_dedupe guard in mirror() will prevent it from being shared-deduped.
    # In that case Step 8 would fire because the reflected output port does not
    # coincide with the primary output anchor.  Fall back to output_anchor.x,
    # which places the twin stage at the correct reflected position and lets FE
    # union-find fuse both stages at the shared output node.
    input_anchors = [a for a in comp.anchors if getattr(a, "role", "") == "input"]
    for _ia in input_anchors:
        for _, (px, py) in out_ports.items():
            if (px - _ia.x_mm) ** 2 + (py - _ia.y_mm) ** 2 <= 2.5 ** 2:
                return float(primary_out.x_mm)

    return cx


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _ns(prefix: str, ident: str) -> str:
    """Prepend `prefix + "_"` to `ident`."""
    return f"{prefix}_{ident}"


def _namespace_comp(comp: Composition, prefix: str) -> Composition:
    """Prefix every instance_id, anchor id, and connection endpoint in *comp*.

    Mirrors nest._namespace_inner (same contract; separate copy so nest's
    public behaviour is not touched).
    """
    def mod_ns(m: ModuleInstance) -> ModuleInstance:
        return replace(
            m,
            instance_id=_ns(prefix, m.instance_id),
            extra_snap_points=tuple(
                {**sp, "id": _ns(prefix, sp["id"])}
                for sp in m.extra_snap_points
            ),
        )

    def ep_ns(ep: str) -> str:
        if "." in ep:
            inst, port = ep.split(".", 1)
            return f"{_ns(prefix, inst)}.{port}"
        return _ns(prefix, ep)

    def conn_ns(c):
        return replace(
            c,
            from_endpoint=ep_ns(c.from_endpoint),
            to_endpoint=ep_ns(c.to_endpoint),
            via_connector_instance=(
                _ns(prefix, c.via_connector_instance)
                if c.via_connector_instance else None
            ),
        )

    def grp_ns(g):
        return replace(
            g,
            id=_ns(prefix, g.id),
            instance_ids=tuple(_ns(prefix, i) for i in g.instance_ids),
        )

    return replace(
        comp,
        modules=tuple(mod_ns(m) for m in comp.modules),
        anchors=tuple(replace(a, id=_ns(prefix, a.id)) for a in comp.anchors),
        connections=tuple(conn_ns(c) for c in comp.connections),
        groups=tuple(grp_ns(g) for g in comp.groups),
    )


def _reflect_module(m: ModuleInstance, axis_x: float) -> ModuleInstance:
    """Reflect a module about the vertical line x = axis_x.

    Two-track reflection:

    **Asymmetric modules** (module_id in _ASYMMETRIC_MODULE_IDS, e.g. "lever"):
        These modules have native mirror_x support in _analysis/_geometry that
        applies a true local-frame x-reflection (mx = -1) BEFORE the rotation.
        For these modules the correct world-reflected placement is:
            origin  → (2·axis_x − ox, oy)
            rotation → θ (UNCHANGED — the local-frame reflection handles direction)
            mirror_x → toggled (False→True)
        Changing the rotation would double-apply the reflection and produce the
        wrong port positions.

    **Symmetric modules** (everything else):
        These have no mirror_x support. The world-reflection of their local frame
        is equivalent to:
            origin  → (2·axis_x − ox, oy)
            rotation → (180 − θ)  mod 360   (direction reverses after x-flip)
            mirror_x → unchanged (False for symmetric modules)
        This is the standard improper-rotation decomposition for geometrically
        symmetric bodies.
    """
    new_x = 2.0 * axis_x - m.x_mm
    new_y = m.y_mm
    if m.module_id in _ASYMMETRIC_MODULE_IDS:
        # Asymmetric: mirror_x handles the local-frame flip; rotation unchanged.
        new_theta = m.rotation_deg
        new_mirror_x = not m.mirror_x
    else:
        # Symmetric: rotation reverses direction after x-flip.
        new_theta = (180.0 - m.rotation_deg) % 360.0
        new_mirror_x = m.mirror_x
    return replace(m, x_mm=new_x, y_mm=new_y, rotation_deg=new_theta, mirror_x=new_mirror_x)


def _reflect_anchor(a: Anchor, axis_x: float) -> Anchor:
    """Reflect an anchor about the vertical line x = axis_x (y unchanged)."""
    return replace(a, x_mm=2.0 * axis_x - a.x_mm, y_mm=a.y_mm)


# ---------------------------------------------------------------------------
# Public helper: twin input position
# ---------------------------------------------------------------------------

def mirror_twin_input_position(
    primary: Composition,
    axis_x_mm: float | None = None,
) -> tuple[float, float]:
    """Return the world position of the twin's (free-riding) input port.

    Callers can use this as the future actuator-#2 attach point without
    modifying the returned mirrored composition (the twin input is intentionally
    NOT grounded — see design sketch §4 / Q-MIR-1).

    Parameters
    ----------
    primary:
        The PRIMARY (single-sided) composition *before* calling mirror().
    axis_x_mm:
        Mirror axis.  None = the primary's output anchor x (same default as
        mirror()).

    Returns
    -------
    (x_mm, y_mm): world coordinates of the reflected input anchor.
    """
    outputs = [a for a in primary.anchors if a.role == "output"]
    if not outputs:
        raise ValueError(
            "mirror_twin_input_position: primary composition has no output anchor; "
            "cannot determine default axis_x"
        )
    # Same default-axis logic as mirror() — the two MUST agree or the
    # actuator-#2 placement helper would disagree with the built geometry.
    axis = axis_x_mm if axis_x_mm is not None else _default_axis(primary, outputs[0])

    inputs = [a for a in primary.anchors if a.role == "input"]
    if not inputs:
        raise ValueError(
            "mirror_twin_input_position: primary composition has no input anchor"
        )
    a = inputs[0]
    return (2.0 * axis - a.x_mm, a.y_mm)


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------

def mirror(
    comp: Composition,
    *,
    axis_x_mm: float | None = None,
) -> Composition:
    """Mirror *comp* about a vertical axis to produce a symmetric two-sided composition.

    Parameters
    ----------
    comp:
        Primary (single-sided) composition. Must have at least one output anchor
        (used to determine the default mirror axis).
    axis_x_mm:
        X coordinate of the vertical mirror axis (mm). Default: the primary's
        output anchor x, so the twin's output stage lands coincident with the
        primary's — shared output body after FE merge.

    Returns
    -------
    Composition
        Merged composition:
          - Primary half modules + mount anchors (unchanged).
          - Twin half modules (prefixed "mir_") + twin mount anchors.
          - Exactly ONE input anchor (from primary).
          - Exactly ONE output anchor (from primary).
          - No twin input anchor (free-riding; see docstring / Q-MIR-1).
        Envelope = union of primary + reflected twin extents.

    Raises
    ------
    ValueError
        If *comp* has no output anchor (axis cannot be determined).
    ValueError
        If after building, the twin's output stage does not land within
        ``lowering._SNAP_TOL_MM`` of the primary's output stage (geometry
        error in the reflection; §6 guard precondition).
    """
    # ------------------------------------------------------------------
    # Step 0: validate — must have an output anchor
    # ------------------------------------------------------------------
    output_anchors = [a for a in comp.anchors if a.role == "output"]
    if not output_anchors:
        raise ValueError(
            "mirror: composition has no output anchor; cannot determine mirror axis. "
            "Compose with at least one output anchor before calling mirror()."
        )
    primary_out = output_anchors[0]
    axis = axis_x_mm if axis_x_mm is not None else _default_axis(comp, primary_out)

    # ------------------------------------------------------------------
    # Step 1: deep-copy the primary (defensive; dataclasses are frozen but
    # inner dicts/tuples could be aliased) and namespace the twin.
    # ------------------------------------------------------------------
    twin_raw = copy.deepcopy(comp)
    twin_ns = _namespace_comp(twin_raw, "mir")

    # ------------------------------------------------------------------
    # Step 2: reflect twin modules and anchors
    # ------------------------------------------------------------------
    twin_modules = tuple(_reflect_module(m, axis) for m in twin_ns.modules)
    twin_anchors_all = tuple(_reflect_anchor(a, axis) for a in twin_ns.anchors)

    # ------------------------------------------------------------------
    # Step 2b: shared-module dedupe (mirror() v2, 2026-06-12).
    #
    # A twin module that is geometrically coincident with its primary
    # counterpart represents SHARED structure (both mirror halves drive
    # the same physical member).  Keeping the twin copy would:
    #   (a) cause Gate I interference kills in the cheap screen for every
    #       candidate that places a module on the mirror axis, and
    #   (b) double-count that member's stiffness in the FE model (merged
    #       nodes + duplicate parallel elements).
    #
    # Dedupe rule: the twin module "mir_X" is dropped if its every port
    # world-position (by port id) coincides with primary module "X"'s
    # corresponding port within _SNAP_TOL_MM.  Also drop the dropped
    # twin modules' connections and mount anchors.
    #
    # Critical invariants preserved:
    #   - The twin INPUT module is on the far side of the axis (its input
    #     port reflects AWAY from the primary input) and can never be
    #     coincident; it always survives.
    #   - If the twin OUTPUT module was deduped (its primary is the shared
    #     central stage), the Step 8 coincidence guard below trivially
    #     passes because the twin output anchor already landed on the
    #     primary output anchor (which is why the module was deduped).
    #   - Non-straddling mirrors (offset lever trains) are byte-identical
    #     to before (no module is coincident → no module is dropped).
    # ------------------------------------------------------------------

    # Build a lookup: primary module instance_id → ModuleInstance
    primary_by_id = {m.instance_id: m for m in comp.modules}

    # For each twin module, check whether it is coincident with ANY primary
    # module of the same module_id.  Coincidence is tested by port position
    # SET (bijective point-set matching) rather than by port id, because
    # reflection can swap which port lands where (cross-wise pairing):
    # e.g. in a symmetric guide, blade bA at x0−d reflects to x0+d, which
    # is exactly where primary blade bB sits — NOT where bA sat.
    #
    # Each primary may absorb at most ONE twin (tracked in `used_primary_ids`)
    # to prevent degenerate many-to-one dedupe.
    deduped_twin_ids: set[str] = set()
    used_primary_ids: set[str] = set()

    # HARD GUARD: the twin counterpart of the INPUT-bearing module is never
    # deduped — it carries the twin input DOF that makes the composition
    # dual-drivable; deleting it silently degenerates the mirror into a
    # single-drive mechanism (p10b failure mode via the overlap fallback).
    never_dedupe: set[str] = set()
    _input_anchors = [a for a in comp.anchors if getattr(a, "role", "") == "input"]
    for _ia in _input_anchors:
        for pm in comp.modules:
            for _, (px, py) in _module_port_world_positions(pm).items():
                if (px - _ia.x_mm) ** 2 + (py - _ia.y_mm) ** 2 <= 2.5 ** 2:
                    never_dedupe.add(_ns("mir", pm.instance_id))
                    break

    # Group primaries by module_id for efficient cross-kind matching.
    primaries_by_module_id: dict[str, list[ModuleInstance]] = {}
    for pm in comp.modules:
        primaries_by_module_id.setdefault(pm.module_id, []).append(pm)

    for tm in twin_modules:
        if tm.instance_id in never_dedupe:
            continue
        if tm.instance_id.startswith("mir_"):
            # Search ALL primaries with the same module_id for a coincident one.
            candidates = primaries_by_module_id.get(tm.module_id, [])
            for pm in candidates:
                if pm.instance_id not in used_primary_ids and _is_twin_coincident_with_primary(pm, tm):
                    deduped_twin_ids.add(tm.instance_id)
                    used_primary_ids.add(pm.instance_id)
                    break  # first match wins; move to next twin

    # Filter twin modules, connections, and mount anchors.
    kept_twin_modules = tuple(
        tm for tm in twin_modules
        if tm.instance_id not in deduped_twin_ids
    )

    # Drop connections that reference a deduped twin instance.
    # (The primary's connections already cover the shared structure.)
    def _conn_refs_deduped(c) -> bool:
        for ep in (c.from_endpoint, c.to_endpoint):
            if "." in ep:
                inst_id = ep.split(".", 1)[0]
                if inst_id in deduped_twin_ids:
                    return True
            # via_connector_instance
        via = getattr(c, "via_connector_instance", None)
        if via and via in deduped_twin_ids:
            return True
        return False

    filtered_twin_connections = tuple(
        c for c in twin_ns.connections
        if not _conn_refs_deduped(c)
    )

    # ------------------------------------------------------------------
    # Step 3: anchor selection
    # Keep from primary: mounts + input + output (all anchors).
    # Keep from twin:    mounts ONLY (drop twin input/output — v1 has one pair)
    #                    AND drop mounts that belong to deduped twin modules
    #                    (the primary's mounts already cover the shared structure).
    # ------------------------------------------------------------------
    primary_anchors = comp.anchors  # all roles

    # Determine which twin mount anchors belong to deduped modules.
    # A twin mount anchor "belongs to" a deduped module if it lands at
    # the same world position as that deduped module's origin — i.e. the
    # anchor snaps onto the deduped module.  Simple conservative rule:
    # drop all twin mount anchors whose position exactly matches any
    # primary module's mount anchor position (within _SNAP_TOL_MM),
    # because if the module was deduped its mounts are identical.
    primary_mount_positions: set[tuple[float, float]] = set()
    for a in primary_anchors:
        if a.role == "mount":
            # Round to avoid floating-point hashing issues.
            primary_mount_positions.add((round(a.x_mm, 6), round(a.y_mm, 6)))

    tol2_sq = _SNAP_TOL_MM ** 2

    def _twin_mount_is_deduped(a: Anchor) -> bool:
        for (px, py) in primary_mount_positions:
            if (a.x_mm - px) ** 2 + (a.y_mm - py) ** 2 <= tol2_sq:
                return True
        return False

    twin_mounts = tuple(
        a for a in twin_anchors_all
        if a.role == "mount" and not _twin_mount_is_deduped(a)
    )

    merged_anchors = primary_anchors + twin_mounts

    # ------------------------------------------------------------------
    # Step 4: merge modules (primary first so declaration order is primary-first,
    # which matters for the PRBM fallback walk in _composition_kinematics).
    # ------------------------------------------------------------------
    merged_modules = comp.modules + kept_twin_modules

    # ------------------------------------------------------------------
    # Step 5: merge connections + groups
    # ------------------------------------------------------------------
    merged_connections = comp.connections + filtered_twin_connections
    merged_groups = comp.groups + twin_ns.groups

    # ------------------------------------------------------------------
    # Step 6: compute envelope = union of primary + reflected twin extents
    # ------------------------------------------------------------------
    # Gather all module origins and anchor positions from both halves.
    pts: list[tuple[float, float]] = (
        [(m.x_mm, m.y_mm) for m in merged_modules]
        + [(a.x_mm, a.y_mm) for a in merged_anchors]
    )
    max_x = max(p[0] for p in pts) + 10.0
    max_y = max(p[1] for p in pts) + 10.0
    merged_env = EnvelopeRect(
        width_mm=max(max_x, comp.envelope.width_mm),
        height_mm=max(max_y, comp.envelope.height_mm),
    )

    # ------------------------------------------------------------------
    # Step 7: assemble the merged composition
    # ------------------------------------------------------------------
    merged = Composition(
        envelope=merged_env,
        anchors=merged_anchors,
        modules=merged_modules,
        connections=merged_connections,
        groups=merged_groups,
        mounting_holes=comp.mounting_holes,
        label=f"mirror({comp.label or '?'})",
        snap_tolerance_mm=comp.snap_tolerance_mm,
        input_stroke_tolerance_frac=comp.input_stroke_tolerance_frac,
    )

    # ------------------------------------------------------------------
    # Step 8: coincidence check — twin's reflected output must land at the
    # same world position as the primary's output anchor (§6 guard).
    # ------------------------------------------------------------------
    # The twin output anchor was dropped from the merged composition, but we can
    # check the pre-drop reflected position (still in twin_anchors_all).
    # If the output-bearing module was shared-deduped (Step 2b), the twin output
    # anchor was already coincident with the primary output anchor by construction;
    # in that case the guard trivially passes (the condition at the axis is the
    # definition of the axis itself).
    # Skip the guard entirely when the output-bearing module's twin was
    # shared-deduped: the twin then drives the PRIMARY's stage directly (one
    # shared output member), and with a symmetry-plane axis the reflected
    # output PORT legitimately lands on the stage's opposite port — a
    # different point, same shared member.
    _out_mod_deduped = False
    for m in comp.modules:
        for _, (px, py) in _module_port_world_positions(m).items():
            if (px - primary_out.x_mm) ** 2 + (py - primary_out.y_mm) ** 2 <= 2.5 ** 2:
                if _ns("mir", m.instance_id) in deduped_twin_ids:
                    _out_mod_deduped = True
                break
        if _out_mod_deduped:
            break

    twin_out_candidates = [a for a in twin_anchors_all if a.role == "output"]
    if twin_out_candidates and not _out_mod_deduped:
        twin_out = twin_out_candidates[0]
        dx = twin_out.x_mm - primary_out.x_mm
        dy = twin_out.y_mm - primary_out.y_mm
        dist = math.hypot(dx, dy)
        if dist > _SNAP_TOL_MM:
            raise ValueError(
                f"mirror: twin output stage does not coincide with primary output stage "
                f"(distance {dist:.4f} mm > snap tolerance {_SNAP_TOL_MM:.4f} mm). "
                f"Primary output: ({primary_out.x_mm:.4f}, {primary_out.y_mm:.4f}); "
                f"twin output: ({twin_out.x_mm:.4f}, {twin_out.y_mm:.4f}). "
                f"This indicates the axis_x does not pass through the output anchor. "
                f"Use axis_x_mm=None (default) to auto-align to the output anchor x."
            )

    return merged
