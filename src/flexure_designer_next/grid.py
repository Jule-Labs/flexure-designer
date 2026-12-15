"""Regular Q4 grid with node/element indexing.

Layout: nelx columns × nely rows of square Q4 elements. Nodes indexed
row-major (x fastest), so node (i, j) at position (i*dx, j*dy) has linear
index j*(nelx+1) + i. Elements indexed similarly with element (ei, ej)
spanning x ∈ [ei*dx, (ei+1)*dx] × y ∈ [ej*dy, (ej+1)*dy].

DOF layout per node: (ux, uy) consecutive. Node n has DOFs (2n, 2n+1).

Element node ordering: counter-clockwise from bottom-left:
  3---2
  |   |
  0---1
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from flexure_designer_next.problem import Region


@dataclass(frozen=True)
class Grid2D:
    domain_width_mm: float
    domain_height_mm: float
    cell_size_mm: float

    def __post_init__(self) -> None:
        if not _divides(self.domain_width_mm, self.cell_size_mm):
            raise ValueError(
                f"cell_size_mm={self.cell_size_mm} must divide domain_width_mm={self.domain_width_mm}"
            )
        if not _divides(self.domain_height_mm, self.cell_size_mm):
            raise ValueError(
                f"cell_size_mm={self.cell_size_mm} must divide domain_height_mm={self.domain_height_mm}"
            )

    @property
    def nelx(self) -> int:
        return int(round(self.domain_width_mm / self.cell_size_mm))

    @property
    def nely(self) -> int:
        return int(round(self.domain_height_mm / self.cell_size_mm))

    @property
    def n_elements(self) -> int:
        return self.nelx * self.nely

    @property
    def n_nodes(self) -> int:
        return (self.nelx + 1) * (self.nely + 1)

    @property
    def n_dofs(self) -> int:
        return 2 * self.n_nodes

    def node_index(self, i: int, j: int) -> int:
        return j * (self.nelx + 1) + i

    def element_nodes(self, ei: int, ej: int) -> tuple[int, int, int, int]:
        n0 = self.node_index(ei, ej)
        n1 = self.node_index(ei + 1, ej)
        n2 = self.node_index(ei + 1, ej + 1)
        n3 = self.node_index(ei, ej + 1)
        return (n0, n1, n2, n3)

    def element_dofs(self, ei: int, ej: int) -> tuple[int, ...]:
        nodes = self.element_nodes(ei, ej)
        return tuple(d for n in nodes for d in (2 * n, 2 * n + 1))

    def region_to_element_mask(self, region: Region) -> np.ndarray:
        """Return (nely, nelx) bool mask: element center inside region (inclusive)."""
        dx = self.cell_size_mm
        ex_centers = (np.arange(self.nelx) + 0.5) * dx
        ey_centers = (np.arange(self.nely) + 0.5) * dx
        x_in = (ex_centers >= region.x_min_mm) & (ex_centers <= region.x_max_mm)
        y_in = (ey_centers >= region.y_min_mm) & (ey_centers <= region.y_max_mm)
        return y_in[:, None] & x_in[None, :]

    def region_to_node_mask(self, region: Region) -> np.ndarray:
        """Return (nely+1, nelx+1) bool mask: node position inside region (inclusive)."""
        dx = self.cell_size_mm
        nx_pos = np.arange(self.nelx + 1) * dx
        ny_pos = np.arange(self.nely + 1) * dx
        x_in = (nx_pos >= region.x_min_mm) & (nx_pos <= region.x_max_mm)
        y_in = (ny_pos >= region.y_min_mm) & (ny_pos <= region.y_max_mm)
        return y_in[:, None] & x_in[None, :]


def _divides(numerator: float, denominator: float, tol: float = 1e-9) -> bool:
    q = numerator / denominator
    return abs(q - round(q)) < tol
