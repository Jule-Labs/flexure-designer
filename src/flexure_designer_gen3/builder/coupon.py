"""Calibration coupons sized to a hand force gauge, with the rated deflection built in as hard stops.

Sizing (this module): bisection on blade thickness so the force at the rated deflection is a
chosen fraction of the gauge's full scale. Geometry (drive tab, frame slot, hard-stop shoulders,
nut pocket, shims) lives in a separate module, `coupon_geometry.py`. Kit writer + CLI (Task 6).
"""
from __future__ import annotations

from flexure_designer._json_strict import dumps_strict
import copy, math
from dataclasses import dataclass
from flexure_designer_gen3.builder.stiffness_map import stiffness_map
from flexure_designer_gen3.builder.materials import material_props, dominant_material, COMPLIANT_MODULE_IDS
from flexure_designer_gen3.builder.dynamics_fatigue import peak_bending_stress_mpa
# Module-level (not local-to-write_kit) so `flexure_designer_gen3.builder.coupon.fabrication`
# is a patchable attribute for tests that monkeypatch the manufacturability-gate calls below.
from flexure_designer_gen3.builder import fabrication

@dataclass(frozen=True)
class GaugeSpec:
    name: str
    full_scale_n: float
    resolution_n: float
    thread: str = "M6"

AIKOH_4001 = GaugeSpec("aikoh-4001", full_scale_n=9.81, resolution_n=0.0981)
GAUGES = {"aikoh-4001": AIKOH_4001}
BLADE_MODULE_IDS = frozenset({"fixed_guided_blade", "fixed_fixed_blade"})

def set_blade_thickness(comp, thickness_mm: float, depth_mm: float | None = None):
    comp = copy.deepcopy(comp)
    for m in comp.modules:
        if m.module_id in BLADE_MODULE_IDS:
            m.parameters["thickness_mm"] = float(thickness_mm)
            if depth_mm is not None:                       # blades ALWAYS take the depth (create the key)
                m.parameters["out_of_plane_thickness_mm"] = float(depth_mm)
        elif depth_mm is not None and "out_of_plane_thickness_mm" in m.parameters:
            m.parameters["out_of_plane_thickness_mm"] = float(depth_mm)
    return comp

DEFAULT_NOTCH_SCALE = 0.8

def set_flexure_thickness(comp, blade_t_mm: float, depth_mm: float | None = None, *,
                          notch_scale: float = DEFAULT_NOTCH_SCALE):
    """Like `set_blade_thickness`, but also scales every `notch_hinge` module's
    `notch_thickness_mm` to `notch_scale * blade_t_mm` (depth already lands on notch_hinge
    modules via `set_blade_thickness`'s depth-propagation branch, since they carry their own
    `out_of_plane_thickness_mm`). For a composition whose flexure compliance comes from BOTH
    blades and necks (e.g. the compound_reducer_v1 recipe: 10 fixed_guided_blade + 2
    notch_hinge), sizing only the blades leaves the necks fixed at their as-printed thickness
    -- the weak link the caller is trying to size. Deep-copies via `set_blade_thickness`;
    never mutates `comp`."""
    comp = set_blade_thickness(comp, blade_t_mm, depth_mm)
    for m in comp.modules:
        if m.module_id == "notch_hinge":
            m.parameters["notch_thickness_mm"] = notch_scale * float(blade_t_mm)
    return comp

@dataclass(frozen=True)
class SizedCoupon:
    comp: object
    travel_axis: str
    k_travel_n_per_mm: float
    rated_deflection_mm: float
    force_at_rated_n: float
    force_fraction_of_full_scale: float
    blade_thickness_mm: float
    depth_mm: float
    peak_stress_mpa: float | None
    stress_fraction_of_yield: float | None
    dial_steps_at_rated: float
    iterations: int
    notes: tuple[str, ...]
    reference: str
    notch_thickness_mm: float | None

def _k_travel(comp, *, reference: str = "output") -> tuple[float, str]:
    sm = stiffness_map(comp, reference=reference)
    return sm.k[sm.travel_axis], sm.travel_axis

def load_recipe_composition(name: str):
    """Load a canonical recipe composition bundled under
    `flexure_designer_gen3/builder/recipes_data/<name>.json` (e.g. the June compound-lever
    reducer, `compound_reducer_v1`, whose 14.8:1 output/input stiffness ratio is the reason
    `size_for_gauge` gained a `reference` parameter -- see this module's docstring)."""
    import importlib.resources
    import json as _json
    from flexure_designer_gen3.builder.composition import composition_from_dict
    text = importlib.resources.files("flexure_designer_gen3.builder").joinpath(
        f"recipes_data/{name}.json").read_text()
    return composition_from_dict(_json.loads(text))

def _current_depth(comp, fallback: float | None) -> float:
    for m in comp.modules:
        if "out_of_plane_thickness_mm" in m.parameters:
            return float(m.parameters["out_of_plane_thickness_mm"])
    return float(fallback if fallback is not None else 3.0)

def _current_blade_thickness(comp) -> float | None:
    """The as-designed `thickness_mm` of the first blade module found (used by the DISPLAY
    coupon variant, which never runs `size_for_gauge`'s bisection and so has no `SizedCoupon`
    to read `blade_thickness_mm` off of). `None` if the composition has no blade module."""
    for m in comp.modules:
        if m.module_id in BLADE_MODULE_IDS:
            return float(m.parameters.get("thickness_mm"))
    return None

def _weakest_yield_mpa(comp) -> float:
    """The MINIMUM yield strength among the materials of `comp`'s COMPLIANT modules (Codex
    H4) — a mixed-material composition must gate on its WEAKEST participating material, not
    `dominant_material`'s majority vote. A one-PLA-blade-among-steel-blades coupon must gate
    at PLA's ~50 MPa, not steel's 1500 MPa, even though steel is the majority. Falls back to
    `dominant_material` only when no compliant module declares a material at all."""
    yields = []
    for m in comp.modules:
        if m.module_id in COMPLIANT_MODULE_IDS:
            mat = (m.parameters or {}).get("material", "spring_steel")
            try:
                yields.append(material_props(mat).yield_mpa)
            except ValueError:
                continue
    if yields:
        return min(yields)
    return material_props(dominant_material(comp)).yield_mpa


def _sub_floor_features(comp, *, process: str = "fdm") -> list[dict]:
    """Every compliant module's blade `thickness_mm` / neck `notch_thickness_mm` that sits
    BELOW the given process's FDM feature floor (`fabrication._PROCESS_FLOOR_MM[process]`) —
    Codex M1. A GAUGE-variant coupon should never produce a non-empty list here:
    `size_for_gauge`'s own `min_thickness_mm` bisection floor keeps every SIZED feature at or
    above the process floor by construction (`write_kit` asserts this). A DISPLAY-variant
    coupon prints the recipe's as-designed thickness unsized, so a thin-blade/thin-neck recipe
    (e.g. `compound_reducer_v1`'s 0.5 mm blades / 0.4 mm necks) can and does trip this.

    Returns a list of ``{"instance_id", "feature", "mm", "floor_mm"}`` dicts, one per
    (module, sub-floor parameter) pair — a module with BOTH a sub-floor `thickness_mm` and a
    sub-floor `notch_thickness_mm` (not possible today, since no module carries both) would
    contribute two entries."""
    floor = fabrication._PROCESS_FLOOR_MM[process]
    out: list[dict] = []
    for m in comp.modules:
        if m.module_id not in COMPLIANT_MODULE_IDS:
            continue
        for feature in ("thickness_mm", "notch_thickness_mm"):
            v = m.parameters.get(feature)
            if v is None:
                continue
            v = float(v)
            if v < floor:
                out.append({"instance_id": m.instance_id, "feature": feature,
                           "mm": round(v, 3), "floor_mm": floor})
    return out


DEFAULT_MAX_BLADE_THICKNESS_MM = 6.0

def size_for_gauge(comp, *, rated_deflection_mm: float = 2.0, gauge: GaugeSpec = AIKOH_4001,
                   target_fraction: float = 0.70, depth_mm: float | None = None,
                   min_thickness_mm: float = 0.8, max_thickness_mm: float = DEFAULT_MAX_BLADE_THICKNESS_MM,
                   max_stress_fraction: float = 0.5,
                   allow_unverified_stress: bool = False,
                   reference: str = "input", scale_notches: bool = True,
                   accept_fraction: tuple[float, float] = (0.6, 0.8)) -> SizedCoupon:
    d = float(rated_deflection_mm)
    target_f = target_fraction * gauge.full_scale_n
    lo_t, hi_t = min_thickness_mm, max_thickness_mm
    thicken = set_flexure_thickness if scale_notches else set_blade_thickness
    k_lo, axis = _k_travel(thicken(comp, lo_t, depth_mm), reference=reference)
    k_hi, _ = _k_travel(thicken(comp, hi_t, depth_mm), reference=reference)
    notes: list[str] = []
    capped = False
    if not (k_lo * d <= target_f <= k_hi * d):
        # Two ways to be unreachable: (a) even the THICKEST allowed blade is too soft to hit
        # the target force -- k_hi * d < target_f -- or (b) even the THINNEST allowed blade is
        # already too stiff -- k_lo * d > target_f. Only (a) gets a fallback: if the force the
        # coupon DOES reach at max_thickness_mm still lands inside the accepted gauge-fraction
        # window (`accept_fraction`), that is a usable coupon, just not the exact
        # `target_fraction` target -- return it AT max_thickness_mm instead of raising. (b) has
        # no such fallback: there is no thinner option below min_thickness_mm to fall back to.
        capped_fraction = k_hi * d / gauge.full_scale_n
        lo_frac, hi_frac = accept_fraction
        if k_hi * d < target_f and lo_frac <= capped_fraction <= hi_frac:
            capped = True
        else:
            raise ValueError(
                f"target {target_f:.2f} N at {d} mm is not reachable with blade thickness in "
                f"[{lo_t}, {hi_t}] mm; reachable force range is [{k_lo*d:.2f}, {k_hi*d:.2f}] N")
    it = 0
    if capped:
        t, k = hi_t, k_hi
        notes.append(
            f"capped at max_thickness_mm={hi_t:g} ; force fraction "
            f"{k * d / gauge.full_scale_n:.0%} (target {target_fraction:.0%} of full scale "
            f"is not reachable within blade thickness [{lo_t}, {hi_t}] mm)")
    else:
        a, b = math.log(lo_t), math.log(hi_t)
        t = math.exp(0.5 * (a + b)); k = None
        while it < 40:
            it += 1
            t = math.exp(0.5 * (a + b))
            k, _ = _k_travel(thicken(comp, t, depth_mm), reference=reference)
            if abs(k * d - target_f) / target_f < 0.005:
                break
            if k * d < target_f:
                a = math.log(t)
            else:
                b = math.log(t)
    sized_comp = thicken(comp, t, depth_mm)
    blade_report = round(t, 3)
    notch_mods = [m for m in sized_comp.modules if m.module_id == "notch_hinge"]
    if not notch_mods:
        notch_thickness = None
    elif scale_notches:
        # Derived from the SAME rounded blade_thickness_mm this SizedCoupon reports (rather
        # than re-reading sized_comp's raw, unrounded notch_thickness_mm) so the reported
        # fields agree exactly: notch_thickness_mm == notch_scale * blade_thickness_mm.
        notch_thickness = DEFAULT_NOTCH_SCALE * blade_report
    else:
        # scale_notches=False: the necks were never touched by sizing; report whatever
        # thickness the composition already carried.
        notch_thickness = float(notch_mods[0].parameters["notch_thickness_mm"])
    stress = peak_bending_stress_mpa(sized_comp, d)
    frac = None
    if stress is None:
        # Codex H4: the stress gate used to fail OPEN here (sizing succeeded with only a
        # note) — a coupon could be "approved" with no stress check ever having run. Fail
        # CLOSED by default; allow_unverified_stress=True is an explicit opt-out for a
        # caller that has already decided it doesn't need this coupon's stress ceiling.
        if not allow_unverified_stress:
            raise ValueError(
                "peak stress could not be evaluated; refusing to size without a stress check")
        notes.append("peak stress could not be evaluated (linear proxy returned None); "
                     "allow_unverified_stress=True was passed, so sizing proceeded WITHOUT a "
                     "verified stress ceiling")
    else:
        yield_mpa = _weakest_yield_mpa(sized_comp)
        frac = stress / yield_mpa
        if frac > max_stress_fraction:
            raise ValueError(
                f"peak stress {stress:.1f} MPa is {frac:.0%} of yield (> {max_stress_fraction:.0%}); "
                f"lower rated_deflection_mm or target_fraction")
    return SizedCoupon(comp=sized_comp, travel_axis=axis, k_travel_n_per_mm=k,
                       rated_deflection_mm=d, force_at_rated_n=k * d,
                       force_fraction_of_full_scale=k * d / gauge.full_scale_n,
                       blade_thickness_mm=blade_report, depth_mm=_current_depth(sized_comp, depth_mm),
                       peak_stress_mpa=stress, stress_fraction_of_yield=frac,
                       dial_steps_at_rated=k * d / gauge.resolution_n, iterations=it, notes=tuple(notes),
                       reference=reference, notch_thickness_mm=notch_thickness)

def long_parallel_guide(blade_len_mm: float = 45.0, blade_t_mm: float = 0.8, depth_mm: float = 5.0):
    """The parallel_guide example with longer blades: PLA cannot take a 2 mm stroke on the
    example's 15 mm free length (the blade's top 5 mm is buried in the stage)."""
    import dataclasses
    from flexure_designer_gen3.builder.examples import get_example
    base = get_example("parallel_guide")
    rise = blade_len_mm - 20.0            # example blades are 20 mm; stage + drive/readout move up with the tips
    mods = []
    for m in base.modules:
        if m.module_id == "fixed_guided_blade":
            p = dict(m.parameters); p.update(length_mm=blade_len_mm, thickness_mm=blade_t_mm, out_of_plane_thickness_mm=depth_mm)
            mods.append(dataclasses.replace(m, parameters=p))
        elif m.instance_id == "moving_stage":
            mods.append(dataclasses.replace(m, y_mm=m.y_mm + rise))
        else:
            mods.append(m)
    anchors = tuple(dataclasses.replace(a, y_mm=a.y_mm + rise) if a.role in ("input", "output") else a for a in base.anchors)
    return dataclasses.replace(base, modules=tuple(mods), anchors=anchors)


# ---------------------------------------------------------------------------
# Kit writer + CLI (Task 6): named recipes -> a printable, preregistered,
# gauge-sized calibration-coupon kit (geometry + schema-v3 record + protocol).
# ---------------------------------------------------------------------------

def _serpentine_recipe(material: str, depth: float):
    from flexure_designer_gen3.builder.materials import with_material
    from flexure_designer_gen3.builder.serpentine import build_serpentine
    return with_material(build_serpentine(
        {"n_folds": 3, "blade_len_mm": 24.0, "blade_t_mm": 0.9, "pitch_mm": 10.0,
         "strand_sep_mm": 18.0, "out_of_plane_mm": depth}), material)


def _parallel_guide_recipe(material: str, depth: float):
    # NOT the catalog example's 20 mm blades: those cannot take a 2 mm rated stroke in
    # PLA without tripping size_for_gauge's stress gate (max_stress_fraction=0.5) at
    # ANY reachable thickness. 45 mm blades give the bisection enough compliance
    # headroom to size down to a printable ~1.83 mm thickness at ~700 g force / ~49%
    # of yield instead (Controller resolution #2, 2026-09-08 phase0 kit task).
    from flexure_designer_gen3.builder.materials import with_material
    return with_material(long_parallel_guide(blade_len_mm=45.0, depth_mm=depth), material)


def _compound_reducer_recipe(material: str, depth: float):
    """The June hand-built `compound_reducer_v1` recipe (17 modules, 10 fixed_guided_blade
    + 2 notch_hinge), with `depth` applied to every module that carries an
    `out_of_plane_thickness_mm` (blades AND necks — the recipe's own depth, 3 mm, is a
    prototyping artifact, not the coupon's depth). Depth must be applied HERE (not left to
    `size_for_gauge`'s thickening step) because the DISPLAY variant never calls
    `size_for_gauge` at all — it prints the recipe's as-designed thicknesses at whatever
    depth this function set."""
    import dataclasses
    from flexure_designer_gen3.builder.materials import with_material

    comp = load_recipe_composition("compound_reducer_v1")
    mods = []
    for m in comp.modules:
        if "out_of_plane_thickness_mm" in m.parameters:
            p = dict(m.parameters)
            p["out_of_plane_thickness_mm"] = float(depth)
            mods.append(dataclasses.replace(m, parameters=p))
        else:
            mods.append(m)
    comp = dataclasses.replace(comp, modules=tuple(mods))
    return with_material(comp, material)


RECIPES = {
    "serpentine": _serpentine_recipe,
    "parallel_guide": _parallel_guide_recipe,
    "compound_reducer": _compound_reducer_recipe,
}


@dataclass(frozen=True)
class ScrewSpec:
    """Hand-screw drive hardware for the DISPLAY coupon variant (see `write_kit`'s
    `variant="display"`). The Ø3.4 mm clearance bore through the top band and the M3 nut
    trap on the top face are added in 3D by the controller (LLMCAD) — the 2D coupon
    geometry only carries a small hand-drilling pilot marker (`ScrewDriveSpec.marker_d_mm`
    in `coupon_geometry.py`) at the screw axis."""

    thread: str = "M3"
    pitch_mm: float = 0.5


# Per-recipe defaults + drive-hardware choices for `write_kit`. `attach` and `indicator`
# feed `coupon_geometry.coupon_part` directly; `function_tag` is descriptive metadata (not
# consumed by any gate); `default_rated_deflection_mm` / `default_depth_mm` are what
# `write_kit` falls back to when the caller passes `None`; `shims_mm` overrides
# `TabSpec.shims_mm` for the GAUGE variant (unused by the DISPLAY variant, which has no
# shims at all); `scale_notches` picks `set_flexure_thickness` (True) vs `set_blade_thickness`
# (False) for `size_for_gauge`'s bisection; `max_blade_thickness_mm` feeds
# `size_for_gauge`'s `max_thickness_mm` (`None` means `DEFAULT_MAX_BLADE_THICKNESS_MM`).
RECIPE_OPTIONS: dict[str, dict] = {
    "serpentine": {
        "attach": "output",
        "indicator": False,
        "function_tag": "guide",
        "default_rated_deflection_mm": 2.0,
        "default_depth_mm": 5.0,
        "shims_mm": (0.5, 1.0, 1.5),
        "scale_notches": True,
        "max_blade_thickness_mm": None,
        # Compact single-blade mechanism: the ring-frame base fits it fine.
        "base": "frame",
        "plate_margin_mm": 18.0,  # unused by "frame" kits
    },
    "parallel_guide": {
        "attach": "output",
        "indicator": False,
        "function_tag": "guide",
        "default_rated_deflection_mm": 2.0,
        "default_depth_mm": 5.0,
        "shims_mm": (0.5, 1.0, 1.5),
        "scale_notches": True,
        "max_blade_thickness_mm": None,
        # Compact two-blade mechanism: the ring-frame base fits it fine.
        "base": "frame",
        "plate_margin_mm": 18.0,  # unused by "frame" kits
    },
    "compound_reducer": {
        "attach": "input",
        "indicator": True,
        "function_tag": "reducer",
        # Controller-verified (2026-09-08 reducer-R3 task): 1.2 mm rated deflection trips
        # size_for_gauge's 50% stress gate at 53%; 1.0 mm sizes to blades 2.234 mm / necks
        # 1.79 mm, ~700 g force, ~47% of yield.
        #
        # Controller-verified (2026-09-08 reducer-R8 task): at 2.234 mm (the unconstrained
        # size_for_gauge result above), two blades that attach to the intermediate stage
        # (fixed_guided_blade_4/7 -> rigid_island_1) leave a wedge-shaped void at their
        # junction narrower than the 0.8 mm FDM floor -- the printer would fuse them to the
        # stage. A single-edge-perturbation sweep on blade thickness found 0 fusing gaps at
        # 1.9 mm (1 gap at 2.0 mm, 2 gaps at 2.234 mm), so 1.9 mm is now a hard cap. At 1.9 mm
        # and the old 8 mm depth the reachable force is only ~44% of full scale (below the
        # accepted 60-80% window); bumping depth to 12 mm restores k_in to ~6.41 N/mm (~654 g
        # at 1.0 mm rated deflection, ~65% of full scale) while stress stays at ~40% of PLA
        # yield (independent of depth) -- see `size_for_gauge`'s `accept_fraction` capped-
        # solution path.
        "default_rated_deflection_mm": 1.0,
        "default_depth_mm": 12.0,
        "shims_mm": (0.3, 0.6),
        "scale_notches": True,
        "max_blade_thickness_mm": 1.9,
        # 17-module, several-interior-mount mechanism: a ring frame would need long
        # carved slabs to reach every mount, so this recipe is cut from a solid slot
        # plate instead (`coupon_geometry.coupon_part(..., base="plate")`).
        "base": "plate",
        "plate_margin_mm": 18.0,
    },
}


def _shim_translated_union(shims: tuple[tuple[float, object], ...]):
    """Union of every shim outline, each translated 30 mm apart along X so they print
    as separate, non-overlapping outlines on one sheet. None if there are no shims."""
    if not shims:
        return None
    from shapely.affinity import translate
    from shapely.ops import unary_union
    polys = [translate(poly, xoff=i * 30.0) for i, (_t, poly) in enumerate(shims)]
    return unary_union(polys)


def _tap_test_predicted_hz(comp, travel_axis: str, *, payload_kg: float,
                           density_kg_m3: float) -> dict[str, float]:
    """Fail-soft predicted tap-test frequencies, keyed the same way as the (human-filled)
    `measured_hz` block: along the coupon's travel axis, and along "z" (out of the
    printed plane, from the out-of-plane lift). Each source is wrapped independently —
    a modal solve failing on one axis must never blank out the other."""
    from flexure_designer_gen3.builder.dynamics_fatigue import resonance_hz
    from flexure_designer_gen3.builder.oop_frame import verify_out_of_plane

    predicted: dict[str, float] = {}
    try:
        in_plane_hz = resonance_hz(comp, payload_kg=payload_kg, density_kg_m3=density_kg_m3)
        if in_plane_hz is not None:
            predicted[travel_axis] = in_plane_hz
    except Exception:  # noqa: BLE001 — fail-soft: a prediction gap, never a kit-build failure
        pass
    try:
        oop = verify_out_of_plane(comp, payload_kg=payload_kg, density_kg_m3=density_kg_m3)
        oop_hz = oop.get("oop_min_mode_hz") if isinstance(oop, dict) and oop.get("ok") else None
        if oop_hz is not None and travel_axis != "z":
            predicted["z"] = oop_hz
    except Exception:  # noqa: BLE001
        pass
    return predicted


def _stop_rows(stops: list[dict], measured_key: str, return_key: str, *, staged: bool = False) -> str:
    """One protocol-table row per stop. `measured_key` (`"measured_push_n"` or
    `"measured_pull_n"`) selects which direction's already-recorded value (if any) fills
    that column; `return_key` (`"measured_push_return_n"` / `"measured_pull_return_n"` —
    Codex H2: push and pull each get their own return-reading field now, not one shared
    `measured_return_n`) selects the matching return-reading column. Regenerating a kit's
    PROTOCOL.md after partial measurement shows the real number instead of a blank; an
    unmeasured stop still prints the fill-in blank.

    `staged=True` (used for the push table — Codex M6) renders rows SMALLEST-deflection-first
    (thickest shim first) regardless of the stored `stops` order, so the operator loads the
    safest point first and works up to the full-stroke point last. This is a DISPLAY-ONLY
    reorder: the canonical `stops` list (used by `predictions.json`, `labels.json`, and
    `stop_force_fit`) is never touched, and `stops[0]` there stays the full-stroke/no-shim
    point that existing consumers expect."""
    def _cell(v):
        return f"{v:.3f}" if isinstance(v, (int, float)) else "__________"

    ordered = sorted(stops, key=lambda s: s["deflection_mm"]) if staged else stops
    rows = []
    for s in ordered:
        force_g = s["predicted_force_n"] / 9.81 * 1000.0
        rows.append(
            f"| {s['shim_mm']:.1f} | {s['deflection_mm']:.2f} | {s['predicted_force_n']:.3f} | "
            f"{force_g:.0f} | {_cell(s.get(measured_key))} | {_cell(s.get(return_key))} |")
    return "\n".join(rows)


def _tap_rows(predicted_hz: dict[str, float]) -> str:
    rows = []
    for ax in ("x", "y", "z"):
        v = predicted_hz.get(ax)
        pred = f"{v:.1f}" if isinstance(v, (int, float)) else "n/a"
        rows.append(f"| {ax} | {pred} | __________ |")
    return "\n".join(rows)


def _stiffness_rows(smap) -> str:
    rows = []
    for ax, k in smap.k.items():
        unit = "N/mm" if ax in ("x", "y", "z") else "N·mm/rad"
        if ax == smap.travel_axis:
            ratio_str = "1.00 (travel)"
        else:
            ratio = smap.ratio_to_travel.get(ax)
            ratio_str = f"{ratio:.2f}" if isinstance(ratio, (int, float)) and math.isfinite(ratio) else "n/a"
        softest_str = "yes" if ax == smap.softest_axis else ""
        k_str = f"{k:.4g}" if math.isfinite(k) else "inf"
        rows.append(f"| {ax} | {k_str} {unit} | {ratio_str} | {softest_str} |")
    return "\n".join(rows)


def _screw_rows(stops: list[dict]) -> str:
    rows = []
    for s in stops:
        pred_um = s.get("predicted_output_mm")
        pred_str = f"{pred_um * 1000.0:.1f}" if isinstance(pred_um, (int, float)) else "n/a"
        rows.append(f"| {s['turns']:.2f} | {s['deflection_mm']:.3f} | {pred_str} |")
    return "\n".join(rows)


def _output_reading_rows(stops: list[dict]) -> str:
    rows = []
    for s in stops:
        pred_um = s.get("predicted_output_mm")
        pred_str = f"{pred_um * 1000.0:.1f}" if isinstance(pred_um, (int, float)) else "n/a"
        if "shim_mm" in s:
            label = f"{s['shim_mm']:.1f} mm shim / {s['deflection_mm']:.2f} mm in"
        else:
            label = f"{s['turns']:.2f} turns / {s['deflection_mm']:.3f} mm in"
        rows.append(f"| {label} | {pred_str} | __________ |")
    return "\n".join(rows)


def _render_output_reading_section(facts: dict) -> str:
    """Body (no heading) of the "Output reading" section shared by both the gauge and
    display protocol templates: fail-soft on every prediction, per-recipe approach
    instructions (a real indicator target boss vs. reading the driven stage directly), an
    indicator-zeroing instruction, a predicted-output table, and the measured-ratio formula
    (`measurements.output_ratio_fit`).

    Codex M5: the indicator target boss's standoff is IN-PLANE, along the travel axis -- the
    indicator's tip senses the boss's SIDE FACE (normal to the travel axis) THROUGH that
    clearance, not the boss's top. This section must never instruct an "approach from above"
    for the measurement direction: a lever-type indicator's tip rests on the side face, and an
    axial plunger-type indicator is aimed IN LINE with the travel axis through the
    drill-marker bore instead.
    """
    ind = facts.get("indicator")
    ratio = facts.get("predicted_ratio")
    ratio_str = f"{ratio:.2f}" if isinstance(ratio, (int, float)) and math.isfinite(ratio) else "n/a"
    if ind is not None and ind.get("target_face_center") is not None:
        tx, ty = ind["target_face_center"]
        dmx, dmy = ind["drill_marker_center"]
        axis_word = ind.get("axis") or facts.get("travel_axis")
        approach = (
            f"This coupon carries a dedicated indicator target boss on the output stage. "
            f"The {ind['standoff_mm']:.1f} mm standoff is IN-PLANE, along the travel axis "
            f"(**{axis_word}**): the indicator's tip must sense the boss's SIDE FACE (normal "
            f"to the travel axis) through that clearance, not the top of the boss. A "
            f"**lever-type** test indicator (or LVDT) rests its tip directly on that side "
            f"face at **({tx:.2f}, {ty:.2f}) mm**. If all you have is an **axial "
            f"plunger-type** indicator, hand-drill the printed Ø2 mm pilot mark on the "
            f"frame's outer face at **({dmx:.2f}, {dmy:.2f}) mm** out to Ø3.4 mm and aim the "
            f"plunger IN LINE with the travel axis, straight through that bore, so its tip "
            f"reaches the target face along the same line the boss moves in."
        )
    else:
        approach = (
            "This recipe's drive point IS the output anchor -- there is no separate target "
            "boss on this coupon. Read the output directly off the driven stage's own "
            "travel (the same face you are already loading in the push/pull or screw-drive "
            "section above)."
        )
    return f"""{approach}

**Zero the indicator at rest before each series** (no load applied on the coupon) and
record the unloaded reading as `coupon.indicator_zero_mm` -- every measured output
reading below is interpreted relative to that baseline, not to an arbitrary indicator
start point.

The measured reduction ratio is the least-squares slope through the origin of EFFECTIVE
input deflection vs. baseline-corrected measured output deflection, inverted:
`measured_ratio = 1 / (sum(input_i * output_i) / sum(input_i**2))`
(`measurements.output_ratio_fit`, `output_ratio_fit_detail` for the full fit detail) --
compare against the tool's predicted ratio **{ratio_str}**.

| Input step | Predicted output (µm) | Measured output (mm) |
|---|---|---|
{_output_reading_rows(facts['stops'])}
"""


def _mounting_holes_str(facts: dict) -> str:
    return ", ".join(f"({x:.2f}, {y:.2f}) mm" for x, y, _d in facts["mounting_holes"])


def _coord_frame_note(facts: dict) -> str:
    """One sentence pinning every coordinate this protocol prints (indicator target, drill
    marker, push face / screw pad, mounting holes) to the SAME frame as the fabrication
    files: `coupon.dxf` / `coupon.svg`. Plate-mode kits (`base="plate"`) are built on a
    TIGHTENED slot-plate stock (see `coupon_geometry.tighten_envelope`) whose own origin sits
    near the plate's lower-left corner, not the original (pre-tighten) composition's frame --
    an operator reading a coordinate off this document must use the plate's frame, never the
    composition the recipe started from."""
    if facts.get("base") == "plate":
        origin = "the plate's lower-left corner region (after `tighten_envelope`)"
    else:
        origin = "the frame's own lower-left corner region"
    return (
        f"All coordinates printed in this document -- indicator target, drill marker, "
        f"push face / screw pad, mounting holes -- are in the `coupon.dxf` / `coupon.svg` "
        f"frame, origin at {origin}."
    )


def _mounting_body(facts: dict) -> str:
    """Shared body (no heading) of the "Mounting" section for both protocol templates
    (Codex H1): standoffs (or an aperture) only -- NEVER a flat bolt-down, which would rub or
    lock the moving islands against the mounting plate, since they are coplanar with the
    frame/plate's underside -- plus a mandatory lift test before any measurement.

    `hole_note` prints the coupon's REAL mounting-hole diameter (frame kits: 3.4 mm; plate
    kits: 3.2 mm, `fabrication.default_mounting_holes`'s own default) instead of a hardcoded
    value (Codex L1), with a reaming note when it is under 3.4 mm (the M3 clearance size)."""
    d = facts.get("mounting_hole_diameter_mm")
    d_str = f"{d:.2f}" if isinstance(d, (int, float)) else "3.40"
    ream = ("" if isinstance(d, (int, float)) and d >= 3.4
            else " -- ream to Ø3.4 mm for M3 clearance if tight")
    if facts.get("variant") == "gauge":
        orient = (
            f"Orient the part so the gauge's axis of travel lines up EXACTLY with the "
            f"coupon's travel axis (**{facts['travel_axis']}**); loading off-axis reads a "
            f"stiffer or softer number than the part's true in-line stiffness."
        )
    else:
        orient = f"The coupon's travel axis is **{facts['travel_axis']}**."
    return f"""Bolt the coupon through its {facts['n_holes']} frame mounting holes (Ø{d_str} mm,
sized for an M3 screw with clearance{ream}) onto **standoffs at least 5 mm tall** (M3
hex standoffs, or the printed jig `jig.stl` when this kit includes one) -- or suspend
it over an aperture in the mounting plate wide enough to clear the whole part. **Never
bolt this coupon flat down onto a solid plate**: the moving islands are coplanar with
the underside of the frame/plate, and a flat mount will rub or lock them before you
ever take a reading. {orient}

Mounting hole centres: {_mounting_holes_str(facts)}.

{_coord_frame_note(facts)}

**Lift test -- do this before any measurement.** Once mounted, gently push the
shuttle/stage by hand through a small fraction of its travel and let go. Confirm it
returns freely on its own: no rubbing, no catching, no drag against the mounting
surface. If it does not return freely, something is touching that should not be --
recheck the standoff height or aperture clearance before taking any reading.
"""


def _thin_features_block(facts: dict) -> str:
    """A "THIN FEATURES" block inserted at the top of "## 1. Print settings" (Codex M1) when
    this coupon carries any compliant-module feature (blade `thickness_mm` / neck
    `notch_thickness_mm`) below the FDM process floor -- e.g. a DISPLAY-variant coupon printed
    at the recipe's as-designed thickness instead of `size_for_gauge`'s floor-respecting
    bisection. Empty string when there is nothing sub-floor (always empty for the GAUGE
    variant -- `size_for_gauge`'s own `min_thickness_mm` floor keeps every sized feature at or
    above the process floor by construction; `write_kit` asserts this)."""
    features = facts.get("sub_floor_features") or ()
    if not features:
        return ""
    detail = "; ".join(
        f"{f['instance_id']} {f['feature']} = {f['mm']:.2f} mm (floor {f['floor_mm']:.2f} mm)"
        for f in features)
    return (
        f"**THIN FEATURES** -- {len(features)} feature(s) below the FDM process floor: "
        f"{detail}. These are below the process floor; print with **single-wall / thin-wall "
        f"mode** and **100% infill**. Verify every blade shows a continuous wall in the "
        f"slicer preview -- the June 2026 part printed successfully at exactly these sizes "
        f"with that setting.\n\n"
    )


def _plate_print_line(facts: dict) -> str:
    """The extra "Plate" print-setting line for `base="plate"` kits (Codex-flagged gap: a
    solid-plate coupon's slots ARE the flexure, and the moat is often the narrowest gap in
    the whole part -- both need calling out separately from the frame-kit print settings
    above). Empty string for `base="frame"` kits."""
    if facts.get("base") != "plate":
        return ""
    moat = facts.get("moat_mm")
    moat_str = f"{moat:.2f}" if isinstance(moat, (int, float)) else "the"
    return (
        f"\n**Plate**: this coupon is cut from a solid plate, not a ring frame -- the carved "
        f"slots (the motion moat around each moving body) ARE the flexure. Print **100% "
        f"infill**, FLAT, at the same **{facts['depth_mm']:.2f} mm** depth as item "
        f"1 above. The narrowest gap anywhere in the part is the **{moat_str} mm** moat "
        f"width -- pick a slicer profile (nozzle diameter, wall/perimeter count) that can "
        f"actually resolve a gap that small, or the moat will print filled in and the "
        f"mechanism will not move.\n"
    )


def _manufacturing_warning_block(facts: dict) -> str:
    """A `MANUFACTURING WARNING` block prepended to `PROTOCOL.md` / `README.md` (reducer-R8;
    extended by Codex H3) when this kit was written with `allow_manufacturing_defects=True`
    OVER a real manufacturability-gate finding: sub-floor fusing voids, blade-root burial
    > 0.2 mm, a dropped-mechanism island from slot-plate refinement, and/or incomplete
    blade-root burial coverage. Empty string when there is nothing overridden -- the normal,
    gate-clean case."""
    if not facts.get("manufacturing_defects_overridden"):
        return ""
    n_gaps = len(facts.get("fusing_gaps") or ())
    max_burial = facts.get("max_burial_mm", 0.0)
    extra_bits = []
    dropped_area = facts.get("dropped_mechanism_area_mm2")
    if dropped_area:
        ids = ", ".join(facts.get("dropped_mechanism_ids") or ()) or "unknown"
        extra_bits.append(
            f"**{dropped_area:.2f} mm²** of mechanism area dropped during slot-plate "
            f"refinement (instance(s): {ids})")
    missing_coverage = facts.get("missing_burial_coverage_ids") or ()
    if missing_coverage:
        extra_bits.append(
            f"blade-root burial coverage missing for mount(s) **{', '.join(missing_coverage)}**")
    extra_str = (" " + "; ".join(extra_bits) + ".") if extra_bits else ""
    return (
        "MANUFACTURING WARNING -- this kit was generated with "
        "`allow_manufacturing_defects=True` OVER a real manufacturability-gate finding: "
        f"**{n_gaps}** sub-floor fusing gap(s) (voids narrower than the 0.8 mm FDM floor -- "
        "see `labels.json`'s `fusing_gaps`) and/or blade-root burial up to "
        f"**{max_burial:.2f} mm** (see `blade_root_burial_mm`), beyond the 0.2 mm this "
        "coupon's beam-model predictions assume for a clamped root." + extra_str + " The "
        "printed part is expected to diverge from the predictions below at the affected "
        "locations -- treat this as a known, accepted defect, not a design that has been "
        "fixed.\n\n---\n\n"
    )


def _endurance_text(facts: dict) -> str:
    """The registry's endurance value for the push-test caveat, or that there is none (#22)."""
    if facts["fatigue_endurance_mpa"] is None:
        return (f"the material registry has no supported\nendurance value for "
                f"{facts['material']}. ")
    return (f"the material registry's own PLACEHOLDER fatigue\n(endurance) strength for "
            f"{facts['material']} is only {facts['fatigue_endurance_mpa']:.0f} MPa,\n"
            "well below that full-stroke stress. ")


def _render_protocol_md(facts: dict) -> str:
    shim_list_str = ", ".join(f"{t:.1f}" for t in facts["shims_mm"])
    # Staged-loading order (Codex M6): thickest shim (smallest deflection) first.
    shim_list_str_desc = ", ".join(f"{t:.1f}" for t in sorted(facts["shims_mm"], reverse=True))
    full_scale_g = facts["gauge"]["full_scale_n"] / 9.81 * 1000.0
    return f"""{_manufacturing_warning_block(facts)}# Coupon calibration protocol -- {facts['name']} ({facts['material']})

Kit label: `{facts['label']}`
Gauge: {facts['gauge']['name']} (full scale {facts['gauge']['full_scale_n']:.2f} N /
{full_scale_g:.0f} g, {facts['gauge']['resolution_n']:.4f} N per dial step,
{facts['gauge']['thread']} male shaft)
Predictions captured: {facts['captured_at']}

> **Preregistration**: every predicted value below was written to git BEFORE this
> coupon was printed or measured. Check the git history for the commit that added
> `predictions.json` to confirm the timestamp predates any measurement you record.

## 1. Print settings

{_thin_features_block(facts)}1. Import `coupon.svg` (or `coupon.dxf`) into your slicer as a 2D profile and extrude
   to **{facts['depth_mm']:.2f} mm** in Z -- the coupon's out-of-plane depth. Do not
   scale the profile itself.
2. Also print the {len(facts['shims_mm'])} shims from `shims.svg` / `shims.dxf` -- one
   outline per shim, translated 30 mm apart on the sheet (see `labels.json`'s
   `shim_positions` for which outline is which thickness: {shim_list_str} mm). Print
   each shim AT ITS OWN thickness in Z -- the shim thickness IS the calibration point,
   not just a spacer.
3. Material: **PLA**. Infill: **100%** for the coupon part (the flexing blade IS the
   structure -- partial infill changes its stiffness unpredictably). Print FLAT: the
   part's plane lies on the print bed, layers stacked in +Z.
4. Blade thickness: **{facts['blade_thickness_mm']:.3f} mm** -- verify in your
   slicer's preview that every blade shows a continuous wall line, not sparse infill.
5. Blade-root burial (as-printed clamp offset): max **{facts['max_burial_mm']:.2f} mm**;
   sub-floor voids: **{len(facts['fusing_gaps'])}**. This is the tool's own manufacturability
   check on the printed part's grounded blade roots and the gaps between neighbouring
   members -- both must be small for the beam-model predictions in this document to describe
   what actually comes off the printer (see `labels.json`'s `blade_root_burial_mm` /
   `fusing_gaps` for the full per-blade / per-gap detail).
{_plate_print_line(facts)}
## 2. Gap check (before any loading)

The push and pull hard-stop gaps are **{facts['gap_push_mm']:.2f} mm** and
**{facts['gap_pull_mm']:.2f} mm** by construction -- both equal the rated deflection
({facts['rated_deflection_mm']:.2f} mm). Before loading the part, measure BOTH gaps on
the printed part with a feeler gauge (a set of feeler-gauge blades, or shim stock of
known thickness) and write down what you get: FDM tolerances shift both faces, and
this is the kit's first predicted-vs-measured check.

- Predicted push gap: {facts['gap_push_mm']:.2f} mm -- measured: __________ mm
- Predicted pull gap: {facts['gap_pull_mm']:.2f} mm -- measured: __________ mm

## 3. Mounting

{_mounting_body(facts)}
## 4. Push test

**Before any push**: fit a flat compression tip of **at least 10 mm diameter** to the
{facts['gauge']['thread']} gauge shaft. The M6 nut pocket's shaft channel through the end
face is only {facts['shaft_channel_mm']:.1f} mm wide -- the BARE 6 mm shaft is narrower than
that channel and fits straight through it. **Never push the bare 6 mm shaft against the
drive tab**: it will poke through the {facts['shaft_channel_mm']:.1f} mm channel and load the
pocket wall (or the threads) instead of the tab's push face, giving a meaningless reading (or
damaging the part). Only the compression-tipped shaft -- wide enough to land on solid head
material on both sides of the channel -- may touch the push face, centred at
**({facts['push_face_center'][0]:.2f}, {facts['push_face_center'][1]:.2f}) mm** (`coupon.dxf`
frame; see section 3's coordinate-frame note).

With the compression tip fitted, load the shim ladder **staged from the smallest deflection
to the largest**: thickest shim first ({shim_list_str_desc} mm), ending with no shim (the
full {facts['rated_deflection_mm']:.2f} mm rated deflection). This order means a problem --
PLA creep, a hard stop that doesn't seat, a blade taking a permanent set -- shows up at the
smallest, safest load BEFORE you commit to the full-stroke reading, instead of the other way
around. For each shim in turn, thread the shaft in against the drive tab's push face and
advance it until the outer shoulder just touches its hard stop (you will feel the stop; do
not force past it). Read the dial, hold for < 3 s (a longer hold lets PLA creep and biases
the reading low), then release smoothly and read the RETURN value (it should return close to
zero; a large offset flags backlash or plastic set). **Stop the sequence -- do not advance to
the next (larger-deflection) shim -- if the return reading drifts**: that is a sign of
permanent set, not elastic noise. Record all {len(facts['stops'])} points:

| Shim (mm) | Deflection (mm) | Predicted force (N) | Predicted force (g) | Measured push (N) | Measured return (N) |
|---|---|---|---|---|---|
{_stop_rows(facts['stops'], 'measured_push_n', 'measured_push_return_n', staged=True)}

**Sacrificial first coupon**: at the full rated deflection this coupon reaches
{facts['peak_stress_mpa']:.1f} MPa -- {facts['stress_fraction_of_yield']:.0%} of
{facts['material']}'s nominal, uncalibrated isotropic yield strength
({facts['yield_mpa']:.0f} MPa) -- and {_endurance_text(facts)}Repeated full-stroke loading has **not** been established
as safe on this part. Measure each point **once**; treat this coupon as sacrificial, not as a
fixture to load over and over.

## 5. Pull test

Drop an M6 hex nut ({facts['nut_af_mm']:.1f} mm across flats x {facts['nut_t_mm']:.1f} mm
thick) into the head's nut pocket, then thread the {facts['gauge']['thread']} gauge
shaft in from the tip until it engages the nut. Pull back through the same shim ladder
as the push test, staged in the SAME order -- thickest shim (smallest deflection) first,
ending with no shim (the full rated deflection) -- reading the dial at each hard stop
and on release exactly as in section 4. Record:

| Shim (mm) | Deflection (mm) | Predicted force (N) | Predicted force (g) | Measured pull (N) | Measured return (N) |
|---|---|---|---|---|---|
{_stop_rows(facts['stops'], 'measured_pull_n', 'measured_pull_return_n', staged=True)}

## 6. Tap test (indicative, not a verification of the stiffness map)

Using a phone spectrum-analyzer app (any FFT/spectrogram app that shows a live
frequency peak), gently tap the MOUNTED coupon -- not the gauge -- along each of the
three lab axes in turn (x, y, z) and record the peak frequency each tap excites.

**What this test can and cannot tell you**: the predicted frequencies below are the LOWEST
in-plane mode and the LOWEST out-of-plane-classified mode from the tool's beam model, not a
per-axis-tap prediction. A real tap along x, y, or z generally excites several modes at once,
and a single spectrum-analyzer peak after a tap does not by itself identify WHICH mode it is.
Even a close frequency match does not "verify" the stiffness map: a squared frequency ratio
equals a stiffness ratio only when the two modes being compared share the same effective
modal mass, which a hand tap does not establish. Treat agreement as an encouraging,
**indicative** data point -- not as confirmation that any particular axis's stiffness is
correct.

| Axis | Predicted (Hz) | Measured (Hz) |
|---|---|---|
{_tap_rows(facts['predicted_hz'])}

Predicted values come from the tool's stiffness map at this coupon's output anchor
(beam-linear-isotropic fidelity) plus the out-of-plane modal lift where available;
"n/a" means that axis's frequency could not be predicted at this fidelity, not that
the axis is expected to be silent.

| Axis | k (N/mm or N·mm/rad) | Ratio to travel axis | Softest? |
|---|---|---|---|
{_stiffness_rows(facts['stiffness_map'])}

Softest axis: **{facts['stiffness_map'].softest_axis}** (travel axis:
**{facts['stiffness_map'].travel_axis}**).

## 7. Output reading

{_render_output_reading_section(facts)}

## 8. Record

Fill in every `__________` above, then transfer the SAME numbers into
`predictions.json`'s `coupon` block (`measured_push_n` / `measured_push_return_n` per push
stop, `measured_pull_n` / `measured_pull_return_n` per pull stop, `measured_gap_push_mm` /
`measured_gap_pull_mm`, `tap_test.measured_hz`, `stops[*].measured_output_mm` and
`indicator_zero_mm` from section 7), and re-save with
`measurements.save_record(record, base="measurements", force=True)` (the
overwrite guard requires `force=True` once a record holds real measured data). Leave any
field you did not measure as `null` -- never invent a number to fill a blank.

## Fidelity caveat

Every predicted number above comes from the tool's `beam-linear-isotropic` fidelity
tier (2D Euler-Bernoulli beam elements in-plane, a linear 3D frame lift out-of-plane)
-- a small-deflection LINEAR model, not a nonlinear FDM material model. Treat
agreement within roughly 20-30% as a healthy first calibration point, not evidence the
model is exact; treat a sign error, an order-of-magnitude miss, or a part that did not
survive assembly as a gate finding, not measurement noise.
"""


def _screw_edge_word(facts: dict) -> str:
    """Which plate/frame edge band the screw bore passes through, derived from this coupon's
    own travel axis + direction (`coupon_geometry.CouponGeometry.direction`): the drive band
    sits on the SAME side of the envelope as the drive anchor, i.e. the far edge the tab/screw
    pushes AWAY from the mechanism towards. `direction == -1` is the lower/left edge (envelope
    minimum side); `direction == +1` is the upper/right edge (envelope maximum side)."""
    axis, direction = facts["travel_axis"], facts["direction"]
    if axis == "y":
        return "lower" if direction < 0 else "upper"
    return "left" if direction < 0 else "right"


def _render_protocol_md_display(facts: dict) -> str:
    screw = facts["screw"]
    pitch = screw["pitch_mm"]
    quarter_mm = 0.25 * pitch
    max_turns = facts["rated_deflection_mm"] / pitch if pitch else 0.0
    edge_word = _screw_edge_word(facts)
    mid_depth_mm = facts["depth_mm"] / 2.0
    return f"""{_manufacturing_warning_block(facts)}# Coupon calibration protocol -- {facts['name']} ({facts['material']}) -- DISPLAY variant

Kit label: `{facts['label']}`
Predictions captured: {facts['captured_at']}

**This is the DISPLAY variant**: a hand-screw-driven demonstrator coupon, not a
force-gauge calibration coupon. There is no gauge and no shim ladder -- the input is set
by counting screw turns, and the blades/necks are printed at the recipe's AS-DESIGNED
thickness ({facts['blade_thickness_mm']:.3f} mm), not gauge-sized.

> **Preregistration**: every predicted value below was written to git BEFORE this
> coupon was printed. Check the git history for the commit that added
> `predictions.json` to confirm the timestamp predates any measurement you record.

## 1. Print settings

{_thin_features_block(facts)}1. Import `coupon.svg` (or `coupon.dxf`) into your slicer as a 2D profile and extrude to
   **{facts['depth_mm']:.2f} mm** in Z -- the coupon's out-of-plane depth. Do not scale
   the profile itself.
2. Material: **PLA**. Infill: **100%** for the coupon part (the flexing blades/necks ARE
   the structure). Print FLAT: the part's plane lies on the print bed, layers stacked in
   +Z.
3. Blade thickness: **{facts['blade_thickness_mm']:.3f} mm** -- verify in your slicer's
   preview that every blade shows a continuous wall line, not sparse infill.
4. Blade-root burial (as-printed clamp offset): max **{facts['max_burial_mm']:.2f} mm**;
   sub-floor voids: **{len(facts['fusing_gaps'])}** (see `labels.json`'s
   `blade_root_burial_mm` / `fusing_gaps` for the per-blade / per-gap detail).
{_plate_print_line(facts)}
## 2. Mounting

{_mounting_body(facts)}
## 3. Screw drive

Drive hardware: **{screw['thread']} x {pitch:.1f}**, through the plate's **{edge_word} edge
band** (the drive-side band, derived from this coupon's travel axis **{facts['travel_axis']}**
and direction), with a captive nut in a trap open to the top face. A **30 mm M3 × 0.5** screw
reaches the push pad with the nut seated. The bore sits at mid-depth, **z = {mid_depth_mm:.2f}
mm** (half this coupon's {facts['depth_mm']:.2f} mm out-of-plane depth). Both the bore and
the nut trap are added in 3D by the controller (LLMCAD); the 2D `coupon.svg` / `.dxf` profile
carries only a small hand-drilling pilot marker at the screw axis, at
**({facts['screw_axis_center'][0]:.2f}, {facts['screw_axis_center'][1]:.2f}) mm**, on the
frame's outer face. The push pad's own face sits at
**({facts['screw_pad_face_center'][0]:.2f}, {facts['screw_pad_face_center'][1]:.2f}) mm**
(both in the `coupon.dxf` frame; see section 2's coordinate-frame note).

A quarter turn of the screw advances the input by **{quarter_mm * 1000.0:.1f} µm**
({quarter_mm:.3f} mm). Approach the zero position GENTLY -- back the screw off until you
feel it just touch the push pad's face, then start counting quarter turns from there.
**Stop at {facts['rated_deflection_mm']:.2f} mm of input travel** ({max_turns:.2f} turns
at this pitch) -- do not drive past it.

| Turns | Input deflection (mm) | Predicted output (µm) |
|---|---|---|
{_screw_rows(facts['stops'])}

## 4. Output reading

{_render_output_reading_section(facts)}

## 5. Record

Fill in every `__________` above, then transfer the same numbers into
`predictions.json`'s `coupon.stops[*].measured_output_mm` and `coupon.indicator_zero_mm`,
and re-save with `measurements.save_record(record, base="measurements", force=True)` (the overwrite guard
requires `force=True` once a record holds real measured data). Leave any field you did
not measure as `null` -- never invent a number to fill a blank.

## Fidelity caveat

Every predicted number above comes from the tool's `beam-linear-isotropic` fidelity
tier (2D Euler-Bernoulli beam elements in-plane, a linear 3D frame lift out-of-plane) --
a small-deflection LINEAR model, not a nonlinear FDM material model, and this variant
was NEVER stress-gated by `size_for_gauge` (no sizing runs for a display coupon). Treat
agreement within roughly 20-30% as a healthy first calibration point, not evidence the
model is exact.
"""


def _render_readme_md(facts: dict) -> str:
    variant = facts["variant"]
    if variant == "gauge":
        variant_line = (
            "**Variant: gauge** -- a hand-force-gauge-sized calibration coupon (push/pull "
            "shim ladder, stress-gated by `size_for_gauge`)."
        )
        workflow_line = (
            "print `coupon.svg` (or `coupon.dxf`) plus the shims from `shims.svg` / "
            "`shims.dxf`, measure the real part per `PROTOCOL.md`, and record what you find."
        )
        outline_note = "drive tab, hard-stop shoulders, nut pocket, frame mounting holes"
        shims_contents = (
            f"- `shims.svg`, `shims.dxf` -- the {len(facts['shims_mm'])} hard-stop shims "
            f"({', '.join(f'{t:.1f} mm' for t in facts['shims_mm'])}), one outline per shim.\n"
        )
    else:
        variant_line = (
            "**Variant: display** -- a hand-screw-driven demonstrator coupon: NO gauge, NO "
            "shims, as-designed (not gauge-sized) thickness."
        )
        workflow_line = (
            "print `coupon.svg` (or `coupon.dxf`), drive it with a hand screw per "
            "`PROTOCOL.md`, and record the output reading you find."
        )
        outline_note = "screw-drive push pad, drill marker, frame mounting holes"
        shims_contents = ""
    return f"""{_manufacturing_warning_block(facts)}# Calibration coupon kit -- {facts['label']}

{variant_line}

This directory is a self-contained calibration-coupon kit for the flexure-designer
project's calibration loop: {workflow_line}

## Contents

- `coupon.svg`, `coupon.dxf` -- the FDM-ready coupon outline ({outline_note}).
{shims_contents}- `predictions.json` -- the tool's predictions for this coupon (schema v3), with the
  `measured` half and every `coupon.stops[*].measured_*` field left entirely `null`.
- `PROTOCOL.md` -- the workbench measurement procedure.
- `labels.json` -- the same numbers `PROTOCOL.md` prints, in machine-readable form.
- This canonical record is also written to
  `measurements/{facts['label']}-fdm.json` (resolved relative to the repository, not
  wherever this kit happened to be generated from), which is where the project's
  calibration tooling looks for it.

## Preregistration statement

**All predictions committed before any measurement existed** -- see git history:
every predicted value in `predictions.json` / `PROTOCOL.md` was written to git before
this coupon was printed or measured. The whole point of this kit is an honest
predicted-vs-measured comparison: **the prediction record is committed to git before
any measurement exists -- the git history is the tamper-evident record.** Check the
git history for the commit that added `predictions.json` to confirm the timestamp
predates any measurement you record.

## How to submit measured data

Edit the saved record directly and re-save it with `save_record(..., force=True)`
(the overwrite guard requires `force=True` once a record holds real measured data, so
regenerating this kit never silently erases it):

```python
import json
from pathlib import Path
from flexure_designer_gen3.builder.measurements import save_record

path = Path("measurements/{facts['label']}-fdm.json")
record = json.loads(path.read_text())
record["coupon"]["stops"][0]["measured_push_n"] = 6.9   # <-- replace with what you measured
save_record(record, base=path.parent, force=True)
```

Only fill in the fields you actually measured -- leave the rest `null`.
"""


def write_kit(name: str, out_dir, *, material: str = "pla",
             rated_deflection_mm: float | None = None, depth_mm: float | None = None,
             gauge: GaugeSpec = AIKOH_4001, measurements_base="measurements",
             force: bool = False, variant: str = "gauge",
             allow_manufacturing_defects: bool = False) -> dict:
    """Build a self-contained, PREREGISTERED calibration-coupon kit for `name` (one of
    `RECIPES`) under `out_dir`: geometry (SVG + DXF), a schema-v3 predictions record (also
    saved under `measurements_base`, per the project's predicted-before-measured convention
    -- see `measurements.save_record`), a human-readable `PROTOCOL.md`, a machine-readable
    `labels.json`, and a `README.md`.

    `variant`:
    - `"gauge"` (default) -- today's hand-force-gauge-sized coupon: `size_for_gauge`
      bisects blade (and, per `RECIPE_OPTIONS[name]["scale_notches"]`, neck) thickness so
      the force at `rated_deflection_mm` lands at ~70% of the gauge's full scale, gated by
      a stress ceiling. Drive hardware is a push/pull tab against a shim ladder
      (`coupon_geometry.coupon_part(..., drive="tab")`); writes `shims.svg` / `shims.dxf`.
    - `"display"` -- a hand-screw-driven demonstrator: NO sizing at all (keeps the
      recipe's as-designed thickness), driven by a hand screw counted in quarter turns
      instead of a shim ladder (`drive="screw"`); no gauge, no shims, not stress-gated.

    `rated_deflection_mm` / `depth_mm` default to `RECIPE_OPTIONS[name]` when `None`: the
    gauge variant uses `default_rated_deflection_mm`; the display variant always defaults
    the deflection to 2.0 mm regardless of recipe (it is never stress-gated, so there is no
    per-recipe safe ceiling to default to) but still uses the recipe's `default_depth_mm`.
    `attach` (which anchor the drive welds to) and `indicator` (whether an indicator/LVDT
    target boss is added on the OTHER anchor) also come from `RECIPE_OPTIONS[name]`, not a
    `write_kit` parameter -- they are a property of the recipe's kinematics (a reducer needs
    to read its OUTPUT while driving its INPUT; a 1:1 guide's drive point IS the output),
    not a per-call choice. Likewise `base` (`"frame"` or `"plate"`, `coupon_geometry.coupon_part`'s
    fabrication substrate) and `plate_margin_mm` come from `RECIPE_OPTIONS[name]` -- a property
    of the recipe's own module count/interior-mount layout (a compact single/two-blade
    mechanism fits a ring frame; a several-interior-mount mechanism like `compound_reducer`
    needs a solid slot plate instead), not a per-call choice. `plate_margin_mm` is unused by
    `"frame"` recipes. In `"plate"` mode, `default_mounting_holes` is never called and
    `base_comp.mounting_holes` is never overwritten -- `coupon_part` computes its own four
    corner holes against the tightened plate stock, and `write_kit` reads them back off the
    returned `CouponGeometry.mounting_holes` (already in the DXF/SVG coordinate system) for
    the manifest and the record's `coupon.mounting_holes` instead.

    After `coupon_part` builds the real part, `write_kit` runs a manufacturability gate with
    FOUR findings (Codex H3 added the last two):
    `fabrication._find_fusing_gaps(g.part, 0.8)` (sub-0.8mm-floor interior voids the FDM
    process will fuse shut); `fabrication.blade_root_burial_mm` (how far each mount-clamped
    blade's root is embedded in ground beyond its modelled clamp point -- must stay <= 0.2 mm
    for the kit's beam-model predictions to describe the printed part); a dropped-mechanism
    island from slot-plate refinement (`getattr(g, "dropped_mechanism_area_mm2", None) > 0.5`
    -- read via `getattr` so this works whether or not `CouponGeometry` carries the field);
    and incomplete blade-root burial coverage (a mount with a real
    `fabrication.mount_root_directions` direction -- i.e. a blade end sits on it -- but no
    matching row in `blade_root_burial_mm`). Any finding raises `ValueError` (naming the
    specific defect) and refuses to write the kit UNLESS `allow_manufacturing_defects=True`,
    in which case the kit is written anyway with a `MANUFACTURING WARNING` block prepended to
    `PROTOCOL.md` and `README.md`. All four findings are always recorded (empty/clean or not)
    in the manifest, `labels.json`, and the record's `coupon` block (`fusing_gaps` /
    `blade_root_burial_mm` / `dropped_mechanism_area_mm2` + `dropped_mechanism_ids` /
    `missing_burial_coverage_ids`).

    `write_kit` also surfaces (never gates on) sub-process-floor FEATURES (Codex M1): any
    compliant module's blade `thickness_mm` / neck `notch_thickness_mm` below
    `fabrication._PROCESS_FLOOR_MM["fdm"]`, recorded as `sub_floor_features` in the manifest /
    `labels.json` / record, with a "THIN FEATURES" block at the top of the protocol's print
    settings when non-empty. The GAUGE variant asserts this list is always empty --
    `size_for_gauge`'s own `min_thickness_mm` floor should prevent it by construction.

    Returns the manifest dict also written to `labels.json` (plus a few extra,
    already-computed fields useful to a caller inspecting the kit programmatically --
    `mounting_holes`, `bbox_mm`, `measurements_path` -- see the body for the full set).
    """
    import dataclasses
    import datetime as _dt
    import json as _json
    from pathlib import Path

    from flexure_designer_gen3.builder.coupon_geometry import (
        IndicatorSpec, TabSpec, coupon_part, tighten_envelope,
    )
    from flexure_designer_gen3.builder.export import geometry_to_dxf_bytes, geometry_to_svg_bytes
    from flexure_designer_gen3.builder.materials import density_for_composition
    from flexure_designer_gen3.builder.measurements import (
        attach_coupon_block, attach_screw_coupon_block, capture_prediction,
        sanitize_record_for_json, save_record,
    )
    from flexure_designer_gen3.builder.precision import precision_report

    if name not in RECIPES:
        raise ValueError(f"unknown coupon recipe {name!r}; choose from {sorted(RECIPES)}")
    if variant not in ("gauge", "display"):
        raise ValueError(f"unknown variant {variant!r}; expected 'gauge' or 'display'")

    options = RECIPE_OPTIONS[name]
    if depth_mm is None:
        depth_mm = options["default_depth_mm"]
    if rated_deflection_mm is None:
        rated_deflection_mm = (
            options["default_rated_deflection_mm"] if variant == "gauge" else 2.0)

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    comp = RECIPES[name](material, depth_mm)
    attach = options["attach"]
    indicator_spec = IndicatorSpec() if options["indicator"] else None
    base_kind = options["base"]
    plate_margin_mm = options["plate_margin_mm"]

    max_blade_thickness_mm = options.get("max_blade_thickness_mm")
    if max_blade_thickness_mm is None:
        max_blade_thickness_mm = DEFAULT_MAX_BLADE_THICKNESS_MM

    sized = None
    if variant == "gauge":
        sized = size_for_gauge(comp, rated_deflection_mm=rated_deflection_mm, gauge=gauge,
                               depth_mm=depth_mm, reference="input",
                               scale_notches=options["scale_notches"],
                               max_thickness_mm=max_blade_thickness_mm)
        base_comp = sized.comp
        blade_thickness_mm = sized.blade_thickness_mm
        drive = "tab"
        tab = dataclasses.replace(TabSpec(), shims_mm=tuple(options["shims_mm"]))
    else:
        base_comp = comp
        blade_thickness_mm = _current_blade_thickness(comp)
        drive = "screw"
        tab = TabSpec()

    if base_kind == "frame":
        clearance = tab.frame_clearance_mm(rated_deflection_mm)
        holes = fabrication.default_mounting_holes(
            base_comp, diameter_mm=3.4, frame_width_mm=tab.frame_width_mm,
            frame_clearance_mm=clearance)
        drilled = dataclasses.replace(base_comp, mounting_holes=holes)
    else:
        # Plate mode (`coupon_geometry._coupon_part_plate`) tightens the composition's
        # envelope to its own footprint + `plate_margin_mm` FIRST, then computes its own
        # four corner mounting holes against the resulting slot-plate stock -- holes sized
        # against `base_comp`'s (pre-tighten) envelope here would land in the wrong place
        # (and possibly outside the plate entirely) once the plate has been shrunk to fit.
        # `g.mounting_holes` (already in the returned part's tightened coordinate system)
        # is the only correct source for this mode; see below.
        drilled = base_comp

    # Codex H3: `capture_prediction` reads its rated stroke from the composition's OWN input
    # anchor `max_stroke_mm` -- but the catalog/example compositions a recipe starts from
    # carry their own (often much smaller) stroke, unrelated to this coupon's actual
    # `rated_deflection_mm` hard-stop geometry. Left unpatched, the preregistered record's
    # peak stress is evaluated at the WRONG deflection. Force every input anchor to the
    # coupon's real rated deflection before snapshotting.
    rated_anchors = tuple(
        dataclasses.replace(a, max_stroke_mm=float(rated_deflection_mm)) if a.role == "input" else a
        for a in drilled.anchors
    )
    drilled = dataclasses.replace(drilled, anchors=rated_anchors)

    g = coupon_part(drilled, rated_deflection_mm=rated_deflection_mm, tab=tab, attach=attach,
                    indicator=indicator_spec, drive=drive, base=base_kind,
                    plate_margin_mm=plate_margin_mm)
    travel_axis = g.travel_axis
    smap = stiffness_map(drilled)

    # --- Manufacturability gate (reducer-R8, 2026-09-08): sub-floor fusing voids + blade-root
    # burial. `comp_for_geometry` must be in the SAME coordinate frame as `g.part`: plate mode
    # tightens `drilled` internally (`_coupon_part_plate`), so we re-tighten with the same
    # margin here; frame mode never translates `drilled`, so it's already in `g.part`'s frame.
    fusing_gaps = [tuple(round(v, 3) for v in bbox)
                  for bbox in fabrication._find_fusing_gaps(g.part, 0.8)]
    if base_kind == "plate":
        comp_for_geometry, _plate_offset = tighten_envelope(drilled, plate_margin_mm)
    else:
        comp_for_geometry = drilled
    blade_root_burial_mm = [
        {**b, "buried_mm": round(float(b["buried_mm"]), 3), "length_mm": round(float(b["length_mm"]), 3)}
        for b in fabrication.blade_root_burial_mm(g.part, comp_for_geometry)
    ]
    over_burial = [b for b in blade_root_burial_mm if b["buried_mm"] > 0.2]

    # --- H3 (writer half): a dropped-mechanism island from slot-plate refinement
    # (`fabrication.refine_slot_plate`'s island removal can drop a moving body, not just a
    # benign interior slug) is read via getattr so this works whether or not `CouponGeometry`
    # / `refine_slot_plate`'s report have grown these fields yet (concurrent work).
    dropped_area = getattr(g, "dropped_mechanism_area_mm2", None) or 0.0
    dropped_ids = tuple(getattr(g, "dropped_mechanism_ids", None) or ())
    dropped_mechanism_present = dropped_area > 0.5

    # --- H3 (writer half): the burial report must cover every mount that actually has a
    # blade end on it -- a mount `mount_root_directions` resolves to a real direction (a
    # blade root/tip sits there) but that has NO row in `blade_root_burial_mm` is a coverage
    # gap: the printed part's real clamp offset at that mount was never measured, so the
    # beam-model predictions for it are unverified, not just "clean".
    mount_dirs = fabrication.mount_root_directions(comp_for_geometry)
    mounts_with_blade_ids = {mid for mid, d in mount_dirs.items() if d is not None}
    burial_mount_ids = {b["mount_id"] for b in blade_root_burial_mm}
    missing_coverage_ids = sorted(mounts_with_blade_ids - burial_mount_ids)

    manufacturing_defects_present = (
        bool(fusing_gaps) or bool(over_burial) or dropped_mechanism_present
        or bool(missing_coverage_ids)
    )
    if manufacturing_defects_present and not allow_manufacturing_defects:
        problems = []
        if fusing_gaps:
            problems.append(
                f"{len(fusing_gaps)} sub-floor fusing gap(s) (voids narrower than the 0.8 mm "
                f"FDM floor -- the printer will fuse them shut) at {fusing_gaps}")
        if over_burial:
            blade_desc = ", ".join(
                f"{b['instance_id']} ({b['buried_mm']:.2f} mm buried at mount {b['mount_id']})"
                for b in over_burial)
            problems.append(f"blade root burial > 0.2 mm on: {blade_desc}")
        if dropped_mechanism_present:
            problems.append(
                f"{dropped_area:.2f} mm^2 of mechanism area was dropped during slot-plate "
                f"refinement (island removal) -- affected instance(s): "
                f"{', '.join(dropped_ids) or 'unknown'}")
        if missing_coverage_ids:
            problems.append(
                "blade-root burial coverage is incomplete: no burial row for mount(s) with a "
                f"blade end attached -- {', '.join(missing_coverage_ids)} (coverage gap)")
        raise ValueError(
            "coupon fails the manufacturability gate: " + "; ".join(problems) +
            " -- fix the geometry, or pass allow_manufacturing_defects=True to override and "
            "write the kit anyway (a MANUFACTURING WARNING is added to PROTOCOL.md / README.md)")

    # --- M1: sub-floor feature surfacing (informational, not gated -- a DISPLAY-variant
    # coupon printing the recipe's as-designed thin blades/necks is an accepted, documented
    # tradeoff, not a manufacturability defect to refuse on). The GAUGE variant must NEVER
    # produce a sub-floor feature: `size_for_gauge`'s own `min_thickness_mm` bisection floor
    # keeps every sized feature at or above the process floor by construction -- this assert
    # is the invariant check for that.
    sub_floor_features = _sub_floor_features(drilled, process="fdm")
    if variant == "gauge":
        assert not sub_floor_features, (
            f"gauge-sized coupon has sub-floor feature(s) below the FDM process floor: "
            f"{sub_floor_features} -- size_for_gauge's min_thickness_mm floor should have "
            f"prevented this")

    predicted_ratio = None
    try:
        pr = precision_report(base_comp)
        if pr.ok:
            predicted_ratio = pr.reduction_ratio
    except Exception:  # noqa: BLE001 -- fail-soft: a prediction gap, never a kit-build failure
        predicted_ratio = None

    indicator_dict = None
    if indicator_spec is not None:
        indicator_dict = {
            "axis": g.indicator_axis,
            "target_face_center": g.indicator_target_face_center,
            "drill_marker_center": g.drill_marker_center,
            "standoff_mm": indicator_spec.standoff_mm,
        }

    label = (f"first-coupon-{name}-{material}" if variant == "gauge"
             else f"display-{name}-{material}")
    gauge_dict = {"name": gauge.name, "full_scale_n": gauge.full_scale_n,
                 "resolution_n": gauge.resolution_n, "thread": gauge.thread}
    record = capture_prediction(drilled, "fdm", payload_kg=0.0, label=label,
                                added_mass_probe_kg=0.05)

    screw = ScrewSpec()
    if variant == "gauge":
        record = attach_coupon_block(
            record, gauge=gauge_dict, rated_deflection_mm=rated_deflection_mm,
            k_travel_n_per_mm=sized.k_travel_n_per_mm, shims_mm=tab.shims_mm,
            stiffness_map=smap.to_dict(), predicted_ratio=predicted_ratio)
    else:
        record = attach_screw_coupon_block(
            record, screw={"thread": screw.thread, "pitch_mm": screw.pitch_mm},
            rated_deflection_mm=rated_deflection_mm, stiffness_map=smap.to_dict(),
            predicted_ratio=predicted_ratio)

    if base_kind == "plate":
        # Plate mode: `default_mounting_holes` was never run against `drilled` (see above) --
        # the only correct hole positions are `g.mounting_holes`, which `coupon_part` computed
        # itself against the TIGHTENED plate stock, already in the returned part's (the DXF's)
        # coordinate system.
        hole_list = [tuple(h) for h in (g.mounting_holes or ())]
    else:
        hole_list = [(mh.x_mm, mh.y_mm, mh.diameter_mm) for mh in drilled.mounting_holes]

    record["coupon"]["variant"] = variant
    record["coupon"]["drive"] = drive
    record["coupon"]["indicator"] = indicator_dict
    record["coupon"]["base"] = base_kind
    record["coupon"]["plate_bounds"] = g.plate_bounds
    record["coupon"]["moat_mm"] = g.moat_mm
    record["coupon"]["plate_offset_mm"] = g.plate_offset_mm
    record["coupon"]["mounting_holes"] = hole_list
    record["coupon"]["fusing_gaps"] = fusing_gaps
    record["coupon"]["blade_root_burial_mm"] = blade_root_burial_mm
    record["coupon"]["sub_floor_features"] = sub_floor_features

    density = density_for_composition(drilled)
    tap_test = record["coupon"].get("tap_test") or {
        "predicted_hz": {}, "measured_hz": {"x": None, "y": None, "z": None}}
    tap_test["predicted_hz"] = _tap_test_predicted_hz(
        drilled, travel_axis, payload_kg=0.0, density_kg_m3=density)
    record["coupon"]["tap_test"] = tap_test
    record["captured_at"] = _dt.datetime.now(_dt.timezone.utc).isoformat()

    meas_path = save_record(record, base=measurements_base, force=force)
    safe_record = sanitize_record_for_json(record)
    (out_dir / "predictions.json").write_text(_json.dumps(safe_record, indent=2, allow_nan=False))

    (out_dir / "coupon.svg").write_bytes(geometry_to_svg_bytes(g.part))
    (out_dir / "coupon.dxf").write_bytes(geometry_to_dxf_bytes(g.part))

    shim_positions = []
    if variant == "gauge":
        shims_geom = _shim_translated_union(g.shims)
        if shims_geom is None:
            from shapely.geometry import Polygon as _Polygon
            shims_geom = _Polygon()
        (out_dir / "shims.svg").write_bytes(geometry_to_svg_bytes(shims_geom))
        (out_dir / "shims.dxf").write_bytes(geometry_to_dxf_bytes(shims_geom))
        shim_positions = [{"thickness_mm": t, "x_offset_mm": i * 30.0}
                          for i, t in enumerate(tab.shims_mm)]
    # DISPLAY variant: no shims.svg/.dxf at all -- there is no shim ladder.

    screw_dict = {"thread": screw.thread, "pitch_mm": screw.pitch_mm} if variant == "display" else None

    manifest = {
        "rated_deflection_mm": rated_deflection_mm,
        "shims_mm": tuple(tab.shims_mm) if variant == "gauge" else (),
        "predicted_force_n_per_stop": (
            [s["predicted_force_n"] for s in record["coupon"]["stops"]]
            if variant == "gauge" else []),
        "blade_thickness_mm": blade_thickness_mm,
        "depth_mm": _current_depth(drilled, depth_mm),
        "material": material,
        "gauge": gauge_dict if variant == "gauge" else None,
        "name": name,
        "label": label,
        "variant": variant,
        "drive": drive,
        "predicted_ratio": predicted_ratio,
        "indicator": indicator_dict,
        "screw": screw_dict,
        "travel_axis": travel_axis,
        "force_at_rated_n": sized.force_at_rated_n if sized is not None else None,
        "force_fraction_of_full_scale": sized.force_fraction_of_full_scale if sized is not None else None,
        "peak_stress_mpa": sized.peak_stress_mpa if sized is not None else None,
        "stress_fraction_of_yield": sized.stress_fraction_of_yield if sized is not None else None,
        "bbox_mm": tuple(round(v, 3) for v in g.part.bounds),
        "mounting_holes": hole_list,
        "measurements_path": str(meas_path),
        "shim_positions": shim_positions,
        "base": base_kind,
        "plate_bounds": g.plate_bounds,
        "moat_mm": g.moat_mm,
        "plate_offset_mm": g.plate_offset_mm,
        "fusing_gaps": fusing_gaps,
        "blade_root_burial_mm": blade_root_burial_mm,
        "sub_floor_features": sub_floor_features,
        "dropped_mechanism_area_mm2": dropped_area if dropped_area else None,
        "dropped_mechanism_ids": dropped_ids,
        "missing_burial_coverage_ids": tuple(missing_coverage_ids),
    }
    (out_dir / "labels.json").write_text(dumps_strict(manifest, indent=2))

    mat_props = material_props(material)
    facts = {
        "name": name, "material": material, "label": label, "gauge": gauge_dict,
        "captured_at": record["captured_at"], "depth_mm": manifest["depth_mm"],
        "shims_mm": tab.shims_mm, "blade_thickness_mm": blade_thickness_mm,
        "gap_push_mm": g.gap_push_mm, "gap_pull_mm": g.gap_pull_mm,
        "rated_deflection_mm": rated_deflection_mm, "n_holes": len(hole_list),
        "travel_axis": travel_axis, "direction": g.direction, "stops": record["coupon"]["stops"],
        "shaft_channel_mm": tab.shaft_diameter_mm + tab.shaft_clearance_mm,
        "nut_af_mm": tab.nut_across_flats_mm, "nut_t_mm": tab.nut_thickness_mm,
        "predicted_hz": record["coupon"]["tap_test"]["predicted_hz"], "stiffness_map": smap,
        # Codex M6: "sacrificial first coupon" caveat -- computed from THIS coupon's actual
        # sizing result + the material registry, not a hardcoded per-recipe percentage.
        "peak_stress_mpa": manifest["peak_stress_mpa"],
        "stress_fraction_of_yield": manifest["stress_fraction_of_yield"],
        "yield_mpa": mat_props.yield_mpa,
        "fatigue_endurance_mpa": mat_props.fatigue_50pct_mpa,
        "variant": variant,
        "predicted_ratio": predicted_ratio,
        "indicator": indicator_dict,
        "screw": screw_dict,
        "base": base_kind,
        "moat_mm": g.moat_mm,
        "mounting_holes": hole_list,
        "push_face_center": g.push_face_center,
        "screw_pad_face_center": g.screw_pad_face_center,
        "screw_axis_center": g.screw_axis_center,
        "fusing_gaps": fusing_gaps,
        "blade_root_burial_mm": blade_root_burial_mm,
        "max_burial_mm": max((b["buried_mm"] for b in blade_root_burial_mm), default=0.0),
        "manufacturing_defects_overridden": manufacturing_defects_present and allow_manufacturing_defects,
        "sub_floor_features": sub_floor_features,
        "dropped_mechanism_area_mm2": dropped_area if dropped_area else None,
        "dropped_mechanism_ids": dropped_ids,
        "missing_burial_coverage_ids": tuple(missing_coverage_ids),
        "mounting_hole_diameter_mm": hole_list[0][2] if hole_list else None,
    }
    if variant == "gauge":
        (out_dir / "PROTOCOL.md").write_text(_render_protocol_md(facts))
    else:
        (out_dir / "PROTOCOL.md").write_text(_render_protocol_md_display(facts))
    (out_dir / "README.md").write_text(_render_readme_md(facts))

    return manifest


def add_cli_subparser(sub) -> None:
    """Register the `coupon` subcommand on the gen3 CLI (see `cli.py`)."""
    from pathlib import Path

    p = sub.add_parser("coupon", help="generate a calibration coupon kit")
    p.add_argument("name", choices=sorted(RECIPES))
    p.add_argument("--out", required=True)
    p.add_argument("--material", default="pla")
    p.add_argument("--variant", default="gauge", choices=("gauge", "display"))
    p.add_argument("--deflection", type=float, default=None,
                   help="rated deflection in mm; defaults to the recipe's own option when "
                        "omitted (gauge: RECIPE_OPTIONS default; display: 2.0 mm)")
    p.add_argument("--depth", type=float, default=None,
                   help="out-of-plane depth in mm; defaults to the recipe's own option "
                        "when omitted")
    p.add_argument("--gauge", default="aikoh-4001", choices=sorted(GAUGES))
    p.add_argument("--force", action="store_true")
    p.add_argument("--allow-defects", action="store_true",
                   help="write the kit even if the manufacturability gate (sub-floor fusing "
                        "gaps and/or blade-root burial > 0.2 mm) finds a defect; adds a "
                        "MANUFACTURING WARNING block to PROTOCOL.md / README.md")

    def _run(args):
        import sys

        try:
            m = write_kit(args.name, Path(args.out), material=args.material,
                          rated_deflection_mm=args.deflection, depth_mm=args.depth,
                          gauge=GAUGES[args.gauge], force=args.force, variant=args.variant,
                          allow_manufacturing_defects=args.allow_defects)
        except ValueError as exc:
            # Sizing and manufacturability refusals are user-facing: print the reason, not a
            # traceback, and exit non-zero.
            print(f"flexure-designer coupon: error: {exc}", file=sys.stderr)
            print("hint: change --deflection, --depth, --material or --gauge. --allow-defects "
                  "writes a kit that fails the manufacturability gate, with a warning.",
                  file=sys.stderr)
            return 2
        print(dumps_strict(m, indent=2))
        return 0

    p.set_defaults(fn=_run)
