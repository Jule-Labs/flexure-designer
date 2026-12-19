"""Reproducible bistability check for plywood-bistable-switch-3mm.flexure.json.

Run from the repository root:

    uv run python examples/plywood-bistable-switch-3mm.check.py

The blades use Al6061T6 as a stand-in for 3 mm birch plywood (the designer has no wood, #45).
Positions and strain do not depend on the modulus; forces scale with it, and the aluminium
strength limits say nothing about plywood. See examples/plywood-stand-in-note.md.

What this checks, and what each result means:

1. verify_bistable drives the input (the shuttle centre) DOWN, along -y, towards the mount line.
   That is the snap direction. With the default 240 arc steps it finds the snap but stops
   before the force comes back to zero.
2. With max_arc_steps=600 the same trace reaches a second zero-load crossing near 7.15 mm.
   A zero-load crossing is a point where the traced drive force is zero. It is not by itself a
   stable rest position: stability needs the refined unloaded equilibrium to have a positive
   free tangent. For this design it has one, so the verifier reports "stable". That holds for
   the in-plane beam model, without yielding, friction, creep or out-of-plane motion. Test a
   cut part before you rely on the second position.
3. The ordinary Freeform audit (audit_composition) drives the input the other way, +y, away
   from the snap. The blades stretch instead of snapping, the stress exceeds the stand-in limit
   and the audit reports audit-failed. That failure is expected and says nothing about the snap.

The script exits with status 1 if a result changes, so the file can serve as a regression
benchmark: if a result changes, update the README entry and this script together.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import flexure_designer_gen3.builder  # noqa: F401  (registers the modules)
from flexure_designer_gen3.builder.audit import audit_composition
from flexure_designer_gen3.builder.bistable_toggle import verify_bistable
from flexure_designer_gen3.builder.composition import composition_from_dict

PROJECT = Path(__file__).with_name("plywood-bistable-switch-3mm.flexure.json")
SECOND_CROSSING_MM = 7.15
CROSSING_TOL_MM = 0.1


def main() -> int:
    project = json.loads(PROJECT.read_text())
    comp = composition_from_dict(project["designs"][0]["data"]["composition"])
    failures: list[str] = []

    def expect(ok: bool, message: str) -> None:
        print(("ok    " if ok else "FAIL  ") + message)
        if not ok:
            failures.append(message)

    print("1. Downward (-y) drive, default 240 arc steps")
    short = verify_bistable(comp)
    expect(short.converged and short.has_snap_through,
           f"snap found, peak force {short.snap_through_force_n:.1f} N with the stand-in")
    expect(short.second_stable_u_mm is None,
           "trace ends before the second zero-load crossing (second_stable_u_mm is None)")

    print("2. Downward (-y) drive, max_arc_steps=600")
    full = verify_bistable(comp, max_arc_steps=600)
    expect(full.converged and full.has_snap_through,
           f"snap found, peak force {full.snap_through_force_n:.1f} N, "
           f"{full.n_negative_stiffness_steps} negative-stiffness steps")
    crossing = full.second_stable_u_mm
    expect(crossing is not None and crossing < 0
           and abs(abs(crossing) - SECOND_CROSSING_MM) <= CROSSING_TOL_MM,
           f"second zero-load crossing at u_y = {crossing if crossing is None else round(crossing, 2)} mm, "
           f"i.e. about {SECOND_CROSSING_MM} mm down")
    expect(short.bistable_result == "not_found_within_limits" and full.bistable_result == "bistable",
           f"stability of that crossing: {full.second_state_stability} in the beam model "
           f"(240 steps: {short.bistable_result}, 600 steps: {full.bistable_result})")

    print("3. Generic Freeform audit, which drives +y, away from the snap")
    audit = audit_composition(comp)
    expect(audit.badge == "audit-failed",
           f"badge {audit.badge}, peak stress {audit.max_sum_stress_mpa:.0f} MPa against the "
           f"aluminium stand-in limit (expected failure, not a statement about the snap)")

    if failures:
        print(f"\n{len(failures)} result(s) changed. Update the README entry and this script together.")
        return 1
    print("\nAll results as recorded. The second state is stable in the beam model.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
