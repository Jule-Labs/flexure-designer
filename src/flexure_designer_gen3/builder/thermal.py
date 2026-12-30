"""Thermal drift metric for builder compositions.

Computes the output-DOF displacement caused by thermal expansion under:
  (a) a uniform temperature rise ΔT across the whole structure, and
  (b) a lateral (x-direction) temperature gradient dT/dx (K/mm).

Physics model
-------------
For a 2D Euler-Bernoulli beam element the standard thermal equivalent
load (due to free axial elongation α·ΔT·L) is a pair of equal-and-
opposite axial forces in the element local frame:

    F_axial = E · A · α · ΔT_element            (N)

applied as a compression at node_a and tension at node_b (the classic
"fixed-end thermal load" converted to the free end-force convention used
by this solver).

In global Cartesian coordinates the nodal force components are:

    Fx = ±F_axial · cos(θ)
    Fy = ±F_axial · sin(θ)

where θ is the element axis angle and the signs follow the standard:
  node_a sees −F_axial (in local x), node_b sees +F_axial (in local x).

Note: bimetallic transverse-temperature curvature through the cross-section
is out of scope (the part is monolithic; curvature would require
a temperature gradient ACROSS the element height, not along it).

Gradient ΔT assignment
-----------------------
For the lateral gradient case, each element is assigned ΔT based on
its midpoint x-coordinate:

    ΔT_element = dt_grad_k_per_mm · (x_mid - x_ref)

where x_ref is the mean x-coordinate of all mount (ground) nodes in the
model (the thermal reference plane: the part of the structure clamped to
the instrument frame).

Material
--------
A single coefficient applies to the whole part. Mixed stock and materials
without a registry estimate require an explicit override.

API
---
    report = thermal_drift_report(comp, alpha_per_k=12e-6, dt_uniform_k=1.0,
                                  dt_grad_k_per_mm=0.01)

    # report.output_drift_uniform_mm_per_k  -- mm per K (scales linearly with dT)
    # report.output_drift_grad_mm           -- mm under the full gradient
    # report.parasitic_drift_uniform_mm_per_k  -- off-axis parasitic under uniform
    # report.parasitic_drift_grad_mm           -- off-axis parasitic under gradient
    # report.to_dict()                       -- JSON-round-trip dict

Solve path
----------
1.  lower_composition_to_model(comp) → LoweredModel (reuses the same lowering
    path as the precision / screen modules).
2.  Assemble the global K and dof_map via nonlinear_linear_solve._assemble.
3.  For each element compute the thermal equivalent nodal force in global
    coordinates; accumulate into an external load vector f_thermal.
4.  Apply Dirichlet BCs from lowered.fixed_dofs (same routine as solve_linear_frame).
5.  Solve K_bc @ u = f_thermal_bc with numpy.
6.  Read output-DOF displacement from u.

The input anchor is intentionally left FREE (no actuation during thermal
soak); only the mount (ground) nodes carry Dirichlet BCs.  This is the
"free thermal expansion with grounded mounts" scenario, physically correct
for a WLI head sitting at a fixed temperature after it has equilibrated.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from flexure_designer_gen3.builder.composition import Composition
from flexure_designer_gen3.builder.materials import MATERIALS, flexure_materials
from flexure_designer_gen3.builder.lowering import lower_composition_to_model
from flexure_designer_gen3.nonlinear_linear_solve import (
    _apply_dirichlet,
    _assemble,
)


# ---------------------------------------------------------------------------
# Result dataclass
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ThermalReport:
    """Result of a thermal drift analysis on a composition.

    Attributes
    ----------
    output_drift_uniform_mm_per_k
        Output DOF displacement (mm) per Kelvin under a UNIFORM ΔT of 1 K.
        Scales linearly: for ΔT=5 K, drift = 5 * this value.
        Sign convention: positive = output moves in the positive DOF direction
        (same as the actuator would for a standard output anchor).
    output_drift_grad_mm
        Output DOF displacement (mm) under the lateral gradient
        dt_grad_k_per_mm (applied across the full structure width).
        This is the ABSOLUTE value — the gradient magnitude and direction
        are defined by the input parameter.
    parasitic_drift_uniform_mm_per_k
        Off-axis (perpendicular to the output DOF) displacement of the
        output node (mm/K) under uniform ΔT.
    parasitic_drift_grad_mm
        Off-axis displacement of the output node (mm) under the lateral gradient.
    alpha_per_k
        Thermal expansion coefficient used (1/K).
    dt_uniform_k
        The uniform ΔT used to compute output_drift_uniform_mm_per_k.
        Because the relationship is linear, this is always the dt passed in,
        and the per-K value divides it back out.  Stored for traceability.
    dt_grad_k_per_mm
        Lateral temperature gradient used (K/mm).
    output_node
        Name of the output FE node.
    output_dof
        DOF index of the output direction (0=x, 1=y).
    n_elements
        Number of elements in the merged model (informational).
    x_ref_mm
        The x-reference plane (mean x of mount nodes; thermal neutral point
        for the gradient case).
    """

    output_drift_uniform_mm_per_k: float | None
    output_drift_grad_mm: float | None
    parasitic_drift_uniform_mm_per_k: float | None
    parasitic_drift_grad_mm: float | None
    alpha_per_k: float | None
    dt_uniform_k: float
    dt_grad_k_per_mm: float
    output_node: str
    output_dof: int
    n_elements: int
    x_ref_mm: float
    unavailable_reason: str | None = None

    def to_dict(self) -> dict:
        """Return a JSON-compatible dict of all fields."""
        return {
            "output_drift_uniform_mm_per_k": self.output_drift_uniform_mm_per_k,
            "output_drift_grad_mm": self.output_drift_grad_mm,
            "parasitic_drift_uniform_mm_per_k": self.parasitic_drift_uniform_mm_per_k,
            "parasitic_drift_grad_mm": self.parasitic_drift_grad_mm,
            "alpha_per_k": self.alpha_per_k,
            "dt_uniform_k": self.dt_uniform_k,
            "dt_grad_k_per_mm": self.dt_grad_k_per_mm,
            "output_node": self.output_node,
            "output_dof": self.output_dof,
            "n_elements": self.n_elements,
            "x_ref_mm": self.x_ref_mm,
            "unavailable_reason": self.unavailable_reason,
        }


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _mount_node_names(lo) -> frozenset[str]:
    """Return the set of node names that are pinned by mount (ground) anchors.

    A node is a 'mount node' if it appears in lo.fixed_dofs.  We collect the
    unique node names from that list — these are the ground-pinned terminals.
    """
    return frozenset(name for name, _dof in lo.fixed_dofs)


def _element_midpoint_x(model, elem) -> float:
    """Return the x-coordinate of element midpoint in world mm."""
    nodes_by_name = {n.name: n for n in model.nodes}
    a = nodes_by_name[elem.node_a]
    b = nodes_by_name[elem.node_b]
    return 0.5 * (a.x_mm + b.x_mm)


def _thermal_load_vector(
    model,
    dof_map: dict,
    alpha: float,
    dt_per_element: "np.ndarray",
) -> "np.ndarray":
    """Assemble the thermal equivalent nodal force vector.

    For each element i:
        F_thermal_i = E_i * A_i * alpha * dt[i]     (N, axial direction)

    The thermal force equivalent for a clamped-free bar is:
        node_a: force = -F_thermal (local x, i.e. pushes back)
        node_b: force = +F_thermal (local x, i.e. pulls forward)

    In global coordinates (element axis angle θ):
        at node_a: (+Fx, +Fy) = -F_thermal * (cos θ, sin θ)
        at node_b: (+Fx, +Fy) = +F_thermal * (cos θ, sin θ)

    This is the standard "equivalent nodal load" for uniform thermal strain,
    see e.g. Cook et al. §3.7 / Bathe §5.5.
    """
    n_dof = 3 * len(model.nodes)
    f = np.zeros(n_dof)

    nodes_by_name = {n.name: n for n in model.nodes}

    for k, elem in enumerate(model.elements):
        na = nodes_by_name[elem.node_a]
        nb = nodes_by_name[elem.node_b]
        dx = nb.x_mm - na.x_mm
        dy = nb.y_mm - na.y_mm
        L_geom = math.hypot(dx, dy)
        if L_geom < 1e-12:
            continue  # degenerate element — skip (harmless; K_local would fail too)

        cos_t = dx / L_geom
        sin_t = dy / L_geom

        # Thermal axial force magnitude (N)
        F_th = elem.E_mpa * elem.area_mm2 * alpha * dt_per_element[k]

        # Equivalent nodal loads in global frame
        ia, ja, _ka = dof_map[elem.node_a]
        ib, jb, _kb = dof_map[elem.node_b]

        f[ia] += -F_th * cos_t   # node_a, global x
        f[ja] += -F_th * sin_t   # node_a, global y
        f[ib] += +F_th * cos_t   # node_b, global x
        f[jb] += +F_th * sin_t   # node_b, global y

    return f


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


def thermal_drift_report(
    comp: Composition,
    *,
    alpha_per_k: float | None = None,
    dt_uniform_k: float = 1.0,
    dt_grad_k_per_mm: float = 0.01,
) -> ThermalReport:
    """Compute thermal drift of the composition's output DOF.

    Parameters
    ----------
    comp
        A Builder Composition (must have at least one mount anchor and one
        output anchor for the drift readout to be meaningful).
    alpha_per_k
        Optional override for the whole part. Defaults to the registry coefficient.
    dt_uniform_k
        Magnitude of the uniform temperature rise for case (a).  The metric
        output_drift_uniform_mm_per_k always normalises back to per-K, so this
        parameter only affects round-trip traceability, not the result.
    dt_grad_k_per_mm
        Lateral temperature gradient (K/mm) for case (b).  Applied as
        ΔT(x) = dt_grad_k_per_mm * (x_elem_mid - x_ref), where x_ref is the
        mean x-coordinate of the mount (ground) nodes.

    Returns
    -------
    ThermalReport

    Raises
    ------
    ValueError
        If the composition cannot be lowered (no modules, disconnected graph, etc.).
    """
    # -----------------------------------------------------------------------
    # Step 1: lower composition → LoweredModel (same path as precision / screen)
    # -----------------------------------------------------------------------
    lo = lower_composition_to_model(comp, allow_output_fallback=True)
    # A fallback to the input is useful for lowering but cannot measure output drift.
    snapped = dict(lo.anchor_nodes)
    has_output = any(a.role == "output" and a.id in snapped for a in comp.anchors)
    model = lo.model
    moment_springs = getattr(model, "pivot_moment_springs", ()) or ()

    # -----------------------------------------------------------------------
    # Step 2: assemble global stiffness and dof_map (reuses private helper)
    # -----------------------------------------------------------------------
    K, dof_map, _ = _assemble(model, moment_springs)

    # -----------------------------------------------------------------------
    # Step 3: compute x_ref = mean x of all mount (ground) nodes
    # -----------------------------------------------------------------------
    mount_names = _mount_node_names(lo)
    nodes_by_name = {n.name: n for n in model.nodes}

    if mount_names:
        x_ref = float(
            np.mean([nodes_by_name[nm].x_mm for nm in mount_names if nm in nodes_by_name])
        )
    else:
        # Fallback: use the model centroid (unusual; every composition should have mounts)
        x_ref = float(np.mean([n.x_mm for n in model.nodes]))

    # -----------------------------------------------------------------------
    # Step 4: build per-element ΔT arrays
    # -----------------------------------------------------------------------
    n_elem = len(model.elements)
    out_node, out_dof_idx = lo.output_dof
    if not has_output:
        out_node = ""
    if alpha_per_k is None:
        names = list(flexure_materials(comp))
        if len(names) == 1 and names[0] in MATERIALS:
            alpha_per_k = MATERIALS[names[0]].alpha_per_k

    def unavailable(reason: str) -> ThermalReport:
        return ThermalReport(None, None, None, None, alpha_per_k, dt_uniform_k,
                             dt_grad_k_per_mm, out_node, out_dof_idx, n_elem, x_ref, reason)

    if not out_node or out_node not in dof_map:
        return unavailable("No resolved output node")
    if alpha_per_k is None:
        return unavailable("Supply alpha_per_k for mixed stock or missing expansion data")
    if not all(map(math.isfinite, (alpha_per_k, dt_uniform_k, dt_grad_k_per_mm))):
        raise ValueError("Thermal inputs must be finite")
    dt_uniform = np.full(n_elem, dt_uniform_k or 1.0)

    x_mids = np.array([_element_midpoint_x(model, e) for e in model.elements])
    dt_grad = dt_grad_k_per_mm * (x_mids - x_ref)

    # -----------------------------------------------------------------------
    # Step 5: assemble thermal load vectors
    # -----------------------------------------------------------------------
    f_uniform = _thermal_load_vector(model, dof_map, alpha_per_k, dt_uniform)
    f_grad = _thermal_load_vector(model, dof_map, alpha_per_k, dt_grad)

    # -----------------------------------------------------------------------
    # Step 6: apply Dirichlet BCs (mount nodes pinned; input node left FREE)
    # -----------------------------------------------------------------------
    K_bc_u, f_bc_u, _ = _apply_dirichlet(K, f_uniform, lo.fixed_dofs, dof_map)
    K_bc_g, f_bc_g, _ = _apply_dirichlet(K.copy(), f_grad, lo.fixed_dofs, dof_map)

    # -----------------------------------------------------------------------
    # Step 7: solve
    # -----------------------------------------------------------------------
    try:
        # Scale the diagonal before testing conditioning to reduce unit dependence.
        scale = np.sqrt(np.abs(np.diag(K_bc_u)))
        if np.any(scale == 0) or np.linalg.cond(K_bc_u / np.outer(scale, scale)) > 1e12:
            return unavailable("Ill-conditioned thermal stiffness matrix")
        u_uniform = np.linalg.solve(K_bc_u, f_bc_u)
    except np.linalg.LinAlgError as exc:
        raise ValueError(
            f"thermal_drift_report: singular stiffness matrix under uniform ΔT; "
            f"check that the composition has enough mount anchors to ground all "
            f"rigid-body modes.  numpy: {exc}"
        ) from exc

    try:
        u_grad = np.linalg.solve(K_bc_g, f_bc_g)
    except np.linalg.LinAlgError as exc:
        raise ValueError(
            f"thermal_drift_report: singular stiffness matrix under gradient ΔT; "
            f"numpy: {exc}"
        ) from exc

    # -----------------------------------------------------------------------
    # Step 8: read output DOF displacement
    # -----------------------------------------------------------------------
    oi = dof_map[out_node]
    parasitic_dof_idx = 1 - out_dof_idx if out_dof_idx in (0, 1) else 0
    drift_per_k = float(u_uniform[oi[out_dof_idx]]) / (dt_uniform_k or 1.0)
    drift_g = float(u_grad[oi[out_dof_idx]])
    par_per_k = float(u_uniform[oi[parasitic_dof_idx]]) / (dt_uniform_k or 1.0)
    par_g = float(u_grad[oi[parasitic_dof_idx]])

    return ThermalReport(
        output_drift_uniform_mm_per_k=drift_per_k,
        output_drift_grad_mm=drift_g,
        parasitic_drift_uniform_mm_per_k=par_per_k,
        parasitic_drift_grad_mm=par_g,
        alpha_per_k=alpha_per_k,
        dt_uniform_k=dt_uniform_k,
        dt_grad_k_per_mm=dt_grad_k_per_mm,
        output_node=out_node or "",
        output_dof=out_dof_idx,
        n_elements=n_elem,
        x_ref_mm=x_ref,
    )
