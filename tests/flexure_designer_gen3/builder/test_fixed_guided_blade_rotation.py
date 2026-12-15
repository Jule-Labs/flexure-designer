import math
from flexure_designer_gen3.builder.modules import fixed_guided_blade as fgb


def test_blade_fragment_rotation_places_guided_end():
    frag = fgb._analysis({"length_mm": 30.0, "n_seg": 5},
                         world_x_mm=0.0, world_y_mm=0.0, rotation_deg=90.0,
                         instance_id="B1")
    terms = {t.port_id: t for t in frag.port_terminals}
    assert abs(terms["guided_end"].world_x_mm - 0.0) < 1e-9
    assert abs(terms["guided_end"].world_y_mm - 30.0) < 1e-9
    end_node = [n for n in frag.nodes if n.name == terms["guided_end"].node_name][0]
    assert abs(end_node.x_mm - 0.0) < 1e-9 and abs(end_node.y_mm - 30.0) < 1e-9


def test_blade_fragment_rotation_zero_unchanged():
    frag = fgb._analysis({"length_mm": 30.0, "n_seg": 5},
                         world_x_mm=0.0, world_y_mm=0.0, instance_id="B1")
    terms = {t.port_id: t for t in frag.port_terminals}
    assert math.isclose(terms["guided_end"].world_x_mm, 30.0)
    assert math.isclose(terms["guided_end"].world_y_mm, 0.0)
