"""Pilot baselines: evaluate known designs against the pilot specs with bounded full evaluations.

Run:  .venv/bin/python -m flexure_designer_gen3.builder.design_bench.pilot_baselines [out.json [spec_id,spec_id]]
"""
from __future__ import annotations

import dataclasses
import json
import sys
import time
import warnings
from pathlib import Path

from flexure_designer_gen3.builder.design_bench.scorecard import GRADED_KEY, rank_key
from flexure_designer_gen3.builder.design_bench.pilot_specs import PILOT_SPEC_IDS, load_pilot_spec, spec_sha256

_GATE_ORDER = ("G0", "G1", "G1b", "G2", "G3", "G4", "G5")
_KEYS = ("G2.realized_ratio_in_over_out", "G2.audit_signed_ratio", "G2.cross_translation_frac", "G2.output_rotation_rad",
         "G2.realized_parasitic_ratio", "G2.finite_stroke_parasitic", "G3.max_combined_mpa", "G3.max_bending_mpa",
         "G3.max_sum_mpa", "G3.achieved_input_stroke_mm", "G3.force_ratio_to_linear", "G5.k_x_over_k_y", "G5.k_rz_over_k_y",
         "G5.k_z_over_k_y", "G5.k_rx_over_k_y", "G5.k_ry_over_k_y",
         "G2.realized_ratio_in_over_out_n8", "G2.realized_ratio_in_over_out_n16",
         "G2.realized_parasitic_ratio_n8", "G2.realized_parasitic_ratio_n16",
         "G2.realized_parasitic_ratio_spread", "G2.realized_ratio_in_over_out_spread", "G2.k_realized_over_beam",
         "G3.beam_gated_stress_raw_mpa", "G3.stress_trust_factor", "G3.corrected_stress_mpa",
         "G1.plate_depth_mm", "G5.payload_f1_hz", "G5.oop_f1_hz", "G5.oop_f1_hz_cg_plus", "G5.oop_f1_hz_cg_minus", "G5.oop_f2_hz", "G5.oop_k_z_n_per_mm",
         "G5.oop_k_rx_nmm_per_rad", "G5.oop_k_ry_nmm_per_rad", "G2.beam_ratio_wire_plus10um",
         "G2.beam_ratio_wire_minus10um")


def _shift(comp, dx, dy, env):
    from flexure_designer_gen3.builder.composition import EnvelopeRect  # noqa: PLC0415
    return dataclasses.replace(
        comp,
        anchors=tuple(dataclasses.replace(a, x_mm=a.x_mm + dx, y_mm=a.y_mm + dy) for a in comp.anchors),
        modules=tuple(dataclasses.replace(m, x_mm=m.x_mm + dx, y_mm=m.y_mm + dy) for m in comp.modules),
        envelope=EnvelopeRect(*env))


def place(comp, env_wh=None, margin=8.0):
    """Translate a builder output so its geometry sits inside the origin-anchored envelope.
    With env_wh: centred in it. Without: margin from the origin, envelope = bbox + 2*margin."""
    from flexure_designer_gen3.builder.render_members import render_members  # noqa: PLC0415
    x0, y0, x1, y1 = render_members(comp).union.bounds
    if env_wh is None:
        return _shift(comp, margin - x0, margin - y0, (x1 - x0 + 2 * margin, y1 - y0 + 2 * margin))
    return _shift(comp, (env_wh[0] - (x1 - x0)) / 2 - x0, (env_wh[1] - (y1 - y0)) / 2 - y0, env_wh)


def candidates() -> dict:
    """name -> zero-arg builder returning a y-axis Composition (not yet placed)."""
    from flexure_designer_gen3.builder import recipes  # noqa: PLC0415
    from flexure_designer_gen3.builder.compound import COMPOUND_PARALLELOGRAM_PARAMS as CP, build_compound  # noqa: PLC0415
    from flexure_designer_gen3.builder.examples import get_example  # noqa: PLC0415
    from flexure_designer_gen3.builder.template_generate import _registry  # noqa: PLC0415
    T = {t.name: t for t in _registry()}
    mid = lambda t: {k: (a + b) / 2 for k, (a, b) in T[t].param_bounds.items()}
    low = lambda t: {k: a for k, (a, b) in T[t].param_bounds.items()}
    cs = {
        # builder/examples.py (the x-axis examples are rebuilt on y with the same parameters)
        "parallel_guide (example params L20 t0.5 span20, y)":
            lambda: recipes.build_guide({"blade_len_mm": 20, "blade_t_mm": 0.5, "span_mm": 20}, "y"),
        "parallel_guide (tuned L35 t0.4 span20, y)":
            lambda: recipes.build_guide({"blade_len_mm": 35, "blade_t_mm": 0.4, "span_mm": 20}, "y"),
        "compound_parallelogram (example params, y)": lambda: build_compound(CP, "y"),
        # folded compound with a wide output platform (build_compound(..., stage_platform_wh_mm)); blade
        # length / thickness / spans tuned per spec; EQUAL inner/outer blade length and thickness so arc errors cancel (docs/experiments/2026-11-10-design-agent-v0.md)
        "compound_parallelogram + 26x26 platform (S1 tune, y)": lambda: build_compound(
            {"outer_blade_len_mm": 14.0, "inner_blade_len_mm": 14.0, "outer_blade_t_mm": 0.35,
             "inner_blade_t_mm": 0.35, "outer_span_mm": 30.0, "inner_span_mm": 22.0}, "y", (26.0, 26.0)),
        "compound_parallelogram + 12x12 platform (S4 tune, y)": lambda: build_compound(
            {"outer_blade_len_mm": 20.0, "inner_blade_len_mm": 20.0, "outer_blade_t_mm": 0.35,
             "inner_blade_t_mm": 0.35, "outer_span_mm": 16.0, "inner_span_mm": 10.0}, "y", (12.0, 12.0)),
        "single_blade_cantilever": lambda: get_example("single_blade_cantilever"),
        "serpentine": lambda: get_example("serpentine"),
        # template_generate compact guide templates (midpoint of bounds / smallest corner of bounds)
        "template compound_parallelogram (small, y)": lambda: build_compound(
            {"outer_blade_len_mm": 16.33, "inner_blade_len_mm": 18.44, "outer_blade_t_mm": 0.40,
             "inner_blade_t_mm": 0.46, "outer_span_mm": 21.25, "inner_span_mm": 12.96}, "y"),
    }
    for n in ("coupled_mirror_guide", "nrrr_guide", "t1_folded_guide"):
        cs[f"template {n} (bounds midpoint)"] = (lambda n=n: T[n].build(mid(n)))
        cs[f"template {n} (bounds minimum)"] = (lambda n=n: T[n].build({**low(n), "blade_t_mm": 0.4}))
    return cs


def reducer_candidates() -> dict:
    """name -> (nominal ratio, zero-arg builder). The reducer designs the builder library already offers, built
    with parameters the library builders expose (arm lengths, hinge size, target ratio, fold, output-guide size).
    A candidate is evaluated only against the reducer spec whose ratio it is built for."""
    from flexure_designer_gen3.builder import recipes  # noqa: PLC0415
    from flexure_designer_gen3.builder.compact_reducer import DEFAULT_PARAMS as CR, build_compact_reducer  # noqa: PLC0415
    from flexure_designer_gen3.builder.examples import get_example  # noqa: PLC0415
    from flexure_designer_gen3.builder.guided_output import add_guided_output  # noqa: PLC0415
    lev = lambda ia, oa, hl, ht: (lambda: recipes.build_lever(
        {"input_arm_mm": ia, "output_arm_mm": oa, "hinge_len_mm": hl, "hinge_t_mm": ht}))
    red = lambda ratio, **kw: (lambda: build_compact_reducer({**CR, "target_ratio": ratio, **kw}))
    og = lambda b, span: (lambda: add_guided_output(b(), span_mm=span))
    out = {}
    for ratio, ia in ((10, 10.0), (100, 100.0)):
        oa = 1.0
        out[f"lever {ratio}:1 (arms {ia:g}/{oa:g}, hinge L4 t0.5)"] = (ratio, lev(ia, oa, 4.0, 0.5))
        out[f"lever {ratio}:1 (arms {ia:g}/{oa:g}, long hinge L8 t0.4)"] = (ratio, lev(ia, oa, 8.0, 0.4))
        out[f"compact_reducer {ratio}:1 (default, unfolded)"] = (ratio, red(ratio))
        out[f"compact_reducer {ratio}:1 (folded)"] = (ratio, red(ratio, fold=1.0))
        out[f"compact_reducer {ratio}:1 (output arm 2.0)"] = (ratio, red(ratio, output_arm_mm=2.0))
        span = 26.0 if ratio == 100 else 20.0
        out[f"lever {ratio}:1 + guided output (span {span:g})"] = (ratio, og(lev(ia, oa, 4.0, 0.5), span))
        out[f"compact_reducer {ratio}:1 + guided output (span {span:g})"] = (ratio, og(red(ratio), span))
    # The library's own knob for the beam-vs-realized gap: the compact reducer's TARGET RATIO. The realized ratio
    # is ~1.4x the target at 10 and ~2.2x at 100 (fast-tier scan, 2026-11-11: target 7 -> realized +10.3, target
    # 50 -> +89.3), so these two are the same template with the target lowered until the REALIZED ratio is inside
    # the band. No other parameter is touched.
    out["compact_reducer 10:1 (target ratio set to 7 so the realized ratio is ~10)"] = (10, red(7))
    out["compact_reducer 100:1 (target ratio set to 50 so the realized ratio is ~89)"] = (100, red(50))
    out["precision_reducer example (100:1)"] = (100, lambda: get_example("precision_reducer"))
    out[S3_REFERENCE_NAME] = (10, s3_reference_two_lever)
    out[S6_REFERENCE_NAME] = (100, s6_reference_two_lever_guided)
    return out


S3_REFERENCE_NAME = "S3 reference: two chained levers, long output arm (+10)"


def s3_reference_two_lever():
    """Hand-sized S3 (10:1, +sign) reference, 2026-11-11 (docs/experiments/2026-11-10-design-agent-v0.md).

    Two plain library levers chained through a compliant coupler (the compact_reducer topology) with the
    arms sized from first principles instead of the compact reducer's 1 mm arms:
      * one lever inverts (-10), two restore the sign (+);
      * a lever's output moves sideways by h/2 per radian of arm rotation against r*theta along the axis, so
        cross/along = h/(2 r) for an output arm r: the OUTPUT stage gets the longest arm (60 mm, hinge 4 mm
        -> 0.033), the ratio is taken mostly by the FIRST stage (input arm 41.3, output arm 8, hinge 6 x 0.5 ->
        hinge stress ~ E t / (2 h ia) = 200000 x 0.5 / (2 x 6 x 41.3) ~ 200 MPa);
      * stage 2: input arm 90, output arm 60 (ratio 1.5), hinge 4 x 0.5; coupler 15 x 0.4 mm.
    The beam ratio is 7.7; the realized ratio is ~1.30x the beam ratio for this chain, so the first-stage input
    arm was shortened from 48.5 (realized 11.75, out of band) to 41.3 (realized 10.03)."""
    from flexure_designer_gen3.builder.compact_reducer import _stage_lever  # noqa: PLC0415
    from flexure_designer_gen3.builder.nest import nest  # noqa: PLC0415
    s1 = _stage_lever(41.3, 8.0, 6.0, 0.5)
    s2 = _stage_lever(90.0, 60.0, 4.0, 0.5)
    return nest(s1, s2, mode="chained", input_from="outer", output_from="inner",
                coupler_len_mm=15.0, coupler_t_mm=0.4, fold_deg=0.0)


S6_REFERENCE_NAME = "S6 reference: two chained levers into a compound-parallelogram platform (+100)"


def _s6_two_lever_into_compound(
    drive_platform: bool, coupler2_len_mm: float, *, output_arm_mm: float = 4.2
):
    """Two levers with 40 mm input arms, 4.2 mm default output arms and 5 x 0.4 mm hinges.
    A 16 mm coupler joins the levers. A second coupler connects the chain to an
    S1-style compound parallelogram (equal 14 mm blades, t 0.35, spans 30 / 22, 26 x 26 platform).
    drive_platform=True: the coupler meets the PLATFORM's south edge midpoint (its centre is clear of the
    outer blades, which end at the platform's west edge column, so a straight coupler from below crosses nothing).
    drive_platform=False: the coupler meets the bottom end of the INTERMEDIATE bar (the first, floating-stage
    version, kept only as a negative example)."""
    import dataclasses as dc  # noqa: PLC0415
    from flexure_designer_gen3.builder.compact_reducer import _stage_lever  # noqa: PLC0415
    from flexure_designer_gen3.builder.compound import build_compound  # noqa: PLC0415
    from flexure_designer_gen3.builder.nest import nest  # noqa: PLC0415
    chain = nest(_stage_lever(40.0, output_arm_mm, 5.0, 0.4),
                 _stage_lever(40.0, output_arm_mm, 5.0, 0.4), mode="chained",
                 input_from="outer", output_from="inner", coupler_len_mm=16.0, coupler_t_mm=0.4)
    # the second nest adds its own "coupler": rename the first so instance ids stay unique
    chain = dc.replace(chain, modules=tuple(
        dc.replace(m, instance_id="cpl1", label="cpl1") if m.instance_id == "coupler" else m for m in chain.modules))
    g = build_compound({"outer_blade_len_mm": 14.0, "inner_blade_len_mm": 14.0, "outer_blade_t_mm": 0.35,
                        "inner_blade_t_mm": 0.35, "outer_span_mm": 30.0, "inner_span_mm": 22.0}, "y", (26.0, 26.0))
    oin = next(a for a in g.anchors if a.role == "input")
    body = next(m for m in g.modules if m.instance_id.endswith("stage2" if drive_platform else "stage1"))
    dy = -13.0 if drive_platform else -15.0     # platform half height / half of the intermediate bar's span
    g = dc.replace(g, anchors=tuple(
        dc.replace(a, x_mm=body.x_mm, y_mm=body.y_mm + dy) if a is oin else a for a in g.anchors))
    return nest(chain, g, mode="chained", input_from="outer", output_from="inner",
                coupler_len_mm=coupler2_len_mm, coupler_t_mm=0.4, fold_deg=0.0)


# Plate depth of the S6 reference (amendment 17, 2026-11-11): the smallest of {3, 5, 6, 8, 10, 12, 15, 20} mm at
# which it clears the out-of-plane payload gate (3 mm: 56.8 Hz, 6 mm: 138.8 Hz, 8 mm: 193.1 Hz against 150 Hz).
S6_REFERENCE_DEPTH_MM = 8.0


def s6_reference_two_lever_guided(depth_mm: float = S6_REFERENCE_DEPTH_MM):
    """Hand-sized S6 (100:1, +sign, parasitic 0.01, 26 x 26 platform, payload resonance 150 Hz with the input
    held) reference, 2026-11-11 (docs/experiments/2026-11-10-design-agent-v0.md, "S6 reference attempt").

    Two 40 / 4.2 levers chained through a 16 mm coupler (beam ratio (40/4.2)^2 = 90.7, realized about 1.13x),
    then a 20 mm coupler straight into the SOUTH EDGE of the compound parallelogram's 26 x 26 platform, so the
    output platform is stiffly tied to the drive. A lever's output moves on an arc (cross/along = h/(2 oa) +
    theta/2), so the platform must be guided; the coupler's lateral stiffness (12 E I / L^3) sets the sideways
    force the arc puts on the platform, hence the 20 mm length (10 mm gave parasitic 0.0122, over the 0.01
    limit; the parasitic fell 6.7x for the doubled length, about the cube law).

    Plate depth ``depth_mm`` (default ``S6_REFERENCE_DEPTH_MM``, 8 mm): every flexure carries it. In plane the
    realized ratio, stress and parasitic do not depend on it; the in-plane payload stiffness goes with it and
    the out-of-plane payload mode (3 mm: 56.8 Hz, rocking and bobbing on blades 17 mm long) needs it."""
    from flexure_designer_gen3.builder.design_bench.oop_payload import with_plate_depth  # noqa: PLC0415
    return with_plate_depth(_s6_two_lever_into_compound(True, 20.0), depth_mm)


S6_FLOATING_STAGE_NEGATIVE_NAME = "S6 NEGATIVE example: lever chain drives the compound's intermediate bar"


def s6_floating_stage_negative_example():
    """The first S6 reference (passed the scorer before the input-held payload gate existed). The last coupler
    drives the compound's INTERMEDIATE bar, so the platform hangs from the two inner blades only: with the input
    held, k_out is 27.5 N/mm (payload resonance about 47 Hz, gravity sag 114 um). NOT a candidate; used only by a
    test that expects the payload-resonance gate to fail it."""
    return _s6_two_lever_into_compound(False, 10.0)


def _summarise(name, sc, wall):
    d = sc.to_dict()
    fails = [g for g in d["diagnostics"] if g["margin_frac"] < 0]
    fails.sort(key=lambda g: _GATE_ORDER.index(g["gate"]) if g["gate"] in _GATE_ORDER else 99)
    gi = d["gate_inputs"]
    first = (fails[0]["gate"] + ":" + fails[0]["metric"]) if fails else None
    if first is None and d["verdict"] == "error":
        first = "error:" + next((n for n in d["notes"] if n.startswith("error")), "?")[:160]
    return {
        "design": name, "verdict": d["verdict"], "first_failing_gate": first,
        "failing": [{k: g[k] for k in ("gate", "metric", "value", "limit", "margin_frac")} for g in fails],
        "metrics": {k: gi[k] for k in _KEYS if k in gi},
        "graded": d["graded"], "wall_s": round(wall, 1),
    }


def run(out_path: Path | None = None, timeout_s: float = 300.0, only: tuple[str, ...] | None = None) -> dict:
    """Evaluate every candidate against every pilot spec. ``only``: re-run just these spec ids and keep the other
    specs' entries from the existing ``out_path`` file (used when a single spec file changed)."""
    warnings.filterwarnings("ignore")
    from flexure_designer_gen3.design_agent.bounded import bounded_evaluate  # noqa: PLC0415
    builders = candidates()
    result = {"specs": {}}
    if only is not None and out_path is not None and out_path.exists():
        result = json.loads(out_path.read_text())
    for sid in (only or PILOT_SPEC_IDS):
        req = load_pilot_spec(sid)
        rows = []
        if req.kinematic_class == "reducer":
            cands = {n: b for n, (ratio, b) in reducer_candidates().items() if ratio == abs(req.ratio_in_over_out)}
        else:
            cands = builders
        for name, b in cands.items():
            try:
                comp = place(b(), req.envelope_wh_mm)
            except Exception as e:  # noqa: BLE001
                rows.append({"design": name, "verdict": "not_built",
                             "first_failing_gate": f"build:{type(e).__name__}: {e}"[:200],
                             "failing": [], "metrics": {}, "graded": {}, "wall_s": 0.0})
                continue
            t = time.perf_counter()
            sc = bounded_evaluate(comp, req, tier="full", timeout_s=timeout_s)
            rows.append(_summarise(name, sc, time.perf_counter() - t))
            print(sid, name, rows[-1]["verdict"], rows[-1]["first_failing_gate"], flush=True)
        passing = [r for r in rows if r["verdict"] == "pass"]
        pm = req.primary_metric
        gk = GRADED_KEY.get(pm, pm)
        best = min(passing, key=lambda r: rank_key(pm, r["graded"])) \
            if passing and all(gk in r["graded"] and "footprint" in r["graded"] for r in passing) else None
        result["specs"][sid] = {
            "spec_sha256": spec_sha256(sid), "requirements": req.to_dict(), "candidates": rows,
            "primary_metric": pm,
            "best_baseline": None if best is None else {"design": best["design"], "primary_metric": pm,
                                                        "value": best["graded"][gk]["value"],
                                                        "unit": best["graded"][gk]["unit"]},
        }
    if out_path:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(result, indent=1, allow_nan=False))
    return result


if __name__ == "__main__":
    run(Path(sys.argv[1]) if len(sys.argv) > 1 else None,
        only=tuple(sys.argv[2].split(",")) if len(sys.argv) > 2 else None)
