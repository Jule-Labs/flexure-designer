# refine_slot_plate (fabrication.py ~L322) returns (geometry, report). The report
# dict keys are: slot_width_mm, components_dropped, dropped_polys, fusing_gaps
# (list of (minx,miny,maxx,maxy) bounds tuples for interior voids the process
# would fuse shut), single_component, mount_count, area_mm2. The per-process floor
# dict is fabrication._PROCESS_FLOOR_MM = {"fdm": 0.8, "wire_edm": 0.35}. In-plane
# flexure thickness params live on each ModuleInstance's .parameters dict under the
# keys in manufacturability_gate._FLEXURE_THICKNESS_KEYS = (thickness_mm,
# hinge_thickness_mm, notch_thickness_mm, hinge_t_mm, blade_t_mm, notch_t_mm);
# out_of_plane (depth) keys are excluded. Empirically the compact_reducer's guide
# blade carries thickness_mm (= min_feature_mm), so min_feature_mm=0.2 yields a
# 0.2mm sub-floor blade (< both floors) and 0.4 yields one < the 0.8 fdm floor but
# >= the 0.35 wire_edm floor; geometry comes back as a single Polygon with no
# fusing_gaps in all the cases tested here.
# Task 3 VERIFY-API-FIRST findings:
#   analysis._mesh_polygon_with_gmsh(polygon: Polygon, target_size: float)
#       -> tuple[points ndarray (N,2), triangles ndarray (M,3) 0-based]; gmsh
#       imported lazily inside the function body.
#   analysis._nodes_in_region(points: ndarray, region: Polygon, fab_min_web: float)
#       -> ndarray[int] of node indices covered by region; strict .covers() first,
#       then retries with region.buffer(fab_min_web/2) if empty. THIS is the
#       patch->nodes primitive reused by _anchor_patches.
#   Anchor fields: id, role ("mount"/"input"/"output"), x_mm, y_mm,
#       force_axis (input), motion_axis (output). parallel_guide has mounts at
#       (10,5)/(30,5), input (10,25, force_axis="x"), output (30,25, motion_axis="x").
# Task 4 VERIFY-API-FIRST findings (read src/flexure_designer/analysis.py):
#   The region/index-mode solve is analysis._solve_plane_stress_full(
#       polygon, material, *, fixed_indices, loaded_indices,
#       load_direction=(fx,fy), load_total_n=1.0, target_mesh_size,
#       points=None, triangles=None) -> dict with keys:
#       {compliance, points, triangles, u (len 2N), D, thickness, loaded_indices}.
#       Load applied as load_total_n split EVENLY across loaded_indices along the
#       (normalized) load_direction. We pass our own meshed points/triangles so the
#       solve reuses the same mesh as _assemble_cst_sparse.
#   analysis._assemble_cst_sparse(points, triangles, D, thickness) -> scipy CSR,
#       shape (2N, 2N), DOF order [u0x,u0y,u1x,u1y,...].
#   analysis.PlaneStressMaterial(young_modulus_gpa, poisson_ratio, thickness):
#       .D is the 3x3 plane-stress matrix; .E_mpa = young_modulus_gpa*1000;
#       thickness is out-of-plane depth (mm). gen3 spring_steel blade: E=200 GPa,
#       nu=0.3, out_of_plane default 3.0 mm.
#   analysis.compute_cross_coupling_ratio(intended_dof("x"/"y"),
#       platform_node_indices, points, u) -> |orthogonal|/|intended| at platform.
# Cross-validation observed: realized continuum signed_ratio (1.039) vs
# beam-audit coupled_signed_ratio (1.000) for the clean parallel_guide agree
# to ~1.04x — see assertion below.
from flexure_designer_gen3.builder.realized_fea import (
    RealizedVerdict,
    REASON_GEOMETRY_UNREALIZABLE,
    REASON_GEOMETRY_FAILED,
    REASON_PATCH_UNRESOLVED,
    REASON_OFF_RATIO,
    REASON_NOT_ARTICULATING,
    REASON_FRAME_FALLBACK,
    REASON_MECHANISM_DROPPED,
    MIN_PATCH_NODES,
    verify_realized,
    _acquire_manufacturable_geometry,
    _mesh_solid,
    _anchor_patches,
    _solve_realized,
    _kinematic_validity,
    ART_THRESH,
    SE_FRAC_MIN,
    _DEFAULT_MATERIAL,
)
from flexure_designer_gen3.builder.audit import audit_composition
from flexure_designer_gen3.builder.composition import Composition, Anchor, EnvelopeRect
from flexure_designer_gen3.builder.compact_reducer import (
    build_compact_reducer,
    DEFAULT_PARAMS,
    build_guided_reducer,
    GUIDED_DEFAULT_PARAMS,
)
from flexure_designer_gen3.builder.examples import get_example


def test_realized_verdict_fields_and_ratio_convention():
    v = RealizedVerdict(process="wire_edm", ok=False, reason="solve_diverged")
    assert v.process == "wire_edm" and v.ok is False and v.reason == "solve_diverged"
    v2 = RealizedVerdict(process="wire_edm", ok=True, reason=None,
                         realized_signed_ratio_input_over_output=100.0,
                         realized_gain_output_over_input=0.01,
                         realized_parasitic_ratio=1e-3, dof_ok=True)
    assert v2.realized_signed_ratio_input_over_output == 100.0
    assert abs(v2.realized_gain_output_over_input - 0.01) < 1e-9
    assert v2.dof_ok is True


def test_acquire_refuses_subfloor_blade_both_processes():
    # min_feature_mm=0.2 → 0.2mm in-plane blade, below BOTH floors (0.35, 0.8).
    comp = build_compact_reducer({**DEFAULT_PARAMS, "min_feature_mm": 0.2})
    assert _acquire_manufacturable_geometry(comp, "wire_edm")[1] == REASON_GEOMETRY_UNREALIZABLE
    assert _acquire_manufacturable_geometry(comp, "fdm")[1] == REASON_GEOMETRY_UNREALIZABLE


def test_acquire_process_specific_floor():
    # min_feature_mm=0.4 → 0.4mm blade: below the 0.8 fdm floor but >= 0.35 wire_edm.
    comp = build_compact_reducer({**DEFAULT_PARAMS, "min_feature_mm": 0.4})
    assert _acquire_manufacturable_geometry(comp, "fdm")[1] == REASON_GEOMETRY_UNREALIZABLE
    poly, reason = _acquire_manufacturable_geometry(comp, "wire_edm")
    assert reason is None
    assert poly is not None


def test_verify_realized_fails_closed_when_plate_drops_the_mechanism():
    """Review 2026-11-10 finding 3: a lever with a 1.0 mm hinge is DROPPED from the wire_edm plate by the
    mount-pad clip (components_dropped=1). verify_realized used to return numbers read from frame nodes
    (+12.29 vs the correct beam -5.05, reason not_articulating). It must now fail closed, with no ratio."""
    from flexure_designer_gen3.builder import materials
    from flexure_designer_gen3.builder.recipes import build_lever
    comp = materials.with_material(
        build_lever({"input_arm_mm": 5.0, "output_arm_mm": 1.0, "hinge_len_mm": 1.0, "hinge_t_mm": 0.8}), "pla")
    poly, reason = _acquire_manufacturable_geometry(comp, "wire_edm")
    assert poly is None and reason == REASON_MECHANISM_DROPPED
    v = verify_realized(comp, "wire_edm")
    assert v.ok is False and v.reason == "mechanism_dropped_from_plate"
    assert v.realized_ratio_in_over_out_signed is None
    assert v.realized_signed_ratio_input_over_output is None


def test_acquire_clean_example_realizable():
    comp = get_example("parallel_guide")
    poly, reason = _acquire_manufacturable_geometry(comp, "wire_edm")
    assert reason is None
    assert poly is not None


def test_acquire_never_falls_back_to_composition_outline(monkeypatch):
    # FAIL-CLOSED: when refine_slot_plate raises, we must return
    # REASON_GEOMETRY_FAILED, never an idealized composition_outline polygon.
    import flexure_designer_gen3.builder.realized_fea as mod

    def _boom(*a, **k):
        raise RuntimeError("slot-plate exploded")

    monkeypatch.setattr(mod, "refine_slot_plate", _boom)
    comp = build_compact_reducer({**DEFAULT_PARAMS, "min_feature_mm": 0.4})
    poly, reason = _acquire_manufacturable_geometry(comp, "wire_edm")
    assert poly is None
    assert reason == REASON_GEOMETRY_FAILED


# ---------------------------------------------------------------------------
# Task 3: boundary-patch BCs from gen3 anchors
# ---------------------------------------------------------------------------

def test_anchor_patches_resolve_on_clean_guide():
    comp = get_example("parallel_guide")
    poly, reason = _acquire_manufacturable_geometry(comp, "wire_edm")
    assert reason is None and poly is not None

    points, triangles = _mesh_solid(poly, 0.3)
    assert points.shape[1] == 2 and triangles.shape[1] == 3

    patches, fail = _anchor_patches(comp, points)
    assert fail is None
    assert len(patches["mount_idx"]) >= MIN_PATCH_NODES
    assert len(patches["input_idx"]) >= MIN_PATCH_NODES
    assert len(patches["output_idx"]) >= MIN_PATCH_NODES
    # parallel_guide: input force_axis="x", output motion_axis="x".
    assert patches["input_axis"] == "x"
    assert patches["output_axis"] == "x"


def test_anchor_patches_fail_closed_off_solid():
    # Mesh the real guide solid, but pass a Composition whose anchors sit far
    # off the meshed solid -> no patch can resolve -> unresolved (fail closed).
    comp = get_example("parallel_guide")
    poly, _ = _acquire_manufacturable_geometry(comp, "wire_edm")
    points, _ = _mesh_solid(poly, 0.3)

    off = Composition(
        envelope=EnvelopeRect(width_mm=60.0, height_mm=80.0),
        anchors=(
            Anchor(id="m", role="mount", x_mm=1000.0, y_mm=1000.0),
            Anchor(id="i", role="input", x_mm=1000.0, y_mm=1000.0, force_axis="x"),
            Anchor(id="o", role="output", x_mm=1000.0, y_mm=1000.0, motion_axis="x"),
        ),
        modules=(),
    )
    patches, fail = _anchor_patches(off, points)
    assert patches == {}
    assert fail == REASON_PATCH_UNRESOLVED


# ---------------------------------------------------------------------------
# Task 4: continuum solve -> realized ratio + parasitic
# ---------------------------------------------------------------------------

def test_solve_realized_clean_guide_ratio_and_parasitic():
    comp = get_example("parallel_guide")
    poly, reason = _acquire_manufacturable_geometry(comp, "wire_edm")
    assert reason is None and poly is not None
    points, triangles = _mesh_solid(poly, 0.3)
    patches, fail = _anchor_patches(comp, points)
    assert fail is None

    res = _solve_realized(poly, patches, points, triangles, _DEFAULT_MATERIAL)
    assert "u" in res and res["u"] is not None
    assert res["K"] is not None
    assert res["n_nodes"] > 0
    # 1:1 guide: input/output displacement magnitudes ~ equal.
    sr = res["signed_ratio"]
    assert 0.5 <= sr <= 2.0, f"guide signed_ratio={sr} not ~1:1"
    # gain is reciprocal.
    assert abs(res["gain"] - 1.0 / sr) < 1e-9
    # parasitic is finite and non-negative.
    par = res["parasitic"]
    assert par >= 0.0
    assert par != float("inf")


def test_solve_realized_agrees_with_beam_audit():
    """Cross-validation: realized continuum signed_ratio vs the beam audit's
    coupled_signed_ratio for the clean parallel_guide.

    Both are 1:1 guides so both ratios should be ~1.0. OBSERVED: realized
    continuum signed_ratio = 1.039, beam coupled_signed_ratio = 1.000 -> they
    agree to within ~1.04x. We assert within 1.15x (a tight, honest bound that
    reflects the measured agreement). If they ever wildly disagree that is a real
    finding (the realized solid does not move like the beam skeleton), NOT
    something to mask with a loose tolerance.
    """
    comp = get_example("parallel_guide")
    poly, reason = _acquire_manufacturable_geometry(comp, "wire_edm")
    assert reason is None
    points, triangles = _mesh_solid(poly, 0.3)
    patches, fail = _anchor_patches(comp, points)
    assert fail is None
    res = _solve_realized(poly, patches, points, triangles, _DEFAULT_MATERIAL)
    realized_sr = res["signed_ratio"]

    a = audit_composition(comp)
    beam_sr = abs(a.coupled_signed_ratio)

    print(f"realized signed_ratio={realized_sr:.4f}  beam coupled={beam_sr:.4f}")
    factor = max(realized_sr / beam_sr, beam_sr / realized_sr)
    assert factor < 1.15, (
        f"realized {realized_sr:.4f} vs beam {beam_sr:.4f} disagree by {factor:.2f}x"
    )


# ---------------------------------------------------------------------------
# Task 5: normalized kinematic-validity verdict (articulation + web strain)
# ---------------------------------------------------------------------------

def _kv_for(comp, process="wire_edm", mesh_size=0.3):
    poly, reason = _acquire_manufacturable_geometry(comp, process)
    assert reason is None and poly is not None, f"geometry not acquirable: {reason}"
    points, triangles = _mesh_solid(poly, mesh_size)
    patches, fail = _anchor_patches(comp, points)
    assert fail is None, f"patches unresolved: {fail}"
    res = _solve_realized(poly, patches, points, triangles, _DEFAULT_MATERIAL)
    return _kinematic_validity(res, patches, poly)


def test_kinematic_validity_clean_guide_passes():
    comp = get_example("parallel_guide")
    dof_ok, diag = _kv_for(comp)
    print(
        f"[good guide] articulation={diag['articulation']:.3f}  "
        f"web_energy_fraction={diag['web_energy_fraction']:.4f}"
    )
    assert dof_ok is True
    # articulation is THE gate; clearly above thresh with margin (~19x).
    assert diag["articulation"] >= ART_THRESH
    # web_energy_fraction is a reported diagnostic, not a gate (calibration found
    # it does NOT separate good from rigid). Just assert it is present + finite.
    assert "web_energy_fraction" in diag
    assert 0.0 <= diag["web_energy_fraction"] <= 1.0


def test_kinematic_validity_rigid_guided_reducer_fails():
    comp = build_guided_reducer({**GUIDED_DEFAULT_PARAMS, "min_feature_mm": 0.4})
    dof_ok, diag = _kv_for(comp)
    print(
        f"[rigid reducer] articulation={diag['articulation']:.3f}  "
        f"web_energy_fraction={diag['web_energy_fraction']:.4f}"
    )
    assert dof_ok is False


def test_kinematic_validity_separation_margin():
    good = get_example("parallel_guide")
    rigid = build_guided_reducer({**GUIDED_DEFAULT_PARAMS, "min_feature_mm": 0.4})
    good_ok, good_diag = _kv_for(good)
    rigid_ok, rigid_diag = _kv_for(rigid)
    assert good_ok is True
    assert rigid_ok is False
    # The good guide's articulation is clearly above thresh; the rigid one is
    # on the wrong side of at least one gate. Assert a real separation margin on
    # the primary metric.
    print(
        f"articulation: good={good_diag['articulation']:.3f} "
        f"rigid={rigid_diag['articulation']:.3f} thresh={ART_THRESH}; "
        f"web: good={good_diag['web_energy_fraction']:.4f} "
        f"rigid={rigid_diag['web_energy_fraction']:.4f} min={SE_FRAC_MIN}"
    )
    # good clears the articulation gate with at least 1.3x headroom.
    assert good_diag["articulation"] >= ART_THRESH * 1.3


# ---------------------------------------------------------------------------
# Task 6: top-level verify_realized ordered gate + the Phase-1 proof harness
# ---------------------------------------------------------------------------

def test_proof_harness():
    from flexure_designer_gen3.builder import examples
    from flexure_designer_gen3.builder.compact_reducer import (
        build_compact_reducer, DEFAULT_PARAMS,
        build_guided_reducer, GUIDED_DEFAULT_PARAMS,
    )
    g = examples.get_example("parallel_guide")
    assert verify_realized(g, "wire_edm").ok is True               # known-good PASS
    gr = build_guided_reducer(dict(GUIDED_DEFAULT_PARAMS, min_feature_mm=0.4))
    assert verify_realized(gr, "wire_edm").dof_ok is False          # rigid guide FAILS kinematics
    r02 = build_compact_reducer(dict(DEFAULT_PARAMS, min_feature_mm=0.2))
    assert verify_realized(r02, "wire_edm").reason == REASON_GEOMETRY_UNREALIZABLE
    assert verify_realized(r02, "fdm").reason == REASON_GEOMETRY_UNREALIZABLE
    r04 = build_compact_reducer(dict(DEFAULT_PARAMS, min_feature_mm=0.4))
    assert verify_realized(r04, "fdm").reason == REASON_GEOMETRY_UNREALIZABLE  # 0.4mm sub-floor for FDM (0.8)

    # HONEST FINDING (do NOT loosen ART_THRESH to force this green): the prompt
    # expected the 0.4mm compact_reducer to PASS on wire_edm (geometry IS
    # realizable there — 0.4 >= the 0.35 wire_edm floor). It does NOT. The
    # realized continuum solid clears geometry but FAILS the articulation gate:
    # measured realized signed_ratio ~= 440 (target was 100) yet articulation
    # ~= 1.95 << ART_THRESH (50). The compact_reducer is a lever-style
    # reducer whose realized output node responds nearly as much to an
    # orthogonal push as to the intended-axis push, so by the kinematic-validity
    # gate (calibrated on the clean parallel_guide vs rigid-guide fixtures) it
    # does NOT articulate as a clean single-DOF reducer at this fidelity. The
    # gate threshold was calibrated in Task 5 and is left untouched; the test
    # records the real verdict instead of weakening the gate. See
    # docs/experiments/2026-06-15-realized-fea-phase1.md "Phase 1 complete".
    v04w = verify_realized(r04, "wire_edm")
    assert v04w.ok is False
    assert v04w.reason == REASON_NOT_ARTICULATING
    assert v04w.dof_ok is False
    # the realized solid IS geometrically acquirable + meshable on wire_edm
    # (numbers populated despite the kinematic failure), confirming the failure
    # is kinematic, not a geometry/floor rejection:
    assert v04w.n_nodes is not None and v04w.n_nodes > 0
    assert v04w.realized_signed_ratio_input_over_output is not None


# ---------------------------------------------------------------------------
# Trust prerequisites (2026-06-15): single-mesh ownership, frame-fallback
# provenance, strict JSON. Closed BEFORE running realized-FEA on WLI seeds so
# that data is meaningful (per the user's Option-2 scope).
# ---------------------------------------------------------------------------

def test_single_mesh_ownership_solve_reuses_caller_mesh():
    # The solve must NOT re-mesh: it operates on the exact points/triangles the
    # caller (and _anchor_patches) used, so patch indices and solved DOFs share
    # one node set. Assert object identity of the threaded mesh.
    comp = get_example("parallel_guide")
    poly, reason = _acquire_manufacturable_geometry(comp, "wire_edm")
    assert reason is None
    points, triangles = _mesh_solid(poly, 0.3)
    patches, fail = _anchor_patches(comp, points)
    assert fail is None
    res = _solve_realized(poly, patches, points, triangles, _DEFAULT_MATERIAL)
    assert res["points"] is points
    assert res["triangles"] is triangles
    assert res["n_nodes"] == len(points)


def test_frame_fallback_provenance_recorded():
    # The clean guide's tight envelope triggers the bbox+margin fallback; the
    # verdict must record it as structured provenance, not just a log line.
    comp = get_example("parallel_guide")
    v = verify_realized(comp, "wire_edm")
    assert v.frame_fell_back is True
    assert v.geometry_provenance is not None
    assert v.geometry_provenance["fell_back"] is True
    assert "envelope_mm" in v.geometry_provenance
    # default fixed_area=False -> fallback does NOT change the verdict.
    assert v.ok is True


def test_fixed_area_claim_fails_on_frame_fallback():
    # Same clean guide, but asserting a fixed-area footprint: the fallback means
    # the declared envelope did not contain the part -> HARD fail, BEFORE solve.
    comp = get_example("parallel_guide")
    v = verify_realized(comp, "wire_edm", fixed_area=True)
    assert v.ok is False
    assert v.reason == REASON_FRAME_FALLBACK
    assert v.frame_fell_back is True
    # fail is raised at gate 1b, before any solve -> no measured numbers.
    assert v.n_nodes is None


def test_to_dict_is_strict_json():
    import json
    comp = get_example("parallel_guide")
    v = verify_realized(comp, "wire_edm")
    d = v.to_dict()
    # round-trips through STRICT json (allow_nan=False) with no tuples/ndarrays.
    s = json.dumps(d, allow_nan=False)
    d2 = json.loads(s)
    assert d2["process"] == "wire_edm"
    assert d2["ok"] is True
    assert d2["frame_fell_back"] is True
    assert isinstance(d2["geometry_provenance"]["envelope_mm"], list)
    assert d2["realized_signed_ratio_input_over_output"] is not None


def test_to_dict_coerces_non_finite_floats(tmp_path):
    # gain = 1/0 -> inf must not leak into the strict JSON (reviewer F3).
    import json
    v = RealizedVerdict(process="wire_edm", ok=True, reason=None,
                        realized_signed_ratio_input_over_output=0.0,
                        realized_gain_output_over_input=float("inf"),
                        realized_parasitic_ratio=float("nan"))
    d = v.to_dict()
    assert d["realized_gain_output_over_input"] is None
    assert d["realized_parasitic_ratio"] is None
    # strict dump must succeed (would raise if a bare Infinity/NaN survived).
    json.dumps(d, allow_nan=False)


def test_frame_provenance_flags_mount_expansion():
    # A mount anchor outside the declared envelope expands the realized frame
    # WITHOUT a mechanism-bbox fallback (mech empty) -> expanded_for_mounts True,
    # fell_back False (reviewer F2 — the previously-missed expansion path).
    from flexure_designer_gen3.builder.fabrication import frame_fallback_provenance
    comp = Composition(
        envelope=EnvelopeRect(width_mm=60.0, height_mm=80.0),
        anchors=(
            Anchor(id="m", role="mount", x_mm=500.0, y_mm=500.0),
            Anchor(id="i", role="input", x_mm=10.0, y_mm=10.0, force_axis="x"),
            Anchor(id="o", role="output", x_mm=20.0, y_mm=10.0, motion_axis="x"),
        ),
        modules=(),
    )
    prov = frame_fallback_provenance(comp)
    assert prov["fell_back"] is False
    assert prov["expanded_for_mounts"] is True
    assert "final_frame_bounds" in prov
    # the final frame reaches out past the 60x80 envelope to the (500,500) mount.
    x0, y0, x1, y1 = prov["final_frame_bounds"]
    assert x1 > 60.0 and y1 > 80.0


def test_verify_realized_short_circuits_before_solve():
    # An unrealizable geometry must return its reason from the ORDERED gate
    # BEFORE any mesh/solve runs -> no measured numbers populated.
    from flexure_designer_gen3.builder.compact_reducer import (
        build_compact_reducer, DEFAULT_PARAMS,
    )
    r02 = build_compact_reducer(dict(DEFAULT_PARAMS, min_feature_mm=0.2))
    v = verify_realized(r02, "wire_edm")
    assert v.ok is False
    assert v.reason == REASON_GEOMETRY_UNREALIZABLE
    assert v.n_nodes is None
    assert v.realized_signed_ratio_input_over_output is None


def test_realized_deformation_fields_and_shapes():
    # The UI viewer's realized-FEA deformation field: a clean 1:1 guide returns a
    # consistent rest mesh + a per-1mm-input displacement field, with ratio ~1.
    import numpy as np
    from flexure_designer_gen3.builder.realized_fea import realized_deformation
    from flexure_designer_gen3.builder.recipes import build_guide

    g = build_guide({"blade_len_mm": 20.0, "blade_t_mm": 0.5, "span_mm": 20.0}, motion_axis="x")
    d = realized_deformation(g, "wire_edm")
    assert "error" not in d, d
    n = d["n_nodes"]
    assert n > 100 and d["n_triangles"] > 100
    assert len(d["points"]) == n and len(d["displacement_per_mm"]) == n
    assert all(len(p) == 2 for p in d["points"][:5])
    assert all(len(t) == 3 for t in d["triangles"][:5])
    # 1:1 guide -> realized ratio close to 1; metrics finite.
    assert d["signed_ratio"] is not None and 0.5 < d["signed_ratio"] < 2.0
    assert d["parasitic"] is not None
    assert d["input_axis"] == "x" and d["output_axis"] == "x"
    # displacement is normalized so the INPUT patch moves ~1mm.
    disp = np.asarray(d["displacement_per_mm"])
    assert np.all(np.isfinite(disp))
    assert len(d["bbox"]) == 4


def test_realized_deformation_fails_closed_on_bad_composition():
    # No input anchor -> patches fail closed -> {"error": ...}, never raises.
    from flexure_designer_gen3.builder.realized_fea import (
        realized_deformation, REASON_PATCH_UNRESOLVED,
    )
    from flexure_designer_gen3.builder.recipes import build_guide
    from dataclasses import replace
    g = build_guide({"blade_len_mm": 20.0, "blade_t_mm": 0.5, "span_mm": 20.0}, motion_axis="x")
    no_input = replace(g, anchors=tuple(a for a in g.anchors if a.role != "input"))
    d = realized_deformation(no_input, "wire_edm")
    assert d.get("error") == REASON_PATCH_UNRESOLVED


def test_realized_deformation_multi_input_per_axis_fields():
    # A multi-DOF stage (precision_xy: drive_base/y + drive_top/x) must return a per-input
    # displacement field for EACH input, so the UI can drive each axis with its own slider
    # (linear superposition). The first input's field is also kept for back-compat.
    from flexure_designer_gen3.builder.realized_fea import realized_deformation
    from flexure_designer_gen3.builder.precision_xy import build_precision_xy
    d = realized_deformation(build_precision_xy(), "wire_edm")
    assert "error" not in d, d
    assert d["n_inputs"] == 2
    ids = {i["id"] for i in d["inputs"]}
    assert {"drive_base", "drive_top"} <= ids
    axes = {i["id"]: i["axis"] for i in d["inputs"]}
    assert axes["drive_base"] == "y" and axes["drive_top"] == "x"
    n = d["n_nodes"]
    for inp in d["inputs"]:
        assert len(inp["displacement_per_mm"]) == n
    # back-compat single field == the first input's field
    assert d["displacement_per_mm"] == d["inputs"][0]["displacement_per_mm"]
