"""Circular notch, stepped beam model: convergence and plate-FEA comparison tables (issue #23).

    uv run python scripts/circular_notch_study.py

Prints the two tables of docs/experiments/2026-12-19-circular-notch.md. Takes about 15 s.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from flexure_formulas import evaluate, formulas  # noqa: E402

from flexure_designer_gen3.builder.notch_plate_check import (  # noqa: E402
    beam_specimen_profile,
    circular_notch_plate_compliance,
)
from flexure_designer_gen3.builder.variable_section import (  # noqa: E402
    CircularNotchProfile,
    stepped_compliance,
    stepped_segments,
)

E, NU, DEPTH = 200_000.0, 0.3, 3.0
RATIOS = (0.25, 0.5, 1.0, 2.0, 3.0, 5.0, 7.0, 10.0, 15.0, 20.0)
COUNTS = (4, 8, 16, 32, 64)
TOL = 0.05


def lobontiu(r, t):
    entry = formulas()["circular_notch_rotation_compliance"]
    return evaluate(entry, {"E": E * 1e6, "w": DEPTH * 1e-3, "t": t * 1e-3, "r": r * 1e-3}) * 1e-3


def convergence_table():
    print(
        "Stepped beam vs Lobontiu Eq. (A3.1): relative error of the rotational compliance, t = 1 mm"
    )
    print("| r/t | " + " | ".join(f"n = {n}" for n in COUNTS) + " |")
    print("|---:|" + "---:|" * len(COUNTS))
    for rt in RATIOS:
        p = CircularNotchProfile(rt, 1.0)
        ref = lobontiu(rt, 1.0)
        cells = [
            stepped_compliance(stepped_segments(p, n), E_mpa=E, depth_mm=DEPTH)[2, 2] / ref - 1
            for n in COUNTS
        ]
        print(f"| {rt:g} | " + " | ".join(f"{100 * c:+.2f} %" for c in cells) + " |")


def plate_table():
    print()
    print(
        "Stepped beam (16 segments) vs plate FEA (T6, 4 / 8 / 16 elements across the neck), t = 1 mm,"
    )
    print(
        "blocks of length T = t + 2r. Error = beam / plate - 1 at 8 across; spread = max change 4 -> 16."
    )
    print("| r/t | moment | force | plate spread | nodes (8 across) | within 5 % |")
    print("|---:|---:|---:|---:|---:|:---:|")
    for rt in RATIOS:
        r, t = rt, 1.0
        block = t + 2 * r
        C = stepped_compliance(
            stepped_segments(beam_specimen_profile(r, t, block), 16), E_mpa=E, depth_mm=DEPTH
        )
        plates = {
            na: circular_notch_plate_compliance(
                r, t, block_mm=block, E_mpa=E, poisson=NU, depth_mm=DEPTH, elements_across=na
            )
            for na in (4.0, 8.0, 16.0)
        }
        p8, p16 = plates[8.0], plates[16.0]
        spread = max(abs(p.moment_compliance / p16.moment_compliance - 1) for p in plates.values())
        spread = max(
            spread, *(abs(p.force_compliance / p16.force_compliance - 1) for p in plates.values())
        )
        em = C[2, 2] / p8.moment_compliance - 1
        ef = C[1, 1] / p8.force_compliance - 1
        ok = "yes" if max(abs(em), abs(ef)) < TOL else "no"
        print(
            f"| {rt:g} | {100 * em:+.1f} % | {100 * ef:+.1f} % | {100 * spread:.2f} % | {p8.n_nodes} | {ok} |"
        )


if __name__ == "__main__":
    convergence_table()
    plate_table()
