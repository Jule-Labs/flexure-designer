"""Realized-geometry continuum-FEA verifier.

Beam-element audits articulate the *idealized* kinematic skeleton; they can pass
a mechanism whose realized (manufactured) geometry does not actually move — e.g.
a slot that closes into solid material, or an anchor patch that welds the stage
to the frame. This module runs a continuum FEA on the realized geometry to catch
those non-articulating cases. Phase 1 is a standalone verdict dataclass only: it
is not yet wired into the manufacturability badge. Ratio fields follow gen3's
convention — ``signed_ratio = input / output`` (a 100:1 reducer ≈ 100) and
``gain = output / input = 1 / signed_ratio`` — so the verdict NEVER carries a
bare ``ratio`` field.

Spec: docs/superpowers/specs/2026-06-15-manufacturable-geometry-fea-verification-design.md
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from shapely.geometry import Point as ShapelyPoint

from flexure_designer.analysis import (
    PlaneStressMaterial,
    _assemble_cst_sparse,
    _mesh_polygon_with_gmsh,
    _nodes_in_region,
    _solve_plane_stress_full,
    compute_cross_coupling_ratio,
)
from flexure_designer_gen3.builder.fabrication import (
    refine_slot_plate,
    frame_fallback_provenance,
    _PROCESS_FLOOR_MM,
)
from flexure_designer_gen3.builder.manufacturability_gate import (
    _FLEXURE_THICKNESS_KEYS,
)


REASON_GEOMETRY_UNREALIZABLE = "realized_geometry_unrealizable"
REASON_GEOMETRY_FAILED = "realized_geometry_failed"
REASON_PATCH_UNRESOLVED = "anchor_patch_unresolved"
REASON_SOLVE_DIVERGED = "solve_diverged"
REASON_NOT_ARTICULATING = "not_articulating"
REASON_OFF_RATIO = "off_ratio"
REASON_GMSH_UNAVAILABLE = "gmsh_unavailable"
# Converged (graded) mode only: the delivered mesh has fewer elements across some flexure than requested
# (minus one element of tolerance). Fail closed: a ratio from an under-resolved flexure is not converged.
REASON_MESH_UNDER_RESOLVED = "realized_mesh_under_resolved"
# The process slot-plate dropped (disconnected) part of the MECHANISM itself (e.g. a lever whose
# arms sit within one slot width of the root plane). The plate then has no such mechanism, so any
# number read from it would describe frame nodes, not the design: fail closed, no ratio.
REASON_MECHANISM_DROPPED = "mechanism_dropped_from_plate"
# The slot plate kept a bolted ground island (issue #28): the mechanism hangs off a separate
# plate piece held by bolts, which this solve does not model (it meshes one polygon and clamps
# the mount patches). Fail closed rather than solve the frame piece alone.
REASON_BOLTED_ISLAND = "bolted_ground_island_not_modelled"
# The realized solid's frame outer boundary fell back from the declared envelope
# to the mechanism bbox + margin — only a failure when the caller asserts a
# fixed-area / fixed-footprint claim (verify_realized(..., fixed_area=True)).
REASON_FRAME_FALLBACK = "frame_fallback_fixed_area"

# Boundary-patch BC resolution (reviewer F4): each gen3 Anchor maps to a SET of
# mesh node indices via a geometric patch clipped to the meshed solid, NOT a
# single nearest node (fragile under remesh). A patch that resolves fewer than
# MIN_PATCH_NODES nodes is treated as unresolved and fails closed.
MIN_PATCH_NODES = 3
_PATCH_RADIUS_MM = 1.5

# Kinematic-validity thresholds (Task 5, F5: NORMALIZED — no raw eigenvalues).
# Calibrated empirically against two fixtures (see
# docs/experiments/2026-06-15-realized-fea-phase1.md):
#   * known-good parallel_guide (wire_edm)   -> articulation 946.9, dof_ok True
#   * withdrawn rigid build_guided_reducer    -> articulation   6.77, dof_ok False
#
# articulation (THE GATE) = output motion under the intended-axis load / output
# motion under the orthogonal-axis load at the same input patch. A working
# flexure is far softer along its DOF (articulation >> 1); a rigidly-carried
# guide responds similarly to either push (articulation ~ 1). The two fixtures
# separate by ~140x (946.9 vs 6.77); ART_THRESH=50 sits in that gap with ~19x
# headroom above the good guide and ~7x below the rigid carry.
ART_THRESH = 50.0
# DIRECTIONALITY (the IN-LINE companion gate, 2026-06-18). The orthogonal-push
# articulation false-negatives IN-LINE mechanisms (input axis == output axis with
# a legitimate cross-axis response — e.g. a displacement INVERTER: its symmetric
# levers route an orthogonal push to the output axis too, so the orthogonal-push
# denominator is large and articulation reads ~32 < 50 despite being a real, clean
# mechanism). Directionality = |output ALONG its axis| / |output PERPENDICULAR|
# under the intended load (read from the SAME realized solve — no extra solve):
# a real mechanism routes the output cleanly along its axis (>> 1; the inverter
# reads ~19000), a rigid/floppy carry scatters it (~1; ground-structure fakes
# read 0.06-0.99). Used as an ADDITIVE pass condition (OR with articulation) so it
# unblocks in-line mechanisms WITHOUT changing any verdict the articulation gate
# already passes (guides/reducers pass on articulation; a blob fails BOTH).
DIR_THRESH = 50.0
#
# web_energy_fraction (DIAGNOSTIC ONLY, NOT a gate). Honest calibration finding:
# the strain-energy-localization cross-check the spec hoped for does NOT cleanly
# separate these two fixtures. Strain energy localizes into a handful of hot
# elements for BOTH the good guide and the rigid carry (a compliant region
# concentrates strain regardless of whether the WHOLE part articulates), and the
# smallest-min-edge-quartile 'web' proxy is anti-correlated with the real flexure
# blades (good guide web_frac=0.0014 < rigid web_frac=0.219 — the wrong order).
# The total strain energy DOES differ ~30x, but that is exactly the compliance
# signal the (normalized) articulation ratio already captures. Per the spec's
# explicit allowance ("you MAY use just the articulation ratio as the primary
# gate and report strain-energy as a diagnostic"), we gate on articulation alone
# and report web_energy_fraction as a non-gating diagnostic rather than fudge a
# web threshold that only works on one fixture. SE_FRAC_MIN is kept for the
# diagnostic's documented floor; it does NOT gate dof_ok.
SE_FRAC_MIN = 0.30

# Spring-steel-ish default, matching the gen3 blade convention: E = 200 GPa,
# nu = 0.3 (out_of_plane.py::_NU), out-of-plane depth 3.0 mm (the blade module's
# out_of_plane_thickness_mm default). thickness here is the PlaneStressMaterial
# out-of-plane depth (mm), NOT an in-plane bending dimension.
_DEFAULT_MATERIAL = PlaneStressMaterial(
    young_modulus_gpa=200.0,
    poisson_ratio=0.3,
    thickness=3.0,
)


@dataclass(frozen=True)
class RealizedVerdict:
    process: str
    ok: bool
    reason: str | None
    realized_signed_ratio_input_over_output: float | None = None
    realized_gain_output_over_input: float | None = None
    realized_parasitic_ratio: float | None = None
    dof_ok: bool | None = None
    n_soft_modes: int | None = None
    soft_mode_gap: float | None = None
    n_nodes: int | None = None
    # Geometry/frame provenance (None until the geometry is acquired at gate 1):
    # frame_fell_back is True when the realized frame outer boundary fell back
    # from the declared envelope to the mechanism bbox + margin (so a fixed-area
    # claim is unsupported); geometry_provenance carries the structured detail.
    frame_fell_back: bool | None = None
    geometry_provenance: dict | None = None
    notes: tuple[str, ...] = ()
    # Readout (2026-11-10 fix): the fields above (``realized_signed_ratio_input_over_output``
    # etc.) stay MAGNITUDES. These add the SIGNED ratio (input/output along the anchors'
    # axes, input load positive, so an inverting lever reads negative — same convention
    # as the beam audit's ``coupled_signed_ratio``), how the displacement was read, and
    # any flags (host body unresolved, non-rigid host, ...). See ``_anchor_readout``.
    realized_ratio_in_over_out_signed: float | None = None
    realized_readout_method: str | None = None
    realized_readout_flags: tuple[str, ...] = ()
    realized_readout_detail: dict | None = None

    def to_dict(self) -> dict:
        """Strict, JSON-serializable rendering of the verdict.

        Used by ``scripts/verify_realized.py --json`` and the realized-FEA
        artifact rows. Every value is a JSON primitive, list, or nested dict —
        and STRICTLY so: non-finite floats (e.g. ``gain = 1/0`` -> inf, or an
        infinite articulation) are coerced to ``None`` so the output survives
        ``json.dumps(..., allow_nan=False)`` and downstream automation never sees
        a bare ``Infinity``/``NaN`` token (a recurring artifact-readability trap).
        """
        import math

        def _fin(x):
            if isinstance(x, float) and not math.isfinite(x):
                return None
            return x

        def _clean(v):
            if isinstance(v, tuple):
                return [_clean(x) for x in v]
            if isinstance(v, list):
                return [_clean(x) for x in v]
            if isinstance(v, dict):
                return {k: _clean(x) for k, x in v.items()}
            return _fin(v)

        prov = _clean(self.geometry_provenance) if self.geometry_provenance is not None else None
        return {
            "process": self.process,
            "ok": self.ok,
            "reason": self.reason,
            "realized_signed_ratio_input_over_output": _fin(self.realized_signed_ratio_input_over_output),
            "realized_gain_output_over_input": _fin(self.realized_gain_output_over_input),
            "realized_parasitic_ratio": _fin(self.realized_parasitic_ratio),
            "dof_ok": self.dof_ok,
            "n_soft_modes": self.n_soft_modes,
            "soft_mode_gap": _fin(self.soft_mode_gap),
            "n_nodes": self.n_nodes,
            "frame_fell_back": self.frame_fell_back,
            "geometry_provenance": prov,
            "notes": list(self.notes),
            "realized_ratio_in_over_out_signed": _fin(self.realized_ratio_in_over_out_signed),
            "realized_readout_method": self.realized_readout_method,
            "realized_readout_flags": list(self.realized_readout_flags),
            "realized_readout_detail": _clean(self.realized_readout_detail)
            if self.realized_readout_detail is not None else None,
        }


def _has_subfloor_flexure(comp, floor: float) -> bool:
    """True if any module carries an in-plane flexure thickness param below the
    process floor — a blade/hinge thinner than the process can print will fuse to
    neighbouring material (or be dropped by the slicer) and print RIGID, so the
    realized solid is NOT the as-built part. The out-of-plane (depth) dimension is
    excluded; only in-plane bending thickness matters.
    """
    for m in getattr(comp, "modules", ()) or ():
        params = getattr(m, "parameters", None) or {}
        for k, v in params.items():
            if "out_of_plane" in k:
                continue
            if k in _FLEXURE_THICKNESS_KEYS and isinstance(v, (int, float)) and v < floor:
                return True
    return False


def _acquire_manufacturable_geometry(comp, process: str, limits=None, enforce_limits: bool = True):
    """Solve the ACTUAL per-process manufacturable solid, failing CLOSED.

    Returns ``(polygon, fail_reason)``:

    * On ANY exception from ``refine_slot_plate`` → ``(None, REASON_GEOMETRY_FAILED)``.
      We NEVER fall back to ``composition_outline`` — that would solve the
      *idealized* part and silently pass a mechanism whose as-built solid differs.
    * If any in-plane flexure thickness is below the process floor, OR the report
      reports non-empty ``fusing_gaps`` → ``(None, REASON_GEOMETRY_UNREALIZABLE)``.
      Until true sub-floor fusing is modelled, we refuse to solve a polygon that
      isn't the as-built part.
    * Otherwise coerce the geometry to a single shapely Polygon (largest part of a
      MultiPolygon by area; empty/None → ``(None, REASON_GEOMETRY_FAILED)``) and
      return ``(polygon, None)``.
    * If the plate dropped part of the mechanism (``report["dropped_mechanism_ids"]``
      non-empty) → ``(None, REASON_MECHANISM_DROPPED)`` (review 2026-11-10 finding 3).
    * If the plate kept a bolted ground island → ``(None, REASON_BOLTED_ISLAND)`` (issue #28).

    ``limits`` (``process_limits.ProcessLimits``) replaces the built-in process limits.
    ``enforce_limits=False`` solves the plate AS DRAWN when a width misses a limit, instead of
    the second case above. The caller must then report
    ``manufacturability_gate.process_limit_failures`` next to the result (issue #40).
    """
    try:
        geometry, report = refine_slot_plate(comp, process=process, limits=limits)
    except Exception:
        return None, REASON_GEOMETRY_FAILED

    floor = limits.min_feature_mm if limits is not None else _PROCESS_FLOOR_MM.get(process)
    if enforce_limits and floor is not None and _has_subfloor_flexure(comp, floor):
        return None, REASON_GEOMETRY_UNREALIZABLE
    if enforce_limits and report.get("fusing_gaps"):
        return None, REASON_GEOMETRY_UNREALIZABLE
    if report.get("dropped_mechanism_ids"):
        return None, REASON_MECHANISM_DROPPED
    if any(e.get("status") == "bolted" for e in report.get("ground_islands") or ()):
        return None, REASON_BOLTED_ISLAND

    if geometry is None or getattr(geometry, "is_empty", True):
        return None, REASON_GEOMETRY_FAILED

    geom_type = getattr(geometry, "geom_type", None)
    if geom_type == "MultiPolygon":
        parts = list(geometry.geoms)
        if not parts:
            return None, REASON_GEOMETRY_FAILED
        geometry = max(parts, key=lambda g: g.area)
    elif geom_type != "Polygon":
        return None, REASON_GEOMETRY_FAILED

    if geometry.is_empty:
        return None, REASON_GEOMETRY_FAILED
    return geometry, None


def _mesh_solid(polygon, mesh_size: float):
    """Mesh the realized solid into a triangle continuum mesh.

    Thin wrapper over ``analysis._mesh_polygon_with_gmsh`` so Task 4 can reuse
    the same entry point. Returns ``(points[N,2], triangles[M,3])`` (0-based node
    indices). If gmsh cannot be imported, raises ``RuntimeError`` carrying
    ``REASON_GMSH_UNAVAILABLE`` so the caller can map it to that fail reason.
    """
    try:
        return _mesh_polygon_with_gmsh(polygon, mesh_size)
    except ImportError as exc:
        raise RuntimeError(REASON_GMSH_UNAVAILABLE) from exc


# ---------------------------------------------------------------------------
# Anchor displacement READOUT (2026-11-10 fix of the diluted-disc defect)
# ---------------------------------------------------------------------------
# The old readout averaged |u| over EVERY mesh node in a 1.5 mm disc around the
# anchor. On a short lever arm that disc swallows ground nodes across a cut and
# near-stationary nodes beside the pivot, diluting the output (a 5:1 lever read 9.7,
# a 10:1 read 20.2) and it was unsigned. The load/BC patch (the disc) is unchanged;
# only the READ differs: the displacement is evaluated AT THE ANCHOR POINT from a
# least-squares rigid-body fit over nodes of the anchor's OWN host body, signed.
_HOST_NODE_TOL_MM = 0.02        # host polygon buffer when collecting its mesh nodes
_HOST_ANCHOR_TOL_MM = 0.05      # anchor within this of a member polygon -> candidate host
_FIT_GROW_ITERS = 6
_FIT_GROW_RADIUS_MM = 2.5       # fit stays LOCAL: only host nodes this close to the anchor
_FIT_GROW_TOL_FRAC = 0.02       # accept a node if its rigid-fit residual < 2 % of fit scale
_FIT_NONRIGID_RELRES = 0.25     # flag host_not_rigid above this relative residual
_FALLBACK_NEAREST_N = 12
READOUT_METHOD_RIGID_HOST = "rigid_fit_host_body"
READOUT_METHOD_RIGID_NEAREST = "rigid_fit_nearest_nodes"
READOUT_METHOD_LEGACY = "legacy_disc_mean_abs"
FLAG_HOST_UNRESOLVED = "host_body_unresolved_nearest_nodes_used"
FLAG_HOST_NOT_RIGID = "host_body_not_rigid"
FLAG_LEGACY_DISC = "legacy_disc_readout_no_host_info"


def _host_member_polygon(comp, a):
    """Polygon of the module (``render_members``) the anchor belongs to, or ``None``.

    Host = the member whose polygon is within ``_HOST_ANCHOR_TOL_MM`` of the anchor;
    ties (an anchor on a junction) go to the member overlapping the anchor's patch
    disc the most. Returns ``(polygon, instance_id)`` or ``(None, None)``.
    """
    try:
        from flexure_designer_gen3.builder.render_members import render_members  # noqa: PLC0415
        members = render_members(comp).members
    except Exception:
        return None, None
    pt = ShapelyPoint(a.x_mm, a.y_mm)
    disk = pt.buffer(_PATCH_RADIUS_MM)
    best = None
    for m in members:
        try:
            d = m.polygon.distance(pt)
        except Exception:
            continue
        if d > _HOST_ANCHOR_TOL_MM:
            continue
        try:
            ov = m.polygon.intersection(disk).area
        except Exception:
            ov = 0.0
        key = (ov, -d)
        if best is None or key > best[0]:
            best = (key, m)
    if best is None:
        return None, None
    return best[1].polygon, best[1].instance_id


_FLEXURE_SHRINK_MM = 0.02      # nodes on a flexure's root face stay ground (they are the clamp line)
MIN_GROUND_NODES = 6           # below this a mount patch is extended to the nearest non-flexure nodes


def _flexure_region(comp):
    """The compliant material of the composition (blades, lever hinge strips, notch-hinge strips) as one shapely
    geometry, or ``None`` when the composition has none or the member polygons cannot be resolved. Rigid
    bodies, links, islands and pads are NOT flexure material. Each flexure is cut back by ``_FLEXURE_SHRINK_MM``
    ALONG its axis at both ends (never sideways, so its long-edge boundary nodes count as flexure) so the nodes
    on its root / tip face stay ground: they are the clamp line, not flexure."""
    try:
        from shapely.geometry import LineString  # noqa: PLC0415
        from shapely.ops import unary_union  # noqa: PLC0415
        from flexure_designer_gen3.builder.fabrication import _root_features  # noqa: PLC0415
        from flexure_designer_gen3.builder.render_members import render_members  # noqa: PLC0415
        members = {m.instance_id: m.polygon for m in render_members(comp).members}
        parts = []
        for f in _root_features(comp):
            poly = members.get(f["instance_id"])
            if poly is None or poly.is_empty:
                continue
            if f["kind"] == "notch_hinge":
                a, b = f["ends"][0][3], f["ends"][1][3]          # compliant strip: start of notch .. end of notch
            else:
                a, b = f["ends"][0][0], f["ends"][0][1]          # blade root..tip, lever hinge root..far
            dx, dy = b[0] - a[0], b[1] - a[1]
            n = float(np.hypot(dx, dy))
            if n <= 2 * _FLEXURE_SHRINK_MM:
                continue
            ux, uy = dx / n, dy / n
            axis = LineString([(a[0] + ux * _FLEXURE_SHRINK_MM, a[1] + uy * _FLEXURE_SHRINK_MM),
                               (b[0] - ux * _FLEXURE_SHRINK_MM, b[1] - uy * _FLEXURE_SHRINK_MM)])
            if f["kind"] == "lever_hinge":
                core = poly.buffer(1e-3).intersection(axis.buffer(f["thickness_mm"] / 2.0 + 0.1, cap_style=2))
            else:
                core = poly.buffer(1e-3).intersection(axis.buffer(50.0, cap_style=2))
            if not core.is_empty:
                parts.append(core)
        return unary_union(parts) if parts else None
    except Exception:
        return None


def ground_nodes(points, comp, mount_anchors, polygon):
    """Mesh nodes to clamp for the mount anchors: the nodes of each anchor's disc that are NOT inside a
    flexure's own material (a mount anchor at a blade or hinge root would otherwise clamp the first
    ``_PATCH_RADIUS_MM`` of the flexure and shorten it). A mount left with fewer than ``MIN_GROUND_NODES``
    is extended to its nearest non-flexure nodes instead of clamping flexure nodes. Returns
    ``(indices, info)`` with ``info = {anchor_id: {"disc": n, "flexure_excluded": n, "ground": n,
    "extended": bool}}``. Without any flexure region the result is the plain disc, as before."""
    import shapely  # noqa: PLC0415
    pts = np.asarray(points, dtype=float)
    F = _flexure_region(comp)
    in_flex = (shapely.contains_xy(F, pts[:, 0], pts[:, 1]) if F is not None
               else np.zeros(len(pts), dtype=bool))
    chunks, info = [], {}
    for a in mount_anchors:
        disk = ShapelyPoint(a.x_mm, a.y_mm).buffer(_PATCH_RADIUS_MM)
        region = disk.intersection(polygon)
        disc = np.array([], dtype=int)
        if not region.is_empty:
            disc = np.nonzero(shapely.covers(region, shapely.points(pts[:, 0], pts[:, 1])))[0]
            if disc.size == 0:
                buf = region.buffer(_PATCH_RADIUS_MM / 2.0)
                disc = np.nonzero(shapely.covers(buf, shapely.points(pts[:, 0], pts[:, 1])))[0]
        keep = disc[~in_flex[disc]]
        extended = False
        if keep.size < MIN_GROUND_NODES and F is not None:
            cand = np.nonzero(~in_flex)[0]
            d = np.hypot(pts[cand, 0] - a.x_mm, pts[cand, 1] - a.y_mm)
            keep = cand[np.argsort(d)[:max(MIN_GROUND_NODES, keep.size)]]
            extended = True
        info[a.id] = {"disc": int(disc.size), "flexure_excluded": int(np.count_nonzero(in_flex[disc])),
                      "ground": int(keep.size), "extended": extended}
        chunks.append(keep)
    idx = np.unique(np.concatenate(chunks)) if chunks else np.array([], dtype=int)
    return idx, info


def _host_node_indices(points, polygon) -> np.ndarray:
    """Mesh node indices lying on (or within a hair of) the host body polygon."""
    import shapely  # noqa: PLC0415
    pts = np.asarray(points, dtype=float)
    buf = polygon.buffer(_HOST_NODE_TOL_MM)
    mask = shapely.contains_xy(buf, pts[:, 0], pts[:, 1])
    return np.nonzero(mask)[0]


def _rigid_fit(pts, u2):
    """Least-squares planar rigid-body (tx, ty, theta) about the node centroid.

    ``u ≈ [tx - θ·(y-cy), ty + θ·(x-cx)]``. Returns ``(params, centre, relres)``
    where relres = ||residual|| / ||u|| over the fitted nodes."""
    c = pts.mean(axis=0)
    r = pts - c
    n = len(pts)
    A = np.zeros((2 * n, 3))
    b = np.zeros(2 * n)
    A[0::2, 0] = 1.0
    A[0::2, 2] = -r[:, 1]
    A[1::2, 1] = 1.0
    A[1::2, 2] = r[:, 0]
    b[0::2] = u2[:, 0]
    b[1::2] = u2[:, 1]
    sol, *_ = np.linalg.lstsq(A, b, rcond=None)
    nb = float(np.linalg.norm(b))
    rel = float(np.linalg.norm(A @ sol - b) / nb) if nb > 0.0 else 0.0
    return sol, c, rel


def _rigid_eval(sol, c, xy):
    tx, ty, th = sol
    dx, dy = xy[0] - c[0], xy[1] - c[1]
    return np.array([tx - th * dy, ty + th * dx])


def _anchor_readouts(u, points, specs, host_idx):
    """Signed displacement of each anchor, evaluated AT the anchor point, one LOCAL fit per anchor.

    ``specs``: list of ``(xy, axis, seed_idx)``. ``host_idx``: mesh nodes of the anchors' own host
    body (``None``/short -> fail-closed fallback to the nearest mesh nodes, flagged; never the old
    disc). Per anchor, a rigid-body (tx, ty, theta) least-squares fit is region-grown from the
    anchor's BC disc restricted to host nodes: fit, keep host nodes within ``_FIT_GROW_RADIUS_MM`` of
    the anchor whose residual is under ``_FIT_GROW_TOL_FRAC`` (2 %) of the fit scale, refit. This rejects
    the compliant hinge / clamped-pad nodes of a monolithic lever module, keeps the arm, and stays
    LOCAL, so a host that itself bends (a long thin arm) is read where the anchor is rather than
    through one global rigid motion. Returns ``([values], info)``.
    """
    pts = np.asarray(points, dtype=float)
    u2 = np.asarray(u, dtype=float).reshape(-1, 2)
    flags: list[str] = []
    vals, ns, rels = [], [], []
    method = READOUT_METHOD_RIGID_HOST
    host_ok = host_idx is not None and len(host_idx) >= MIN_PATCH_NODES
    if not host_ok:
        method = READOUT_METHOD_RIGID_NEAREST
        flags.append(FLAG_HOST_UNRESOLVED)
    for xy, axis, seed_idx in specs:
        xy = np.asarray(xy, dtype=float)
        if host_ok:
            host = np.asarray(host_idx, dtype=int)
            near = host[np.linalg.norm(pts[host] - xy, axis=1) <= _FIT_GROW_RADIUS_MM]
            seed = np.intersect1d(np.asarray(seed_idx, dtype=int), near)
            if len(seed) < MIN_PATCH_NODES:
                d = np.linalg.norm(pts[host] - xy, axis=1)
                seed = host[np.argsort(d)[:_FALLBACK_NEAREST_N]]
                near = np.union1d(near, seed)
        else:
            d = np.linalg.norm(pts - xy, axis=1)
            seed = np.argsort(d)[:_FALLBACK_NEAREST_N]     # nearest nodes only; no growth
            near = seed
        S = seed
        sol, c, rel = _rigid_fit(pts[S], u2[S])
        for _ in range(0 if not host_ok else _FIT_GROW_ITERS):
            pred = np.stack([sol[0] - sol[2] * (pts[near, 1] - c[1]),
                             sol[1] + sol[2] * (pts[near, 0] - c[0])], axis=1)
            res = np.linalg.norm(u2[near] - pred, axis=1)
            scale = float(np.max(np.linalg.norm(pred[np.isin(near, S)], axis=1)))
            new = near[res <= _FIT_GROW_TOL_FRAC * scale] if scale > 0.0 else S
            if len(new) < MIN_PATCH_NODES or (len(new) == len(S) and np.all(np.sort(new) == np.sort(S))):
                break
            S = new
            sol, c, rel = _rigid_fit(pts[S], u2[S])
        if rel > _FIT_NONRIGID_RELRES and FLAG_HOST_NOT_RIGID not in flags:
            flags.append(FLAG_HOST_NOT_RIGID)
        uv = _rigid_eval(sol, c, xy)
        vals.append(float(uv[0] if axis == "x" else uv[1]))
        ns.append(int(len(S)))
        rels.append(rel)
    return vals, {"method": method, "n_fit_nodes": ns, "relres": max(rels), "flags": flags}


# Test/audit switch ONLY: True reproduces the pre-fix disc mean-of-|u| readout so the
# before/after impact audit can be re-run. Never set in production code.
import os as _os  # noqa: E402
_FORCE_LEGACY_READOUT = _os.environ.get("FLEXURE_REALIZED_LEGACY_READOUT") == "1"


def _read_in_out_signed(u, points, patches):
    """``(input_signed, output_signed, readout_info)`` for the 1-in/1-out solve."""
    in_idx = np.asarray(patches["input_idx"], dtype=int)
    out_idx = np.asarray(patches["output_idx"], dtype=int)
    ia, oa = patches["input_axis"], patches["output_axis"]
    if _FORCE_LEGACY_READOUT or "input_xy" not in patches or "output_xy" not in patches:
        def _m(idx, ax):
            return float(np.mean(np.abs(u[2 * idx] if ax == "x" else u[2 * idx + 1])))
        info = {"method": READOUT_METHOD_LEGACY, "n_fit_nodes": None, "relres": None,
                "flags": [FLAG_LEGACY_DISC]}
        return _m(in_idx, ia), _m(out_idx, oa), info
    (vi,), i1 = _anchor_readouts(u, points, [(patches["input_xy"], ia, in_idx)],
                                 patches.get("input_host_idx"))
    (vo,), i2 = _anchor_readouts(u, points, [(patches["output_xy"], oa, out_idx)],
                                 patches.get("output_host_idx"))
    info = {"method": i1["method"] if i1["method"] == i2["method"] else f"{i1['method']}+{i2['method']}",
            "n_fit_nodes": {"input": i1["n_fit_nodes"][0], "output": i2["n_fit_nodes"][0]},
            "relres": max(i1["relres"], i2["relres"]),
            "flags": list(dict.fromkeys(i1["flags"] + i2["flags"]))}
    return vi, vo, info


def _anchor_patches(comp, points):
    """Resolve gen3 anchors to mesh node-index patches, failing CLOSED.

    For each anchor an axis-symmetric shapely disk of radius ``_PATCH_RADIUS_MM``
    is built around ``(x_mm, y_mm)`` and intersected with the meshed solid via
    ``analysis._nodes_in_region`` (which retries with a tolerance buffer if the
    strict patch is empty). Mount patches are unioned; the single input/output
    anchors contribute their patch plus their force/motion axis.

    Returns ``(patches, fail_reason)``:

    * On success ``patches`` is
      ``{"mount_idx": ndarray, "input_idx": ndarray, "input_axis": "x"|"y",
         "output_idx": ndarray, "output_axis": "x"|"y"}`` and ``fail_reason`` is
      ``None``.
    * If any of the mount / input / output patches resolves fewer than
      ``MIN_PATCH_NODES`` nodes (or the input/output anchor is missing), returns
      ``({}, REASON_PATCH_UNRESOLVED)``.
    """
    points = np.asarray(points)

    def _patch(a) -> np.ndarray:
        disk = ShapelyPoint(a.x_mm, a.y_mm).buffer(_PATCH_RADIUS_MM)
        return _nodes_in_region(points, disk, _PATCH_RADIUS_MM)

    anchors = getattr(comp, "anchors", ()) or ()
    mount_anchors = [a for a in anchors if a.role == "mount"]
    input_anchors = [a for a in anchors if a.role == "input"]
    output_anchors = [a for a in anchors if a.role == "output"]

    if not mount_anchors or not input_anchors or not output_anchors:
        return {}, REASON_PATCH_UNRESOLVED

    mount_lists = [_patch(a) for a in mount_anchors]
    if mount_lists:
        mount_idx = np.unique(np.concatenate(mount_lists))
    else:
        mount_idx = np.array([], dtype=int)

    input_anchor = input_anchors[0]
    output_anchor = output_anchors[0]
    input_idx = _patch(input_anchor)
    output_idx = _patch(output_anchor)

    if (
        len(mount_idx) < MIN_PATCH_NODES
        or len(input_idx) < MIN_PATCH_NODES
        or len(output_idx) < MIN_PATCH_NODES
    ):
        return {}, REASON_PATCH_UNRESOLVED

    def _host(a):
        poly, _iid = _host_member_polygon(comp, a)
        return _host_node_indices(points, poly) if poly is not None else None

    return (
        {
            "mount_idx": mount_idx,
            "input_idx": input_idx,
            "input_axis": input_anchor.force_axis,
            "output_idx": output_idx,
            "output_axis": output_anchor.motion_axis,
            # readout info (see _anchor_readout): anchor points + own-host-body nodes.
            "input_xy": (input_anchor.x_mm, input_anchor.y_mm),
            "output_xy": (output_anchor.x_mm, output_anchor.y_mm),
            "input_host_idx": _host(input_anchor),
            "output_host_idx": _host(output_anchor),
        },
        None,
    )


def _solve_realized(polygon, patches, points, triangles, material=_DEFAULT_MATERIAL):
    """Continuum solve of the realized solid under the anchor boundary patches.

    SINGLE-MESH OWNERSHIP: the caller owns the one mesh (``points``, ``triangles``)
    and threads it through mesh → patch → solve. This function does NOT mesh — it
    receives the SAME ``points``/``triangles`` that ``_anchor_patches`` resolved
    its node indices against, so the patch indices and the solved DOFs refer to
    one identical node set (a self-meshing solve would silently renumber nodes and
    invalidate the patches).

    Reuses the gen1 region/index-mode static solve
    (``analysis._solve_plane_stress_full``) with the mount patch clamped and the
    input patch loaded by a UNIT total force along the input axis. Reads the REAL
    behaviour off the displacement field:

    * ``signed_ratio`` = mean|u·input_axis| over input nodes / mean|u·output_axis|
      over output nodes (gen3 convention: input / output; a 100:1 reducer ≈ 100).
    * ``gain`` = 1 / signed_ratio.
    * ``parasitic`` = ``compute_cross_coupling_ratio`` at the output patch
      (orthogonal / intended response).

    Keeps ``K``, ``u``, ``points``, ``triangles`` so Task 5's kinematic-validity
    check can reuse them without re-meshing or re-assembling.

    Raises ``RuntimeError(REASON_SOLVE_DIVERGED)`` on a singular/NaN solve or a
    vanishing-output divide-by-zero.
    """
    K = _assemble_cst_sparse(points, triangles, material.D, material.thickness)

    input_axis = patches["input_axis"]
    output_axis = patches["output_axis"]
    load_direction = (1.0, 0.0) if input_axis == "x" else (0.0, 1.0)

    try:
        result = _solve_plane_stress_full(
            polygon,
            material,
            fixed_indices=patches["mount_idx"],
            loaded_indices=patches["input_idx"],
            load_direction=load_direction,
            load_total_n=1.0,
            points=points,
            triangles=triangles,
        )
    except Exception as exc:  # singular K_ff, etc.
        raise RuntimeError(REASON_SOLVE_DIVERGED) from exc

    u = result["u"]
    if u is None or not np.all(np.isfinite(u)):
        raise RuntimeError(REASON_SOLVE_DIVERGED)

    input_idx = np.asarray(patches["input_idx"], dtype=int)
    output_idx = np.asarray(patches["output_idx"], dtype=int)

    # SIGNED, anchor-point, own-host-body readout (see _anchor_readout). Input is
    # loaded in +axis so its displacement is positive; an inverting mechanism has a
    # negative output and hence a negative directed ratio.
    input_disp_s, output_disp_s, ro_info = _read_in_out_signed(u, points, patches)
    input_disp = abs(input_disp_s)
    output_disp = abs(output_disp_s)

    if output_disp < 1e-18 or input_disp < 1e-18:
        raise RuntimeError(REASON_SOLVE_DIVERGED)

    signed_ratio = input_disp / output_disp              # magnitude (back-compat)
    directed_ratio = input_disp_s / output_disp_s        # signed, input/output
    gain = 1.0 / signed_ratio if signed_ratio != 0.0 else float("inf")

    parasitic = compute_cross_coupling_ratio(output_axis, output_idx, points, u)

    return {
        "K": K,
        "u": u,
        "points": points,
        "triangles": triangles,
        "signed_ratio": signed_ratio,
        "signed_ratio_directed": directed_ratio,
        "input_disp": input_disp,
        "readout": ro_info,
        "gain": gain,
        "parasitic": parasitic,
        "n_nodes": len(points),
        # carried for Task 5 so the orthogonal-load re-solve reuses the SAME mesh
        # / material / boundary patches without re-meshing.
        "polygon": polygon,
        "material": material,
    }


# ---------------------------------------------------------------------------
# Task 5: normalized kinematic-validity (does it actually articulate?)
# ---------------------------------------------------------------------------

def _element_strain_energies(K_or_D, u, points, triangles, material):
    """Per-element CST strain energy ``0.5 ueᵀ Ke ue`` and per-element min edge
    length. Returns ``(energies[M], min_edges[M])`` (degenerate elements -> 0).

    Recomputes each element stiffness ``Ke`` directly (cheaper + clearer than
    slicing the assembled global K), matching ``analysis._assemble_cst_sparse``.
    """
    D = material.D
    thickness = material.thickness
    pts = np.asarray(points, dtype=float)
    tris = np.asarray(triangles, dtype=int)
    energies = np.zeros(len(tris), dtype=float)
    min_edges = np.zeros(len(tris), dtype=float)

    for t, tri in enumerate(tris):
        i, j, k = int(tri[0]), int(tri[1]), int(tri[2])
        xi, yi = pts[i]
        xj, yj = pts[j]
        xk, yk = pts[k]

        area2 = (xj - xi) * (yk - yi) - (xk - xi) * (yj - yi)
        if abs(area2) < 1e-30:
            continue
        A = abs(area2) / 2.0

        b_i = (yj - yk) / area2
        b_j = (yk - yi) / area2
        b_k = (yi - yj) / area2
        c_i = (xk - xj) / area2
        c_j = (xi - xk) / area2
        c_k = (xj - xi) / area2

        B = np.array(
            [
                [b_i, 0.0, b_j, 0.0, b_k, 0.0],
                [0.0, c_i, 0.0, c_j, 0.0, c_k],
                [c_i, b_i, c_j, b_j, c_k, b_k],
            ]
        )
        Ke = thickness * A * (B.T @ D @ B)

        dof = [2 * i, 2 * i + 1, 2 * j, 2 * j + 1, 2 * k, 2 * k + 1]
        ue = u[dof]
        energies[t] = 0.5 * float(ue @ (Ke @ ue))

        e_ij = float(np.hypot(xj - xi, yj - yi))
        e_jk = float(np.hypot(xk - xj, yk - yj))
        e_ki = float(np.hypot(xi - xk, yi - yk))
        min_edges[t] = min(e_ij, e_jk, e_ki)

    return energies, min_edges


def _articulation(solve_result, patches) -> float:
    """Dimensionless: output motion (along the output axis) under the intended
    input-axis load DIVIDED BY output motion under a load rotated 90° at the
    SAME input patch. Reuses the cached mesh so it does not re-mesh.

    A real flexure routes motion to the output along its DOF and resists the
    orthogonal push -> articulation >> 1. A rigidly-carried guide moves with its
    carrier regardless of load direction -> articulation ~ 1.
    """
    polygon = solve_result["polygon"]
    material = solve_result["material"]
    points = solve_result["points"]
    triangles = solve_result["triangles"]

    input_axis = patches["input_axis"]
    output_axis = patches["output_axis"]
    output_idx = np.asarray(patches["output_idx"], dtype=int)

    intended_dir = (1.0, 0.0) if input_axis == "x" else (0.0, 1.0)
    orthogonal_dir = (0.0, 1.0) if input_axis == "x" else (1.0, 0.0)

    def _out_disp(load_dir) -> float:
        res = _solve_plane_stress_full(
            polygon,
            material,
            fixed_indices=patches["mount_idx"],
            loaded_indices=patches["input_idx"],
            load_direction=load_dir,
            load_total_n=1.0,
            points=points,
            triangles=triangles,
        )
        u2 = res["u"]
        comp = u2[2 * output_idx] if output_axis == "x" else u2[2 * output_idx + 1]
        return float(np.mean(np.abs(comp)))

    intended = _out_disp(intended_dir)
    orthogonal = _out_disp(orthogonal_dir)
    if orthogonal < 1e-30:
        return float("inf")
    return intended / orthogonal


def _directionality(solve_result, patches) -> float:
    """Dimensionless IN-LINE-correct companion to ``_articulation`` (see DIR_THRESH).

    Output motion ALONG its axis vs PERPENDICULAR to it, under the intended input
    load — read from the SAME realized solve (``solve_result["u"]`` IS the
    intended-load response), so NO extra solve. A real mechanism routes the output
    cleanly along its axis (>> 1); a rigid/floppy carry scatters it (~1). This
    reads high for in-line mechanisms (e.g. a displacement inverter) that the
    orthogonal-push articulation false-negatives.
    """
    u = solve_result["u"]
    output_axis = patches["output_axis"]
    output_idx = np.asarray(patches["output_idx"], dtype=int)
    # MEAN-ABSOLUTE component magnitudes (matching _articulation / _solve_realized),
    # NOT signed patch means: an output patch that ROTATES or SHEARS under the load
    # has antisymmetric perpendicular motion that CANCELS in a signed mean → a
    # spuriously huge directionality that could false-pass a bad in-line mechanism.
    # The abs-mean counts that perpendicular motion so a rotating/shearing patch
    # reads ~1 and fails (Codex P1 2026-06-18).
    out_x = float(np.mean(np.abs(u[2 * output_idx])))
    out_y = float(np.mean(np.abs(u[2 * output_idx + 1])))
    along = out_x if output_axis == "x" else out_y
    perp = out_y if output_axis == "x" else out_x
    return along / (perp + 1e-30)


def _kinematic_validity(solve_result, patches, polygon):
    """Normalized kinematic-validity verdict (F5): does the realized solid
    actually articulate along its intended DOF?

    Phase 1 gates on ONE dimensionless metric (NO raw eigenvalue thresholds):

    * **articulation** (THE GATE) = output motion under the intended-axis load /
      output motion under the orthogonal-axis load at the same input patch. A
      real flexure is far softer along its DOF (articulation >> 1); a rigid carry
      responds similarly to either push (articulation ~ 1). Gate: ``>= ART_THRESH``.

    ``web_energy_fraction`` is recorded as **non-gating provenance only**. The
    Task-5 calibration found the strain-energy-web proxy does NOT separate the
    good guide from the rigid carry (see the ART_THRESH/SE_FRAC_MIN notes), so it
    is reported but NEVER gates ``dof_ok`` — gating on it would be dishonest.

    Returns ``(dof_ok, diagnostics)`` where diagnostics carries ``articulation``,
    ``web_energy_fraction`` (diagnostic), ``web_threshold_mm``, and optionally
    ``soft_mode_gap`` (diagnostic only).
    """
    u = solve_result["u"]
    points = solve_result["points"]
    triangles = solve_result["triangles"]
    material = solve_result["material"]

    articulation = _articulation(solve_result, patches)
    directionality = _directionality(solve_result, patches)

    energies, min_edges = _element_strain_energies(
        None, u, points, triangles, material
    )
    total_energy = float(np.sum(energies))

    # Web classification (mesh-derived, scale-free): the spec permits using the
    # smallest-min-edge quartile of elements as the 'web' proxy. gmsh sizes the
    # mesh finer across thin members, so the thinnest-edge elements ARE the
    # flexure webs. This needs no Composition handle and is robust to remesh.
    if len(min_edges):
        web_thresh = float(np.quantile(min_edges, 0.25))
    else:
        web_thresh = 0.0

    if total_energy <= 0.0:
        web_fraction = 0.0
    else:
        web_mask = min_edges <= web_thresh
        web_fraction = float(np.sum(energies[web_mask]) / total_energy)

    diag = {
        "articulation": articulation,
        "directionality": directionality,
        "web_energy_fraction": web_fraction,
        "web_threshold_mm": web_thresh,
    }

    # GATE: pass if EITHER the orthogonal-push articulation is high (guides/
    # reducers — the original validated metric, leaves every currently-passing
    # verdict unchanged) OR the directionality is high (IN-LINE mechanisms like a
    # displacement inverter, which the orthogonal-push test false-negatives). The
    # OR is additive — a rigid/floppy carry fails BOTH (low articulation AND low
    # directionality). web_energy_fraction stays a non-gating diagnostic.
    dof_ok = (articulation >= ART_THRESH) or (directionality >= DIR_THRESH)
    return dof_ok, diag


# ---------------------------------------------------------------------------
# Task 6: top-level ordered-gate verdict
# ---------------------------------------------------------------------------

# Default realized-solve mesh size (mm) — matches the fidelity the Task 4/5
# fixtures and _solve_realized default were calibrated at.
_DEFAULT_MESH_SIZE = 0.3

# Ratio-vs-target tolerance: ±30% relative band, matching the gen3 gate-policy
# convention (canonical_seed_pool ratio_band_multiplier (0.7, 1.3)).
RATIO_BAND_MULTIPLIER = (0.7, 1.3)

# Coarse mesh for the UI deformation VIEWER: the fine _DEFAULT_MESH_SIZE (0.3 mm)
# meshes a typical part to ~40k nodes — far too large for an interactive JSON
# payload. ~2 mm gives a few-thousand-node mesh that renders the deformed solid
# smoothly. The viewer SHOWS motion; it is not the accuracy path (that is the
# verify_* functions at the fine mesh).
_VIEWER_MESH_SIZE_MM = 2.0


def _finite_or_none(x):
    try:
        xf = float(x)
        return xf if np.isfinite(xf) else None
    except (TypeError, ValueError):
        return None


def realized_deformation(comp, process: str = "wire_edm", *, mesh_size=None,
                         limits=None, enforce_limits: bool = True):
    """Realized-FEA deformation field of the MANUFACTURABLE solid, for the UI viewer.

    Runs the same acquire → mesh → patch → solve pipeline as ``verify_realized`` (on
    the per-process manufacturable geometry, NOT the idealized beam skeleton), then
    returns the rest mesh plus the displacement field NORMALIZED to a 1 mm input
    stroke. Because the realized solve is linear, the UI scales that field by the
    desired stroke client-side (one solve, instant slider) and draws
    ``rest + stroke_mm · displacement_per_mm``.

    Returns a dict:
      ``{"points": [[x,y]...], "triangles": [[i,j,k]...],
         "displacement_per_mm": [[dx,dy]...], "n_nodes", "n_triangles",
         "signed_ratio", "parasitic", "input_axis", "output_axis", "process",
         "bbox": [minx,miny,maxx,maxy]}``
    or ``{"error": <reason>}`` if the geometry/patches/solve fail (fails closed,
    same reasons as ``verify_realized``). Uses the FIRST input/output anchor, so it
    targets single-input mechanisms (the builder's typical case).
    """
    if mesh_size is None:
        mesh_size = _VIEWER_MESH_SIZE_MM

    polygon, fail_reason = _acquire_manufacturable_geometry(comp, process, limits, enforce_limits)
    if fail_reason is not None or polygon is None:
        return {"error": fail_reason or REASON_GEOMETRY_FAILED}
    try:
        points, triangles = _mesh_solid(polygon, mesh_size)
    except RuntimeError as exc:
        return {"error": str(exc) if str(exc) == REASON_GMSH_UNAVAILABLE else REASON_GEOMETRY_FAILED}
    except Exception:
        return {"error": REASON_GEOMETRY_FAILED}
    if points is None or len(points) == 0 or triangles is None or len(triangles) == 0:
        return {"error": REASON_GEOMETRY_FAILED}

    # MULTI-INPUT: solve a per-input displacement field (one per input anchor) so the UI
    # can drive each axis with its own slider and superpose them (linear solve). For each
    # input we clamp the mounts and load THAT input along its force axis with the others
    # left FREE (the open-loop convention of verify_coupling). A multi-DOF stage
    # (precision_xy: drive_base + drive_top; xytheta: 3 inputs) thus animates on every axis,
    # not just the first.
    anchors = getattr(comp, "anchors", ()) or ()
    mount_anchors = [a for a in anchors if a.role == "mount"]
    input_anchors = [a for a in anchors if a.role == "input"]
    output_anchors = [a for a in anchors if a.role == "output"]
    if not mount_anchors or not input_anchors or not output_anchors:
        return {"error": REASON_PATCH_UNRESOLVED}

    mount_lists = [_resolve_patch(points, a.x_mm, a.y_mm) for a in mount_anchors]
    mount_idx = np.unique(np.concatenate(mount_lists)) if mount_lists else np.array([], dtype=int)
    output_anchor = output_anchors[0]
    output_idx = _resolve_patch(points, output_anchor.x_mm, output_anchor.y_mm)
    output_axis = output_anchor.motion_axis or "x"
    if len(mount_idx) < MIN_PATCH_NODES or len(output_idx) < MIN_PATCH_NODES:
        return {"error": REASON_PATCH_UNRESOLVED}

    inputs_out = []
    for ia in input_anchors:
        in_idx = _resolve_patch(points, ia.x_mm, ia.y_mm)
        if len(in_idx) < MIN_PATCH_NODES:
            continue
        in_axis = ia.force_axis or "x"
        def _host_of(a):
            poly, _iid = _host_member_polygon(comp, a)
            return _host_node_indices(points, poly) if poly is not None else None
        ip = {"mount_idx": mount_idx, "input_idx": in_idx, "input_axis": in_axis,
              "output_idx": output_idx, "output_axis": output_axis,
              "input_xy": (ia.x_mm, ia.y_mm), "output_xy": (output_anchor.x_mm, output_anchor.y_mm),
              "input_host_idx": _host_of(ia), "output_host_idx": _host_of(output_anchor)}
        try:
            sol = _solve_realized(polygon, ip, points, triangles)
        except Exception:  # noqa: BLE001 — skip an input whose solve diverges
            continue
        u = np.asarray(sol["u"], dtype=float).reshape(-1, 2)
        # scale the field so THIS input's anchor point moves 1 mm (anchor-point rigid-body
        # readout, not the disc mean — see _anchor_readout).
        disp = float(sol.get("input_disp") or 0.0)
        scale = (1.0 / disp) if disp > 1e-18 else 0.0
        inputs_out.append({
            "id": ia.id,
            "axis": in_axis,
            "displacement_per_mm": (u * scale).tolist(),  # moves THIS input by 1 mm
            "signed_ratio": _finite_or_none(sol.get("signed_ratio")),
            "signed_ratio_directed": _finite_or_none(sol.get("signed_ratio_directed")),
            "parasitic": _finite_or_none(sol.get("parasitic")),
        })
    if not inputs_out:
        return {"error": REASON_SOLVE_DIVERGED}

    pts = np.asarray(points, dtype=float)
    bbox = [float(pts[:, 0].min()), float(pts[:, 1].min()),
            float(pts[:, 0].max()), float(pts[:, 1].max())]
    boundary = _boundary_edges(np.asarray(triangles, dtype=int))
    primary = inputs_out[0]
    return {
        "points": pts.tolist(),
        "triangles": np.asarray(triangles, dtype=int).tolist(),
        "boundary_edges": boundary.tolist(),   # [[i,j]...] mesh-boundary edges (outline)
        "inputs": inputs_out,                  # per-input fields (one slider each in the UI)
        # back-compat: the first input's field + axis (single-input callers/tests).
        "displacement_per_mm": primary["displacement_per_mm"],
        "input_axis": primary["axis"],
        "n_inputs": len(inputs_out),
        "n_nodes": int(len(points)),
        "n_triangles": int(len(triangles)),
        "n_boundary_edges": int(len(boundary)),
        "signed_ratio": primary["signed_ratio"],
        "parasitic": primary["parasitic"],
        "output_axis": output_axis,
        "process": process,
        "bbox": bbox,
    }


def _boundary_edges(triangles):
    """Edges of the triangle mesh that belong to exactly ONE triangle = the outline
    (including hole rims). Returns an [E,2] int array of node-index pairs. The UI
    draws ``rest + stroke·disp`` along these to show the deformed manufacturable
    OUTLINE cheaply (hundreds of segments) instead of every interior triangle.
    """
    tris = np.asarray(triangles, dtype=int)
    if len(tris) == 0:
        return np.zeros((0, 2), dtype=int)
    e = np.vstack([tris[:, [0, 1]], tris[:, [1, 2]], tris[:, [2, 0]]])
    e = np.sort(e, axis=1)                      # canonical (min, max) per edge
    uniq, counts = np.unique(e, axis=0, return_counts=True)
    return uniq[counts == 1]


def verify_realized(comp, process: str, *, target_ratio=None, mesh_size=None,
                    fixed_area=False, flexure_mesh=None, ground="mount_discs", material=None,
                    limits=None, enforce_limits: bool = True) -> RealizedVerdict:
    """Top-level realized-geometry verdict via an EXPLICIT ORDERED gate.

    Threads Tasks 2→3→4→5 (→ optional ratio-vs-target). The FIRST gate that
    fails returns immediately with ``ok=False`` and the specific ``reason``;
    only after every gate passes is ``ok=True`` returned. Gates 1–4 legitimately
    lack measured numbers (no solve has run yet); from gate 5 onward the verdict
    populates the realized ratio / parasitic / node-count / soft-mode fields even
    on the failure paths so a kinematic or off-ratio failure still reports its
    measured numbers (useful for the manufacturability badge later).

    SINGLE-MESH OWNERSHIP: this function meshes ONCE (gate 2) and threads the
    same ``points``/``triangles`` through the patches (gate 3) and the solve
    (gate 4) — no function re-meshes, so patch node-indices and solved DOFs
    always refer to one identical node set.

    Provenance: once the geometry is acquired the verdict carries
    ``frame_fell_back`` + ``geometry_provenance`` (whether the realized frame
    outer boundary grew beyond the declared envelope, by EITHER a mechanism-bbox
    fallback OR a mount-anchor expansion). With ``fixed_area=True`` either growth
    path is a HARD failure (``REASON_FRAME_FALLBACK``): the declared footprint did
    not contain the part, so any fixed-area claim is unsupported.

    Ratio convention: ``signed_ratio = input / output`` (a 100:1 reducer ≈ 100).

    ``flexure_mesh`` (DEFAULT ``None`` = the mesh-converged mode, changed 2026-11-11; Q-REALIZED-MESH-
    CONVERGENCE): ``None`` / ``True`` use ``realized_mesh.FlexureMeshSpec()`` (8 elements across the
    local thickness); a ``FlexureMeshSpec`` (or a number = ``elements_across``) picks the level. The
    converged mode is quadratic triangles on a thickness-graded mesh, a mesh-independent area load on
    the input host body and a fixed-window readout (``builder/realized_mesh.py``; mesh-convergence log
    ``docs/experiments/2026-11-10-realized-fea-mesh-convergence.md``). ``mesh_size`` is ignored there
    (a ``UserWarning`` is issued when it is passed anyway). ``flexure_mesh=False`` selects the LEGACY
    path below (linear CST triangles, one global ``mesh_size`` of 0.30 mm, region-growing readout):
    mesh-dependent on multi-hinge ratios and stiffness; kept for reproducing pre-2026-11-11 numbers.
    Verdict differences of the converged mode: ``n_soft_modes`` / ``soft_mode_gap`` are never set (they
    are not set by the legacy path either); ``realized_readout_method`` is
    ``"rigid_fit_host_window_fixed_radius"`` and ``realized_readout_detail`` has a different key set
    (``mesh``, ``input_stiffness_n_per_mm``, ``articulation``, ``directionality``, ``wall_seconds``,
    ``growth_readout_ratio_in_over_out``); verdicts that fail before the solve carry no readout fields
    in either mode.

    ``ground`` (converged mode only): ``"mount_discs"`` (default, unchanged) or ``"frame_held"`` (clamp the
    outer rim of the ground-connected frame away from flexure roots instead of the mount discs; see
    ``realized_mesh.frame_held_ground_nodes``). ``"frame_held"`` fails closed with reason
    ``frame_held_ground_unavailable`` when it cannot be evaluated, including in the legacy mode.

    ``limits`` / ``enforce_limits``: see ``_acquire_manufacturable_geometry``.
    """
    if ground != "mount_discs" and flexure_mesh is False:
        return RealizedVerdict(process=process, ok=False, reason="frame_held_ground_unavailable")
    if flexure_mesh is not False:
        from flexure_designer_gen3.builder import realized_mesh  # noqa: PLC0415
        if mesh_size is not None:
            import warnings  # noqa: PLC0415
            warnings.warn(
                "verify_realized: mesh_size is ignored by the default converged mesh "
                "(flexure_mesh=None); pass flexure_mesh=False to use the legacy global mesh_size.",
                UserWarning, stacklevel=2)
        spec = realized_mesh.resolve_flexure_mesh(True if flexure_mesh is None else flexure_mesh)
        return realized_mesh.verify_realized_graded(
            comp, process, spec=spec, target_ratio=target_ratio, fixed_area=fixed_area, ground=ground,
            material=material, limits=limits, enforce_limits=enforce_limits)

    if mesh_size is None:
        mesh_size = _DEFAULT_MESH_SIZE

    prov = None
    frame_fell_back = None

    ro: dict = {}

    def _v(**kw) -> RealizedVerdict:
        return RealizedVerdict(process=process, frame_fell_back=frame_fell_back,
                               geometry_provenance=prov, **ro, **kw)

    # --- Gate 1: acquire the actual per-process manufacturable solid -----------
    polygon, fail_reason = _acquire_manufacturable_geometry(comp, process, limits, enforce_limits)
    if fail_reason is not None or polygon is None:
        # geometry not acquirable -> no meaningful frame provenance yet.
        return _v(ok=False, reason=fail_reason or REASON_GEOMETRY_FAILED)

    # Frame/footprint provenance (geometry exists, so the boundary decision is
    # well-defined). Recorded on every verdict from here on.
    frame_expanded_for_mounts = None
    try:
        prov = frame_fallback_provenance(comp)
        frame_fell_back = bool(prov.get("fell_back"))
        frame_expanded_for_mounts = bool(prov.get("expanded_for_mounts"))
    except Exception:
        prov, frame_fell_back = None, None

    # --- Gate 1b: a fixed-area claim must not rest on a frame that grew beyond --
    # the declared envelope by EITHER path (bbox fallback OR mount expansion).
    if fixed_area and (frame_fell_back or frame_expanded_for_mounts):
        return _v(ok=False, reason=REASON_FRAME_FALLBACK)

    # --- Gate 2: mesh the realized solid (the ONE mesh) ------------------------
    try:
        points, triangles = _mesh_solid(polygon, mesh_size)
    except RuntimeError as exc:
        reason = str(exc) if str(exc) == REASON_GMSH_UNAVAILABLE else REASON_GEOMETRY_FAILED
        return _v(ok=False, reason=reason)
    except Exception:
        return _v(ok=False, reason=REASON_GEOMETRY_FAILED)
    if points is None or len(points) == 0 or triangles is None or len(triangles) == 0:
        return _v(ok=False, reason=REASON_GEOMETRY_FAILED)

    # --- Gate 3: resolve anchor boundary patches (against the gate-2 mesh) ------
    patches, patch_fail = _anchor_patches(comp, points)
    if patch_fail is not None:
        return _v(ok=False, reason=patch_fail)

    # --- Gate 4: continuum solve (on the SAME gate-2 mesh) ---------------------
    try:
        solve_result = _solve_realized(polygon, patches, points, triangles, material or _DEFAULT_MATERIAL)
    except RuntimeError as exc:
        reason = str(exc)
        if reason not in (REASON_SOLVE_DIVERGED, REASON_GMSH_UNAVAILABLE):
            reason = REASON_SOLVE_DIVERGED
        return _v(ok=False, reason=reason)

    signed_ratio = solve_result["signed_ratio"]
    gain = solve_result["gain"]
    parasitic = solve_result["parasitic"]
    n_nodes = solve_result["n_nodes"]
    rd = solve_result["readout"]
    ro.update(
        realized_ratio_in_over_out_signed=solve_result["signed_ratio_directed"],
        realized_readout_method=rd["method"],
        realized_readout_flags=tuple(rd["flags"]),
        realized_readout_detail=rd,
    )

    # --- Gate 5: normalized kinematic validity (does it articulate?) -----------
    dof_ok, diag = _kinematic_validity(solve_result, patches, polygon)
    soft_mode_gap = diag.get("soft_mode_gap")
    n_soft_modes = diag.get("n_soft_modes")
    if dof_ok is False:
        return _v(
            ok=False,
            reason=REASON_NOT_ARTICULATING,
            realized_signed_ratio_input_over_output=signed_ratio,
            realized_gain_output_over_input=gain,
            realized_parasitic_ratio=parasitic,
            dof_ok=False,
            n_soft_modes=n_soft_modes,
            soft_mode_gap=soft_mode_gap,
            n_nodes=n_nodes,
        )

    # --- Gate 6: realized ratio vs target (only when a target is given) --------
    if target_ratio is not None:
        lo = target_ratio * RATIO_BAND_MULTIPLIER[0]
        hi = target_ratio * RATIO_BAND_MULTIPLIER[1]
        if not (lo <= signed_ratio <= hi):
            return _v(
                ok=False,
                reason=REASON_OFF_RATIO,
                realized_signed_ratio_input_over_output=signed_ratio,
                realized_gain_output_over_input=gain,
                realized_parasitic_ratio=parasitic,
                dof_ok=True,
                n_soft_modes=n_soft_modes,
                soft_mode_gap=soft_mode_gap,
                n_nodes=n_nodes,
            )

    # --- All gates pass --------------------------------------------------------
    return _v(
        ok=True,
        reason=None,
        realized_signed_ratio_input_over_output=signed_ratio,
        realized_gain_output_over_input=gain,
        realized_parasitic_ratio=parasitic,
        dof_ok=True,
        n_soft_modes=n_soft_modes,
        soft_mode_gap=soft_mode_gap,
        n_nodes=n_nodes,
    )


# ---------------------------------------------------------------------------
# Multi-DOF realized validation (coupling matrix + rotary couple response)
# ---------------------------------------------------------------------------
# Generalizes the 1-DOF verifier to multiple drive/output axes. The 1-DOF
# verify_realized assumes exactly one input + one output anchor; these validate
# multi-axis architectures (XY stages, rotary θ-stages, XYθ, ...). First proven on
# build_xy_stage / build_rotary_stage / build_xytheta_stage (2026-06-16) — see
# docs/experiments/2026-06-15-generic-multidof-xy-stage.md.

def _resolve_patch(points, x, y, radius=_PATCH_RADIUS_MM):
    return _nodes_in_region(np.asarray(points), ShapelyPoint(x, y).buffer(radius), radius)


def verify_coupling(comp, *, drives, output_id, process="wire_edm", mesh_size=None,
                    material=None, limits=None, enforce_limits: bool = True):
    """Realized OPEN-LOOP COMPLIANCE coupling matrix for a multi-DOF mechanism.

    For each (anchor_id, axis) in ``drives``, apply a unit load along that axis on
    the realized manufacturable geometry (all ``mount`` anchors clamped) and read
    the ``output_id`` platform's x AND y response. A decoupled stage has a
    diagonal-dominant matrix (drive_x → out_x, drive_y → out_y, small cross terms).

    BOUNDARY-CONDITION CONTRACT (reviewer F2 — this is NOT a "universal" validator):
    this measures **open-loop compliance with the NON-driven inputs left FREE**
    (only mounts are constrained; every other drive/output patch is mechanically
    free). That is one valid validation condition, not the only one — a stage whose
    other actuators are HELD, force-zeroed, or servo-controlled can show different
    cross-talk/stiffness. A ``drive_boundary_mode`` parameter (free / held /
    force_zero) is the planned extension before this is promoted to a product
    ``verify_realized_multidof``. Pair this with ``gate_manufacturability`` (reviewer
    F4): a clean coupling matrix on a gate-REJECTED geometry is NOT a valid badge.

    Fails closed (reviewer F3): every mount, drive, and output patch must resolve
    ≥ ``MIN_PATCH_NODES`` mesh nodes, else a structured ``{"error": ...}`` is
    returned rather than averaging over an empty/under-resolved slice.

    Returns ``{"n_nodes", "patch_nodes": {...}, "matrix": {"<id>/<axis>":
    {"out_x","out_y"}}}`` or ``{"error": ...}``.
    """
    material = material or _DEFAULT_MATERIAL
    mesh_size = mesh_size or _DEFAULT_MESH_SIZE
    # Fail closed on bad input BEFORE the expensive acquire/mesh (reviewer F3 — no
    # KeyError; cheap to validate a caller mistake).
    by_id = {a.id: a for a in comp.anchors}
    missing = [aid for aid in [output_id, *(d for d, _ in drives)] if aid not in by_id]
    if missing:
        return {"error": f"missing_anchor: {missing}"}
    if not any(a.role == "mount" for a in comp.anchors):
        return {"error": "no_mount_anchors"}
    poly, reason = _acquire_manufacturable_geometry(comp, process, limits, enforce_limits)
    if reason:
        return {"error": f"acquire_fail:{reason}"}
    points, triangles = _mesh_solid(poly, mesh_size)
    mounts = [a for a in comp.anchors if a.role == "mount"]
    mount_idx = np.unique(np.concatenate([_resolve_patch(points, a.x_mm, a.y_mm) for a in mounts]))
    out_a = by_id[output_id]
    out_idx = _resolve_patch(points, out_a.x_mm, out_a.y_mm)
    # patch_nodes is built incrementally so every error return carries the
    # provenance resolved so far (reviewer F3).
    patch_nodes = {"mounts": int(len(mount_idx)), output_id: int(len(out_idx))}
    if len(mount_idx) < MIN_PATCH_NODES:
        return {"error": f"patch_unresolved (mounts: {len(mount_idx)} nodes)", "patch_nodes": patch_nodes}
    if len(out_idx) < MIN_PATCH_NODES:
        return {"error": f"patch_unresolved (output {output_id}: {len(out_idx)} nodes)", "patch_nodes": patch_nodes}

    cols = {}
    for drive_id, axis in drives:
        a = by_id[drive_id]
        d_idx = _resolve_patch(points, a.x_mm, a.y_mm)
        patch_nodes[drive_id] = int(len(d_idx))
        if len(d_idx) < MIN_PATCH_NODES:
            return {"error": f"patch_unresolved (drive {drive_id}: {len(d_idx)} nodes)", "patch_nodes": patch_nodes}
        patch_nodes[drive_id] = int(len(d_idx))
        ld = (1.0, 0.0) if axis == "x" else (0.0, 1.0)
        res = _solve_plane_stress_full(poly, material, fixed_indices=mount_idx,
                                       loaded_indices=d_idx, load_direction=ld,
                                       load_total_n=1.0, points=points, triangles=triangles)
        u = res["u"]
        if u is None or not np.all(np.isfinite(u)):
            return {"error": f"solve_fail driving {drive_id}/{axis}"}
        cols[f"{drive_id}/{axis}"] = {"out_x": float(np.mean(u[2 * out_idx])),
                                      "out_y": float(np.mean(u[2 * out_idx + 1]))}
    return {"n_nodes": len(points), "patch_nodes": patch_nodes,
            "drive_boundary_mode": "free", "matrix": cols}


def verify_rotary(comp, *, rim_right_id, rim_left_id, center_id, process="wire_edm",
                  mesh_size=None, material=None):
    """Realized rotation response of a rotary (θ) stage under a PURE COUPLE.

    A single point force translates AND rotates, so rotation must be driven by a
    torque with zero net force. The couple is built by linear superposition:
    ``u = u(+Fy@rim_right) − u(+Fy@rim_left)`` (net force zero).

    θ-PURITY DECOMPOSITION (Q-MD-ROTARY-PROBE): the rim y-motion is split into its
    antisymmetric part (ROTATION: ``rotational_amplitude`` = 0.5|uy_R − uy_L| = θ·r)
    and its symmetric part (COMMON-MODE TRANSLATION: ``common_mode_translation`` =
    0.5|uy_R + uy_L|). The honest purity metric is ``common_to_rotational_ratio`` =
    common-mode / rotation: ~0 = a torque gives pure rotation about a fixed center
    (a clean rotary, e.g. the symmetric 4-blade rotary_stage ≈ 0.03); >>1 = the
    center wanders under torque (translation dominates, e.g. the asymmetric XYθ
    frame). NOTE a net-force-zero couple still translates a reference point whose
    elastic centre ≠ geometric centre — so a high ratio is a real property of an
    ASYMMETRIC rotor/frame, not a probe bug. ``parasitic_translation_ratio`` is
    kept as an alias of ``common_to_rotational_ratio``; the old
    center/rim_tangential ratio was dropped (it read ~1 whenever common-mode
    dominated, uninformative). Returns those fields + ``theta_rad_per_unit_load``,
    ``center_translation``, ``patch_nodes``, or ``{"error": ...}``.
    """
    material = material or _DEFAULT_MATERIAL
    mesh_size = mesh_size or _DEFAULT_MESH_SIZE
    # Fail closed on bad input BEFORE the expensive acquire/mesh (reviewer F3).
    by_id = {a.id: a for a in comp.anchors}
    missing = [aid for aid in (rim_right_id, rim_left_id, center_id) if aid not in by_id]
    if missing:
        return {"error": f"missing_anchor: {missing}"}
    if not any(a.role == "mount" for a in comp.anchors):
        return {"error": "no_mount_anchors"}
    poly, reason = _acquire_manufacturable_geometry(comp, process)
    if reason:
        return {"error": f"acquire_fail:{reason}"}
    points, triangles = _mesh_solid(poly, mesh_size)
    mounts = [a for a in comp.anchors if a.role == "mount"]
    mount_idx = np.unique(np.concatenate([_resolve_patch(points, a.x_mm, a.y_mm) for a in mounts]))

    # Fail closed (reviewer F3): mounts + all three measurement/drive patches
    # (rim_right, rim_left, center) must resolve >= MIN_PATCH_NODES before we
    # solve / average, else a drifted-off-material anchor yields NaN, not a verdict.
    # patch_nodes is carried into every error return.
    patch_nodes = {"mounts": int(len(mount_idx))}
    for aid in (rim_right_id, rim_left_id, center_id):
        n = len(_resolve_patch(points, by_id[aid].x_mm, by_id[aid].y_mm))
        patch_nodes[aid] = int(n)
        if n < MIN_PATCH_NODES:
            return {"error": f"patch_unresolved ({aid}: {n} nodes)", "patch_nodes": patch_nodes}
    if len(mount_idx) < MIN_PATCH_NODES:
        return {"error": f"patch_unresolved (mounts: {len(mount_idx)} nodes)", "patch_nodes": patch_nodes}

    def _solve_fy(aid):
        a = by_id[aid]
        idx = _resolve_patch(points, a.x_mm, a.y_mm)
        res = _solve_plane_stress_full(poly, material, fixed_indices=mount_idx,
                                       loaded_indices=idx, load_direction=(0.0, 1.0),
                                       load_total_n=1.0, points=points, triangles=triangles)
        return res["u"]

    # Pure couple by linear superposition: +Fy@rim_right and -Fy@rim_left (net
    # force zero) — a torque, not a point force (which would translate AND rotate).
    uR, uL = _solve_fy(rim_right_id), _solve_fy(rim_left_id)
    if uR is None or uL is None or not np.all(np.isfinite(uR)) or not np.all(np.isfinite(uL)):
        return {"error": "solve_fail"}
    u = uR - uL

    def _disp(aid):
        a = by_id[aid]
        idx = _resolve_patch(points, a.x_mm, a.y_mm)
        return float(np.mean(u[2 * idx])), float(np.mean(u[2 * idx + 1])), a

    rrx, rry, ra = _disp(rim_right_id)
    rlx, rly, la = _disp(rim_left_id)
    cx, cy, _ = _disp(center_id)
    sep = (ra.x_mm - la.x_mm)
    radius = abs(sep) / 2.0
    theta = (rry - rly) / sep if sep else float("nan")

    # HONEST θ-purity decomposition (Q-MD-ROTARY-PROBE, 2026-06-16): split the rim
    # y-motion into its antisymmetric (ROTATION) and symmetric (COMMON-MODE
    # TRANSLATION) parts. For uy_R = T + θr and uy_L = T − θr:
    #   rotational_amplitude = 0.5|uy_R − uy_L| = θ·radius
    #   common_mode_translation = 0.5|uy_R + uy_L| = |T|
    # The clean-rotary metric is common_mode / rotational: ~0 means a torque
    # produces pure rotation about a fixed center; >>1 means the center wanders
    # (translation dominates). This replaces the earlier center/rim_tangential
    # ratio, which read ~1 whenever common-mode dominated (uninformative).
    rotational_amplitude = 0.5 * abs(rry - rly)
    common_mode_translation = 0.5 * abs(rry + rly)
    common_to_rotational = (common_mode_translation / rotational_amplitude
                            if rotational_amplitude else float("inf"))
    center_trans = float(np.hypot(cx, cy))
    return {"n_nodes": len(points), "patch_nodes": patch_nodes, "drive_mode": "pure_couple",
            "theta_rad_per_unit_load": theta, "radius_mm": radius,
            "rotational_amplitude": rotational_amplitude,
            "common_mode_translation": common_mode_translation,
            # THE honest θ-purity metric: common-mode translation / rotation amplitude.
            "common_to_rotational_ratio": common_to_rotational,
            "center_translation": center_trans,
            # back-compat (deprecated — uninformative when common-mode dominates):
            "rim_tangential_disp": 0.5 * (abs(rry) + abs(rly)),
            "parasitic_translation_ratio": common_to_rotational}


def _patch_rotation(u, out_idx, points):
    """Fit best-fit rigid-body rotation (rad) from patch-node displacements.

    For a set of nodes at positions p_i (relative to their centroid) with
    displacements d_i, the least-squares rigid rotation satisfies:
      θ = Σ (p_ix · d_iy - p_iy · d_ix) / Σ |p_i|²
    This is the cross-product formula; it equals the mass-moment-weighted
    average of the instantaneous angular velocity, and recovers θ exactly for
    a rigid rotation of a cloud of points.

    Returns θ in radians (positive = CCW). Returns 0.0 if only one node or
    all nodes are at the same position (degenerate patch).
    """
    pts = np.asarray(points)[out_idx]           # shape (N, 2)
    dx = u[2 * out_idx]                         # shape (N,)
    dy = u[2 * out_idx + 1]
    cx, cy = pts[:, 0].mean(), pts[:, 1].mean()
    rx = pts[:, 0] - cx
    ry = pts[:, 1] - cy
    denom = float(np.sum(rx**2 + ry**2))
    if denom < 1e-18:
        return 0.0
    return float(np.sum(rx * dy - ry * dx) / denom)


def verify_coupling_3dof(
    comp,
    *,
    drive_x_id: str,
    drive_y_id: str,
    drive_theta_rim_right_id: str,
    drive_theta_rim_left_id: str,
    output_id: str,
    output_rim_right_id: str | None = None,
    output_rim_left_id: str | None = None,
    process: str = "wire_edm",
    mesh_size=None,
    material=None,
    characteristic_radius_mm: float | None = None,
):
    """Full 3×3 compliance/coupling matrix for a parallel-kinematic XYθ stage.

    Three drives, three output DOFs (Δx, Δy, Δθ):

      Drive X  (F=1 N along +x at drive_x_id)  → (out_x, out_y, out_theta)
      Drive Y  (F=1 N along +y at drive_y_id)  → (out_x, out_y, out_theta)
      Drive θ  (pure couple, +Fy@rim_right − Fy@rim_left, net force 0)
                                                 → (out_x, out_y, out_theta)

    θ at the output is recovered by fitting a rigid-body rotation to the
    output patch node displacements (_patch_rotation).

    For a decoupled parallel XYθ stage the matrix is diagonal:
      drive_x  → out_x large,  out_y ≈ 0,  out_theta ≈ 0
      drive_y  → out_y large,  out_x ≈ 0,  out_theta ≈ 0
      drive_θ  → out_theta large, out_x ≈ 0, out_y ≈ 0

    Off-diagonal / diagonal ratio is the parasitic cross-coupling.

    BOUNDARY-CONDITION CONTRACT (same as verify_coupling): open-loop compliance
    — only mount anchors are clamped; all drive/output patches are left free.

    Returns:
      { "n_nodes", "patch_nodes",
        "matrix": {
          "drive_x/x": {"out_x", "out_y", "out_theta"},
          "drive_y/y": {"out_x", "out_y", "out_theta"},
          "drive_theta/couple": {"out_x", "out_y", "out_theta"},
        },
        "drive_boundary_mode": "free",
        "coupling_summary": {
          "theta_drives_x_ratio",   # |drive_θ→out_x| / |drive_θ→out_theta|
          "theta_drives_y_ratio",   # |drive_θ→out_y| / |drive_θ→out_theta|
          "x_drives_theta_ratio",   # |drive_x→out_theta| / |drive_x→out_x|
          "y_drives_theta_ratio",   # |drive_y→out_theta| / |drive_y→out_y|
        }
      }
    or { "error": ... }.
    """
    material = material or _DEFAULT_MATERIAL
    mesh_size = mesh_size or _DEFAULT_MESH_SIZE

    by_id = {a.id: a for a in comp.anchors}
    needed = [output_id, drive_x_id, drive_y_id,
              drive_theta_rim_right_id, drive_theta_rim_left_id]
    if output_rim_right_id:
        needed.append(output_rim_right_id)
    if output_rim_left_id:
        needed.append(output_rim_left_id)
    missing = [aid for aid in needed if aid not in by_id]
    if missing:
        return {"error": f"missing_anchor: {missing}"}
    if not any(a.role == "mount" for a in comp.anchors):
        return {"error": "no_mount_anchors"}

    poly, reason = _acquire_manufacturable_geometry(comp, process)
    if reason:
        return {"error": f"acquire_fail:{reason}"}
    points, triangles = _mesh_solid(poly, mesh_size)
    pts_arr = np.asarray(points)

    mounts = [a for a in comp.anchors if a.role == "mount"]
    mount_idx = np.unique(np.concatenate(
        [_resolve_patch(points, a.x_mm, a.y_mm) for a in mounts]
    ))

    # Resolve patches for all drive/output anchors.
    patch_nodes = {"mounts": int(len(mount_idx))}

    def _patch(aid):
        a = by_id[aid]
        idx = _resolve_patch(points, a.x_mm, a.y_mm)
        patch_nodes[aid] = int(len(idx))
        return idx

    out_idx = _patch(output_id)
    dx_idx = _patch(drive_x_id)
    dy_idx = _patch(drive_y_id)
    tr_idx = _patch(drive_theta_rim_right_id)
    tl_idx = _patch(drive_theta_rim_left_id)

    # Optional separate output-rim patches for θ (if distinct from output_id).
    # If not provided, we fall back to output_id for the rotation fit.
    or_idx = _patch(output_rim_right_id) if output_rim_right_id else out_idx
    ol_idx = _patch(output_rim_left_id) if output_rim_left_id else out_idx

    for name, idx in [("mounts", mount_idx), (output_id, out_idx),
                      (drive_x_id, dx_idx), (drive_y_id, dy_idx),
                      (drive_theta_rim_right_id, tr_idx),
                      (drive_theta_rim_left_id, tl_idx)]:
        if len(idx) < MIN_PATCH_NODES:
            return {"error": f"patch_unresolved ({name}: {len(idx)} nodes)",
                    "patch_nodes": patch_nodes}

    def _solve(loaded_idx, load_dir):
        res = _solve_plane_stress_full(
            poly, material,
            fixed_indices=mount_idx,
            loaded_indices=loaded_idx,
            load_direction=load_dir,
            load_total_n=1.0,
            points=points,
            triangles=triangles,
        )
        return res["u"]

    def _read_output(u):
        """Read (out_x, out_y, out_theta) from displacement field u."""
        ux = float(np.mean(u[2 * out_idx]))
        uy = float(np.mean(u[2 * out_idx + 1]))
        theta = _patch_rotation(u, out_idx, pts_arr)
        return ux, uy, theta

    matrix = {}

    # --- Drive X: unit force +x at drive_x_id ---
    u = _solve(dx_idx, (1.0, 0.0))
    if u is None or not np.all(np.isfinite(u)):
        return {"error": "solve_fail driving drive_x/x"}
    ox, oy, ot = _read_output(u)
    matrix["drive_x/x"] = {"out_x": ox, "out_y": oy, "out_theta": ot}

    # --- Drive Y: unit force +y at drive_y_id ---
    u = _solve(dy_idx, (0.0, 1.0))
    if u is None or not np.all(np.isfinite(u)):
        return {"error": "solve_fail driving drive_y/y"}
    ox, oy, ot = _read_output(u)
    matrix["drive_y/y"] = {"out_x": ox, "out_y": oy, "out_theta": ot}

    # --- Drive θ: pure couple (+Fy@rim_right − Fy@rim_left, net force = 0) ---
    uR = _solve(tr_idx, (0.0, 1.0))
    uL = _solve(tl_idx, (0.0, 1.0))
    if uR is None or uL is None or not np.all(np.isfinite(uR)) or not np.all(np.isfinite(uL)):
        return {"error": "solve_fail driving drive_theta/couple"}
    u_couple = uR - uL
    ox, oy, ot = _read_output(u_couple)
    matrix["drive_theta/couple"] = {"out_x": ox, "out_y": oy, "out_theta": ot}

    # Coupling summary (off-diagonal / diagonal ratios).
    eps = 1e-18

    def _ratio(num, den):
        return float(abs(num) / (abs(den) + eps))

    dx_row = matrix["drive_x/x"]
    dy_row = matrix["drive_y/y"]
    dt_row = matrix["drive_theta/couple"]
    # Codex F3 (2026-06-17): θ-vs-translation ratios mix units (mm vs rad), so the
    # raw quotients are mm/rad (θ→translation) or rad/mm (translation→θ) — NOT
    # dimensionless percentages. Keys now carry the units explicitly. The X/Y
    # cross-coupling (mm/mm) IS dimensionless. A dimensionless θ-decoupling metric
    # needs a length scale: the parasitic centre translation as a fraction of the
    # rim arc (R·Δθ) — added as ``*_normalized`` when characteristic_radius_mm is
    # supplied (the rotor/blade radius). This is the right dimensionless figure.
    coupling_summary = {
        # θ-drive spurious translation (raw, mm per rad).
        "theta_drives_x_mm_per_rad": _ratio(dt_row["out_x"], dt_row["out_theta"]),
        "theta_drives_y_mm_per_rad": _ratio(dt_row["out_y"], dt_row["out_theta"]),
        # X/Y drives spurious rotation (raw, rad per mm).
        "x_drives_theta_rad_per_mm": _ratio(dx_row["out_theta"], dx_row["out_x"]),
        "y_drives_theta_rad_per_mm": _ratio(dy_row["out_theta"], dy_row["out_y"]),
        # X/Y cross-coupling (dimensionless, mm/mm).
        "x_drives_y_ratio": _ratio(dx_row["out_y"], dx_row["out_x"]),
        "y_drives_x_ratio": _ratio(dy_row["out_x"], dy_row["out_y"]),
        "characteristic_radius_mm": characteristic_radius_mm,
    }
    if characteristic_radius_mm and characteristic_radius_mm > 0.0:
        rim = characteristic_radius_mm
        # Dimensionless: parasitic centre translation / rim arc (R·Δθ).
        coupling_summary["theta_drives_x_normalized"] = _ratio(
            dt_row["out_x"], rim * dt_row["out_theta"]
        )
        coupling_summary["theta_drives_y_normalized"] = _ratio(
            dt_row["out_y"], rim * dt_row["out_theta"]
        )

    return {
        "n_nodes": len(points),
        "patch_nodes": patch_nodes,
        "drive_boundary_mode": "free",
        "matrix": matrix,
        "coupling_summary": coupling_summary,
    }
