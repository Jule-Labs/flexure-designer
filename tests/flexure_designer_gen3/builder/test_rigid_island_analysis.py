import math
from flexure_designer_gen3.builder.registry import resolve_model


def test_rigid_island_fragment_hub_star():
    analysis = resolve_model("rigid_island.analysis")
    frag = analysis({"width_mm": 30.0, "height_mm": 20.0},
                    world_x_mm=50.0, world_y_mm=50.0, rotation_deg=0.0,
                    instance_id="I1")
    assert len(frag.nodes) == 5      # hub + 4 ports
    assert len(frag.elements) == 4   # 4 rigid spokes
    assert all(e.family == "rigid_stub" for e in frag.elements)
    terms = {t.port_id: t for t in frag.port_terminals}
    assert set(terms) == {"port_n", "port_e", "port_s", "port_w"}
    assert math.isclose(terms["port_n"].world_x_mm, 50.0) and math.isclose(terms["port_n"].world_y_mm, 60.0)
    assert math.isclose(terms["port_e"].world_x_mm, 65.0) and math.isclose(terms["port_e"].world_y_mm, 50.0)
    assert math.isclose(terms["port_s"].world_x_mm, 50.0) and math.isclose(terms["port_s"].world_y_mm, 40.0)
    assert math.isclose(terms["port_w"].world_x_mm, 35.0) and math.isclose(terms["port_w"].world_y_mm, 50.0)
