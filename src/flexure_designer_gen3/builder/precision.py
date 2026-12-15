"""Precision report for a composed reducer/flexure (Phase A — the precision yardstick).

At the nanometer scale the mechanics are linear, so we read the precision-relevant
quantities directly from the robust linear solver (`solve_linear_frame`), scale-free:

  - reduction_ratio = |input on-axis / output on-axis|   (>1 = reduction, <1 = amplification)
  - parasitic_frac  = |output off-axis / output on-axis|  (sideways error as a fraction of motion)
  - tilt_rad_per_mm = |output rotation / output on-axis|  (angular error per mm of output travel)

These three numbers decide whether a reducer is actually *precise* — the ratio is
trivial geometry; parasitic and tilt are the real design problem (a bare reduction
lever has parasitic ~100%). All are independent of load magnitude (linear), so one
unit-load solve characterizes the design.
"""
from __future__ import annotations

from dataclasses import dataclass

from flexure_designer_gen3.builder.composition import Composition
from flexure_designer_gen3.builder.lowering import lower_composition_to_model
from flexure_designer_gen3.nonlinear_linear_solve import solve_linear_frame


@dataclass(frozen=True)
class PrecisionReport:
    ok: bool
    reduction_ratio: float | None      # |input_on_axis / output_on_axis|; >1 = reduction
    parasitic_frac: float | None       # |output_off_axis / output_on_axis|
    tilt_rad_per_mm: float | None       # |output_rotation / output_on_axis|
    input_node: str = ""
    output_node: str = ""
    note: str = ""


def precision_report(comp: Composition) -> PrecisionReport:
    """Linear-regime precision metrics for a composed flexure. See module docstring."""
    lo = lower_composition_to_model(comp)
    in_node, in_dof = lo.input_dof
    out_node, out_dof = lo.output_dof
    if not in_node or not out_node:
        return PrecisionReport(False, None, None, None, in_node, out_node,
                               "composition has no input and/or output anchor")
    if out_dof not in (0, 1) or in_dof not in (0, 1):
        return PrecisionReport(False, None, None, None, in_node, out_node,
                               "input/output DOF must be a translation axis (x or y)")

    res = solve_linear_frame(
        lo.model, loads=lo.base_loads, fixed_dofs=lo.fixed_dofs,
        moment_springs=getattr(lo.model, "pivot_moment_springs", ()),
    )
    u = res.displacements_mm
    dm = res.dof_map
    oi = dm[out_node]      # (ux_idx, uy_idx, theta_idx) for the output node
    ii = dm[in_node]

    out_on = u[oi[out_dof]]
    out_off = u[oi[1 - out_dof]]   # the other translation axis (0<->1)
    out_theta = u[oi[2]]
    in_on = u[ii[in_dof]]

    if abs(out_on) < 1e-18:
        return PrecisionReport(False, None, None, None, in_node, out_node,
                               "output does not move under unit input load")

    return PrecisionReport(
        ok=True,
        reduction_ratio=abs(in_on / out_on),
        parasitic_frac=abs(out_off / out_on),
        tilt_rad_per_mm=abs(out_theta / out_on),
        input_node=in_node,
        output_node=out_node,
    )
