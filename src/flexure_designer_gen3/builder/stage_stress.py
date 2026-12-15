"""Recover in-plane web stresses from the stage's quadratic plate elements."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

import numpy as np

from flexure_designer_gen3.builder.realized_mesh import _GAUSS3, _corner_geometry, _dN_T6

if TYPE_CHECKING:
    from flexure_designer.analysis import PlaneStressMaterial
    from flexure_designer_gen3.builder.stage_layout import WebPath


_SAMPLES = np.vstack((_GAUSS3, (1 - np.eye(3)) / 2))
_SHAPE_GRADIENTS = np.array([_dN_T6(sample) for sample in _SAMPLES])
_FILLET_MARGIN_MM = 0.22 + 1e-6  # Largest supported root radius plus outline snapping.


def _web_region(samples: np.ndarray, profile: WebPath) -> np.ndarray:
    start, end, waist, center_width, neck = profile
    direction = np.subtract(end, start)
    length = np.hypot(*direction)
    if length <= 0 or waist <= 0 or not 0 <= 2 * neck <= length or center_width < waist:
        raise ValueError("Invalid web stress profile.")
    ux, uy = direction / length
    x, y = np.moveaxis(samples - start, -1, 0)
    axial = ux * x + uy * y
    transverse = np.abs(ux * y - uy * x)
    end_distance = np.minimum(axial, length - axial)
    radius = _FILLET_MARGIN_MM
    half_width = waist / 2
    region = end_distance >= -radius
    if neck:
        # Match the shoulder ramp in stage_stock._link. Pad the span and
        # half-width by the fillet radius to cover rounded web transitions.
        ramp = min((center_width - waist) * 0.42, (length - 2 * neck) * 0.25)
        region &= end_distance <= neck + ramp + radius
        if ramp:
            fraction = np.clip((end_distance + radius - neck) / ramp, 0, 1)
            half_width += (center_width - waist) / 2 * fraction
    return region & (transverse <= half_width + radius)


def neck_stress(
    points: np.ndarray,
    connectivity: np.ndarray,
    material: PlaneStressMaterial,
    displacement: np.ndarray,
    web_profiles: Sequence[WebPath],
) -> dict:
    """Return peak sampled von Mises MPa, local XY in mm and a 1-based web ID.

    Use the supplied incremental drive displacement in mm on straight-sided
    T6 elements. Recover unsmoothed plane stress at the three interior Gauss
    points and three edge midpoints. The web mask covers both terminal necks
    and their ramps (or the full span for a uniform web), with a fillet-sized
    margin around the roots and shoulders. The reported stress is a sampled
    mesh estimate for these regions only.
    """
    if not web_profiles:
        raise ValueError("Web stress requires at least one web profile.")

    corners = points[connectivity[:, :3]]
    samples = np.einsum("si,tij->tsj", _SAMPLES, corners)
    constitutive = material.D
    peak = -1.0
    result = {}
    for web, profile in enumerate(web_profiles, 1):
        elements, sample_indices = np.where(_web_region(samples, profile))
        if not len(elements):
            raise RuntimeError(f"The plate mesh has no stress samples for web {web}.")
        nodes = connectivity[elements]
        _, dL_dx, dL_dy = _corner_geometry(points, nodes)
        gradients = _SHAPE_GRADIENTS[sample_indices]
        dN_dx = np.einsum("sij,sj->si", gradients, dL_dx)
        dN_dy = np.einsum("sij,sj->si", gradients, dL_dy)
        # Remove each element's common translation before differentiating.
        motion = displacement[nodes] - displacement[nodes[:, :1]]
        du_dx = np.einsum("si,sij->sj", dN_dx, motion)
        du_dy = np.einsum("si,sij->sj", dN_dy, motion)
        strain = np.column_stack((du_dx[:, 0], du_dy[:, 1], du_dx[:, 1] + du_dy[:, 0]))
        sx, sy, txy = (strain @ constitutive.T).T
        mean = (sx + sy) / 2
        radius = np.hypot((sx - sy) / 2, txy)
        mises = np.hypot(mean, np.sqrt(3) * radius)
        if not np.isfinite(mises).all():
            raise RuntimeError(f"The plate solve produced non-finite stress for web {web}.")
        index = int(np.argmax(mises))
        if mises[index] > peak:
            peak = float(mises[index])
            result = {
                "neck_stress": peak,
                "stress_xy": samples[elements[index], sample_indices[index]].tolist(),
                "stress_web": web,
            }
    return result
