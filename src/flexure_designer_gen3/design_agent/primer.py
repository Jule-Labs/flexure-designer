"""PRIMER.md generator for a design-agent run directory.

The module catalog section is read from the live registry (ids, parameters, bands, ports) so it
cannot go stale. The worked example is a single cantilever blade: it demonstrates the API and is
deliberately not a solution to any benchmark spec. ``tests`` build + evaluate it.
"""
from __future__ import annotations

import sys
from pathlib import Path

from flexure_designer_gen3.builder.design_bench.requirements import HIGHER_IS_BETTER, Requirements
from flexure_designer_gen3.builder.design_bench.scorecard import GRADED_KEY, RESOLUTION_FLOOR

TOOLS_MODULE = "flexure_designer_gen3.design_agent.tools"

WORKED_EXAMPLE = '''\
from flexure_designer_gen3.builder.composition import (
    Anchor, Composition, EnvelopeRect, ModuleInstance)


def build():
    # One spring-steel blade, clamped at the left end, tip free. Blade runs along local +x.
    return Composition(
        envelope=EnvelopeRect(width_mm=80.0, height_mm=40.0),
        anchors=(
            Anchor(id="base", role="mount", x_mm=0.0, y_mm=20.0),
            Anchor(id="drive", role="input", x_mm=30.0, y_mm=20.0,
                   force_n=1.0, force_axis="y", max_stroke_mm=0.1),
            Anchor(id="readout", role="output", x_mm=30.0, y_mm=20.0, motion_axis="y"),
        ),
        modules=(
            ModuleInstance(instance_id="blade", module_id="fixed_guided_blade",
                           x_mm=0.0, y_mm=20.0, rotation_deg=0.0,
                           parameters={"length_mm": 30.0, "thickness_mm": 0.5,
                                       "out_of_plane_thickness_mm": 3.0, "n_seg": 8}),
        ),
    )
'''


def tool_command(python: str | None = None) -> str:
    return f"{python or sys.executable} -m {TOOLS_MODULE}"


def _req_lines(r: Requirements) -> list[str]:
    L = [f"- spec id: `{r.spec_id}` (tier {r.tier}); kinematic class: **{r.kinematic_class}**; "
         f"output axis: **{r.axis}**",
         f"- process: **{r.process}**; material: **{r.material_id}**"]
    if r.stroke_mm is not None:
        L.append(f"- rated INPUT stroke: **{r.stroke_mm} mm** (stress, clearance and the ratio are "
                 "evaluated at this stroke; `evaluate` overrides your first input anchor's "
                 "`max_stroke_mm` with it)")
    if r.stroke_rad is not None:
        L.append(f"- rated INPUT stroke: {r.stroke_rad} rad")
    if r.ratio_in_over_out is not None:
        lo, hi = r.resolved_ratio_band
        L.append(f"- required ratio input/output = **{r.ratio_in_over_out:g}** (accepted band "
                 f"[{lo:g}, {hi:g}]); a reducer has |ratio| > 1 (input moves MORE than output)")
    if r.parasitic_max is not None:
        L.append(f"- parasitic (cross-axis motion / travel) <= {r.parasitic_max:g}, judged BOTH by a "
                 "small-signal solve AND at the full rated stroke from the nonlinear beam solve "
                 "(`finite_stroke_parasitic`): that includes arc error - a blade deflected sideways shortens "
                 "by about 0.6 d^2/L, so an unfolded parallelogram or two stages in series drift sideways by "
                 "~1e-2 of the stroke; fold the stages back with EQUAL blade lengths so the shortenings cancel")
    for ax, v in sorted(r.stiffness_floors.items()):
        L.append(f"- stiffness floor on `{ax}`: k_{ax}/k_travel >= {v:g}")
    if r.envelope_wh_mm:
        L.append(f"- envelope (frame) <= {r.envelope_wh_mm[0]:g} x {r.envelope_wh_mm[1]:g} mm")
    if r.force_ratio_to_linear_max is not None:
        L.append(f"- actuation force at full stroke at most {r.force_ratio_to_linear_max:g}x the "
                 "linear-spring prediction (no membrane-stiffening guides; reported as "
                 "`force_ratio_to_linear`)")
    if r.stage_min_platform_mm is not None:
        L.append(f"- the moving output stage must be a rigid body at least {r.stage_min_platform_mm[0]:g} x "
                 f"{r.stage_min_platform_mm[1]:g} mm (x by y) so it can carry a payload; the check measures the "
                 "rectangle of the rigid_island / rigid_link_straight that holds the output anchor "
                 "(`stage_min_platform`)")
    L.append(f"- stress at rated stroke <= {r.stress_fraction_max:g} x yield of the material (the gated stress is the "
             "beam stress scaled up when the realized plate is stiffer than the beam model, e.g. flexures "
             "overlapped by lever bodies; the scorecard shows both as `G3.beam_gated_stress_raw_mpa` and "
             "`G3.corrected_stress_mpa`)")
    if r.min_f1_hz:
        L.append(f"- first resonance >= {r.min_f1_hz:g} Hz")
    if r.payload_kg:
        L.append(f"- payload {r.payload_kg:g} kg")
    if r.plate_depth_range_mm is not None:
        lo, hi = r.plate_depth_range_mm
        L.append(f"- **plate depth is a design variable**: any single value from {lo:g} to {hi:g} mm (set "
                 "`out_of_plane_thickness_mm` to the same value on every flexure module); in-plane stiffness and "
                 "mass go with depth, out-of-plane stiffness with its cube (`G1.plate_depth_mm`)")
    if r.payload_cg_above_face_mm is not None:
        L.append(f"- out-of-plane payload mode (`G5.oop_f1_hz`) >= {r.min_f1_hz:g} Hz: input held, mounts grounded, "
                 f"the payload as a rigid {r.payload_diameter_mm:g} x {r.payload_length_mm:g} mm cylinder (axis along "
                 f"the motion axis) whose centre of gravity is {r.payload_cg_above_face_mm:g} mm above the plate face "
                 "over the platform centre. The payload hangs off one end, so its centre of gravity also sits "
                 f"{r.payload_cg_along_axis_mm:g} mm from the platform centre along the motion axis (both ends "
                 "tried, the lower mode counts). It rocks or bobs on the flexures' out-of-plane stiffness: deeper "
                 "plate, blades spaced wider across the rocking axis")
    L.append(f"- after all gates pass, designs are ranked by: {_ranking_text(r.primary_metric)}")
    return L


def _ranking_text(pm: str) -> str:
    gk = GRADED_KEY.get(pm, pm)
    txt = pm if gk == pm else f"{pm} (graded value `{gk}`)"
    if pm in RESOLUTION_FLOOR:
        txt += (f"; values at or below {RESOLUTION_FLOOR[pm]:g} count as equal (numerical noise), and equal "
                "designs are separated by the smaller `footprint`")
    return txt


def _tie_text(pm: str) -> str:
    if pm not in RESOLUTION_FLOOR:
        return ""
    return (f"; values at or below {RESOLUTION_FLOOR[pm]:g} count as equal, and equal designs are "
            "separated by the smaller `footprint`")


def catalog_section() -> str:
    from flexure_designer_gen3.builder.registry import list_catalog, resolve_model
    out = ["## Module catalog (read live from the registry)", "",
           "A module is placed at its LOCAL ORIGIN `(x_mm, y_mm)`, rotated CCW by `rotation_deg` about "
           "that origin (`mirror_x=True` reflects it in its local x axis first). A port's world position "
           "= origin + R(rotation) * local_port_position. Port local positions below are at DEFAULT "
           "parameters; they move with the parameters (e.g. a blade's far end is at `(length_mm, 0)`), "
           "and `build` prints the real world positions of every port after you build.", ""]
    for e in list_catalog():
        d_params = {p.name: p.default for p in e.parameters}
        out.append(f"### `{e.id}` — {e.display_name}")
        flags = [f"family {e.family}", f"validation {e.validation_tier}",
                 f"manufacturing {e.manufacturing_tier}"]
        if e.is_connector:
            flags.append("RIGID connector (all its ports move together)")
        out.append("- " + "; ".join(flags))
        if e.caveat_message:
            out.append(f"- caveat: {e.caveat_message}")
        out.append("- parameters (name unit default [hard min, max] validated-band; values outside the "
                   "hard range are a build error; outside the band they are allowed but unvalidated):")
        for p in e.parameters:
            out.append(f"  - `{p.name}` {p.units} default {p.default:g} [{p.min:g}, {p.max:g}] "
                       f"band ({p.validated_band[0]:g}, {p.validated_band[1]:g})")
        out.append("  - optional `material` (string; one of the registered material ids) on compliant "
                   "modules, default `spring_steel`")
        out.append("- ports (id, role, local position at default params, dof, groundable):")
        for p in e.ports:
            try:
                x, y = resolve_model(p.local_position_model)(d_params)
                pos = f"({x:g}, {y:g})"
            except Exception:  # noqa: BLE001
                pos = "(see build output)"
            out.append(f"  - `{p.id}` {p.role}, local {pos}, dof {p.dof_axis_local}"
                       f"{', groundable (may sit on a mount anchor)' if p.groundable else ''}"
                       f"{', output sign -' if p.sign_convention == '-' else ''}")
        out.append("")
    return "\n".join(out)


def _turn_budget_lines(max_turns: int | None) -> list[str]:
    """Primer rules about the turn limit: a run that hits it without `submit` is a no-submit FAIL."""
    if not max_turns:
        return []
    return [
        f"- **Turn limit: {int(max_turns)} turns** (every tool call and every message counts). A run "
        "that hits the limit without `submit` is recorded as no submission. Keep the best design "
        "that passed a FULL evaluation (remember its exact `design.py` content). When about 5 turns "
        "or 2 full evaluations remain, stop exploring: restore that best passing design to "
        "`design.py` (re-run `build`; no new full evaluation is needed if its content is unchanged) "
        "and `submit`. If nothing has passed yet, submit your best attempt anyway and say plainly "
        "in your final message that it did not pass.",
    ]


def reducer_notes(requirements: Requirements | None = None) -> list[str]:
    """Primer block for kinematic class `reducer` (facts about the scorer, not hints about a solution)."""
    return [
        "## Reducer scoring (read this before designing a reducer)", "",
        "- **Sign.** The ratio is SIGNED input/output: +100 means the output moves 1/100 as far, in the SAME "
        "sense as the input. A single lever inverts the motion and reads NEGATIVE (about -10 for a 10:1 "
        "lever); an inverted reading fails the band even when the size is right. An even number of "
        "inverting stages reads positive.",
        "- **The realized ratio decides, not the beam ratio.** The full tier judges the ratio from a "
        "continuum FE solve of the as-cut plate (`G2.realized_ratio_in_over_out`). The beam-model ratio "
        "(`G2.audit_signed_ratio`) is only a cross-check and is NOT a design value for chains with several "
        "hinges: it can be off by 2x (a compact two-lever 100:1 reducer reads 100.5 in the beam model and "
        "about +221 realized), while a single plain lever agrees within a few percent. Size lever arms "
        "from the realized ratio, not the beam one.",
        "- **Fast tier** (`evaluate --fast`) runs ONE realized solve at 8 elements across the flexure "
        "(about 1-4 s) and reports `G2.realized_ratio_in_over_out` labelled `realized-T6-graded(across=8)`, "
        "plus an info line saying whether it is inside the band. It is a single mesh, not convergence-"
        "checked, and never a verdict.",
        "- **Full tier** solves at 8 AND 16 elements across, judges the 16 value, and fails with "
        "`realized_not_mesh_converged` when the two readings differ enough that the band verdict could "
        "change (that is NOT a wrong-ratio verdict: change the design so the value settles).",
        "- **The output platform must be stiffly tied to the drive.** When the spec sets a payload and a "
        "resonance floor, the scorer holds the INPUT fixed (the input is a screw, a displacement source), "
        "pushes 1 N on the output body, and reports `G5.output_stiffness_input_held_n_per_mm`, "
        "`G5.payload_f1_hz` and `G5.payload_sag_um`; `G5.payload_f1_hz` below the floor fails. Driving a "
        "compound guide's INTERMEDIATE stage leaves the platform hanging on the inner blades alone (about "
        "27 N/mm, about 47 Hz for a 0.32 kg payload) and fails; couple the last stage into the platform "
        "body itself.",
        "- Articulation / directionality are reported but do not decide a reducer. A flagged displacement "
        "readout (`host_body_not_rigid`, ...) fails G2: make the output body rigid and put the output "
        "anchor on it.", "",
    ] + (_depth_notes(requirements) if requirements is not None and requirements.payload_cg_above_face_mm is not None
         else [])


def _depth_notes(r: Requirements) -> list[str]:
    """Two-line primer block when the spec makes plate depth free and gates the out-of-plane payload mode."""
    lo, hi = r.plate_depth_range_mm or (3.0, 20.0)
    return [
        f"- **Depth is a free variable here, and an out-of-plane gate uses it.** The plate depth (one "
        f"`out_of_plane_thickness_mm` on every flexure module, {lo:g} to {hi:g} mm) is yours to choose. "
        "`G5.oop_f1_hz` is the lowest out-of-plane mode of the payload (a rigid cylinder whose centre of gravity "
        f"sits {r.payload_cg_above_face_mm:g} mm above the plate face) on the flexures' out-of-plane stiffness with "
        "the input held; below the floor it fails and the diagnostic names the motion (bobbing in z, or rocking "
        "about x or y) and the stiffness terms. Stiffness goes with depth cubed, mass with depth; rocking stiffness "
        "also with the spacing of the flexures across the rocking axis (flexures all on one line resist it by "
        "torsion only).", "",
    ]


def build_primer(requirements: Requirements, python: str | None = None,
                 max_turns: int | None = None) -> str:
    cmd = tool_command(python)
    from flexure_designer_gen3.builder.fabrication import _PROCESS_FLOOR_MM
    from flexure_designer_gen3.builder.materials import MATERIALS
    mat = MATERIALS.get(requirements.material_id)
    mat_line = (f"- {requirements.material_id}: E = {mat.E_mpa:g} MPa, yield {mat.yield_mpa:g} MPa"
                if mat is not None and hasattr(mat, "E_mpa") and hasattr(mat, "yield_mpa") else "")
    return "\n".join([
        "# Flexure design task",
        "",
        "You design a 2D compliant mechanism by writing a Python file `design.py` that defines "
        "`build() -> Composition` from the builder's real module catalog. A separate, strict scorer "
        "judges it. Work only in this directory.",
        "",
        "## The task", "", f"> {requirements.goal_text}", "", *_req_lines(requirements), "",
        f"Process minimum feature: {_PROCESS_FLOOR_MM.get(requirements.process, '?')} mm "
        f"(flexure thickness and the gaps between members must exceed it).",
        *([mat_line] if mat_line else []), "",
        "## Tools (run from this directory; these are the ONLY way to get a verdict)", "",
        "The shell is restricted: it runs ONLY the tool commands listed below. Create and change "
        "`design.py` with the file Write/Edit tools, never with shell commands (`cat >`, `sed`, "
        "heredocs and the like are denied). A 'permission denied' on some other shell command is "
        "expected and does NOT mean the tools below are unavailable — run them as written.", "",
        f"- `{cmd} build` — runs `design.py`, validates it, writes `composition.json`, prints errors "
        "in plain text plus the world position of every port and which ports/anchors coincide.",
        f"- `{cmd} evaluate --fast` — seconds; geometry + beam checks only. Never yields pass/fail "
        "(verdict `unjudgeable`) but shows diagnostics. Use it to iterate.",
        f"- `{cmd} evaluate` — the full scorer (10-50 s; hard timeout 300 s). The only call that can "
        "return **PASS**. Each diagnostic shows value, limit, signed margin (negative = failing), "
        "offending module ids and a hint. Budgeted: spend full evaluations deliberately.",
        f"- `{cmd} render [--highlight id,id] [--zoom mechanism|plate]` — writes a PNG and prints "
        "its path; look at it with the image-reading tool. Shows the rest geometry, anchors, and the "
        "deformed outline at the rated stroke (exaggerated, factor stated in the image).",
        f"- `{cmd} submit` — declares the current `design.py` your final answer. Call it once, last.",
        "",
        "Every call is logged and budgeted (see `budget.json`). When a tool prints "
        "`budget exhausted — submit`, run `submit` and stop.",
        "",
        *(reducer_notes(requirements) if requirements.kinematic_class == "reducer" else []),
        "## Rules", "",
        f"- A PASS is the minimum, not the goal. Among passing designs the one with the better "
        f"`{GRADED_KEY.get(requirements.primary_metric, requirements.primary_metric)}` wins "
        f"({'higher' if requirements.primary_metric in HIGHER_IS_BETTER else 'lower'} "
        "is better; it is printed in every full evaluation"
        f"{_tie_text(requirements.primary_metric)}). After your first PASS, use "
        "the remaining budget to improve that metric, keep a copy of the best passing `design.py` "
        "content in mind, and make sure the file you `submit` is one you have seen PASS at full tier.",
        *_turn_budget_lines(max_turns),
        "- Only the tool's verdict counts. Your own estimate of success is irrelevant; the run is "
        "re-evaluated independently from `design.py` after you submit, and a design you call good "
        "that fails is recorded as a mismatch.",
        "- Do NOT read or edit the repository source tree (`src/`, `tests/`, `docs/`, the installed "
        "package). Everything you need is in this file and the tool output. Do not read any file "
        "outside this directory.",
        "- Write `design.py` as ordinary Python using only the imports shown below. Keep `build()` "
        "deterministic and fast (it runs under a 60 s timeout).",
        "- If a diagnostic fails, fix the cause named by the diagnostic (read its hint) rather than "
        "randomly perturbing geometry. If two edits in a row did not help, stop and reason about "
        "the kinematics instead of another edit.",
        "",
        "## Builder API", "",
        "```python",
        "from flexure_designer_gen3.builder.composition import (",
        "    Anchor, Composition, Connection, EnvelopeRect, ModuleInstance)",
        "```",
        "- `EnvelopeRect(width_mm, height_mm)` — the plate envelope.",
        "- `Anchor(id, role, x_mm, y_mm, ...)` with `role` in `mount | input | output`:",
        "  - `mount`: ground. It must coincide (within 0.05 mm) with a *groundable* port. Several "
        "mount anchors are fine.",
        "  - `input`: where the actuator pushes. `force_axis` 'x' or 'y' (+ direction), `force_n`, "
        "`max_stroke_mm` (overridden by the scorer with the rated stroke). Must coincide with the "
        "port you drive.",
        "  - `output`: where motion is measured; `motion_axis` 'x' or 'y'. Must coincide with a "
        "module port, otherwise it measures nothing.",
        "- `ModuleInstance(instance_id, module_id, x_mm, y_mm, rotation_deg=0.0, parameters={...}, "
        "mirror_x=False, sign_flip=False)` — free 2D placement; ids must be unique.",
        "- Connectivity is by COINCIDENCE: two ports (or a port and an anchor) closer than 0.05 mm "
        "are joined. Rigid connector modules (`rigid_island`, `rigid_link_straight`) carry motion "
        "between all their ports. You may also add `Connection(from_endpoint, to_endpoint)` with "
        "endpoints `\"<instance>.<port>\"` or an anchor id; non-coincident explicit connections only "
        "produce a warning, the scorer judges the physical geometry, so make ports actually coincide.",
        "- Every module must be reachable from an input anchor, and at least one module port must "
        "sit on a mount anchor; `build` reports violations.",
        "- To find where a port lands, call `resolve_all_port_worlds(comp)` from "
        "`flexure_designer_gen3.builder.connectivity` (returns `{\"inst.port\": (x, y)}`), or read the "
        "table `build` prints.",
        "",
        catalog_section(),
        "## Worked example (one cantilever blade — an API illustration, NOT a solution to your task)",
        "",
        "```python",
        WORKED_EXAMPLE.rstrip(),
        "```",
        "",
        "Save your file as `design.py`, then: build -> evaluate --fast -> render -> evaluate -> "
        "iterate -> submit.",
        "",
    ])


def write_primer(requirements: Requirements, run_dir: str | Path, python: str | None = None,
                 max_turns: int | None = None) -> Path:
    p = Path(run_dir) / "PRIMER.md"
    p.write_text(build_primer(requirements, python, max_turns))
    return p
