"""Keystone double-blade compliance: gmsh vs the browser mesher vs the beam formula.

Run on a desktop install (gmsh present) from the repository root:
    uv run python web/compare/keystone.py
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "py"))

from flexure_web import mesher  # noqa: E402

from flexure_designer import analysis  # noqa: E402
from flexure_designer.analysis import (  # noqa: E402
    PlaneStressMaterial,
    parallel_double_blade_polygon,
    solve_plane_stress_compliance,
)

L, W, SPACING, DEPTH, ANCHOR, PLATFORM = 40.0, 1.0, 30.0, 5.0, 8.0, 8.0
E_GPA, NU = 2.0, 0.41


def solve(mesh_fn, size):
    analysis_mesh = analysis._mesh_polygon_with_gmsh
    analysis._mesh_polygon_with_gmsh = mesh_fn
    try:
        polygon = parallel_double_blade_polygon(
            L=L, w=W, blade_spacing=SPACING, anchor_height=ANCHOR, platform_height=PLATFORM
        )
        points, tris = mesh_fn(polygon, size)
        t0 = time.perf_counter()
        c = solve_plane_stress_compliance(
            polygon=polygon,
            material=PlaneStressMaterial(young_modulus_gpa=E_GPA, poisson_ratio=NU,
                                         thickness=DEPTH),
            anchor_y_max=ANCHOR, load_y_min=ANCHOR + L, load_direction=(1.0, 0.0),
            load_total_n=1.0, target_mesh_size=size,
        )
        return c, len(points), len(tris), time.perf_counter() - t0
    finally:
        analysis._mesh_polygon_with_gmsh = analysis_mesh


def main() -> None:
    exact = L**3 / (24.0 * E_GPA * 1000.0 * DEPTH * W**3 / 12.0)
    print(f"beam formula C_x = {exact:.6e} mm/N")
    print("size  mesher  nodes  tris  C_x (mm/N)  vs gmsh  vs formula  s")
    for size in (0.5, 0.3, 0.25):
        ref = None
        for name, fn in (("gmsh", analysis._mesh_polygon_with_gmsh),
                         ("web", mesher.mesh_polygon)):
            c, n, m, dt = solve(fn, size)
            ref = ref or c
            print(f"{size:<5} {name:<6} {n:6d} {m:6d} {c:.5e} {100 * (c / ref - 1):+7.2f}% "
                  f"{100 * (c / exact - 1):+8.2f}% {dt:5.1f}")


if __name__ == "__main__":
    main()
