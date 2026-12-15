"""Record schema v3, protocol, kit writer, `coupon` CLI (Task 6).

Pins: `write_kit` produces a self-contained, preregistered coupon kit (geometry +
predictions.json schema v3 + PROTOCOL.md + labels.json + README.md) for a named
recipe; the kit's frame carries real mounting holes that are actually cut out of
the printed part; `attach_coupon_block` / `stop_force_stiffness` give the
push/pull-stop calibration schema and its least-squares fit; `calibration_summary`
folds a coupon-block record's fitted stiffness into `input_stiffness_n_per_mm`
without disturbing the existing predicted/measured-metric summary path.
"""
from __future__ import annotations

import dataclasses
import json

import pytest
from shapely.geometry import Point

import flexure_designer_gen3.builder.coupon as coupon_mod
from flexure_designer_gen3.builder.coupon import RECIPE_OPTIONS, RECIPES, write_kit
from flexure_designer_gen3.builder.coupon import size_for_gauge, AIKOH_4001
from flexure_designer_gen3.builder.coupon_geometry import IndicatorSpec, TabSpec, coupon_part
from flexure_designer_gen3.builder.fabrication import default_mounting_holes
from flexure_designer_gen3.builder.measurements import (
    attach_coupon_block,
    calibration_summary,
    load_records,
    stop_force_fit,
    stop_force_stiffness,
)


def test_write_kit_serpentine_produces_preregistered_files(tmp_path):
    out = tmp_path / "kit"
    meas = tmp_path / "measurements"
    manifest = write_kit("serpentine", out, measurements_base=meas)

    for f in ("coupon.svg", "coupon.dxf", "shims.svg", "shims.dxf",
              "predictions.json", "PROTOCOL.md", "labels.json", "README.md"):
        assert (out / f).exists(), f

    rec = json.loads((out / "predictions.json").read_text())
    assert rec["schema_version"] == 3 and rec["coupon"]["gauge"]["name"] == "aikoh-4001"
    g_force = rec["coupon"]["stops"][0]["predicted_force_n"] / 9.81 * 1000
    assert 600 <= g_force <= 800
    assert all(s["measured_push_n"] is None for s in rec["coupon"]["stops"])

    # Codex H3: the record's rated stroke must match the coupon's real rated deflection (not
    # a stale catalog-example stroke), and the predicted peak stress at that stroke must agree
    # with the manifest's (independently computed via `size_for_gauge`) peak stress.
    assert rec["rated_stroke_mm"] == 2.0
    assert rec["predicted"]["peak_stress_mpa"] is not None
    assert manifest["peak_stress_mpa"] is not None
    rel_err = abs(rec["predicted"]["peak_stress_mpa"] - manifest["peak_stress_mpa"]) / manifest["peak_stress_mpa"]
    assert rel_err < 0.05

    proto = (out / "PROTOCOL.md").read_text()
    for token in ("0.5", "1.0", "1.5", "feeler", "tap", "M6"):
        assert token in proto

    assert manifest["blade_thickness_mm"] > 1.0
    assert (meas / "first-coupon-serpentine-pla-fdm.json").exists()

    # Reducer-R8: the manufacturability gate (sub-floor fusing gaps + blade-root burial) is
    # unaffected on this frame-mode single-blade recipe -- clean gaps, burial within the 0.2 mm
    # clamp-fidelity tolerance.
    assert manifest["fusing_gaps"] == []
    assert manifest["blade_root_burial_mm"]
    for b in manifest["blade_root_burial_mm"]:
        assert b["buried_mm"] <= 0.2, b
    assert "Blade-root burial" in proto


def test_write_kit_protocol_push_section_requires_tip_staged_order_and_honesty(tmp_path):
    """Codex M5/M6/M7: the push section requires a compression tip before any push and warns
    against the bare shaft; the push table is staged smallest-deflection-first; a sacrificial-
    coupon caveat is present; the tap section is labeled indicative, not a verification."""
    out = tmp_path / "kit"
    meas = tmp_path / "measurements"
    write_kit("serpentine", out, measurements_base=meas)
    proto = (out / "PROTOCOL.md").read_text()

    push_start = proto.index("## 4. Push test")
    pull_start = proto.index("## 5. Pull test")
    push_section = proto[push_start:pull_start]

    # Codex M5: compression-tip instruction precedes any push-face instruction, and the bare
    # 6 mm shaft / channel risk is spelled out explicitly.
    tip_idx = push_section.index("compression tip")
    push_face_idx = push_section.index("push face")
    assert tip_idx < push_face_idx
    assert "6.6" in push_section
    assert "bare 6 mm shaft" in push_section

    # Codex M6: staged loading (thickest shim / smallest deflection first — the 1.5 mm shim
    # row appears before the no-shim/largest-deflection row) plus the sacrificial caveat.
    row_15 = push_section.index("| 1.5 |")
    row_00 = push_section.index("| 0.0 |")
    assert row_15 < row_00
    assert "Sacrificial first coupon" in push_section
    assert "measure each point" in push_section.lower()

    # Codex M7: the tap section is explicitly labeled indicative, not a verification.
    assert "indicative, not a verification" in proto
    tap_start = proto.index("## 6. Tap test")
    tap_section = proto[tap_start:]
    assert "modal mass" in tap_section


def test_write_kit_mounting_holes_are_actually_cut(tmp_path):
    """The four frame mounting holes declared in the manifest are real subtracted
    holes in the printed part: their centres are empty, but a point 4 mm inward
    (toward the part's centre, both axes) of each is solid."""
    out = tmp_path / "kit"
    meas = tmp_path / "measurements"
    manifest = write_kit("serpentine", out, measurements_base=meas)

    holes = manifest["mounting_holes"]
    assert len(holes) == 4

    # Rebuild the same sized+drilled coupon geometry write_kit built internally,
    # using the same default parameters, to check the holes against the real part.
    rated_deflection_mm, depth_mm = 2.0, 5.0
    comp = RECIPES["serpentine"]("pla", depth_mm)
    sized = size_for_gauge(comp, rated_deflection_mm=rated_deflection_mm,
                           gauge=AIKOH_4001, depth_mm=depth_mm)
    tab = TabSpec()
    clearance = tab.frame_clearance_mm(rated_deflection_mm)
    drilled = dataclasses.replace(
        sized.comp,
        mounting_holes=default_mounting_holes(
            sized.comp, diameter_mm=3.4, frame_width_mm=tab.frame_width_mm,
            frame_clearance_mm=clearance),
    )
    g = coupon_part(drilled, rated_deflection_mm=rated_deflection_mm, tab=tab)

    minx, miny, maxx, maxy = g.part.bounds
    cx, cy = (minx + maxx) / 2.0, (miny + maxy) / 2.0
    for x, y, _diameter in holes:
        assert not g.part.contains(Point(x, y)), (x, y)
        sx = 4.0 if x < cx else -4.0
        sy = 4.0 if y < cy else -4.0
        assert g.part.contains(Point(x + sx, y + sy)), (x, y)


def test_write_kit_parallel_guide_end_to_end(tmp_path):
    """The `parallel_guide` recipe (45 mm blades, per controller resolution 2) also
    produces a full, gauge-sized, preregistered kit — not just `serpentine`. Slow-ish
    (~20-30 s) because of the sizing bisection; that is acceptable."""
    out = tmp_path / "kit"
    meas = tmp_path / "m"
    manifest = write_kit("parallel_guide", out, measurements_base=meas)

    assert 1.6 < manifest["blade_thickness_mm"] < 2.1
    assert 0.6 <= manifest["force_fraction_of_full_scale"] <= 0.8
    assert manifest["travel_axis"] == "x"

    rec = json.loads((out / "predictions.json").read_text())
    g_force = rec["coupon"]["stops"][0]["predicted_force_n"] / 9.81 * 1000
    assert 600 <= g_force <= 800

    for f in ("coupon.svg", "coupon.dxf", "shims.svg", "shims.dxf",
              "predictions.json", "PROTOCOL.md", "labels.json", "README.md"):
        assert (out / f).exists(), f

    # Reducer-R8: manufacturability gate unaffected on this frame-mode two-blade recipe.
    assert manifest["fusing_gaps"] == []
    assert manifest["blade_root_burial_mm"]
    for b in manifest["blade_root_burial_mm"]:
        assert b["buried_mm"] <= 0.2, b


def test_write_kit_refuses_a_kit_with_sub_floor_voids(tmp_path, monkeypatch):
    """Reducer-R8: `write_kit`'s manufacturability gate fails CLOSED when
    `fabrication._find_fusing_gaps` reports a sub-floor void -- refuses to write ANY kit file
    -- unless the caller explicitly opts in with `allow_manufacturing_defects=True`, in which
    case the kit is written with a `MANUFACTURING WARNING` block at the top of both
    `PROTOCOL.md` and `README.md`."""
    monkeypatch.setattr(
        coupon_mod.fabrication, "_find_fusing_gaps", lambda *a, **k: [(1, 1, 2, 2)])

    out = tmp_path / "kit"
    meas = tmp_path / "m"
    with pytest.raises(ValueError, match="sub-floor"):
        write_kit("serpentine", out, measurements_base=meas)
    assert not (out / "PROTOCOL.md").exists()
    assert not (out / "README.md").exists()

    out2 = tmp_path / "kit-override"
    meas2 = tmp_path / "m2"
    manifest = write_kit("serpentine", out2, measurements_base=meas2,
                         allow_manufacturing_defects=True)
    assert manifest["fusing_gaps"] == [(1, 1, 2, 2)]

    readme = (out2 / "README.md").read_text()
    assert readme.startswith("MANUFACTURING WARNING")
    proto = (out2 / "PROTOCOL.md").read_text()
    assert proto.startswith("MANUFACTURING WARNING")

    rec = json.loads((out2 / "predictions.json").read_text())
    assert rec["coupon"]["fusing_gaps"] == [[1, 1, 2, 2]]


def test_write_kit_refuses_dropped_mechanism(tmp_path, monkeypatch):
    """H3 (writer half): the manufacturability gate also refuses when the coupon geometry
    reports a dropped-mechanism island from slot-plate refinement
    (`dropped_mechanism_area_mm2 > 0.5`), naming the dropped instance id(s) in the error;
    `allow_manufacturing_defects=True` overrides it exactly like the other manufacturability
    findings, with a `MANUFACTURING WARNING` block prepended to `PROTOCOL.md` / `README.md`.

    `coupon_part` is monkeypatched to wrap the REAL geometry it would have returned with the
    two new attributes -- this must work whether or not `CouponGeometry` itself has grown
    those fields yet (`write_kit` reads them via `getattr(..., None)`), so a plain
    `types.SimpleNamespace` copy of the real result is used instead of `dataclasses.replace`."""
    import types

    import flexure_designer_gen3.builder.coupon_geometry as coupon_geometry_mod

    real_coupon_part = coupon_geometry_mod.coupon_part

    def _fake_coupon_part(*a, **k):
        g = real_coupon_part(*a, **k)
        merged = {**vars(g), "dropped_mechanism_area_mm2": 12.0,
                  "dropped_mechanism_ids": ("rigid_island_1",)}   # fields may already exist on CouponGeometry
        return types.SimpleNamespace(**merged)

    monkeypatch.setattr(coupon_geometry_mod, "coupon_part", _fake_coupon_part)

    out = tmp_path / "kit"
    meas = tmp_path / "m"
    with pytest.raises(ValueError, match="rigid_island_1"):
        write_kit("serpentine", out, measurements_base=meas)
    assert not (out / "PROTOCOL.md").exists()
    assert not (out / "README.md").exists()

    out2 = tmp_path / "kit-override"
    meas2 = tmp_path / "m2"
    manifest = write_kit("serpentine", out2, measurements_base=meas2,
                         allow_manufacturing_defects=True)
    assert manifest is not None
    readme = (out2 / "README.md").read_text()
    assert readme.startswith("MANUFACTURING WARNING")
    proto = (out2 / "PROTOCOL.md").read_text()
    assert proto.startswith("MANUFACTURING WARNING")


def test_write_kit_refuses_incomplete_burial_coverage(tmp_path, monkeypatch):
    """H3 (writer half): the manufacturability gate also refuses when the blade-root burial
    report does not cover every mount that has a blade end on it -- fewer rows than
    `fabrication.mount_root_directions(comp)`'s non-None entries -- naming the coverage gap;
    same `allow_manufacturing_defects` opt-out and MANUFACTURING WARNING block."""
    real_burial = coupon_mod.fabrication.blade_root_burial_mm

    def _short_burial(part, comp, *a, **k):
        rows = real_burial(part, comp, *a, **k)
        assert len(rows) >= 2, "test recipe must have >=2 mount+blade pairs to prove partial coverage"
        return rows[:-1]   # drop one row -> incomplete coverage

    monkeypatch.setattr(coupon_mod.fabrication, "blade_root_burial_mm", _short_burial)

    out = tmp_path / "kit"
    meas = tmp_path / "m"
    with pytest.raises(ValueError, match="coverage"):
        write_kit("serpentine", out, measurements_base=meas)
    assert not (out / "PROTOCOL.md").exists()
    assert not (out / "README.md").exists()

    out2 = tmp_path / "kit-override"
    meas2 = tmp_path / "m2"
    manifest = write_kit("serpentine", out2, measurements_base=meas2,
                         allow_manufacturing_defects=True)
    assert manifest is not None
    readme = (out2 / "README.md").read_text()
    assert readme.startswith("MANUFACTURING WARNING")
    proto = (out2 / "PROTOCOL.md").read_text()
    assert proto.startswith("MANUFACTURING WARNING")


def test_write_kit_protocol_mounting_standoff_lift_test_and_staged_pull(tmp_path):
    """H1 (renderer half) + H2 (renderer half): the mounting section instructs standoffs (or
    an aperture) instead of a flat bolt-down, and adds a mandatory lift test before any
    measurement; the pull table is staged smallest-deflection-first exactly like the push
    table (thickest shim first), not full-stroke-first."""
    out = tmp_path / "kit"
    meas = tmp_path / "m"
    write_kit("serpentine", out, measurements_base=meas)
    proto = (out / "PROTOCOL.md").read_text()

    assert "standoff" in proto.lower()
    assert "lift test" in proto.lower()
    assert "zero the indicator" in proto.lower()
    assert "flat" in proto.lower()  # "never bolt ... flat" warning still present

    push_start = proto.index("## 4. Push test")
    pull_start = proto.index("## 5. Pull test")
    tap_start = proto.index("## 6. Tap test")
    push_section = proto[push_start:pull_start]
    pull_section = proto[pull_start:tap_start]

    push_15 = push_section.index("| 1.5 |")
    push_00 = push_section.index("| 0.0 |")
    assert push_15 < push_00, "push table must be staged thickest-shim-first"

    pull_15 = pull_section.index("| 1.5 |")
    pull_00 = pull_section.index("| 0.0 |")
    assert pull_15 < pull_00, "pull table must be staged thickest-shim-first, exactly like push"


def test_write_kit_display_mounting_hole_diameter_is_plate_actual(tmp_path):
    """L1: the display protocol's mounting section prints the coupon's ACTUAL mounting-hole
    diameter (plate-mode kits: 3.2 mm, `fabrication.default_mounting_holes`'s own default,
    used by `compound_reducer`'s plate-mode geometry) instead of a hardcoded 3.4 mm that
    disagrees with `labels.json`."""
    out = tmp_path / "kit"
    meas = tmp_path / "m"
    manifest = write_kit("compound_reducer", out, measurements_base=meas, variant="display")
    assert manifest["mounting_holes"][0][2] == pytest.approx(3.2)

    proto = (out / "PROTOCOL.md").read_text()
    mounting_start = proto.index("## 2. Mounting")
    screw_start = proto.index("## 3. Screw drive")
    mounting_section = proto[mounting_start:screw_start]
    assert "3.2" in mounting_section
    assert "ream" in mounting_section.lower()


def test_display_kit_surfaces_sub_floor_features(tmp_path):
    """M1: `compound_reducer`'s DISPLAY variant prints the recipe's as-designed thickness
    (10 blades at 0.5 mm, 2 necks at 0.4 mm) -- all below the 0.8 mm FDM feature floor.
    `write_kit` must surface every sub-floor feature in the manifest/labels/record and add a
    THIN FEATURES block to the protocol. The GAUGE variant sizes every feature at or above the
    process floor by construction, so its list must be empty."""
    out = tmp_path / "kit-display"
    meas = tmp_path / "m-display"
    manifest = write_kit("compound_reducer", out, measurements_base=meas, variant="display")

    features = manifest["sub_floor_features"]
    assert len(features) == 12
    thicknesses = sorted(round(f["mm"], 1) for f in features)
    assert thicknesses.count(0.5) == 10
    assert thicknesses.count(0.4) == 2
    for f in features:
        assert f["floor_mm"] == pytest.approx(0.8)
        assert "instance_id" in f and "feature" in f

    labels = json.loads((out / "labels.json").read_text())
    assert len(labels["sub_floor_features"]) == 12

    rec = json.loads((out / "predictions.json").read_text())
    assert len(rec["coupon"]["sub_floor_features"]) == 12

    proto = (out / "PROTOCOL.md").read_text()
    assert "THIN FEATURES" in proto

    out_g = tmp_path / "kit-gauge"
    meas_g = tmp_path / "m-gauge"
    manifest_g = write_kit("compound_reducer", out_g, measurements_base=meas_g, variant="gauge")
    assert manifest_g["sub_floor_features"] == []
    proto_g = (out_g / "PROTOCOL.md").read_text()
    assert "THIN FEATURES" not in proto_g


def test_stop_force_stiffness_fits_measured_forces():
    rec = {"predicted": {}, "measured": {}}
    rec = attach_coupon_block(
        rec, gauge={"name": "g", "full_scale_n": 9.81, "resolution_n": 0.0981, "thread": "M6"},
        rated_deflection_mm=2.0, k_travel_n_per_mm=3.5, shims_mm=(0.5, 1.0, 1.5),
        stiffness_map={})
    assert rec["schema_version"] == 3
    # per-stop schema (Codex H2): push/pull each get their OWN return-reading field.
    assert "measured_push_return_n" in rec["coupon"]["stops"][0]
    assert "measured_pull_return_n" in rec["coupon"]["stops"][0]
    assert "measured_return_n" not in rec["coupon"]["stops"][0]
    assert stop_force_stiffness(rec) is None
    for s, f in zip(rec["coupon"]["stops"], (7.4, 5.5, 3.7, 1.9)):   # ~3.7 N/mm
        s["measured_push_n"] = f
    fit = stop_force_fit(rec)
    assert fit["n_push"] == 4 and fit["n_pull"] == 0
    assert fit["used_measured_gap_push"] is False
    k = stop_force_stiffness(rec)   # thin wrapper, side="push" by default
    assert k == fit["push"]
    assert 3.6 < k < 3.8
    summ = calibration_summary([rec])
    assert summ["n_with_measured"] == 1 and "input_stiffness_n_per_mm" in summ["by_metric"]


def test_stop_force_fit_uses_measured_push_gap_over_nominal_deflection():
    """Codex H2: once a real `measured_gap_push_mm` is on record, the push fit's x-values
    become `measured_gap_push_mm - shim_mm` instead of the nominal `deflection_mm`. Two repeat
    readings at the SAME shim (0.0 mm, i.e. the rated-deflection stop) isolate the effect:
    the forces don't change, only the x-value's source does, so the fitted k must change by
    EXACTLY the nominal/measured-gap ratio (2.0 / 2.2)."""
    rec = {
        "predicted": {}, "measured": {},
        "coupon": {
            "measured_gap_push_mm": None, "measured_gap_pull_mm": None,
            "stops": [
                {"shim_mm": 0.0, "deflection_mm": 2.0, "measured_push_n": 7.0,
                 "measured_pull_n": None},
                {"shim_mm": 0.0, "deflection_mm": 2.0, "measured_push_n": 7.4,
                 "measured_pull_n": None},
            ],
        },
    }
    fit_nominal = stop_force_fit(rec)
    assert fit_nominal["used_measured_gap_push"] is False
    assert fit_nominal["n_push"] == 2
    k_nominal = fit_nominal["push"]
    assert k_nominal == pytest.approx((7.0 + 7.4) / 2.0 / 2.0)

    rec["coupon"]["measured_gap_push_mm"] = 2.2   # printed gap is larger than the 2.0 mm nominal
    fit_gap = stop_force_fit(rec)
    assert fit_gap["used_measured_gap_push"] is True
    k_gap = fit_gap["push"]
    assert k_gap == pytest.approx(k_nominal * (2.0 / 2.2), rel=1e-9)


def test_calibration_summary_unaffected_for_records_without_a_coupon_block():
    """A plain (no coupon block) record still summarizes exactly as before —
    the coupon extension must be a strict addition, not a behavior change."""
    rec = {"predicted": {"reduction_ratio": 2.0}, "measured": {"reduction_ratio": 2.2}}
    summ = calibration_summary([rec])
    assert summ["n_with_measured"] == 1
    assert summ["by_metric"]["reduction_ratio"]["n"] == 1
    assert "input_stiffness_n_per_mm" not in summ["by_metric"]


def test_recipes_cover_both_phase0_coupons():
    assert set(RECIPES) >= {"serpentine", "parallel_guide"}


def test_write_kit_compound_reducer_gauge_variant(tmp_path):
    """The `compound_reducer` recipe's GAUGE variant: attach="input" (per RECIPE_OPTIONS),
    an indicator target boss on the output stage, and a predicted output/input ratio wired
    through to each stop's `predicted_output_mm`. Slow-ish (~30-60 s) — the sizing bisection
    runs on a 17-module composition."""
    out = tmp_path / "kit"
    meas = tmp_path / "m"
    manifest = write_kit("compound_reducer", out, measurements_base=meas)

    assert manifest["variant"] == "gauge"
    assert manifest["travel_axis"] == "y"
    # Reducer-R8 (2026-09-08): 1.9 mm is now a hard `max_blade_thickness_mm` cap (junction-void
    # sweep: 0 fusing gaps at 1.9 mm vs 1-2 at 2.0-2.234 mm) -- the coupon sizes AT the cap via
    # size_for_gauge's capped-solution fallback, at the new 12 mm default depth.
    assert manifest["blade_thickness_mm"] == pytest.approx(1.9)
    assert manifest["depth_mm"] == 12.0
    assert 0.6 <= manifest["force_fraction_of_full_scale"] <= 0.8
    assert manifest["rated_deflection_mm"] == 1.0
    predicted_ratio = manifest["predicted_ratio"]
    assert predicted_ratio is not None and 13 < predicted_ratio < 17
    assert manifest["indicator"]["axis"] == "y"

    # Manufacturability gate (reducer-R8): the 1.9 mm cap was chosen specifically to clear it --
    # 0 sub-floor fusing gaps and every grounded blade root buried <= 0.2 mm (6 blades attach
    # directly to a mount anchor out of compound_reducer_v1's 10).
    assert manifest["fusing_gaps"] == []
    assert len(manifest["blade_root_burial_mm"]) == 6
    for b in manifest["blade_root_burial_mm"]:
        assert b["buried_mm"] <= 0.2, b

    for f in ("coupon.svg", "coupon.dxf", "shims.svg", "shims.dxf",
              "predictions.json", "PROTOCOL.md", "labels.json", "README.md"):
        assert (out / f).exists(), f

    rec = json.loads((out / "predictions.json").read_text())
    assert rec["rated_stroke_mm"] == 1.0
    assert rec["coupon"]["indicator"]["axis"] == "y"
    assert rec["coupon"]["stops"][0]["predicted_output_mm"] == pytest.approx(
        1.0 / predicted_ratio, rel=1e-6)
    assert all(s["measured_output_mm"] is None for s in rec["coupon"]["stops"])
    assert rec["coupon"]["fusing_gaps"] == []
    assert len(rec["coupon"]["blade_root_burial_mm"]) == 6

    proto = (out / "PROTOCOL.md").read_text()
    assert "Output reading" in proto
    assert "drill" in proto.lower()
    assert "Blade-root burial" in proto

    # Plate-mode fields: `compound_reducer` is a `base="plate"` recipe (RECIPE_OPTIONS) --
    # a 17-module, several-interior-mount mechanism cut from a solid slot plate instead of a
    # ring frame. `mounting_holes` come from the geometry's own tightened-plate corner holes
    # (never `fabrication.default_mounting_holes` against the pre-tighten composition).
    assert manifest["base"] == "plate"
    assert len(manifest["mounting_holes"]) == 4
    minx, miny, maxx, maxy = manifest["plate_bounds"]
    assert (maxx - minx) <= 130.0
    assert (maxy - miny) <= 130.0

    # Rebuild the exact same sized + plated coupon geometry `write_kit` built internally
    # (same recipe defaults, same sizing target -- deterministic bisection) to probe the
    # mounting holes against the real printed part: each hole centre is empty, a point 4 mm
    # inward (toward the part's centre, both axes) is solid.
    options = RECIPE_OPTIONS["compound_reducer"]
    rd_mm, depth_mm = options["default_rated_deflection_mm"], options["default_depth_mm"]
    comp = RECIPES["compound_reducer"]("pla", depth_mm)
    sized = size_for_gauge(comp, rated_deflection_mm=rd_mm, gauge=AIKOH_4001, depth_mm=depth_mm,
                           reference="input", scale_notches=options["scale_notches"],
                           max_thickness_mm=options["max_blade_thickness_mm"])
    tab = dataclasses.replace(TabSpec(), shims_mm=tuple(options["shims_mm"]))
    rated_anchors = tuple(
        dataclasses.replace(a, max_stroke_mm=float(rd_mm)) if a.role == "input" else a
        for a in sized.comp.anchors
    )
    drilled = dataclasses.replace(sized.comp, anchors=rated_anchors)
    g = coupon_part(
        drilled, rated_deflection_mm=rd_mm, tab=tab, attach=options["attach"],
        indicator=IndicatorSpec() if options["indicator"] else None, drive="tab",
        base=options["base"], plate_margin_mm=options["plate_margin_mm"])

    gminx, gminy, gmaxx, gmaxy = g.part.bounds
    cx, cy = (gminx + gmaxx) / 2.0, (gminy + gmaxy) / 2.0
    for x, y, _diameter in manifest["mounting_holes"]:
        assert not g.part.contains(Point(x, y)), (x, y)
        sx = 4.0 if x < cx else -4.0
        sy = 4.0 if y < cy else -4.0
        assert g.part.contains(Point(x + sx, y + sy)), (x, y)


def test_write_kit_compound_reducer_display_variant(tmp_path):
    """The `compound_reducer` recipe's DISPLAY variant: no sizing (as-designed 0.5 mm
    blades), a hand-screw drive with quarter-turn stops instead of a shim ladder, no
    gauge, no shims. Fast (~1-2 s) — no sizing bisection."""
    out = tmp_path / "kit"
    meas = tmp_path / "m"
    manifest = write_kit("compound_reducer", out, measurements_base=meas, variant="display")

    assert manifest["variant"] == "display"
    assert manifest["drive"] == "screw"
    assert manifest["blade_thickness_mm"] == pytest.approx(0.5)
    assert manifest["gauge"] is None
    assert manifest["label"].startswith("display-")

    # Controller resolution (2026-09-08 reducer-R5 task): the display variant must also carry
    # an indicator target boss on the output stage -- `write_kit` was found to risk dropping it
    # for `drive="screw"`; it must not.
    assert manifest["indicator"]["target_face_center"] is not None
    assert manifest["base"] == "plate"

    rec = json.loads((out / "predictions.json").read_text())
    assert rec["coupon"]["gauge"] is None
    assert rec["coupon"]["drive"] == "screw"
    assert rec["coupon"]["indicator"]["target_face_center"] is not None
    stops = rec["coupon"]["stops"]
    assert len(stops) > 0
    for s in stops:
        assert "turns" in s and "predicted_output_mm" in s and "measured_output_mm" in s
        assert "measured_push_n" not in s and "predicted_force_n" not in s

    assert not (out / "shims.svg").exists()
    assert not (out / "shims.dxf").exists()
    for f in ("coupon.svg", "coupon.dxf", "predictions.json", "PROTOCOL.md",
              "labels.json", "README.md"):
        assert (out / f).exists(), f

    proto = (out / "PROTOCOL.md").read_text()
    assert "M3" in proto
    assert "quarter turn" in proto.lower()


def test_frame_kits_do_not_get_plate_fields_changed(tmp_path):
    """`serpentine` (`base="frame"` per RECIPE_OPTIONS) must regenerate exactly as before:
    `base == "frame"` and its mounting holes equal the four `default_mounting_holes`
    positions -- unaffected by the plate-mode wiring added for `compound_reducer`."""
    out = tmp_path / "kit"
    meas = tmp_path / "measurements"
    manifest = write_kit("serpentine", out, measurements_base=meas)

    assert manifest["base"] == "frame"
    assert manifest["plate_bounds"] is None
    assert manifest["moat_mm"] is None
    assert manifest["plate_offset_mm"] is None

    rec = json.loads((out / "predictions.json").read_text())
    assert rec["coupon"]["base"] == "frame"
    assert rec["coupon"]["plate_bounds"] is None
    assert rec["coupon"]["moat_mm"] is None
    assert rec["coupon"]["plate_offset_mm"] is None
    assert [tuple(h) for h in rec["coupon"]["mounting_holes"]] == [
        tuple(h) for h in manifest["mounting_holes"]]

    # Rebuild the same sized+drilled coupon exactly as `test_write_kit_mounting_holes_are_
    # actually_cut` does, and check `default_mounting_holes` against the SAME sized composition
    # gives the SAME four hole positions `write_kit` put in the manifest -- i.e. frame-mode
    # hole placement is untouched by the new `base=`/`plate_margin_mm=` plumbing.
    rated_deflection_mm, depth_mm = 2.0, 5.0
    comp = RECIPES["serpentine"]("pla", depth_mm)
    sized = size_for_gauge(comp, rated_deflection_mm=rated_deflection_mm,
                           gauge=AIKOH_4001, depth_mm=depth_mm)
    tab = TabSpec()
    clearance = tab.frame_clearance_mm(rated_deflection_mm)
    expected = [
        (mh.x_mm, mh.y_mm, mh.diameter_mm)
        for mh in default_mounting_holes(
            sized.comp, diameter_mm=3.4, frame_width_mm=tab.frame_width_mm,
            frame_clearance_mm=clearance)
    ]
    got = [tuple(h) for h in manifest["mounting_holes"]]
    assert len(got) == 4
    for (gx, gy, gd), (ex, ey, ed) in zip(got, expected):
        assert gx == pytest.approx(ex)
        assert gy == pytest.approx(ey)
        assert gd == pytest.approx(ed)
