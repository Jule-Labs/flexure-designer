import numpy as np
import pytest

from flexure_designer_next.grid import Grid2D
from flexure_designer_next.problem import Region


def test_grid_shapes():
    g = Grid2D(domain_width_mm=80.0, domain_height_mm=40.0, cell_size_mm=2.0)
    assert g.nelx == 40
    assert g.nely == 20
    assert g.n_elements == 800
    assert g.n_nodes == 41 * 21
    assert g.n_dofs == 2 * 41 * 21


def test_grid_node_index_is_row_major_x_fastest():
    g = Grid2D(80.0, 40.0, 2.0)
    # node at (i, j) has linear index j * (nelx+1) + i
    assert g.node_index(0, 0) == 0
    assert g.node_index(g.nelx, 0) == g.nelx
    assert g.node_index(0, 1) == g.nelx + 1


def test_element_to_node_indices_returns_4_ccw():
    g = Grid2D(4.0, 4.0, 1.0)  # 4x4 grid, 16 elements, 25 nodes
    # element (0, 0): bottom-left corner, nodes ccw from bottom-left
    nodes = g.element_nodes(0, 0)
    assert nodes == (0, 1, 6, 5)  # (i,j), (i+1,j), (i+1,j+1), (i,j+1)


def test_element_dof_indices_8_per_element():
    g = Grid2D(4.0, 4.0, 1.0)
    dofs = g.element_dofs(0, 0)
    assert len(dofs) == 8
    # node 0 -> dofs (0, 1); node 1 -> dofs (2, 3); etc.
    assert dofs == (0, 1, 2, 3, 12, 13, 10, 11)


def test_region_to_element_mask_covers_inclusive_bounds():
    g = Grid2D(8.0, 8.0, 1.0)
    region = Region(x_min_mm=0.0, y_min_mm=0.0, x_max_mm=4.0, y_max_mm=2.0)
    mask = g.region_to_element_mask(region)
    assert mask.shape == (g.nely, g.nelx)
    # elements with center in [0,4] x [0,2] should be True; centers are at 0.5, 1.5, 2.5, 3.5
    assert mask[:2, :4].all()
    assert not mask[2:, :].any()
    assert not mask[:, 4:].any()


def test_region_to_node_mask_covers_inclusive_bounds():
    g = Grid2D(4.0, 4.0, 1.0)  # 5x5 nodes
    region = Region(0.0, 0.0, 2.0, 0.0)  # bottom edge, 3 nodes wide
    nmask = g.region_to_node_mask(region)
    assert nmask.shape == (5, 5)  # (nely+1, nelx+1)
    assert nmask[0, 0] and nmask[0, 1] and nmask[0, 2]
    assert not nmask[1, 0] and not nmask[0, 3]


def test_grid_rejects_non_integer_cells():
    with pytest.raises(ValueError, match="must divide"):
        Grid2D(80.0, 40.0, 3.0)
