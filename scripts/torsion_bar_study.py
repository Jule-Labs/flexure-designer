"""Cross-check rectangular torsion constants and print a two-bar hinge example (#30)."""

import json

import numpy as np
from scipy.fft import dstn, idstn

from flexure_designer_gen3.builder.out_of_plane import (
    rectangular_torsion_constant,
    torsion_bar_hinge,
)


def prandtl(width, depth, intervals):
    """Solve -Laplacian(phi) = 2 with zero edges on an isotropic grid.

    The short edge has 'intervals' cells. The sine transform diagonalizes
    the five-point difference stencil on the interior nodes.
    """
    h = min(width, depth) / intervals
    nx, ny = round(width / h), round(depth / h)
    if not (np.isclose(nx * h, width) and np.isclose(ny * h, depth)):
        raise ValueError("Both dimensions must span whole cells")

    def eigenvalues(n):
        return (2 * np.sin(np.pi * np.arange(1, n) / (2 * n)) / h) ** 2

    diagonal = eigenvalues(nx)[:, None] + eigenvalues(ny)[None, :]
    rhs = np.full((nx - 1, ny - 1), 2.0)
    phi = idstn(dstn(rhs, type=1) / diagonal, type=1)
    return 2 * h**2 * phi.sum()


def main():
    print("| Section (mm) | Series J (mm⁴) | 64 | 128 | 256 |")
    print("|---|---:|---:|---:|---:|")
    for width, depth in [(1, 1), (2, 1), (3, 1), (3, 0.6), (10, 1)]:
        ref = rectangular_torsion_constant(width, depth)
        errors = [prandtl(width, depth, n) / ref - 1 for n in (64, 128, 256)]
        cells = " | ".join(f"{e:+.5%}" for e in errors)
        print(f"| {width} × {depth} | {ref:.9f} | {cells} |")
        if abs(errors[-1]) > 0.0001:
            raise SystemExit("Finest mesh disagrees by more than 0.01%")

    hinge = torsion_bar_hinge(
        length_mm=30, width_mm=0.6, depth_mm=3, shear_modulus_mpa=26_000, torque_nmm=1
    )
    print(json.dumps(hinge, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
