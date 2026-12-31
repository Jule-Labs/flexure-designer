"""Realized-plate FEA readouts: gmsh (desktop) vs the browser mesher.

The cases are the ones pinned in tests/flexure_designer_gen3/builder/test_realized_mesh.py.
Run on a desktop install from the repository root:
    uv run python web/compare/realized.py
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

import numpy as np
from shapely.geometry import box

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "py"))

from flexure_web import mesher  # noqa: E402

from flexure_designer.analysis import PlaneStressMaterial  # noqa: E402
from flexure_designer_gen3.builder import realized_fea as rf  # noqa: E402
from flexure_designer_gen3.builder import realized_mesh as rm  # noqa: E402
from flexure_designer_gen3.builder.recipes import build_lever  # noqa: E402


def cantilever(order):
    """Tip compliance / Timoshenko, 0.4 x 4 mm cantilever, 2 elements across (as the test)."""
    t, length = 0.4, 4.0
    spec = rm.FlexureMeshSpec(elements_across=2.0, element_order=order, bulk_size_mm=t,
                              min_size_mm=t / 64)
    pts, conn = rm.graded_mesh(box(0.0, 0.0, length, t), spec)
    mat = PlaneStressMaterial(200.0, 0.3, 3.0)
    K = rm.assemble_stiffness(pts, conn, mat.D, mat.thickness)
    fixed = np.nonzero(pts[:, 0] < 1e-9)[0]
    loaded = np.nonzero(pts[:, 0] > length - 1e-9)[0]
    w = np.zeros(len(pts))
    w[loaded] = 1.0 / len(loaded)
    u = rm._Factor(K, fixed).solve(w, (0.0, 1.0))
    inertia = 3.0 * t**3 / 12.0
    exact = length**3 / (3 * 200e3 * inertia) + length / ((5 / 6) * (200e3 / 2.6) * 3.0 * t)
    return float(u[2 * loaded + 1].mean()) / exact


def lever_ratio(n):
    comp = build_lever({"input_arm_mm": 10.0, "output_arm_mm": 1.0, "hinge_len_mm": 4.0,
                        "hinge_t_mm": 0.8})
    v = rf.verify_realized(comp, "wire_edm", flexure_mesh=rm.FlexureMeshSpec(elements_across=n))
    return v.realized_ratio_in_over_out_signed


def compound_stiffness(n):
    from flexure_designer_gen3.builder.compound import COMPOUND_PARALLELOGRAM_PARAMS as CP
    from flexure_designer_gen3.builder.compound import build_compound

    v = rf.verify_realized(build_compound(CP, "y"), "wire_edm",
                           flexure_mesh=rm.FlexureMeshSpec(elements_across=n))
    return v.realized_readout_detail["input_stiffness_n_per_mm"]


def reducer_ratio(n):
    from flexure_designer_gen3.builder.compact_reducer import DEFAULT_PARAMS, build_compact_reducer

    v = rf.verify_realized(build_compact_reducer(dict(DEFAULT_PARAMS)), "wire_edm",
                           flexure_mesh=rm.FlexureMeshSpec(elements_across=n))
    return v.realized_ratio_in_over_out_signed


def guide_ratio():
    from flexure_designer_gen3.builder.examples import get_example

    v = rf.verify_realized(get_example("parallel_guide"), "wire_edm", flexure_mesh=True,
                           target_ratio=1.0)
    return v.realized_signed_ratio_input_over_output


def legacy_lever_ratio():
    """Legacy CST path: ``analysis._mesh_polygon_with_gmsh`` at 0.6 mm."""
    comp = build_lever({"input_arm_mm": 10.0, "output_arm_mm": 1.0, "hinge_len_mm": 4.0,
                        "hinge_t_mm": 0.8})
    v = rf.verify_realized(comp, "wire_edm", mesh_size=0.6, flexure_mesh=False)
    return v.realized_ratio_in_over_out_signed


CASES = [
    ("Cantilever T6, tip compliance / Timoshenko", lambda: cantilever(2)),
    ("Cantilever CST, tip compliance / Timoshenko", lambda: cantilever(1)),
    ("Lever 10:1 signed ratio, 2 across", lambda: lever_ratio(2)),
    ("Lever 10:1 signed ratio, 8 across (default)", lambda: lever_ratio(8)),
    ("Lever 10:1 signed ratio, legacy CST 0.6 mm", legacy_lever_ratio),
    ("Compound parallelogram k_in (N/mm), 2 across", lambda: compound_stiffness(2)),
    ("Compound parallelogram k_in (N/mm), 4 across", lambda: compound_stiffness(4)),
    ("Compact reducer signed ratio, 4 across", lambda: reducer_ratio(4)),
    ("Compact reducer signed ratio, 8 across", lambda: reducer_ratio(8)),
    ("Parallel guide signed ratio, default", guide_ratio),
]


def main() -> None:
    graded, uniform = rm._graded_mesh_once, rf._mesh_polygon_with_gmsh
    print("| Case | gmsh | browser | difference | gmsh s | browser s |")
    print("|---|---:|---:|---:|---:|---:|")
    for label, fn in CASES:
        values, seconds = [], []
        for use_web in (False, True):
            rm._graded_mesh_once = mesher.graded_mesh_once if use_web else graded
            rf._mesh_polygon_with_gmsh = mesher.mesh_polygon if use_web else uniform
            t0 = time.perf_counter()
            try:
                values.append(fn())
            finally:
                rm._graded_mesh_once, rf._mesh_polygon_with_gmsh = graded, uniform
            seconds.append(time.perf_counter() - t0)
        g, w = values
        diff = f"{100 * (w / g - 1):+.2f} %" if g and w else "n/a"
        print(f"| {label} | {g:.5g} | {w:.5g} | {diff} | {seconds[0]:.1f} | {seconds[1]:.1f} |",
              flush=True)


if __name__ == "__main__":
    main()
