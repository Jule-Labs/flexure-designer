"""Cross-check radial spring compliance against assembled 3D beam stiffness."""

import math

import numpy as np
import pytest

from flexure_designer_gen3.builder.design_bench.oop_payload import assemble_k
from flexure_designer_gen3.builder.radial_spring import radial_response
from flexure_designer_gen3.nonlinear import (
    CorotationalBeamElement,
    NonlinearModel,
    NonlinearNode,
)


@pytest.mark.parametrize("legs", [3, 4, 7])
@pytest.mark.parametrize("length,radius,width,depth", [(30, 10, 1, 3), (40, 6, 3, 0.6)])
def test_radial_response_matches_assembled_frame(legs, length, radius, width, depth):
    E, nu = 70000.0, 0.33
    force, x_load, y_load = 1.0, 3.0, -2.0
    nodes = []
    elements = []
    for i in range(legs):
        angle = 2 * math.pi * i / legs
        c, s = math.cos(angle), math.sin(angle)
        inner = NonlinearNode(f"hub_{i}", radius * c, radius * s, "carrier", False)
        outer = NonlinearNode(
            f"mount_{i}", (radius + length) * c, (radius + length) * s, "mount", True
        )
        nodes.extend((inner, outer))
        elements.append(
            CorotationalBeamElement(
                name=f"beam_{i}",
                node_a=outer.name,
                node_b=inner.name,
                E_mpa=E,
                area_mm2=width * depth,
                inertia_mm4=depth * width**3 / 12,
                length_mm=length,
                family="blade",
                blade_count=1,
            )
        )
    model = NonlinearModel(
        nodes=tuple(nodes),
        elements=tuple(elements),
        input_port="hub_0",
        output_port="hub_0",
        motion_transforms=(),
        witness_motion_transforms=(),
        mode="parametric",
        model_warnings=(),
    )
    K, dof_map = assemble_k(model, nu)

    # Map the rigid hub's three free DOFs into nodal displacements.
    # Outer mounts and in-plane DOFs have zero displacement.
    tie = np.zeros((K.shape[0], 3))
    for node in model.nodes:
        if node.fixed:
            continue
        base = dof_map[node.name]
        tie[base + 2] = [1, node.y_mm, -node.x_mm]
        tie[base + 3] = [0, 1, 0]
        tie[base + 4] = [0, 0, 1]
    load = force * np.array([1, y_load, -x_load])
    center_z, rx, ry = np.linalg.solve(tie.T @ K @ tie, load)
    load_z = center_z + rx * y_load - ry * x_load

    params = {
        "legs": legs,
        "length_mm": length,
        "hub_radius_mm": radius,
        "width_mm": width,
        "depth_mm": depth,
        "E_mpa": E,
        "nu": nu,
        "force_n": force,
        "x_mm": x_load,
        "y_mm": y_load,
    }
    response = radial_response(**params)
    assert response["center_z_mm"] == pytest.approx(center_z, rel=1e-8)
    assert response["rx_rad"] == pytest.approx(rx, rel=1e-8)
    assert response["ry_rad"] == pytest.approx(ry, rel=1e-8)
    assert response["load_z_mm"] == pytest.approx(load_z, rel=1e-8)

    reactions = K @ (tie @ np.array([center_z, rx, ry]))
    for i in range(legs):
        clamp = radial_response(**params, clamp_index=i)["clamp_reaction"]
        start = dof_map[f"mount_{i}"] + 2
        actual = [clamp["fz_n"], clamp["mx_nmm"], clamp["my_nmm"]]
        assert actual == pytest.approx(reactions[start : start + 3], rel=1e-8, abs=1e-12)
