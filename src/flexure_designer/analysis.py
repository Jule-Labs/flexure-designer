"""Plane-stress FEA for flexure compliance + stress.

Uses CST (constant-strain triangle) elements assembled into a sparse stiffness
matrix, with gmsh as the mesher. The sparse format keeps solve times well under
1 s for the ~5 k-DOF problems typical of a GA inner loop.

Physical model
--------------
All dimensions in mm, forces in N.  The out-of-plane depth (``thickness``) is
treated as a constant factor on the element stiffness — this is the standard
plane-stress approximation for thin plates.

Analytical reference (used in the keystone test)
-------------------------------------------------
A *parallel double-blade* flexure consists of two thin rectangular blades of
length L and in-plane width w, both fully clamped at the anchor end and
constrained against rotation (but free to translate) at the platform end.

For a *fixed-guided* blade (both ends clamped in rotation):
    C_per_blade = L³ / (12·E·I)

For two such blades in parallel (each carries half the force):
    C_total = L³ / (24·E·I)

where I = thickness·w³/12.

The blades in ``parallel_double_blade_polygon`` are oriented VERTICALLY
(spanning from y=anchor_height to y=anchor_height+L).  Their thin dimension
(w) runs in the X direction, so the *flexible* direction is **X** (lateral).
The FEA test therefore applies a unit force in X and measures X displacement.
"""

from __future__ import annotations

import logging
import tempfile
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import numpy as np
import scipy.sparse
import scipy.sparse.linalg
from shapely.geometry import Point as ShapelyPoint
from shapely.geometry import Polygon, box
from shapely.ops import unary_union

if TYPE_CHECKING:
    from flexure_designer.core.contract import AnalysisCase

logger = logging.getLogger(__name__)


def _dof_to_unit_vector(dof: str) -> tuple[float, float]:
    """Map a translational DOF string to a planar unit force/displacement direction.

    For ``theta_z`` this returns a translational proxy; the *true* rotational
    moment-loading and rotation-fitting paths are implemented in
    :func:`_apply_dof_load` and :func:`_measure_dof_displacement`. The proxy
    is kept here only as a coarse fallback for code paths that still ask for
    a unit vector (e.g. legacy off-axis perpendicular projections).
    """
    if dof == "x":
        return (1.0, 0.0)
    if dof == "y":
        return (0.0, 1.0)
    if dof == "theta_z":
        return (0.0, 1.0)  # translational proxy only; see _apply_dof_load
    raise ValueError(f"Unknown dof: {dof!r}")


def _apply_dof_load(
    dof: str,
    region_node_indices: np.ndarray,
    points: np.ndarray,
    force_value: float,
    f_vector: np.ndarray,
) -> None:
    """Add a generalised DOF load to the global force vector ``f_vector``.

    For translational DOFs ("x", "y") this distributes ``force_value`` Newtons
    evenly over the loaded nodes in the requested direction.

    For ``theta_z`` it distributes tangential nodal forces around the loaded
    region's centroid such that the *net force* is zero and the *net moment*
    around the centroid equals ``force_value`` (units: N·mm). For each loaded
    node at offset (dx, dy) from the centroid::

        F_node = scale * (-dy, dx)
        scale  = force_value / sum(dx**2 + dy**2)

    Parameters
    ----------
    dof : str
        One of "x", "y", "theta_z".
    region_node_indices : ndarray of int
        0-based node indices into ``points`` over which to distribute the load.
    points : ndarray, shape (N, 2)
        All mesh node coordinates (mm).
    force_value : float
        Magnitude of the generalised load. For "x"/"y" this is in N; for
        "theta_z" it is in N·mm (a moment).
    f_vector : ndarray, shape (2*N,)
        Global force vector — modified in place.
    """
    region_node_indices = np.asarray(region_node_indices, dtype=int)
    n_loaded = int(region_node_indices.size)
    if n_loaded == 0:
        raise RuntimeError("No loaded nodes provided to _apply_dof_load.")

    if dof in ("x", "y"):
        ux, uy = _dof_to_unit_vector(dof)
        fx = ux * force_value / n_loaded
        fy = uy * force_value / n_loaded
        for idx in region_node_indices:
            f_vector[2 * int(idx)]     += fx
            f_vector[2 * int(idx) + 1] += fy
        return

    if dof == "theta_z":
        centroid = points[region_node_indices].mean(axis=0)
        dx = points[region_node_indices, 0] - centroid[0]
        dy = points[region_node_indices, 1] - centroid[1]
        sum_r2 = float(np.sum(dx * dx + dy * dy))
        if sum_r2 < 1e-12:
            # All loaded nodes coincident with centroid — no moment arm.
            return
        scale = force_value / sum_r2
        for local_idx, node_idx in enumerate(region_node_indices):
            f_vector[2 * int(node_idx)]     += scale * (-dy[local_idx])
            f_vector[2 * int(node_idx) + 1] += scale * ( dx[local_idx])
        return

    raise ValueError(f"Unknown dof: {dof!r}")


def _measure_dof_displacement(
    dof: str,
    region_node_indices: np.ndarray,
    points: np.ndarray,
    u: np.ndarray,
) -> float:
    """Measure the generalised displacement of a region in DOF ``dof``.

    For translational DOFs ("x", "y") this returns the average projected
    displacement of the loaded nodes onto the DOF direction (units: mm).

    For ``theta_z`` it fits a rigid-body rotation about the region centroid::

        theta = sum(uy*dx - ux*dy) / sum(dx**2 + dy**2)

    in radians, where (dx, dy) are nodal offsets from the centroid.
    """
    region_node_indices = np.asarray(region_node_indices, dtype=int)
    if region_node_indices.size == 0:
        return 0.0

    if dof in ("x", "y"):
        ux, uy = _dof_to_unit_vector(dof)
        avg_ux = float(u[2 * region_node_indices].mean())
        avg_uy = float(u[2 * region_node_indices + 1].mean())
        return avg_ux * ux + avg_uy * uy

    if dof == "theta_z":
        centroid = points[region_node_indices].mean(axis=0)
        dx = points[region_node_indices, 0] - centroid[0]
        dy = points[region_node_indices, 1] - centroid[1]
        sum_r2 = float(np.sum(dx * dx + dy * dy))
        if sum_r2 < 1e-12:
            return 0.0
        ux_loaded = u[2 * region_node_indices]
        uy_loaded = u[2 * region_node_indices + 1]
        return float(np.sum(uy_loaded * dx - ux_loaded * dy) / sum_r2)

    raise ValueError(f"Unknown dof: {dof!r}")


def compute_cross_coupling_ratio(
    intended_dof: str,
    platform_node_indices: np.ndarray,
    points: np.ndarray,
    u: np.ndarray,
) -> float:
    """Cross-coupling ratio at the platform under a single input-load solve.

    Decomposes the average platform displacement (from an FEA solve performed
    with input force at the actuator pad in ``actuator_dof``) into the
    component along ``intended_dof`` (the *output* direction) and the
    orthogonal-translational component, and returns::

        ratio = |disp_orthogonal| / |disp_intended|

    Lower ratio = better kinematic/structural cancellation of parasitic
    motion at the platform. Distinct from ``parasitic_compliance`` (separate
    parasitic-direction load case) — this is the orthogonal *response* to the
    intended loading, which is what amplifier/compound topologies are
    designed to minimise.

    Parameters
    ----------
    intended_dof : str
        Output DOF: "x", "y", or "theta_z".
    platform_node_indices : ndarray of int
        Indices of platform/output nodes into ``points``.
    points : ndarray, shape (N, 2)
        All node coordinates.
    u : ndarray, shape (2*N,)
        Displacement vector from the *intended* (actuator-loaded) FEA solve.

    Returns
    -------
    float
        Non-negative ratio. ``0.0`` for a perfectly cancelled topology.
        ``inf`` if the intended displacement vanishes (degenerate). For
        ``theta_z`` intended DOF, the orthogonal "translational drift" of
        the platform centroid is divided by the rotational displacement
        (rad) — units mix, but the ratio is still useful as a relative
        kinematic-quality indicator.
    """
    platform_node_indices = np.asarray(platform_node_indices, dtype=int)
    if platform_node_indices.size == 0:
        return float("inf")

    avg_ux = float(u[2 * platform_node_indices].mean())
    avg_uy = float(u[2 * platform_node_indices + 1].mean())

    if intended_dof == "x":
        disp_intended = abs(avg_ux)
        disp_orth = abs(avg_uy)
    elif intended_dof == "y":
        disp_intended = abs(avg_uy)
        disp_orth = abs(avg_ux)
    elif intended_dof == "theta_z":
        # Rigid-body rotation fit at the platform centroid.
        theta = _measure_dof_displacement(
            "theta_z", platform_node_indices, points, u
        )
        disp_intended = abs(theta)
        # Orthogonal "drift" = magnitude of platform-centroid translation.
        disp_orth = float((avg_ux * avg_ux + avg_uy * avg_uy) ** 0.5)
    else:
        raise ValueError(f"Unknown intended_dof: {intended_dof!r}")

    if disp_intended < 1e-15:
        return float("inf")
    return float(disp_orth / disp_intended)


def _nodes_in_region(
    points: np.ndarray, region: Polygon, fab_min_web: float
) -> np.ndarray:
    """Return indices of mesh nodes whose (x, y) lies inside ``region``.

    Strict containment first; if empty, retry with ``region.buffer(fab_min_web/2)``.
    Returns indices into ``points`` (0-based, contiguous).
    """
    if region is None or region.is_empty:
        return np.array([], dtype=int)
    hits = np.array(
        [i for i, (x, y) in enumerate(points) if region.covers(ShapelyPoint(x, y))],
        dtype=int,
    )
    if hits.size > 0:
        return hits
    # Fallback: tolerance buffer
    buffered = region.buffer(fab_min_web / 2.0)
    return np.array(
        [i for i, (x, y) in enumerate(points) if buffered.covers(ShapelyPoint(x, y))],
        dtype=int,
    )


# ---------------------------------------------------------------------------
# Material
# ---------------------------------------------------------------------------

@dataclass
class PlaneStressMaterial:
    young_modulus_gpa: float
    poisson_ratio: float
    thickness: float  # out-of-plane depth (mm)

    @property
    def E_mpa(self) -> float:
        return self.young_modulus_gpa * 1000.0

    @property
    def D(self) -> np.ndarray:
        """Plane-stress constitutive matrix [3×3] (N/mm²)."""
        E = self.E_mpa
        nu = self.poisson_ratio
        factor = E / (1 - nu * nu)
        return factor * np.array(
            [
                [1.0, nu, 0.0],
                [nu, 1.0, 0.0],
                [0.0, 0.0, (1 - nu) / 2.0],
            ]
        )


# ---------------------------------------------------------------------------
# Reference geometry
# ---------------------------------------------------------------------------

def parallel_double_blade_polygon(
    L: float,
    w: float,
    blade_spacing: float,
    anchor_height: float,
    platform_height: float,
) -> Polygon:
    """Return a parallel double-blade flexure as a single shapely Polygon.

    Coordinate layout (mm, x right, y up):

        y = anchor_height + L + platform_height  ┌─ platform ─────────────┐
        y = anchor_height + L                    │ left │   gap  │ right │
        y = anchor_height                        └─ anchor ───────────────┘
        y = 0

    * **Anchor**: full-width block from y=0 to y=``anchor_height``.
    * **Blades**: two thin vertical rectangles (width=``w`` in X) spanning
      y=``anchor_height`` to y=``anchor_height``+``L``.  Their centers are at
      cx ± blade_spacing/2 where cx = plate_width/2.
    * **Platform**: full-width block from y=``anchor_height+L`` to
      y=``anchor_height+L+platform_height``.

    The *flexible* direction for this geometry is **X** (lateral): the blades
    are thin (w) in X and long (L) in Y, so they bend easily under X loads.
    """
    plate_width = blade_spacing + w + 4.0  # small margin so blades don't hit edges
    cx = plate_width / 2.0

    anchor = box(0.0, 0.0, plate_width, anchor_height)
    platform = box(
        0.0,
        anchor_height + L,
        plate_width,
        anchor_height + L + platform_height,
    )

    half_w = w / 2.0
    left_blade = box(
        cx - blade_spacing / 2.0 - half_w,
        anchor_height,
        cx - blade_spacing / 2.0 + half_w,
        anchor_height + L,
    )
    right_blade = box(
        cx + blade_spacing / 2.0 - half_w,
        anchor_height,
        cx + blade_spacing / 2.0 + half_w,
        anchor_height + L,
    )

    return unary_union([anchor, left_blade, right_blade, platform])


# ---------------------------------------------------------------------------
# Meshing
# ---------------------------------------------------------------------------

def _mesh_polygon_with_gmsh(
    polygon: Polygon, target_size: float
) -> tuple[np.ndarray, np.ndarray]:
    """Mesh a shapely Polygon with gmsh.

    Returns
    -------
    points : ndarray, shape (N, 2)
    triangles : ndarray, shape (M, 3) — 0-based node indices
    """
    import gmsh  # noqa: PLC0415 (deferred import — gmsh is a heavy dep)

    gmsh.initialize()
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.option.setNumber("Mesh.MeshSizeMin", target_size * 0.5)
        gmsh.option.setNumber("Mesh.MeshSizeMax", target_size)
        model = gmsh.model
        model.add("flex")

        def add_loop(coords: list[tuple[float, float]]) -> int:
            pts = list(coords[:-1])  # last coord == first for closed ring
            pt_tags = [model.geo.addPoint(x, y, 0.0, target_size) for x, y in pts]
            n = len(pt_tags)
            line_tags = [
                model.geo.addLine(pt_tags[i], pt_tags[(i + 1) % n]) for i in range(n)
            ]
            return model.geo.addCurveLoop(line_tags)

        outer_loop = add_loop(list(polygon.exterior.coords))
        inner_loops = [add_loop(list(ring.coords)) for ring in polygon.interiors]
        model.geo.addPlaneSurface([outer_loop, *inner_loops])
        model.geo.synchronize()
        model.mesh.generate(2)

        node_tags, node_coords, _ = model.mesh.getNodes()
        coords = np.array(node_coords).reshape(-1, 3)[:, :2]
        tag_to_idx = {int(t): i for i, t in enumerate(node_tags)}

        elem_types, _elem_tags, elem_node_tags = model.mesh.getElements(2)
        tris: list[list[int]] = []
        for et, enodes in zip(elem_types, elem_node_tags):
            if et == 2:  # 3-node triangle
                arr = np.array(enodes, dtype=np.int64).reshape(-1, 3)
                for row in arr:
                    tris.append([tag_to_idx[int(t)] for t in row])
        triangles = np.array(tris, dtype=np.int64)
    finally:
        gmsh.finalize()

    return coords, triangles


# ---------------------------------------------------------------------------
# Stiffness assembly (CST, sparse)
# ---------------------------------------------------------------------------

def _assemble_cst_sparse(
    points: np.ndarray,
    triangles: np.ndarray,
    D: np.ndarray,
    thickness: float,
) -> scipy.sparse.csr_matrix:
    """Assemble the global stiffness matrix K in CSR format.

    DOF ordering: [u0_x, u0_y, u1_x, u1_y, …, u_{N-1}_x, u_{N-1}_y]
    """
    n = len(points)
    rows: list[int] = []
    cols: list[int] = []
    vals: list[float] = []

    for tri in triangles:
        i, j, k = int(tri[0]), int(tri[1]), int(tri[2])
        xi, yi = points[i]
        xj, yj = points[j]
        xk, yk = points[k]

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

        Ke = thickness * A * (B.T @ D @ B)  # [6×6]

        dof = [2 * i, 2 * i + 1, 2 * j, 2 * j + 1, 2 * k, 2 * k + 1]
        for a in range(6):
            for b_ in range(6):
                rows.append(dof[a])
                cols.append(dof[b_])
                vals.append(float(Ke[a, b_]))

    return scipy.sparse.coo_matrix(
        (vals, (rows, cols)), shape=(2 * n, 2 * n)
    ).tocsr()


# ---------------------------------------------------------------------------
# Von Mises stress extractor
# ---------------------------------------------------------------------------

def _compute_max_von_mises(
    points: np.ndarray,
    triangles: np.ndarray,
    u: np.ndarray,
    D: np.ndarray,
    thickness: float,
    return_field: bool = False,
) -> float | tuple[np.ndarray, float]:
    """Compute plane-stress von Mises stress across all triangles given displacement u.

    Parameters
    ----------
    points : ndarray (N, 2)
    triangles : ndarray (M, 3) — 0-based indices
    u : ndarray (2*N,) — displacement vector [ux0, uy0, ux1, uy1, ...]
    D : ndarray (3, 3) — plane-stress constitutive matrix
    thickness : float — unused here but kept for API symmetry
    return_field : bool — if True, return ``(per_element_stress, max_stress)``;
        otherwise return just ``max_stress`` (legacy behaviour).

    Returns
    -------
    float
        Max von Mises stress (MPa) across all elements when
        ``return_field=False``.
    tuple[np.ndarray, float]
        ``(per_element_stress_mpa, max_stress)`` when ``return_field=True``.
        Per-element array has length ``len(triangles)``; degenerate elements
        (zero area) report 0.0.
    """
    n_tri = len(triangles)
    field = np.zeros(n_tri, dtype=float)
    max_vm = 0.0
    for ti, tri in enumerate(triangles):
        i, j, k = int(tri[0]), int(tri[1]), int(tri[2])
        x_i, y_i = points[i]
        x_j, y_j = points[j]
        x_k, y_k = points[k]
        area2 = (x_j - x_i) * (y_k - y_i) - (x_k - x_i) * (y_j - y_i)
        if abs(area2) < 1e-12:
            continue
        b_i = (y_j - y_k) / area2
        b_j = (y_k - y_i) / area2
        b_k = (y_i - y_j) / area2
        c_i = (x_k - x_j) / area2
        c_j = (x_i - x_k) / area2
        c_k = (x_j - x_i) / area2
        B = np.array([
            [b_i, 0,   b_j, 0,   b_k, 0  ],
            [0,   c_i, 0,   c_j, 0,   c_k],
            [c_i, b_i, c_j, b_j, c_k, b_k],
        ])
        ue = np.array([u[2*i], u[2*i+1], u[2*j], u[2*j+1], u[2*k], u[2*k+1]])
        eps = B @ ue
        sigma = D @ eps
        sx, sy, txy = float(sigma[0]), float(sigma[1]), float(sigma[2])
        vm = float(np.sqrt(sx*sx - sx*sy + sy*sy + 3.0*txy*txy))
        field[ti] = vm
        if vm > max_vm:
            max_vm = vm
    if return_field:
        return field, float(max_vm)
    return float(max_vm)


# ---------------------------------------------------------------------------
# Public solver (original API — unchanged, returns float)
# ---------------------------------------------------------------------------

def solve_plane_stress_compliance(
    polygon: Polygon,
    material: PlaneStressMaterial,
    anchor_y_max: float,
    load_y_min: float,
    load_direction: tuple[float, float],
    load_total_n: float,
    target_mesh_size: float = 0.3,
) -> float:
    """Solve K·u = f and return compliance C = u_loaded / F.

    Parameters
    ----------
    polygon:
        Shapely Polygon of the 2-D cross-section (mm).
    material:
        Plane-stress material including out-of-plane thickness.
    anchor_y_max:
        All nodes with y ≤ anchor_y_max are fully clamped (Ux = Uy = 0).
    load_y_min:
        All nodes with y ≥ load_y_min receive an equal share of the total
        applied force in ``load_direction``.
    load_direction:
        Unit vector (dx, dy) for the force (need not be normalised; it is
        normalised internally).
    load_total_n:
        Total applied force (N).
    target_mesh_size:
        gmsh target edge length (mm).  Default 0.3 mm gives ~8 % error for
        the 1 mm-wide blade keystone geometry; 0.25 gives ~4 %.

    Returns
    -------
    float
        Compliance C = projected average displacement / load_total_n  (mm/N).
    """
    result = _solve_plane_stress_full(
        polygon=polygon,
        material=material,
        anchor_y_max=anchor_y_max,
        load_y_min=load_y_min,
        load_direction=load_direction,
        load_total_n=load_total_n,
        target_mesh_size=target_mesh_size,
    )
    return result["compliance"]


@dataclass
class _SolveResult:
    """Internal result object from a full plane-stress solve."""
    compliance: float
    points: np.ndarray
    triangles: np.ndarray
    u: np.ndarray
    D: np.ndarray
    thickness: float
    loaded_indices: np.ndarray  # indices of loaded nodes


def _solve_plane_stress_full(
    polygon: Polygon,
    material: PlaneStressMaterial,
    anchor_y_max: float | None = None,
    load_y_min: float | None = None,
    load_direction: tuple[float, float] = (1.0, 0.0),
    load_total_n: float = 1.0,
    target_mesh_size: float = 0.3,
    points: np.ndarray | None = None,
    triangles: np.ndarray | None = None,
    fixed_indices: np.ndarray | None = None,
    loaded_indices: np.ndarray | None = None,
) -> dict:
    """Full solver returning compliance, displacement vector, and mesh.

    Node selection has two modes:

    1. **Region/index mode** (preferred): pass ``fixed_indices`` and
       ``loaded_indices`` directly — node-index arrays into ``points``.
       This is what ``evaluate_candidate`` does using polygon containment.
    2. **Y-zone fallback** (legacy): pass ``anchor_y_max`` and ``load_y_min``;
       all nodes with ``y <= anchor_y_max`` are clamped, all nodes with
       ``y >= load_y_min`` are loaded. Used by the keystone test and any
       caller that doesn't have a Spec available.

    If ``points`` and ``triangles`` are provided, reuse them (avoids re-meshing
    when doing multiple solves on the same geometry).

    Returns a dict with keys: compliance, points, triangles, u, D, thickness,
    loaded_indices.
    """
    ld = np.asarray(load_direction, dtype=float)
    ld_norm = np.linalg.norm(ld)
    if ld_norm < 1e-12:
        raise ValueError("load_direction must be non-zero")
    ld = ld / ld_norm

    if points is None or triangles is None:
        points, triangles = _mesh_polygon_with_gmsh(polygon, target_mesh_size)

    K = _assemble_cst_sparse(points, triangles, material.D, material.thickness)

    n = len(points)
    tol = 1e-6

    # Resolve fixed node indices
    if fixed_indices is None:
        if anchor_y_max is None:
            raise ValueError(
                "Must provide either fixed_indices or anchor_y_max"
            )
        fixed_indices = np.where(points[:, 1] <= anchor_y_max + tol)[0]
    else:
        fixed_indices = np.asarray(fixed_indices, dtype=int)

    # Resolve loaded node indices
    if loaded_indices is None:
        if load_y_min is None:
            raise ValueError(
                "Must provide either loaded_indices or load_y_min"
            )
        loaded_indices = np.where(points[:, 1] >= load_y_min - tol)[0]
    else:
        loaded_indices = np.asarray(loaded_indices, dtype=int)

    n_loaded = int(loaded_indices.size)
    if n_loaded == 0:
        raise RuntimeError("No loaded nodes found for plane-stress solve.")

    f = np.zeros(2 * n)
    fx = ld[0] * load_total_n / n_loaded
    fy = ld[1] * load_total_n / n_loaded
    for idx in loaded_indices:
        f[2 * int(idx)] += fx
        f[2 * int(idx) + 1] += fy

    # Free DOFs = everything not fixed
    fixed_dofs: list[int] = []
    for idx in fixed_indices:
        fixed_dofs.extend([2 * int(idx), 2 * int(idx) + 1])

    free_mask = np.ones(2 * n, dtype=bool)
    if fixed_dofs:
        free_mask[fixed_dofs] = False
    free_dofs = np.where(free_mask)[0]

    K_ff = K[free_dofs][:, free_dofs]
    f_f = f[free_dofs]

    u_f = scipy.sparse.linalg.spsolve(K_ff, f_f)

    u = np.zeros(2 * n)
    u[free_dofs] = u_f

    avg_ux = u[2 * loaded_indices].mean()
    avg_uy = u[2 * loaded_indices + 1].mean()
    projected = avg_ux * ld[0] + avg_uy * ld[1]
    compliance = float(projected / load_total_n)

    return {
        "compliance": compliance,
        "points": points,
        "triangles": triangles,
        "u": u,
        "D": material.D,
        "thickness": material.thickness,
        "loaded_indices": loaded_indices,
    }


# ---------------------------------------------------------------------------
# Rotational compliance solver
# ---------------------------------------------------------------------------

def solve_plane_stress_rotational_compliance(
    polygon: Polygon,
    material: PlaneStressMaterial,
    anchor_y_max: float | None = None,
    load_y_min: float | None = None,
    target_mesh_size: float = 1.0,
    points: np.ndarray | None = None,
    triangles: np.ndarray | None = None,
    fixed_indices: np.ndarray | None = None,
    loaded_indices: np.ndarray | None = None,
) -> float:
    """Apply a unit moment about Z at the platform; return rotation per unit moment.

    Node selection: pass either ``fixed_indices``/``loaded_indices`` (region-
    polygon based, preferred) or the legacy ``anchor_y_max``/``load_y_min``
    y-zone heuristic (kept for tests/keystone callers without a Spec).

    Forces at loaded nodes are tangent to their position vectors relative to
    the platform centroid: F_i = scale * (-dy_i, dx_i). Net force is zero, net
    moment is scale * sum(dx²+dy²); pick scale so net moment = 1 N·mm.

    Then fit a rigid rotation θ to the loaded-zone displacement field and return θ.

    Returns
    -------
    float
        Rotational compliance θ_z (rad / N·mm). Lower is stiffer.
    """
    if points is None or triangles is None:
        points, triangles = _mesh_polygon_with_gmsh(polygon, target_mesh_size)

    K = _assemble_cst_sparse(points, triangles, material.D, material.thickness)

    n = len(points)
    tol = 1e-6

    # Resolve fixed node indices (region indices preferred, y-zone fallback)
    if fixed_indices is None:
        if anchor_y_max is None:
            raise ValueError("Must provide either fixed_indices or anchor_y_max")
        fixed_indices = np.where(points[:, 1] <= anchor_y_max + tol)[0]
    else:
        fixed_indices = np.asarray(fixed_indices, dtype=int)

    # Resolve loaded node indices
    if loaded_indices is None:
        if load_y_min is None:
            raise ValueError("Must provide either loaded_indices or load_y_min")
        loaded_indices = np.where(points[:, 1] >= load_y_min - tol)[0]
    else:
        loaded_indices = np.asarray(loaded_indices, dtype=int)

    if len(loaded_indices) == 0:
        raise RuntimeError("No loaded nodes found for rotational compliance solve.")

    # Platform centroid
    centroid = points[loaded_indices].mean(axis=0)

    # Offset vectors from centroid
    dx = points[loaded_indices, 0] - centroid[0]
    dy = points[loaded_indices, 1] - centroid[1]

    sum_r2 = float(np.sum(dx**2 + dy**2))
    if sum_r2 < 1e-12:
        return 0.0  # degenerate: all loaded nodes at centroid

    # Scale so total moment = 1 N·mm
    scale = 1.0 / sum_r2

    f = np.zeros(2 * n)
    for local_idx, node_idx in enumerate(loaded_indices):
        f[2 * node_idx]     += scale * (-dy[local_idx])
        f[2 * node_idx + 1] += scale * (  dx[local_idx])

    # Boundary conditions
    fixed_dofs: list[int] = []
    for idx in fixed_indices:
        fixed_dofs.extend([2 * int(idx), 2 * int(idx) + 1])

    free_mask = np.ones(2 * n, dtype=bool)
    if fixed_dofs:
        free_mask[fixed_dofs] = False
    free_dofs = np.where(free_mask)[0]

    K_ff = K[free_dofs][:, free_dofs]
    f_f = f[free_dofs]

    u_f = scipy.sparse.linalg.spsolve(K_ff, f_f)
    u = np.zeros(2 * n)
    u[free_dofs] = u_f

    # Fit rigid rotation: θ = sum(uy*dx - ux*dy) / sum(dx²+dy²)
    ux_loaded = u[2 * loaded_indices]
    uy_loaded = u[2 * loaded_indices + 1]
    theta = float(np.sum(uy_loaded * dx - ux_loaded * dy) / sum_r2)

    return theta


# ---------------------------------------------------------------------------
# Per-candidate evaluation pipeline
# ---------------------------------------------------------------------------

@dataclass
class AnalysisResult:
    """All metrics extracted from a single candidate evaluation."""
    # Compliance of the intended DOF, measured at the moving platform under a
    # unit generalised load applied at the actuator pad. **Units depend on
    # the spec's ``intended_dof``**:
    #   * "x" / "y"  → mm/N    (translational compliance)
    #   * "theta_z"  → rad/(N·mm)  (rotational compliance)
    # Downstream consumers should treat this value semantically based on
    # ``spec.motion.intended_dof`` rather than assuming mm/N.
    intended_compliance: float
    parasitic_compliance: float      # mm/N in the primary parasitic direction
    parasitic_compliance_theta: float  # rad/(N·mm) — rotational compliance
    peak_stress_mpa: float           # FE-based peak von Mises stress at target stroke (MPa)
    parasitic_ratio: float           # intended_compliance / parasitic_compliance
    n_dofs: int                      # total DOF count (diagnostic)
    achieved_amplification: float = 1.0  # actual output_disp / input_disp
    actuator_compliance: float = 0.0     # input_disp / force at actuator pad (mm/N)
    off_axis_coupling: float = 0.0       # |u_perpendicular / u_intended| at platform
                                         # under intended-DOF unit force
    # Cross-coupling ratio (Q6): |disp_parasitic| / |disp_intended| at the
    # moving platform, both components extracted from the *same* single-load
    # FEA solve (input force at actuator pad in the actuator_dof direction).
    # Distinct from ``parasitic_compliance`` (which uses a separate parasitic-
    # direction load case): cross_coupling_ratio measures how much output
    # parasitic motion is induced by the *real* loading. Lower = better
    # kinematic/structural cancellation. For translational intended DOFs the
    # numerical value coincides with ``off_axis_coupling``; the field is
    # surfaced separately so the oracle can gate on it independently and so
    # future theta-z handling can diverge.
    cross_coupling_ratio: float = 0.0
    # Optional full stress field — populated only when ``is_top_n=True`` is
    # passed to ``evaluate_candidate`` to avoid storing arrays for every GA
    # candidate. Used by the heatmap-overlay renderer.
    stress_field_mpa: np.ndarray | None = None  # (M,) per-triangle von Mises (MPa)
    triangle_indices: np.ndarray | None = None  # (M, 3) int triangle node indices
    point_coords: np.ndarray | None = None      # (N, 2) node x/y coords (mm)
    # Per-node displacement under a *unit* force in the actuator_dof direction.
    # Populated only when ``is_top_n=True``. Used by the drag-to-deform viewer
    # to scale displacements linearly with applied force at runtime.
    displacement_field: np.ndarray | None = None  # (N, 2) per-node x/y displacement (mm/N)
    # Fraction of each port region's area actually covered by material
    # (intersection of ``realize_candidate(...)`` with the region polygon).
    # When the GA cuts material out from under the actuator pad, the AP appears
    # to "float" in the rendered output and the FEA may still produce numbers
    # by snapping to nearby mesh nodes via the buffered fallback — those
    # numbers are physically meaningless. The oracle's feasibility gate fails
    # if any of these falls below ``oracle.MIN_REGION_COVERAGE``.
    fixed_mount_coverage: float = 1.0
    actuator_pad_coverage: float = 1.0
    moving_platform_coverage: float = 1.0


def _anchor_load_zones(spec: object) -> tuple[float, float]:
    """Return (anchor_y_max, load_y_min) from spec regions.

    Works for any spec where fixed_mount is below the moving_platform in Y
    (the standard 80×80 toy layout: anchor bottom y=0..8, platform top y=72..80).
    """
    from flexure_designer.geometry import region_polygon

    anchor = region_polygon(spec, "fixed_mount")  # type: ignore[arg-type]
    platform = region_polygon(spec, "moving_platform")  # type: ignore[arg-type]
    return float(anchor.bounds[3]), float(platform.bounds[1])


def _nodes_in_region_bounds(
    points: np.ndarray,
    bounds: tuple[float, float, float, float],
    tol: float = 1e-6,
) -> np.ndarray:
    """Return indices of nodes inside (minx, miny, maxx, maxy) with tolerance."""
    minx, miny, maxx, maxy = bounds
    mask = (
        (points[:, 0] >= minx - tol) & (points[:, 0] <= maxx + tol) &
        (points[:, 1] >= miny - tol) & (points[:, 1] <= maxy + tol)
    )
    return np.where(mask)[0]


def evaluate_candidate(
    candidate: object,
    spec: object,
    target_mesh_size: float = 1.5,
    is_top_n: bool = False,
    *,
    analysis_case: "AnalysisCase | None" = None,
) -> AnalysisResult:
    """Run plane-stress solves on a candidate and return all metrics.

    Solves performed:
    1. Intended DOF direction with force at actuator pad:
       - Measures input displacement at actuator pad (actuator_compliance)
       - Measures output displacement at moving platform (intended_compliance)
       - Computes achieved_amplification = output / input
    2. Parasitic translational direction (90° to intended) — parasitic_compliance.
    3. Rotational (θz) at the platform — parasitic_compliance_theta.

    Note: intended_compliance is now measured at the platform with force at
    the actuator pad (not at the platform itself). For specs where actuator_pad
    and moving_platform are co-located (amplification_ratio=1.0), the result
    is approximately the same as before but not identical. This change supports
    amplification ratio computation without extra solves.

    The fixture uses a Y-stacked layout (anchor bottom, platform top) regardless
    of whether intended_dof is "x" or "y", so anchor_y_max / load_y_min are always
    derived from the region Y bounds.  The *load direction* vector encodes DOF.

    Parameters
    ----------
    analysis_case:
        Optional explicit :class:`AnalysisCase` describing which regions are
        clamped, loaded, and measured. When ``None`` (the default), one is
        constructed via :meth:`AnalysisCase.from_spec` to reproduce the legacy
        single-output wiring. This hook lets future multi-output and
        multi-input experiments route different ports through the same FEA
        driver without changing call sites.

    MultiPolygon and mesh-failure exceptions are caught; degenerate candidates
    return an AnalysisResult with infinite compliance and zero DOFs.
    """
    from shapely.geometry import MultiPolygon

    from flexure_designer.core.contract import AnalysisCase as _AnalysisCase
    from flexure_designer.geometry import plate_polygon, realize_candidate, region_polygon

    if analysis_case is None:
        analysis_case = _AnalysisCase.from_spec(spec)  # type: ignore[arg-type]

    # ------------------------------------------------------------------ shape
    plate = plate_polygon(spec)  # type: ignore[arg-type]
    try:
        final_shape = realize_candidate(candidate, spec)  # type: ignore[arg-type]
    except Exception:
        return _degenerate_result()

    # Guard: multi-polygon (disconnected) → penalty
    if isinstance(final_shape, MultiPolygon) or final_shape.is_empty:
        return _degenerate_result()
    if final_shape.area < plate.area * 0.02:
        return _degenerate_result()

    # ------------------------------------------------------------------ material / BCs
    mat = PlaneStressMaterial(
        young_modulus_gpa=spec.plate.material.young_modulus_gpa,  # type: ignore[attr-defined]
        poisson_ratio=spec.plate.material.poisson_ratio,  # type: ignore[attr-defined]
        thickness=spec.plate.thickness,  # type: ignore[attr-defined]
    )

    # DOF semantics (now sourced from analysis_case):
    #   * input.dof   = direction the actuator pushes  (actuator_dof)
    #   * output.dof  = direction we measure platform displacement (intended_dof)
    # In a single-DOF flexure these are equal; in an amplifier they may be
    # orthogonal (e.g. vertical input -> horizontal output).
    intended_dof = analysis_case.output.dof
    actuator_dof = analysis_case.input.dof
    # Parasitic translational direction = perpendicular to intended_dof.
    # Pulled from the first translational ("x"/"y") parasitic Port for
    # backwards-compatibility with the legacy single-direction parasitic solve.
    _parasitic_translational: tuple[float, float] | None = None
    for _p in analysis_case.parasitic:
        if _p.dof == "x":
            _parasitic_translational = (1.0, 0.0)
            break
        if _p.dof == "y":
            _parasitic_translational = (0.0, 1.0)
            break
    if _parasitic_translational is not None:
        parasitic_dir: tuple[float, float] = _parasitic_translational
    elif intended_dof == "x":
        parasitic_dir = (0.0, 1.0)
    elif intended_dof == "y":
        parasitic_dir = (1.0, 0.0)
    else:
        # theta_z — use X as parasitic proxy for v1
        parasitic_dir = (1.0, 0.0)

    # Legacy y-zone fallback values (used only by the parasitic + rotational
    # solves below, which still take anchor_y_max / load_y_min args).
    anchor_y_max, load_y_min = _anchor_load_zones(spec)

    # ------------------------------------------------------------------ mesh (once, reused)
    try:
        points, triangles = _mesh_polygon_with_gmsh(final_shape, target_mesh_size)
    except Exception:
        return _degenerate_result()

    n_dofs = 2 * len(points)

    # ------------------------------------------------------------------ region-based node selection
    # Polygon-containment selection is the primary path. Region names come
    # from `analysis_case` so multi-output / unconventional wiring is a small
    # extension. If all three regions come back empty we fall back to the
    # y-zone heuristic with a warning.
    try:
        fixed_poly = region_polygon(spec, analysis_case.fixed.region)  # type: ignore[arg-type]
        actuator_poly = region_polygon(spec, analysis_case.input.region)  # type: ignore[arg-type]
        platform_poly = region_polygon(spec, analysis_case.output.region)  # type: ignore[arg-type]
    except Exception:
        return _degenerate_result()

    fab_min_web = float(spec.fab.min_web_thickness)  # type: ignore[attr-defined]
    anchor_node_indices = _nodes_in_region(points, fixed_poly, fab_min_web)
    actuator_node_indices = _nodes_in_region(points, actuator_poly, fab_min_web)
    platform_node_indices = _nodes_in_region(points, platform_poly, fab_min_web)

    # Region coverage = fraction of region-polygon area actually covered by
    # the candidate's material polygon. Catches "AP floating in mid-air"
    # cases where the GA has cut material out from under the actuator pad
    # but the buffered node-selection fallback still produces FEA numbers.
    def _coverage(region_poly) -> float:
        if region_poly is None or region_poly.is_empty:
            return 0.0
        ra = region_poly.area
        if ra <= 0.0:
            return 0.0
        try:
            return float(final_shape.intersection(region_poly).area / ra)
        except Exception:
            return 0.0

    fm_coverage = _coverage(fixed_poly)
    ap_coverage = _coverage(actuator_poly)
    mp_coverage = _coverage(platform_poly)

    if (
        anchor_node_indices.size == 0
        and actuator_node_indices.size == 0
        and platform_node_indices.size == 0
    ):
        # All three region selections empty — fall back to the legacy y-zone
        # heuristic so we don't regress on tiny/coarse meshes that miss the
        # spec regions entirely.
        logger.warning(
            "evaluate_candidate: polygon-based node selection found no nodes "
            "in fixed_mount/actuator_pad/moving_platform; falling back to "
            "y-zone heuristic. This usually indicates a very coarse mesh or "
            "degenerate region geometry."
        )
        tol_fb = 1e-6
        anchor_node_indices = np.where(points[:, 1] <= anchor_y_max + tol_fb)[0]
        platform_node_indices = np.where(points[:, 1] >= load_y_min - tol_fb)[0]
        actuator_node_indices = platform_node_indices

    if (
        anchor_node_indices.size == 0
        or actuator_node_indices.size == 0
        or platform_node_indices.size == 0
    ):
        # Still degenerate after fallback.
        return _degenerate_result()

    # ------------------------------------------------------------------ solve 1: actuator → platform
    try:
        n_pts = len(points)

        # Build force vector: unit generalised load applied at the actuator
        # pad in the **actuator_dof** direction. For x/y this is a 1 N force
        # spread over actuator nodes; for theta_z this is a 1 N·mm moment
        # distributed as tangential nodal forces around the pad centroid.
        f_intended = np.zeros(2 * n_pts)
        _apply_dof_load(
            actuator_dof,
            actuator_node_indices,
            points,
            1.0,
            f_intended,
        )

        # Boundary conditions: clamp every node inside fixed_mount.
        fixed_dofs: list[int] = []
        for idx in anchor_node_indices:
            fixed_dofs.extend([2 * int(idx), 2 * int(idx) + 1])

        K = _assemble_cst_sparse(points, triangles, mat.D, mat.thickness)
        free_mask = np.ones(2 * n_pts, dtype=bool)
        if fixed_dofs:
            free_mask[fixed_dofs] = False
        free_dofs = np.where(free_mask)[0]

        K_ff = K[free_dofs][:, free_dofs]
        f_f = f_intended[free_dofs]
        u_f = scipy.sparse.linalg.spsolve(K_ff, f_f)
        u_intended = np.zeros(2 * n_pts)
        u_intended[free_dofs] = u_f

        # Per-node displacement field under a unit actuator force (mm/N).
        # Shape (N, 2): (.., 0) is x, (.., 1) is y. Fixed (clamped) nodes are
        # exactly zero. Captured only on top-N validation passes — used by the
        # drag-to-deform result viewer.
        if is_top_n:
            displacement_field = np.column_stack(
                (u_intended[0::2], u_intended[1::2])
            ).astype(float, copy=True)
        else:
            displacement_field = None

        # Input "displacement": generalised displacement of the actuator pad
        # in the actuator_dof direction. For x/y this is mm; for theta_z this
        # is radians. (Compliance below has the corresponding mixed units —
        # see the AnalysisResult.intended_compliance docstring.)
        input_disp = _measure_dof_displacement(
            actuator_dof, actuator_node_indices, points, u_intended
        )

        # Output displacement: generalised displacement of the moving
        # platform in the intended_dof direction.
        output_disp = _measure_dof_displacement(
            intended_dof, platform_node_indices, points, u_intended
        )

        # Off-axis coupling: only meaningful for translational intended DOFs.
        # For theta_z there is no obvious "perpendicular" translation, so we
        # report 0.0 (the legacy behaviour passed 1.0 through as a degenerate
        # marker; the actuator_dir/intended_dir vectors used the y-axis proxy
        # which produced a meaningless ratio anyway).
        plat_ux = float(u_intended[2 * platform_node_indices].mean())
        plat_uy = float(u_intended[2 * platform_node_indices + 1].mean())
        if intended_dof == "x":
            _off_axis_num = abs(plat_uy)
            _off_axis_den = abs(plat_ux)
        elif intended_dof == "y":
            _off_axis_num = abs(plat_ux)
            _off_axis_den = abs(plat_uy)
        else:
            _off_axis_num = 0.0
            _off_axis_den = 1.0  # theta_z: no perpendicular concept
        if _off_axis_den > 1e-12:
            off_axis_coupling = float(_off_axis_num / _off_axis_den)
        else:
            off_axis_coupling = 1.0  # degenerate: no intended displacement

        # Cross-coupling ratio (Q6): tap the *same* solve for the orthogonal
        # vs intended platform displacement. For x/y intended DOFs this
        # numerically matches off_axis_coupling above; for theta_z it diverges
        # (orthogonal = translation drift / intended = rotation). Surfaced
        # separately so the oracle can gate on it via motion.cross_coupling_max
        # without coupling that gate to the legacy off_axis_penalty fitness term.
        try:
            cross_coupling_ratio = compute_cross_coupling_ratio(
                intended_dof, platform_node_indices, points, u_intended
            )
        except Exception:
            cross_coupling_ratio = float("inf")

        # Compliance measures (per unit generalised force at actuator)
        actuator_compliance = abs(input_disp)
        C_intended = abs(output_disp)  # platform output per actuator input force/moment

        # Amplification: |output / input| in their respective DOFs.
        if abs(input_disp) > 1e-12:
            achieved_amplification = float(abs(output_disp) / abs(input_disp))
        else:
            achieved_amplification = 1.0

        # Real von Mises: scale u by actual force needed for target_stroke at platform
        target_stroke = spec.motion.target_stroke  # type: ignore[attr-defined]
        if C_intended > 1e-12:
            F_actual = target_stroke / C_intended
        else:
            F_actual = 1.0
        u_scaled = u_intended * F_actual
        if is_top_n:
            stress_field, peak_stress = _compute_max_von_mises(
                points, triangles, u_scaled, mat.D, mat.thickness, return_field=True
            )
        else:
            stress_field = None
            peak_stress = _compute_max_von_mises(
                points, triangles, u_scaled, mat.D, mat.thickness
            )
        if peak_stress < 1e-9:
            # Fallback to rough estimate if FE gives zero (e.g., rigid body).
            # Region-based effective length: distance between fixed_mount and
            # moving_platform centroids (works for any layout, including side-
            # mounted bridge designs where the legacy y-zone diff is negative).
            try:
                fm_c = fixed_poly.centroid
                mp_c = platform_poly.centroid
                L_eff = max(
                    float(((fm_c.x - mp_c.x) ** 2 + (fm_c.y - mp_c.y) ** 2) ** 0.5),
                    1.0,
                )
            except Exception:
                L_eff = max(load_y_min - anchor_y_max, 1.0)
            peak_stress = mat.E_mpa * abs(target_stroke) / L_eff

        C_intended = max(C_intended, 1e-12)

    except Exception:
        return _degenerate_result()

    # ------------------------------------------------------------------ solve 2: parasitic translational
    # Region-based BCs: anchor at fixed_mount, load at moving_platform.
    # Direction is parasitic_dir (perpendicular to intended_dof). This is
    # correct for any layout — unlike the legacy y-zone heuristic which
    # silently produced wrong numbers on side-mounted / bridge layouts.
    try:
        parasitic_result = _solve_plane_stress_full(
            polygon=final_shape,
            material=mat,
            load_direction=parasitic_dir,
            load_total_n=1.0,
            target_mesh_size=target_mesh_size,
            points=points,
            triangles=triangles,
            fixed_indices=anchor_node_indices,
            loaded_indices=platform_node_indices,
        )
        C_parasitic = max(abs(parasitic_result["compliance"]), 1e-12)
    except Exception:
        C_parasitic = 1e-9  # assume very stiff if solve fails

    # ------------------------------------------------------------------ solve 3: rotational
    # Same region-based node sets as parasitic: anchor on fixed_mount,
    # distributed moment around the moving_platform centroid.
    try:
        C_theta = solve_plane_stress_rotational_compliance(
            polygon=final_shape,
            material=mat,
            target_mesh_size=target_mesh_size,
            points=points,
            triangles=triangles,
            fixed_indices=anchor_node_indices,
            loaded_indices=platform_node_indices,
        )
        C_theta = max(C_theta, 0.0)
    except Exception:
        C_theta = 0.0

    # ------------------------------------------------------------------ ratios
    parasitic_ratio = C_intended / C_parasitic

    return AnalysisResult(
        intended_compliance=C_intended,
        parasitic_compliance=C_parasitic,
        parasitic_compliance_theta=C_theta,
        peak_stress_mpa=peak_stress,
        parasitic_ratio=parasitic_ratio,
        n_dofs=n_dofs,
        achieved_amplification=achieved_amplification,
        actuator_compliance=actuator_compliance,
        off_axis_coupling=off_axis_coupling,
        cross_coupling_ratio=cross_coupling_ratio,
        stress_field_mpa=stress_field if is_top_n else None,
        triangle_indices=triangles if is_top_n else None,
        point_coords=points if is_top_n else None,
        displacement_field=displacement_field,
        fixed_mount_coverage=fm_coverage,
        actuator_pad_coverage=ap_coverage,
        moving_platform_coverage=mp_coverage,
    )


def _degenerate_result() -> AnalysisResult:
    """Return a penalty AnalysisResult for degenerate/disconnected shapes."""
    return AnalysisResult(
        intended_compliance=float("inf"),
        parasitic_compliance=0.0,
        parasitic_compliance_theta=0.0,
        peak_stress_mpa=float("inf"),
        parasitic_ratio=0.0,
        n_dofs=0,
        achieved_amplification=1.0,
        actuator_compliance=0.0,
        cross_coupling_ratio=float("inf"),
    )
