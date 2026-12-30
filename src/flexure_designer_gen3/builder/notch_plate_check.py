"""Plane-stress plate reference for circular and elliptical notch hinges.

The independent check for the stepped beam model in ``variable_section`` (issue #23). It uses the repo's
plate path: the thickness-graded gmsh mesh and quadratic (T6) plane-stress stiffness of
``realized_mesh`` (``graded_mesh`` + ``assemble_stiffness``), the same elements the realized-geometry
verifier uses.

Circular specimen (x along the hinge axis, mm)::

    x = -e .. 0          stiff block, height T = t + 2 r
    x =  0 .. 2 r        blank of height T with two semicircular cuts of radius r centred at (r, +-T/2),
                         leaving a neck of thickness t at x = r
    x = 2 r .. 2 r + e   stiff block, height T

The face ``x = -e`` is clamped (both displacement components). The face ``x = 2 r + e`` carries either a
pure moment (linear axial traction, zero net force) or a transverse force (uniform shear traction), as
consistent T6 edge loads. The reported compliance is work-conjugate: ``f . u / P^2`` for the load ``P``
(rad/(N mm) for the moment, mm/N for the force), so it does not depend on how the face warps.

For elliptical cuts, replace the axial radius by a and retain the transverse radius r.
The load face moves to x = 2 a + e. The height and both end block lengths stay fixed.

The beam model of the same specimen is ``ProfileChain((block, notch, block))`` (see
``beam_specimen_profile``), so the blocks are counted in both.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import scipy.sparse.linalg as spla
from shapely.affinity import scale
from shapely.geometry import Point, box

from flexure_designer_gen3.builder import realized_mesh
from flexure_designer_gen3.builder.variable_section import (
    CircularNotchProfile,
    EllipticalNotchProfile,
    ProfileChain,
    UniformProfile,
)

_FACE_TOL = 1e-7
# Quadratic edge shape functions at 3-point Gauss points on [0, 1] (end a, end b, middle).
_G1 = np.array([0.5 - math.sqrt(15) / 10, 0.5, 0.5 + math.sqrt(15) / 10])
_W1 = np.array([5 / 18, 8 / 18, 5 / 18])


def _N_edge(xi):
    return np.array([(1 - xi) * (1 - 2 * xi), xi * (2 * xi - 1), 4 * xi * (1 - xi)])


def specimen_polygon(
    radius_mm: float, min_thickness_mm: float, block_mm: float, arc_segments: int = 256
):
    """The cut blank (shapely polygon), axis on y = 0, notch centre at x = r."""
    r, t, e = float(radius_mm), float(min_thickness_mm), float(block_mm)
    H = 0.5 * t + r
    blank = box(-e, -H, 2 * r + e, H)
    cut_top = Point(r, H).buffer(r, quad_segs=arc_segments)
    cut_bot = Point(r, -H).buffer(r, quad_segs=arc_segments)
    return blank.difference(cut_top).difference(cut_bot)


def beam_specimen_profile(
    radius_mm: float, min_thickness_mm: float, block_mm: float
) -> ProfileChain:
    """The same specimen as a variable-section profile: block, circular notch, block."""
    notch = CircularNotchProfile(radius_mm, min_thickness_mm)
    block = UniformProfile(block_mm, notch.blank_thickness_mm)
    return ProfileChain((block, notch, block))


def _face_edges(points, conn, x_face):
    """T6 element edges lying on the face x = x_face: (corner a, corner b, mid) node triples."""
    pairs = ((0, 1, 3), (1, 2, 4), (2, 0, 5))
    out = []
    on = np.abs(points[:, 0] - x_face) < _FACE_TOL
    for el in conn:
        for a, b, m in pairs:
            if on[el[a]] and on[el[b]]:
                out.append((int(el[a]), int(el[b]), int(el[m])))
    return out


def _consistent_face_load(points, edges, traction, n_nodes):
    """Nodal load vector of a traction ``traction(y) -> (tx, ty)`` (N/mm^2 x depth folded in by caller)
    over the given quadratic edges (consistent: integral of N_i * traction)."""
    f = np.zeros(2 * n_nodes)
    for a, b, m in edges:
        ya, yb = points[a, 1], points[b, 1]
        length = abs(yb - ya)
        for xi, wgt in zip(_G1, _W1):
            N = _N_edge(xi)
            y = ya + xi * (yb - ya)
            tx, ty = traction(y)
            for node, Ni in zip((a, b, m), N):
                f[2 * node] += wgt * length * Ni * tx
                f[2 * node + 1] += wgt * length * Ni * ty
    return f


@dataclass(frozen=True)
class PlateResult:
    moment_compliance: float  # rad / (N mm)
    force_compliance: float  # mm / N (transverse, at the loaded face)
    n_nodes: int
    n_elements: int
    elements_across: float


def circular_notch_plate_compliance(
    radius_mm: float,
    min_thickness_mm: float,
    *,
    block_mm: float,
    E_mpa: float,
    poisson: float,
    depth_mm: float,
    elements_across: float = 8.0,
) -> PlateResult:
    """Circular case of the elliptical plate solve, with equal semiaxes."""
    return elliptical_notch_plate_compliance(
        radius_mm, radius_mm, min_thickness_mm, block_mm=block_mm,
        E_mpa=E_mpa, poisson=poisson, depth_mm=depth_mm, elements_across=elements_across,
    )


def elliptical_specimen_polygon(notch: EllipticalNotchProfile, block_mm: float):
    """Stretch the circular cut along X, keeping the final block lengths fixed."""
    if not math.isfinite(block_mm) or block_mm <= 0:
        raise ValueError("Block length must be finite and positive")
    ratio = notch.axial_radius / notch.radial_radius
    circular = specimen_polygon(notch.radial_radius, notch.min_thickness, block_mm / ratio)
    return circular if ratio == 1 else scale(circular, xfact=ratio, yfact=1, origin=(0, 0))


def elliptical_notch_plate_compliance(
    axial_radius_mm: float,
    radial_radius_mm: float,
    min_thickness_mm: float,
    *,
    block_mm: float,
    E_mpa: float,
    poisson: float,
    depth_mm: float,
    elements_across: float = 8.0,
) -> PlateResult:
    """Plane-stress T6 solve with independent axial and transverse cut radii."""
    notch = EllipticalNotchProfile(axial_radius_mm, radial_radius_mm, min_thickness_mm)
    poly = elliptical_specimen_polygon(notch, block_mm)
    t = notch.min_thickness
    T = notch.blank_thickness_mm
    spec = realized_mesh.FlexureMeshSpec(
        elements_across=float(elements_across),
        element_order=2,
        bulk_size_mm=max(T / 4.0, t),
        min_size_mm=min(0.02, t / (4 * elements_across)),
    )
    points, conn = realized_mesh.graded_mesh(poly, spec)
    n = len(points)
    nu = float(poisson)
    D = E_mpa / (1 - nu * nu) * np.array([[1, nu, 0], [nu, 1, 0], [0, 0, (1 - nu) / 2]])
    K = realized_mesh.assemble_stiffness(points, conn, D, depth_mm).tocsc()

    x_fix, x_load = -block_mm, notch.length_mm + block_mm
    fixed = np.nonzero(np.abs(points[:, 0] - x_fix) < _FACE_TOL)[0]
    edges = _face_edges(points, conn, x_load)
    if len(fixed) < 3 or not edges:
        raise RuntimeError("specimen faces not resolved by the mesh")
    I_face = depth_mm * T**3 / 12.0
    A_face = depth_mm * T
    # Unit moment: sigma_xx = -M y / I (positive M rotates the face counter-clockwise).
    f_m = _consistent_face_load(points, edges, lambda y: (-y / I_face * depth_mm, 0.0), n)
    # Unit transverse force (+y): uniform shear traction.
    f_v = _consistent_face_load(points, edges, lambda y: (0.0, depth_mm / A_face), n)

    mask = np.ones(2 * n, dtype=bool)
    mask[2 * fixed] = False
    mask[2 * fixed + 1] = False
    free = np.nonzero(mask)[0]
    lu = spla.splu(K[free][:, free])
    out = []
    for f in (f_m, f_v):
        u = np.zeros(2 * n)
        u[free] = lu.solve(f[free])
        out.append(float(f @ u))
    return PlateResult(
        moment_compliance=out[0],
        force_compliance=out[1],
        n_nodes=n,
        n_elements=len(conn),
        elements_across=float(elements_across),
    )
