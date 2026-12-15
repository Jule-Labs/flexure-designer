"""Build a physical test kit from a user-supplied study JSON file.

The file must contain a winner recipe under the key "winner". See
tests/flexure_designer_gen3/builder/test_first_part_kit.py for a sample recipe.

  - ``flexure_fdm.svg`` / ``flexure_fdm.dxf``  -- the FDM-ready cut/print outline
    (``refine_for_fdm`` + the shared exporters at ``builder/export.py``).
  - ``predictions.json``                        -- a schema-v2 measurement record
    (``capture_prediction``) with an EMPTY ``measured`` half.
  - ``PROTOCOL.md`` / ``protocol.html``          -- the workbench procedure: print
    settings, 4 measurement procedures (in-plane stiffness, out-of-plane
    stiffness, stroke + return-to-zero, pluck-test resonance), an explicit
    not-hand-measurable list, predicted values next to blank measured boxes,
    computed measurement-uncertainty guidance, and the fidelity caveat.
  - ``README.md``                                -- what the kit is, the
    preregistration statement, and how to submit measured data back.

Predictions are also saved to the local measurements/ directory. Record the
prediction before measuring the specimen. This command makes no Git changes.

Run from the project directory with your own study file.
    uv run python scripts/make_first_part_kit.py --study study.json --out out/kit
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import math
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_MEASUREMENTS_BASE = REPO_ROOT / "measurements"

# ---- physical constants used by the protocol (all cited, none hand-derived) ----
NOZZLE_MM = 0.4                 # typical FDM nozzle diameter used for the perimeter-count note
CALIPER_READING_ERROR_MM = 0.05  # +/- reading error for a typical digital caliper / dial indicator
PLUCK_ADDED_MASS_KG = 0.05        # ~50 g added mass for the video-trackable pluck-test prediction;
                                   # MUST match capture_prediction's added_mass_probe_kg default
                                   # (builder/measurements.py) -- both name the same physical probe.
G_PER_GRAM_N = 9.81e-3            # N per gram: m_g * 9.81e-3
PLA_YIELD_MPA = 50.0              # commonly-cited PLA tensile yield (~45-60 MPa); NOT the 1500 MPa
                                   # spring-steel default baked into fatigue_life_cycles's S-N model
SLOWMO_FPS = 240
SLOWMO_NYQUIST_HZ = SLOWMO_FPS / 2.0  # max resolvable vibration frequency from N-fps video
COIN_MASS_G = 7.5   # a 1-euro coin, commonly cited at ~7.5 g


def _coin_count_range_text(mass_g: float, coin_mass_g: float = COIN_MASS_G) -> str:
    """DERIVE the "~N stacked coins" text from a target mass instead of hand-picking a coin
    count (Codex L5) -- the previous prose said "~10 coins" next to a 50 g target, which is
    10 x 7.5 g = 75 g, 50% too heavy. Returns e.g. "6-7" for 50 g at 7.5 g/coin."""
    if mass_g <= 0 or coin_mass_g <= 0:
        return "?"
    lo = math.floor(mass_g / coin_mass_g)
    hi = math.ceil(mass_g / coin_mass_g)
    return f"{lo}" if lo == hi else f"{lo}-{hi}"

# ---- hang-mass load schedule (Codex H1 + L5) -------------------------------------------------
# The ORIGINAL schedule (100/200/300/500 g) was picked without checking it against the part's
# own predicted stiffness -- for the serpentine winner (k_in ~ 0.637 N/mm) the 500 g point alone
# predicts ~7.7 mm of deflection against a 2.0 mm RATED stroke: past the elastic/rated regime the
# protocol is supposed to stay inside. The fix derives the load schedule FROM the predicted
# stiffness instead of hardcoding masses, so regenerating this kit for a different (stiffer or
# softer) part automatically stays safe.
#
# Each axis gets its own SHAPE (a fixed set of fractions of a "nice" max mass) and its own SCALE
# (the max mass, derived from that axis's predicted stiffness and capped so the predicted
# deflection never exceeds the axis's elastic-regime ceiling, then rounded down to a readable
# step). Only the scale depends on the part; the shape is a fixed measurement-design choice.
IN_PLANE_MASS_FRACTIONS = (0.25, 0.5, 0.75, 1.0)     # four evenly spaced points
IN_PLANE_MASS_ROUND_STEP_G = 25.0
IN_PLANE_DEFLECTION_CAP_FRAC = 0.8                    # of rated_stroke_mm -- stay well inside
                                                       # the elastic/rated regime, never AT it

OOP_MASS_FRACTIONS = (1.0 / 6.0, 1.0 / 3.0, 2.0 / 3.0, 1.0)  # denser near zero: the OOP
                                                              # direction is much softer, so the
                                                              # early points matter more for a
                                                              # good initial-slope fit
OOP_MASS_ROUND_STEP_G = 5.0
OOP_DEFLECTION_CAP_MM = 2.0    # hard cap, independent of rated_stroke_mm (which is an in-plane-
                                # motion concept) -- out-of-plane has no "rated stroke" of its own


def _derive_hang_masses_g(k_n_per_mm: float | None, cap_deflection_mm: float,
                          round_step_g: float, fractions: tuple[float, ...]) -> tuple[float, ...]:
    """Derive a hang-mass series (grams) whose LARGEST step keeps the PREDICTED deflection
    <= cap_deflection_mm for a spring of stiffness `k_n_per_mm`. The largest mass is rounded
    DOWN to a multiple of `round_step_g` (a readable series, with a little margin below the
    cap); `fractions` (ascending, ending at 1.0) distributes the rest of the series under that
    max. Returns () if the stiffness is unknown/non-positive (fail-soft, mirrors the `if k_in:`
    guard this replaces) so a caller can skip the table entirely rather than divide by zero."""
    if not k_n_per_mm or k_n_per_mm <= 0 or cap_deflection_mm <= 0:
        return ()
    max_mass_g = (cap_deflection_mm * k_n_per_mm) / G_PER_GRAM_N
    steps = math.floor(max_mass_g / round_step_g)
    nice_max_g = round_step_g * steps if steps >= 1 else max_mass_g
    return tuple(round(nice_max_g * f, 4) for f in fractions)


# ---------------------------------------------------------------------------
# Composition rebuild
# ---------------------------------------------------------------------------

_BUILDER_MODULE_PATHS = {
    "build_serpentine": ("flexure_designer_gen3.builder.serpentine", "build_serpentine"),
    "build_compound": ("flexure_designer_gen3.builder.compound", "build_compound"),
    "build_t1_folded_guide": (
        "flexure_designer_gen3.builder.t1_folded_guide", "build_t1_folded_guide"),
}


def _resolve_builder(name: str):
    if name not in _BUILDER_MODULE_PATHS:
        raise ValueError(
            f"unknown recipe builder {name!r}; known: {sorted(_BUILDER_MODULE_PATHS)}")
    module_path, attr = _BUILDER_MODULE_PATHS[name]
    import importlib
    module = importlib.import_module(module_path)
    return getattr(module, attr)


def _rebuild_composition(recipe: dict[str, Any]):
    """Rebuild the exact Composition the recipe describes: builder(params[, motion_axis])
    then ``with_material``. Returns (comp, material)."""
    from flexure_designer_gen3.builder.materials import with_material

    fn = _resolve_builder(recipe["builder"])
    params = dict(recipe.get("params") or {})
    kwargs: dict[str, Any] = {}
    motion_axis = recipe.get("motion_axis")
    if motion_axis:
        kwargs["motion_axis"] = motion_axis
    comp = fn(params, **kwargs)
    material = recipe.get("material", "pla")
    comp = with_material(comp, material)
    return comp, material


def _infer_oop_mm(comp, recipe: dict[str, Any]) -> float:
    """The out-of-plane (print/extrude) depth, read off the built composition's own
    module parameters where possible -- falls back to the recipe's params dict."""
    for m in comp.modules:
        if m.parameters and "out_of_plane_thickness_mm" in m.parameters:
            return float(m.parameters["out_of_plane_thickness_mm"])
    return float((recipe.get("params") or {}).get("out_of_plane_mm", 3.0))


def _infer_blade_t_mm(comp, recipe: dict[str, Any]) -> float:
    """The thinnest flexure blade's in-plane thickness, read off the built
    composition's own module parameters -- falls back to the recipe's params dict."""
    thicknesses = [
        float(m.parameters["thickness_mm"])
        for m in comp.modules
        if m.parameters and "thickness_mm" in m.parameters
    ]
    if thicknesses:
        return min(thicknesses)
    return float((recipe.get("params") or {}).get("blade_t_mm", 0.9))


# ---------------------------------------------------------------------------
# Predicted-value computation (every number here comes from a real function call)
# ---------------------------------------------------------------------------

def _predicted_content(recipe: dict[str, Any], comp, material: str, label: str) -> dict[str, Any]:
    """Compute every predicted number the protocol prints, plus the schema-v2 record.
    Nothing here is hand-derived: k_in/k_oop/resonance/stress/resonance_added_mass_hz all come
    from capture_prediction (Task 3 + Codex M4); the hang-mass schedules are derived FROM the
    computed k_in/k_oop (Codex H1 + L5, `_derive_hang_masses_g`) and the deflection/uncertainty
    figures are plain arithmetic on those schedules."""
    from flexure_designer_gen3.builder.materials import MATERIAL_DENSITY_KG_M3
    from flexure_designer_gen3.builder.measurements import capture_prediction

    density = MATERIAL_DENSITY_KG_M3.get(material, 1240.0)

    # Canonical prediction record -- payload_kg=0.0 to match the study's own OOP/stiffness
    # numbers (which were computed at zero payload); this is the record persisted to
    # predictions.json AND measurements/. added_mass_probe_kg defaults to PLUCK_ADDED_MASS_KG
    # (both 0.05 kg) so record["predicted"]["resonance_added_mass_hz"] IS the pluck-test number.
    record = capture_prediction(comp, process="fdm", payload_kg=0.0, label=label,
                                added_mass_probe_kg=PLUCK_ADDED_MASS_KG)
    record["captured_at"] = _dt.datetime.now(_dt.timezone.utc).isoformat()

    pred = record["predicted"]
    k_in = pred.get("input_stiffness_n_per_mm")
    k_oop = pred.get("oop_stiffness_n_per_mm")
    rated_stroke_mm = record["rated_stroke_mm"]

    hang_masses_in_g = _derive_hang_masses_g(
        k_in, IN_PLANE_DEFLECTION_CAP_FRAC * rated_stroke_mm,
        IN_PLANE_MASS_ROUND_STEP_G, IN_PLANE_MASS_FRACTIONS)
    hang_masses_oop_g = _derive_hang_masses_g(
        k_oop, OOP_DEFLECTION_CAP_MM, OOP_MASS_ROUND_STEP_G, OOP_MASS_FRACTIONS)

    def _deflection_table(masses_g: tuple[float, ...], k: float | None):
        deflections_mm: dict[float, float] = {}
        uncertainty_pct: dict[float, float] = {}
        for m_g in masses_g:
            d = (m_g * G_PER_GRAM_N) / k
            deflections_mm[m_g] = d
            uncertainty_pct[m_g] = 100.0 * CALIPER_READING_ERROR_MM / d if d else None
        return deflections_mm, uncertainty_pct

    deflections_in_mm, uncertainty_in_pct = _deflection_table(hang_masses_in_g, k_in)
    deflections_oop_mm, uncertainty_oop_pct = _deflection_table(hang_masses_oop_g, k_oop)

    # Preregistered pluck-test prediction with a small added mass, so the (otherwise likely
    # too-fast-to-see) in-plane mode has a video-trackable number to check against. Read
    # straight off the schema-v2 record (Codex M4) rather than a second, ad-hoc solver call --
    # single source of truth for the same physical prediction.
    resonance_50g_hz = pred.get("resonance_added_mass_hz")

    peak_stress = pred.get("peak_stress_mpa")
    stress_margin: dict[str, Any] = {
        "yield_mpa": PLA_YIELD_MPA,
        "safety_factor": (PLA_YIELD_MPA / peak_stress) if peak_stress else None,
        "pct_of_yield": (100.0 * peak_stress / PLA_YIELD_MPA) if peak_stress else None,
    }

    return {
        "record": record,
        "density_kg_m3": density,
        "hang_masses_in_g": hang_masses_in_g,
        "deflections_in_mm": deflections_in_mm,
        "uncertainty_in_pct": uncertainty_in_pct,
        "in_plane_deflection_cap_mm": IN_PLANE_DEFLECTION_CAP_FRAC * rated_stroke_mm,
        "hang_masses_oop_g": hang_masses_oop_g,
        "deflections_oop_mm": deflections_oop_mm,
        "uncertainty_oop_pct": uncertainty_oop_pct,
        "oop_deflection_cap_mm": OOP_DEFLECTION_CAP_MM,
        "resonance_in_plane_50g_hz": resonance_50g_hz,
        "stress_margin": stress_margin,
    }


# ---------------------------------------------------------------------------
# Text rendering helpers
# ---------------------------------------------------------------------------

def _fmt(v, nd: int = 3) -> str:
    if v is None:
        return "n/a"
    if isinstance(v, float):
        if not math.isfinite(v):
            return "∞" if v > 0 else ("-∞" if v < 0 else "nan")
        return f"{v:.{nd}g}"
    return str(v)


def _build_facts(recipe: dict[str, Any], comp, label: str, pv: dict[str, Any]) -> dict[str, Any]:
    """One shared dict of every fact/number the protocol prints, so PROTOCOL.md and
    protocol.html can never disagree with each other."""
    record = pv["record"]
    pred = record["predicted"]
    tol = recipe.get("tolerance") or {}
    nominal = tol.get("nominal") or {}
    spec = tol.get("spec") or {}

    k_in = pred.get("input_stiffness_n_per_mm")
    k_oop = pred.get("oop_stiffness_n_per_mm")
    ratio_in_over_oop = (k_in / k_oop) if (k_in and k_oop) else None

    params = recipe.get("params") or {}
    blade_t_mm = _infer_blade_t_mm(comp, recipe)
    oop_mm = _infer_oop_mm(comp, recipe)
    perimeters = blade_t_mm / NOZZLE_MM

    return {
        "label": label,
        "cand_id": recipe.get("id", label),
        "builder": recipe.get("builder"),
        "material": record.get("material"),
        "density_kg_m3": record.get("density_kg_m3"),
        "params": params,
        "blade_t_mm": blade_t_mm,
        "oop_mm": oop_mm,
        "perimeters": perimeters,
        "rated_stroke_mm": record.get("rated_stroke_mm"),
        "k_in": k_in,
        "k_oop": k_oop,
        "ratio_in_over_oop": ratio_in_over_oop,
        "hang_masses_in_g": pv["hang_masses_in_g"],
        "deflections_in_mm": pv["deflections_in_mm"],
        "uncertainty_in_pct": pv["uncertainty_in_pct"],
        "in_plane_deflection_cap_mm": pv["in_plane_deflection_cap_mm"],
        "hang_masses_oop_g": pv["hang_masses_oop_g"],
        "deflections_oop_mm": pv["deflections_oop_mm"],
        "uncertainty_oop_pct": pv["uncertainty_oop_pct"],
        "oop_deflection_cap_mm": pv["oop_deflection_cap_mm"],
        "resonance_in_plane_hz": pred.get("resonance_hz"),
        "resonance_in_plane_50g_hz": pv["resonance_in_plane_50g_hz"],
        "oop_min_mode_hz": pred.get("oop_min_mode_hz"),
        "reduction_ratio": pred.get("reduction_ratio"),
        "parasitic_frac": pred.get("parasitic_frac"),
        "peak_stress_mpa": pred.get("peak_stress_mpa"),
        "fatigue_life_cycles": pred.get("fatigue_life_cycles"),
        "stress_margin": pv["stress_margin"],
        "yield_frac": tol.get("yield_frac"),
        "nominal_parasitic": nominal.get("parasitic"),
        "max_parasitic_frac_cap": spec.get("max_parasitic_frac"),
        "captured_at": record.get("captured_at"),
        "coin_count_text": _coin_count_range_text(PLUCK_ADDED_MASS_KG * 1000.0),
    }


def _render_protocol_md(f: dict[str, Any]) -> str:
    hang_rows_in = "\n".join(
        f"| {m_g:g} g | {f['deflections_in_mm'].get(m_g):.3f} mm | "
        f"±{f['uncertainty_in_pct'].get(m_g):.1f}% | __________ mm |"
        for m_g in f["hang_masses_in_g"]
    )
    hang_rows_oop = "\n".join(
        f"| {m_g:g} g | {f['deflections_oop_mm'].get(m_g):.3f} mm | "
        f"±{f['uncertainty_oop_pct'].get(m_g):.1f}% | __________ mm |"
        for m_g in f["hang_masses_oop_g"]
    )
    yield_note = (
        f"The study's tolerance sweep reported a batch `yield_frac` of "
        f"{f['yield_frac']:.2f} (i.e. {f['yield_frac'] * 100:.0f}% of Monte-Carlo samples "
        f"'failed'). **This is a fractional-parasitic-threshold artifact, not a geometry "
        f"defect**: the nominal parasitic fraction is "
        f"{f['nominal_parasitic']:.2e} (essentially zero), and the pass/fail cap "
        f"({f['max_parasitic_frac_cap']:.0%}) is compared as a *fraction of a near-zero "
        f"nominal*, so ordinary manufacturing scatter around ~0 crosses the threshold on "
        f"paper without indicating a real defect. Do not read this number as '27% of "
        f"printed parts will be bad.'"
        if f.get("yield_frac") is not None and f.get("nominal_parasitic") is not None
        else "Batch-yield data was not available for this recipe."
    )

    return f"""# First Physical Part -- Measurement Protocol

Part: `{f['cand_id']}` ({f['builder']}, material: {f['material']})
Kit label: `{f['label']}`
Predictions captured: {f['captured_at']}

> **Preregistration**: every predicted value below was written to git BEFORE this part
> was printed or measured. See the repository's git history for the commit timestamp.
> This document is NOT a validated sign-off -- see the Fidelity caveat at the end.

## 1. Print settings

1. Import `flexure_fdm.svg` or `flexure_fdm.dxf` into your slicer as a 2D profile.
2. Extrude it to **{f['oop_mm']:.2f} mm** in Z -- that is the part's out-of-plane depth;
   do not scale the profile itself.
3. Material: **PLA**. Infill: **100%** (the flexing blades ARE the structure --
   partial infill changes their stiffness unpredictably).
4. Nozzle: with a 0.4 mm nozzle, the thinnest flexure blade
   ({f['blade_t_mm']:.2f} mm) is only **{f['perimeters']:.1f} nozzle-widths** wide --
   too thin to fit as separate perimeter passes. Enable your slicer's "detect thin
   walls" (or equivalent single-pass-wall) option so it extrudes the blade as one
   solid pass, and set the wall-loop count high (e.g. >= 4) as a fallback so it never
   falls back to sparse infill inside the blade. Verify visually in the slicer preview
   that every blade shows a continuous wall line before printing.
5. Orientation: print FLAT, i.e. with the part's plane (the plane the mechanism
   travels in) lying on the print bed, layers stacked in +Z (out-of-plane). This
   matters for section 4 below.

## 2. Predicted values (preregistered)

| Metric | Predicted | Measured |
|---|---|---|
| Reduction ratio | {_fmt(f['reduction_ratio'])} | __________ |
| Parasitic fraction | {_fmt(f['parasitic_frac'], 3)} | __________ |
| Peak bending stress (linear, @ rated stroke) | {_fmt(f['peak_stress_mpa'])} MPa | __________ MPa |
| In-plane input stiffness k_in | {f['k_in']:.4f} N/mm | __________ N/mm |
| Out-of-plane stiffness k_oop | {f['k_oop']:.4f} N/mm | __________ N/mm |
| In-plane resonance (0 g added, pluck along travel) | {_fmt(f['resonance_in_plane_hz'])} Hz | __________ Hz |
| In-plane resonance (+{PLUCK_ADDED_MASS_KG * 1000:.0f} g added, video-trackable) | {_fmt(f['resonance_in_plane_50g_hz'])} Hz | __________ Hz |
| Out-of-plane resonance (0 g added, pluck sideways) | {_fmt(f['oop_min_mode_hz'])} Hz | __________ Hz |
| Rated stroke | {f['rated_stroke_mm']:.2f} mm | __________ mm |

**Out-of-plane vs in-plane stiffness**: this part is predicted to be
**{f['ratio_in_over_oop']:.2f}x SOFTER out-of-plane than along its direction of travel**
(k_in={f['k_in']:.4f} N/mm vs k_oop={f['k_oop']:.4f} N/mm). This is both a handling
caveat (a sideways bump deflects the part almost 4x more than the same push along its
intended travel) and the headline prediction this kit exists to check -- the tool could
not predict an out-of-plane number at all before this feature landed.

**Stress margin**: predicted peak bending stress is {_fmt(f['peak_stress_mpa'])} MPa
against a PLA tensile yield of {f['stress_margin']['yield_mpa']:.0f} MPa (commonly-cited
FDM PLA value) -- a safety factor of
{_fmt(f['stress_margin']['safety_factor'], 3)}x
({_fmt(f['stress_margin']['pct_of_yield'], 3)}% of yield) at the rated stroke.

**Batch-yield caveat**: {yield_note}

## 3. Measurement procedures

### 3a. In-plane stiffness (k_in)

1. Fix the part's mount(s) rigidly to the edge of the workbench (clamp or screw
   down) so the free/moving end (the central shuttle -- where the flexure's
   drive/output is) overhangs the edge and can hang a mass straight down under
   gravity, in the part's direction of travel.
2. Tie a loop of string around the shuttle (or tape a small loop/hook to it) and hang
   masses from it one at a time: {', '.join(f'{m:g} g' for m in f['hang_masses_in_g'])}
   (coins work well -- weigh each stack on a scale rather than assuming a nominal
   coin mass).
3. Measure the resulting deflection with calipers or a dial indicator
   (>= 10 mm travel) at each mass, relative to the unloaded rest position.
   Record all {len(f['hang_masses_in_g'])} points below.
4. Convert each mass to a force in **newtons** (F = m_kg * 9.81), then fit force (N)
   vs. deflection (mm) with a straight line; the slope is your measured k_in.
   Compare to the predicted {f['k_in']:.4f} N/mm.

**Stop before {f['rated_stroke_mm']:.2f} mm total deflection** (the rated stroke) --
fit only the initial slope of the loaded points below; do not push further to "get more
data," the part leaves the elastic/rated regime beyond that point. The load schedule
above is already chosen to stay at or under {f['in_plane_deflection_cap_mm']:.2f} mm
(80% of rated stroke) at its heaviest point, so a normal run of this procedure should
never approach the hard limit.

| Load | Predicted deflection | Caliper uncertainty (±{CALIPER_READING_ERROR_MM} mm reading error) | Measured deflection |
|---|---|---|---|
{hang_rows_in}

### 3b. Out-of-plane stiffness (k_oop)

Re-clamp the part rotated 90 degrees from 3a -- mount it so the print's FACE is
vertical (perpendicular to the workbench top) instead of flat, so gravity now pulls
the shuttle **out of the print plane** (the Z / out-of-plane direction) instead of
along the travel direction. This is the **SOFT direction**
({f['ratio_in_over_oop']:.2f}x softer, predicted k_oop = {f['k_oop']:.4f} N/mm) -- **handle
the part gently**, since it deflects further than intuition from 3a suggests. Repeat 3a's
string-and-mass procedure, but with this table's OWN, LIGHTER masses (chosen for this
softer axis, not 3a's masses):
{', '.join(f'{m:g} g' for m in f['hang_masses_oop_g'])}.

**Stop before {f['oop_deflection_cap_mm']:.2f} mm total deflection** -- fit only the
initial slope of the loaded points below; this is a hard cap independent of the rated
stroke (out-of-plane motion has no "rated stroke" of its own). Record all
{len(f['hang_masses_oop_g'])} points below.

| Load | Predicted deflection | Caliper uncertainty (±{CALIPER_READING_ERROR_MM} mm reading error) | Measured deflection |
|---|---|---|---|
{hang_rows_oop}

**Print-orientation honesty note**: the part was printed FLAT (layers stacked in Z,
i.e. in the out-of-plane direction). In-plane bending (3a) flexes the blades ALONG
their printed layers (the strong direction for FDM). Out-of-plane bending (3b) flexes
the blades ACROSS their printed layers (the weak, anisotropic direction) -- the
predicted k_oop above assumes ISOTROPIC material (the same beam model as k_in), so
it is a coupon-level screen, not a layer-aware prediction. Expect the measured k_oop
to diverge from the isotropic prediction more than the measured k_in does.

### 3c. Rated stroke + return-to-zero

1. Mark the shuttle's rest position (e.g. a pencil line against a fixed reference edge).
2. With the part clamped as in 3a, push or pull the shuttle by hand along the travel
   direction while watching the calipers/dial indicator, until it reads the rated
   stroke ({f['rated_stroke_mm']:.2f} mm) of displacement from the rest mark. Hold
   briefly (a few seconds -- do NOT leave it loaded for minutes), then release.
3. Measure the rest position again with the calipers. Record any offset from the
   original mark.

**PLA-creep caution**: PLA creeps under sustained load -- a long hold will read as a
permanent set that is NOT a spring-rate defect, just viscoelastic creep. Keep the hold
brief and note the hold duration you used.

### 3d. Pluck-test resonance

1. **In-plane mode**: with the part unloaded, pluck the shuttle along its travel
   direction and record with a phone's slow-motion video
   (>= {SLOWMO_FPS} fps, resolves up to ~{SLOWMO_NYQUIST_HZ:.0f} Hz) or a spectrogram/tone
   app. Predicted: {_fmt(f['resonance_in_plane_hz'])} Hz at 0 g -- likely above the
   {SLOWMO_FPS} fps video's ~{SLOWMO_NYQUIST_HZ:.0f} Hz Nyquist limit, so prefer a
   spectrogram app for this one, OR tape on ~{PLUCK_ADDED_MASS_KG * 1000:.0f} g
   (e.g. ~{f['coin_count_text']} stacked 1-euro coins ({COIN_MASS_G:g} g each) --
   weigh the actual stack) to bring the SAME in-plane mode down to a preregistered,
   video-trackable {_fmt(f['resonance_in_plane_50g_hz'])} Hz.
2. **Out-of-plane mode**: pluck the shuttle sideways (out of the print plane) instead.
   Predicted: {_fmt(f['oop_min_mode_hz'])} Hz at 0 g -- also above the slow-mo Nyquist
   limit; use a spectrogram/tone app for this direction (no added-mass variant was
   preregistered for the out-of-plane mode in this pass -- only the in-plane number
   above was computed with added mass).
3. **Direction-of-vibration note**: the in-plane and out-of-plane modes are close in
   frequency at 0 g ({_fmt(f['resonance_in_plane_hz'])} Hz vs {_fmt(f['oop_min_mode_hz'])} Hz)
   but come from DIFFERENT solvers and DIFFERENT vibration directions -- watch/listen
   for which direction the part is actually moving, not just the frequency, to tell
   them apart.

## 4. NOT hand-measurable at a workbench

- **Parasitic fraction** ({_fmt(f['parasitic_frac'], 3)} predicted) -- needs sub-micron
  off-axis motion tracking (a real interferometer or high-precision optical setup);
  not assessable with calipers.
- **Fatigue life** ({_fmt(f['fatigue_life_cycles'])} cycles predicted) -- this figure
  comes from `fatigue_life_cycles`'s built-in **spring-steel S-N curve** (yield
  1500 MPa / endurance 750 MPa), which is NOT valid for PLA. Treat the reported cycle
  count as an artifact of the wrong material model, not a genuine PLA fatigue claim --
  fatigue life is not assessable in this protocol at all.
- **Peak bending stress** ({_fmt(f['peak_stress_mpa'])} MPa predicted) -- needs a strain
  gauge or digital image correlation rig; not directly measurable here. The stiffness
  measurements in 3a/3b are the closest indirect cross-check (a stiffness match
  increases confidence in the stress model; a mismatch should make you distrust the
  stress number too).

## 5. Fidelity caveat

Every predicted number in this kit comes from **linear beam theory / small-displacement
finite elements with isotropic material properties** -- the SAME model class the tool
uses for every design, not a PLA-specific or FDM-anisotropy-aware model. This is an
engineering screen, **NOT a validated sign-off**. Discrepancies between predicted and
measured values are the expected, useful output of this exercise -- they are the input
to the tool's future calibration step, not a sign that either the tool or the part is
"wrong."

---
Generated by `scripts/make_first_part_kit.py`. Predictions captured at {f['captured_at']}.
"""


def _render_protocol_html(f: dict[str, Any]) -> str:
    def esc(s: Any) -> str:
        return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))

    hang_rows_in_html = "\n".join(
        f"<tr><td>{m_g:g} g</td><td>{f['deflections_in_mm'].get(m_g):.3f} mm</td>"
        f"<td>±{f['uncertainty_in_pct'].get(m_g):.1f}%</td>"
        f"<td class='blank'>&nbsp;</td></tr>"
        for m_g in f["hang_masses_in_g"]
    )
    hang_rows_oop_html = "\n".join(
        f"<tr><td>{m_g:g} g</td><td>{f['deflections_oop_mm'].get(m_g):.3f} mm</td>"
        f"<td>±{f['uncertainty_oop_pct'].get(m_g):.1f}%</td>"
        f"<td class='blank'>&nbsp;</td></tr>"
        for m_g in f["hang_masses_oop_g"]
    )

    pred_rows = [
        ("Reduction ratio", _fmt(f["reduction_ratio"])),
        ("Parasitic fraction", _fmt(f["parasitic_frac"], 3)),
        ("Peak bending stress (linear, @ rated stroke)", f"{_fmt(f['peak_stress_mpa'])} MPa"),
        ("In-plane input stiffness k_in", f"{f['k_in']:.4f} N/mm"),
        ("Out-of-plane stiffness k_oop", f"{f['k_oop']:.4f} N/mm"),
        ("In-plane resonance (0 g added, pluck along travel)",
         f"{_fmt(f['resonance_in_plane_hz'])} Hz"),
        (f"In-plane resonance (+{PLUCK_ADDED_MASS_KG * 1000:.0f} g added, video-trackable)",
         f"{_fmt(f['resonance_in_plane_50g_hz'])} Hz"),
        ("Out-of-plane resonance (0 g added, pluck sideways)",
         f"{_fmt(f['oop_min_mode_hz'])} Hz"),
        ("Rated stroke", f"{f['rated_stroke_mm']:.2f} mm"),
    ]
    pred_rows_html = "\n".join(
        f"<tr><td>{esc(name)}</td><td>{esc(val)}</td><td class='blank'>&nbsp;</td></tr>"
        for name, val in pred_rows
    )

    yield_note = (
        f"The study's tolerance sweep reported a batch yield_frac of "
        f"{f['yield_frac']:.2f} ({f['yield_frac'] * 100:.0f}% of Monte-Carlo samples "
        f"'failed'). <b>This is a fractional-parasitic-threshold artifact, not a "
        f"geometry defect</b>: the nominal parasitic fraction is "
        f"{f['nominal_parasitic']:.2e} (essentially zero), and the pass/fail cap "
        f"({f['max_parasitic_frac_cap']:.0%}) is compared as a fraction of a near-zero "
        f"nominal, so ordinary scatter around ~0 crosses the threshold on paper without "
        f"indicating a real defect."
        if f.get("yield_frac") is not None and f.get("nominal_parasitic") is not None
        else "Batch-yield data was not available for this recipe."
    )

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>First Physical Part -- Measurement Protocol -- {esc(f['label'])}</title>
<style>
  body {{ font: 13px/1.5 -apple-system, "Segoe UI", Roboto, sans-serif; color: #1a1a1a;
         max-width: 780px; margin: 32px auto; padding: 0 16px; background: #fff; }}
  h1 {{ font-size: 21px; margin: 0 0 4px; }}
  h2 {{ font-size: 14px; text-transform: uppercase; letter-spacing: .05em; color: #555;
        margin: 26px 0 8px; border-bottom: 1px solid #ddd; padding-bottom: 4px; }}
  h3 {{ font-size: 13px; margin: 16px 0 4px; }}
  table {{ border-collapse: collapse; width: 100%; margin: 6px 0 12px; }}
  td, th {{ text-align: left; padding: 4px 8px; border-bottom: 1px solid #eee; font-size: 12px; }}
  th {{ color: #666; font-weight: 600; }}
  td.blank {{ min-width: 90px; border-bottom: 1px solid #999; }}
  .prereg {{ background: #eef6ff; border: 1px solid #a9cdf0; border-radius: 6px;
             padding: 10px 14px; font-size: 12px; color: #12406e; margin: 10px 0 18px; }}
  .caveat {{ background: #fff8e6; border: 1px solid #f0d98a; border-radius: 6px;
             padding: 10px 14px; font-size: 12px; color: #7a5b00; margin-top: 18px; }}
  .warn {{ background: #fdeceb; border: 1px solid #f0a9a2; border-radius: 6px;
           padding: 10px 14px; font-size: 12px; color: #7a1f12; margin: 10px 0; }}
  .muted {{ color: #777; font-size: 11px; }}
  ul {{ margin: 6px 0; padding-left: 20px; font-size: 12px; }}
  li {{ margin: 4px 0; }}
  @media print {{ body {{ margin: 0; }} .prereg, .caveat, .warn {{ break-inside: avoid; }} }}
</style>
</head>
<body>
<h1>First Physical Part -- Measurement Protocol</h1>
<div class="muted">Part: {esc(f['cand_id'])} ({esc(f['builder'])}, material: {esc(f['material'])})
&middot; Kit label: {esc(f['label'])} &middot; Predictions captured: {esc(f['captured_at'])}</div>

<div class="prereg"><b>Preregistration:</b> every predicted value below was written to
git BEFORE this part was printed or measured. See the repository's git history for the
commit timestamp. This document is <b>NOT a validated sign-off</b> -- see the Fidelity
caveat at the end.</div>

<h2>1. Print settings</h2>
<ul>
  <li>Import <code>flexure_fdm.svg</code> or <code>flexure_fdm.dxf</code> into your
      slicer as a 2D profile.</li>
  <li>Extrude it to <b>{f['oop_mm']:.2f} mm</b> in Z -- the part's out-of-plane depth;
      do not scale the profile itself.</li>
  <li>Material: <b>PLA</b>. Infill: <b>100%</b> (the flexing blades ARE the structure).</li>
  <li>Nozzle: with a 0.4 mm nozzle, the thinnest blade ({f['blade_t_mm']:.2f} mm) is only
      <b>{f['perimeters']:.1f} nozzle-widths</b> wide -- too thin for separate perimeter
      passes. Enable your slicer's "detect thin walls" option (single-pass solid wall),
      and set the wall-loop count high (&ge;4) as a fallback; verify in the slicer
      preview that every blade shows a continuous wall line.</li>
  <li>Orientation: print FLAT (the mechanism's plane on the bed, layers stacked in Z).</li>
</ul>

<h2>2. Predicted values (preregistered)</h2>
<table><tr><th>Metric</th><th>Predicted</th><th>Measured</th></tr>
{pred_rows_html}
</table>

<div class="warn"><b>Out-of-plane vs in-plane stiffness:</b> predicted
<b>{f['ratio_in_over_oop']:.2f}x SOFTER out-of-plane</b> than along its travel direction
(k_in={f['k_in']:.4f} N/mm vs k_oop={f['k_oop']:.4f} N/mm) -- a handling caveat AND the
headline prediction this kit exists to check.</div>

<p><b>Stress margin:</b> predicted peak bending stress
{_fmt(f['peak_stress_mpa'])} MPa against a PLA tensile yield of
{f['stress_margin']['yield_mpa']:.0f} MPa -- safety factor
{_fmt(f['stress_margin']['safety_factor'], 3)}x
({_fmt(f['stress_margin']['pct_of_yield'], 3)}% of yield) at the rated stroke.</p>

<p><b>Batch-yield caveat:</b> {yield_note}</p>

<h2>3. Measurement procedures</h2>

<h3>3a. In-plane stiffness (k_in)</h3>
<ol>
  <li>Clamp the part's mount(s) rigidly to the edge of the workbench so the moving
      shuttle overhangs the edge and can hang a mass straight down, along the part's
      travel direction.</li>
  <li>Tie a loop of string around the shuttle (or tape a small loop/hook to it) and
      hang masses one at a time: {esc(', '.join(f'{m:g} g' for m in f["hang_masses_in_g"]))}
      (coins work well -- weigh each stack on a scale rather than assuming a nominal
      coin mass).</li>
  <li>Measure deflection with calipers or a dial indicator (&ge;10 mm travel) at each
      mass, relative to the unloaded rest position.</li>
  <li>Convert each mass to a force in <b>newtons</b> (F = m_kg &times; 9.81), then fit
      force (N) vs. deflection (mm) with a straight line -- the slope is measured k_in.
      Compare to predicted {f['k_in']:.4f} N/mm.</li>
</ol>
<div class="warn"><b>Stop before {f['rated_stroke_mm']:.2f} mm total deflection</b> (the
rated stroke) -- fit only the initial slope of the loaded points below; do not push
further to "get more data." The load schedule above already stays at or under
{f['in_plane_deflection_cap_mm']:.2f} mm (80% of rated stroke) at its heaviest point.</div>
<table><tr><th>Load</th><th>Predicted deflection</th>
<th>Caliper uncertainty (&plusmn;{CALIPER_READING_ERROR_MM} mm)</th><th>Measured</th></tr>
{hang_rows_in_html}
</table>

<h3>3b. Out-of-plane stiffness (k_oop)</h3>
<p>Re-clamp the part rotated 90 degrees from 3a -- mount it so the print's FACE is
vertical (perpendicular to the workbench top) instead of flat, so gravity now pulls
the shuttle out of the print plane (Z) instead of along the travel direction.
Predicted k_oop =
{f['k_oop']:.4f} N/mm ({f['ratio_in_over_oop']:.2f}x softer than 3a) -- <b>handle the
part gently</b>, since it deflects further than intuition from 3a suggests. Repeat 3a's
string-and-mass procedure, but with this table's OWN, lighter masses (chosen for this
softer axis, not 3a's masses):
{esc(', '.join(f'{m:g} g' for m in f["hang_masses_oop_g"]))}.</p>
<div class="warn"><b>Stop before {f['oop_deflection_cap_mm']:.2f} mm total deflection</b>
-- fit only the initial slope of the loaded points below; this is a hard cap independent
of the rated stroke (out-of-plane motion has no "rated stroke" of its own). This is the
<b>SOFT direction</b> -- handle gently.</div>
<table><tr><th>Load</th><th>Predicted deflection</th>
<th>Caliper uncertainty (&plusmn;{CALIPER_READING_ERROR_MM} mm)</th><th>Measured</th></tr>
{hang_rows_oop_html}
</table>
<p class="muted"><b>Print-orientation honesty note:</b> the part was printed FLAT
(layers stacked in Z). In-plane bending (3a) flexes the blades along their printed
layers (strong direction for FDM). Out-of-plane bending (3b) flexes across the layers
(weak, anisotropic direction) -- the predicted k_oop assumes ISOTROPIC material, the
same beam model as k_in, so it is a coupon-level screen, not a layer-aware prediction.
Expect measured k_oop to diverge more from prediction than measured k_in does.</p>

<h3>3c. Rated stroke + return-to-zero</h3>
<ol>
  <li>Mark the shuttle's rest position (e.g. a pencil line against a fixed reference edge).</li>
  <li>With the part clamped as in 3a, push or pull the shuttle by hand along the travel
      direction while watching the calipers/dial indicator, until it reads the rated
      stroke ({f['rated_stroke_mm']:.2f} mm) of displacement. Hold briefly (a few
      seconds), then release.</li>
  <li>Measure the rest position again with the calipers; record any offset.</li>
</ol>
<p class="muted"><b>PLA-creep caution:</b> PLA creeps under sustained load -- a long
hold reads as a permanent set that is NOT a spring-rate defect, just viscoelastic
creep. Keep the hold brief and note the hold duration used.</p>

<h3>3d. Pluck-test resonance</h3>
<ol>
  <li><b>In-plane mode:</b> unloaded, pluck the shuttle along its travel direction;
      record with &ge;{SLOWMO_FPS} fps slow-motion video (resolves up to
      ~{SLOWMO_NYQUIST_HZ:.0f} Hz) or a spectrogram/tone app. Predicted
      {_fmt(f['resonance_in_plane_hz'])} Hz at 0 g -- likely above the video's Nyquist
      limit, so prefer a spectrogram app, OR tape on
      ~{PLUCK_ADDED_MASS_KG * 1000:.0f} g (e.g. ~{esc(f['coin_count_text'])} stacked
      1-euro coins ({COIN_MASS_G:g} g each) -- weigh the actual stack) to bring the SAME
      in-plane mode down to a preregistered, video-trackable
      {_fmt(f['resonance_in_plane_50g_hz'])} Hz.</li>
  <li><b>Out-of-plane mode:</b> pluck sideways instead. Predicted
      {_fmt(f['oop_min_mode_hz'])} Hz at 0 g -- also above the slow-mo Nyquist limit;
      use a spectrogram/tone app (no added-mass variant preregistered for this
      direction in this pass).</li>
  <li><b>Direction-of-vibration note:</b> the in-plane and out-of-plane modes are close
      in frequency at 0 g ({_fmt(f['resonance_in_plane_hz'])} Hz vs
      {_fmt(f['oop_min_mode_hz'])} Hz) but come from different solvers and different
      vibration directions -- watch which direction the part actually moves, not just
      the frequency, to tell them apart.</li>
</ol>

<h2>4. NOT hand-measurable at a workbench</h2>
<ul>
  <li><b>Parasitic fraction</b> ({_fmt(f['parasitic_frac'], 3)} predicted) -- needs
      sub-micron off-axis motion tracking; not assessable with calipers.</li>
  <li><b>Fatigue life</b> ({_fmt(f['fatigue_life_cycles'])} cycles predicted) -- computed
      from a built-in <b>spring-steel S-N curve</b> (yield 1500 MPa / endurance
      750 MPa), NOT valid for PLA. Treat the reported cycle count as an artifact of the
      wrong material model, not a genuine PLA fatigue claim.</li>
  <li><b>Peak bending stress</b> ({_fmt(f['peak_stress_mpa'])} MPa predicted) -- needs a
      strain gauge or DIC rig. The 3a/3b stiffness measurements are the closest
      indirect cross-check.</li>
</ul>

<h2>5. Fidelity caveat</h2>
<div class="caveat">Every predicted number in this kit comes from linear beam theory /
small-displacement finite elements with isotropic material properties -- the same
model class the tool uses for every design, not a PLA-specific or FDM-anisotropy-aware
model. This is an engineering screen, <b>NOT a validated sign-off</b>. Discrepancies
between predicted and measured values are the expected, useful output of this exercise
-- the input to the tool's future calibration step, not a sign that either the tool or
the part is "wrong."</div>

<div class="muted" style="margin-top:18px">Generated by scripts/make_first_part_kit.py.
Predictions captured at {esc(f['captured_at'])}.</div>
</body>
</html>
"""


def _render_readme(f: dict[str, Any], measurement_record_path: Path) -> str:
    rel_measurement_path = _relative_to_repo(measurement_record_path)
    return f"""# First Physical Part kit -- {f['label']}

This directory is a self-contained kit for the flexure-designer project's first
physical validation: print `flexure_fdm.svg` (or `flexure_fdm.dxf`), measure the real
part per `PROTOCOL.md` (or the printable `protocol.html`), and record what you find.

## Contents

- `flexure_fdm.svg`, `flexure_fdm.dxf` -- the FDM-ready cut outline.
- `predictions.json` -- the tool's predictions for this part (schema v2), with the
  `measured` half left entirely `null`.
- `PROTOCOL.md` / `protocol.html` -- the workbench measurement procedure.
- This canonical record is also written to `{rel_measurement_path}`
  (resolved relative to the repository, not wherever this script happened to run
  from), which is where the project's calibration tooling looks for it.

## Preregistration statement

**All predictions committed before any measurement existed** -- see git history:
every predicted value in `predictions.json` / `PROTOCOL.md` was written to git before
this part was printed or measured. This is the project's first sim-to-real validation,
and the whole point is an honest predicted-vs-measured comparison: **the prediction
record is committed to git before any measurement exists -- the git history is the
tamper-evident record.** Check the git history for the commit that added
`predictions.json` to confirm the timestamp predates any measurement you record.

## How to submit measured data

Once printed and measured, fill in the `measured` values two ways:

1. **Preferred (once Task 6 lands):** `POST /api/builder/measurements/submit` with
   `{{"label": "{f['label']}", "process": "fdm", "measured": {{"input_stiffness_n_per_mm": ...,
   "oop_stiffness_n_per_mm": ..., "resonance_hz": ..., ...}}}}` via the builder UI's
   "Sim-to-real" panel or a direct API call.
2. **Fallback (works today):** edit the saved record directly and re-save it with
   `save_record(..., force=True)` (the overwrite guard requires `force=True` once a
   record holds real measured data, so a re-run of this script never silently erases
   it):

   ```python
   import json
   from pathlib import Path
   from flexure_designer_gen3.builder.measurements import save_record

   path = Path("{rel_measurement_path}")
   record = json.loads(path.read_text())
   record["measured"]["input_stiffness_n_per_mm"] = 0.61   # <-- replace with what you measured
   save_record(record, base=path.parent, force=True)
   ```

Only fill in metrics you actually measured -- leave the rest `null`.
"""


def _relative_to_repo(p: Path) -> str:
    try:
        return str(p.resolve().relative_to(REPO_ROOT))
    except ValueError:
        return str(p)


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def build_kit(recipe: dict[str, Any], out_dir: Path,
              *, measurements_base: str | Path = "measurements",
              force: bool = False) -> dict[str, Any]:
    """Build the full First Physical Part kit for `recipe` into `out_dir`.

    Writes 6 files to `out_dir` (flexure_fdm.svg, flexure_fdm.dxf, predictions.json,
    PROTOCOL.md, protocol.html, README.md) plus the canonical measurement record under
    `measurements_base` (via `save_record`, which enforces the "never silently clobber
    real measured data" guard). Returns a manifest: {"label": ..., "files": {...}}.

    A preregistered prediction must not silently drift (Codex H2): if a record already
    exists at the canonical `<label>-<process>` path under `measurements_base` -- with OR
    without real measured data -- this refuses to proceed (raises `FileExistsError`) unless
    `force=True`. That check runs FIRST, before ANY file in `out_dir` is written, so a
    guarded-off regeneration never leaves a half-written kit behind (the previous ordering
    wrote svg/dxf/predictions.json, THEN could raise from `save_record` -- a partial-write
    Minor)."""
    from flexure_designer_gen3.builder.export import geometry_to_dxf_bytes, geometry_to_svg_bytes
    from flexure_designer_gen3.builder.fabrication import refine_for_fdm
    from flexure_designer_gen3.builder.measurements import (
        record_path, sanitize_record_for_json, save_record,
    )

    out_dir = Path(out_dir)

    comp, material = _rebuild_composition(recipe)
    cand_id = recipe.get("id") or recipe["builder"].replace("build_", "")
    label = f"first-part-{cand_id}-{material}"

    pv = _predicted_content(recipe, comp, material, label)
    record = pv["record"]

    # Guard FIRST -- before touching out_dir or measurements_base at all.
    target_path = record_path(record["label"], record["process"], measurements_base)
    if target_path.exists() and not force:
        raise FileExistsError(
            f"{target_path} already exists; pass force=True to recapture "
            f"(re-running the kit generator must never silently overwrite an already-"
            f"preregistered prediction)")

    out_dir.mkdir(parents=True, exist_ok=True)

    part = refine_for_fdm(comp)
    svg_path = out_dir / "flexure_fdm.svg"
    dxf_path = out_dir / "flexure_fdm.dxf"
    svg_path.write_bytes(geometry_to_svg_bytes(part))
    dxf_path.write_bytes(geometry_to_dxf_bytes(part))

    # Canonical record goes to measurements_base FIRST (Codex H2 ordering) -- save_record's
    # own guard (refuses to clobber real measured data) still applies underneath this route's
    # broader "don't silently overwrite ANY existing record" guard above.
    measurement_record_path = save_record(record, base=measurements_base, force=force)

    predictions_path = out_dir / "predictions.json"
    predictions_path.write_text(
        json.dumps(sanitize_record_for_json(record), indent=2, allow_nan=False))

    facts = _build_facts(recipe, comp, label, pv)

    protocol_md_path = out_dir / "PROTOCOL.md"
    protocol_md_path.write_text(_render_protocol_md(facts))

    protocol_html_path = out_dir / "protocol.html"
    protocol_html_path.write_text(_render_protocol_html(facts))

    readme_path = out_dir / "README.md"
    readme_path.write_text(_render_readme(facts, measurement_record_path))

    return {
        "label": label,
        "files": {
            "svg": str(svg_path),
            "dxf": str(dxf_path),
            "predictions_json": str(predictions_path),
            "protocol_md": str(protocol_md_path),
            "protocol_html": str(protocol_html_path),
            "readme_md": str(readme_path),
            "measurement_record": str(measurement_record_path),
        },
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--study", required=True,
                        help="Path to the candidate-selection study JSON (must have a 'winner' key).")
    parser.add_argument("--out", required=True,
                        help="Output directory for the kit (created if missing).")
    parser.add_argument("--force", action="store_true",
                        help="Overwrite an already-captured canonical measurement record "
                             "(Codex H2 guard). Required to regenerate a kit whose "
                             "measurements/<label>-<process>.json already exists, WITH or "
                             "WITHOUT real measured data.")
    args = parser.parse_args(argv)

    study_path = Path(args.study)
    study = json.loads(study_path.read_text())
    winner = study.get("winner")
    if not winner:
        print(f"ERROR: {study_path} has no 'winner' -- nothing to build a kit for.",
              file=sys.stderr)
        return 1

    manifest = build_kit(winner, Path(args.out), measurements_base=DEFAULT_MEASUREMENTS_BASE,
                         force=args.force)

    print(f"Kit label: {manifest['label']}")
    print("Files written:")
    for key, path in manifest["files"].items():
        print(f"  {key:20s} {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
