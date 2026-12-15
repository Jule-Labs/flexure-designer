import math
from flexure_designer_gen3.builder.registry import MODULE_REGISTRY, resolve_model
from flexure_designer_gen3.builder.composition import (
    Anchor,
    Composition,
    EnvelopeRect,
    ModuleInstance,
)


# ---------------------------------------------------------------------------
# Helper: build a minimal two-bar composition with a notch_hinge in the middle
# ---------------------------------------------------------------------------

def _hinge_two_bar_comp() -> Composition:
    """Driven two-bar: link_in → notch_hinge → link_out, horizontal layout.

    Layout (rest_angle_deg=0, all rotation_deg=0, 10 mm links):

      link_in: placed at (10, 50)
        in  → (10, 50)   ← mount anchor (grounds the chain)
        out → (20, 50)   ← coincident with hinge.port_a

      hinge: placed at (20, 50)  [hinge.port_a local = (0,0)]
        port_a → (20, 50)   ← coincident with link_in.out
        port_b → (35, 50)   ← lug_length=6 + notch_length=3 + lug_length=6 = 15 mm
                               (coincident with link_out.in)

      link_out: placed at (35, 50)
        in  → (35, 50)   ← coincident with hinge.port_b
        out → (45, 50)   ← input + output anchor (driven port; readout)

    §1.6 transmission: hinge.port_a is groundable but NOT at the mount (which is at
    (10,50), not (20,50)), so it goes into in_refs; hinge.port_b (role=output) goes into
    out_refs.  The BFS from the input anchor therefore flows:
        input_anchor(45,50) → link_out.out → [rigid body] → link_out.in
        → [coincidence] → hinge.port_b → [§1.6 edge] → hinge.port_a
        → [coincidence] → link_in.out → [rigid body] → link_in.in
    All three modules are reachable → no orphan.

    Stroke 0.3 mm (at the tip of link_out): the 10 mm rigid arm + 15 mm hinge
    is short enough that the co-rotational solver converges cleanly at this
    working point (confirmed empirically; 0.05 mm hits a step-size
    conditioning cliff in the line-search).
    """
    import flexure_designer_gen3.builder  # noqa: F401  (trigger registration)

    # 10 mm links stay within the rigid_link_straight validated band [10, 100].
    link_params = {"length_mm": 10.0, "link_width_mm": 4.0}
    hinge_params = {
        "notch_thickness_mm": 0.4,
        "notch_length_mm": 3.0,
        "lug_length_mm": 6.0,
        "rest_angle_deg": 0.0,
        "out_of_plane_thickness_mm": 3.0,
        "n_seg": 8,
    }

    # Resolved local port positions (rotation_deg=0, so world = module_origin + local).
    link_in_local  = resolve_model("rigid_link_straight.port.in")(link_params)   # (0, 0)
    link_out_local = resolve_model("rigid_link_straight.port.out")(link_params)  # (10, 0)
    h_a_local      = resolve_model("notch_hinge.port.port_a")(hinge_params)      # (0, 0)
    h_b_local      = resolve_model("notch_hinge.port.port_b")(hinge_params)      # (15, 0)

    # Module origins (world).
    LINK_IN_ORIGIN  = (10.0, 50.0)
    # hinge placed so port_a coincides with link_in.out
    HINGE_ORIGIN    = (LINK_IN_ORIGIN[0] + link_out_local[0] - h_a_local[0],
                       LINK_IN_ORIGIN[1] + link_out_local[1] - h_a_local[1])
    # link_out placed so 'in' coincides with hinge.port_b
    LINK_OUT_ORIGIN = (HINGE_ORIGIN[0] + h_b_local[0] - link_in_local[0],
                       HINGE_ORIGIN[1] + h_b_local[1] - link_in_local[1])

    # World coordinates of key ports.
    mount_xy  = (LINK_IN_ORIGIN[0]  + link_in_local[0],  LINK_IN_ORIGIN[1]  + link_in_local[1])
    driven_xy = (LINK_OUT_ORIGIN[0] + link_out_local[0], LINK_OUT_ORIGIN[1] + link_out_local[1])

    return Composition(
        envelope=EnvelopeRect(width_mm=160.0, height_mm=120.0),
        anchors=(
            Anchor(id="mount", role="mount",
                   x_mm=mount_xy[0], y_mm=mount_xy[1]),
            Anchor(id="drive", role="input",
                   x_mm=driven_xy[0], y_mm=driven_xy[1],
                   force_n=1.0, max_stroke_mm=0.3, force_axis="y"),
            Anchor(id="readout", role="output",
                   x_mm=driven_xy[0], y_mm=driven_xy[1],
                   motion_axis="y"),
        ),
        modules=(
            ModuleInstance(
                instance_id="link_in",
                module_id="rigid_link_straight",
                x_mm=LINK_IN_ORIGIN[0],
                y_mm=LINK_IN_ORIGIN[1],
                rotation_deg=0.0,
                parameters=link_params,
            ),
            ModuleInstance(
                instance_id="hinge",
                module_id="notch_hinge",
                x_mm=HINGE_ORIGIN[0],
                y_mm=HINGE_ORIGIN[1],
                rotation_deg=0.0,
                parameters=hinge_params,
            ),
            ModuleInstance(
                instance_id="link_out",
                module_id="rigid_link_straight",
                x_mm=LINK_OUT_ORIGIN[0],
                y_mm=LINK_OUT_ORIGIN[1],
                rotation_deg=0.0,
                parameters=link_params,
            ),
        ),
    )



def test_notch_hinge_in_catalog():
    import flexure_designer_gen3.builder  # noqa: F401  (triggers registration)
    assert "notch_hinge" in MODULE_REGISTRY, sorted(MODULE_REGISTRY)
    e = MODULE_REGISTRY["notch_hinge"]
    assert e.family == "notch_hinge"
    assert e.is_connector is False  # compliant, not a rigid body
    pids = {p.id for p in e.ports}
    assert pids == {"port_a", "port_b"}
    for p in e.ports:
        assert p.display_name.strip()
    pnames = {p.name for p in e.parameters}
    assert {"notch_thickness_mm", "notch_length_mm", "lug_length_mm",
            "rest_angle_deg", "out_of_plane_thickness_mm"} <= pnames


def test_notch_hinge_geometry_rest_angle():
    import flexure_designer_gen3.builder  # noqa: F401
    geom = resolve_model("notch_hinge.geometry")
    p = {"notch_thickness_mm": 0.4, "notch_length_mm": 3.0, "lug_length_mm": 6.0,
         "rest_angle_deg": 0.0, "out_of_plane_thickness_mm": 3.0, "fillet_radius_mm": 0.3}
    out0 = geom(p, world_x_mm=0.0, world_y_mm=0.0, rotation_deg=0.0)
    assert out0["outline"] and isinstance(out0["outline"][0], list)
    pb = resolve_model("notch_hinge.port.port_b")(p)
    assert math.isclose(pb[1], 0.0, abs_tol=1e-9)          # y == 0 when straight
    assert pb[0] > 0
    p90 = dict(p, rest_angle_deg=90.0)
    pb90 = resolve_model("notch_hinge.port.port_b")(p90)
    assert pb90[1] > 0.1, f"rest angle should lift port_b off-axis: {pb90}"


def test_notch_hinge_fragment_structure():
    import flexure_designer_gen3.builder  # noqa: F401
    analysis = resolve_model("notch_hinge.analysis")
    p = {"notch_thickness_mm": 0.4, "notch_length_mm": 3.0, "lug_length_mm": 6.0,
         "rest_angle_deg": 0.0, "out_of_plane_thickness_mm": 3.0, "n_seg": 4}
    frag = analysis(p, world_x_mm=10.0, world_y_mm=5.0, rotation_deg=0.0, instance_id="H1")
    fams = [e.family for e in frag.elements]
    assert fams.count("rigid_stub") == 2          # two lugs
    assert fams.count("blade") == 4               # n_seg notch beams
    terms = {t.port_id: t for t in frag.port_terminals}
    assert set(terms) == {"port_a", "port_b"}
    assert math.isclose(terms["port_a"].world_x_mm, 10.0)
    assert math.isclose(terms["port_a"].world_y_mm, 5.0)
    assert math.isclose(terms["port_b"].world_y_mm, 5.0, abs_tol=1e-9)   # straight => same world-y
    assert all(n.name.startswith("H1::") for n in frag.nodes)


def test_notch_hinge_fragment_rest_angle_geometry():
    import flexure_designer_gen3.builder  # noqa: F401
    analysis = resolve_model("notch_hinge.analysis")
    p = {"notch_thickness_mm": 0.4, "notch_length_mm": 3.0, "lug_length_mm": 6.0,
         "rest_angle_deg": 90.0, "out_of_plane_thickness_mm": 3.0, "n_seg": 4}
    frag = analysis(p, world_x_mm=0.0, world_y_mm=0.0, rotation_deg=0.0, instance_id="H2")
    terms = {t.port_id: t for t in frag.port_terminals}
    assert terms["port_b"].world_y_mm > 0.1, terms["port_b"]   # 90deg lifts port_b off-axis


def test_notch_hinge_audit_converges_bounded_stress():
    import flexure_designer_gen3.builder  # noqa: F401
    from flexure_designer_gen3.builder.modules.notch_hinge import _audit
    p = {"notch_thickness_mm": 0.4, "notch_length_mm": 3.0, "lug_length_mm": 6.0,
         "rest_angle_deg": 0.0, "out_of_plane_thickness_mm": 3.0, "n_seg": 8}
    r = _audit(p)
    print(f"[audit ra=0] ok={r.get('ok')}, converged={r.get('converged')}, "
          f"max_abs_element_rotation_rad={r.get('max_abs_element_rotation_rad'):.4f}, "
          f"bending_stress_in_plane={r.get('bending_stress_proxy_in_plane_mpa'):.1f} MPa")
    assert r.get("available") is True
    assert r.get("ok") is True, r
    assert r.get("converged") is True, r
    # Gate on the IN-PLANE bending proxy — the correct fiber distance for the
    # hinge's in-plane flexure. (The legacy stress_proxy_mpa uses the out-of-plane
    # fiber and over-reads ~7.5x; nonlinear_finite_stroke says use the in-plane
    # field for new code.)
    assert r["bending_stress_proxy_in_plane_mpa"] < 1500.0, r
    # Must achieve a REAL rotation (axial-slide near-zero rotation must never pass).
    assert r["max_abs_element_rotation_rad"] > 0.01, r


def test_notch_hinge_audit_rest_angle_converges():
    import flexure_designer_gen3.builder  # noqa: F401
    from flexure_designer_gen3.builder.modules.notch_hinge import _audit
    p = {"notch_thickness_mm": 0.4, "notch_length_mm": 3.0, "lug_length_mm": 6.0,
         "rest_angle_deg": 30.0, "out_of_plane_thickness_mm": 3.0, "n_seg": 8}
    r = _audit(p)
    print(f"[audit ra=30] converged={r.get('converged')}, "
          f"max_abs_element_rotation_rad={r.get('max_abs_element_rotation_rad'):.4f}")
    assert r.get("converged") is True, r
    assert r["max_abs_element_rotation_rad"] > 0.01, r


def test_notch_hinge_audit_large_rest_angle():
    """Audit at rest_angle_deg=90 — the previously broken case.

    A world-y force at port_b is AXIAL at 90° and gives ~0.005° rotation
    (false-pass).  The moment-driven audit must give real flexure: rotation > 0.01 rad.
    """
    import flexure_designer_gen3.builder  # noqa: F401
    from flexure_designer_gen3.builder.modules.notch_hinge import _audit
    p = {"notch_thickness_mm": 0.4, "notch_length_mm": 3.0, "lug_length_mm": 6.0,
         "rest_angle_deg": 90.0, "out_of_plane_thickness_mm": 3.0, "n_seg": 8}
    r = _audit(p)
    print(f"[audit ra=90] converged={r.get('converged')}, "
          f"max_abs_element_rotation_rad={r.get('max_abs_element_rotation_rad'):.4f}, "
          f"bending_stress_in_plane={r.get('bending_stress_proxy_in_plane_mpa'):.1f} MPa")
    assert r.get("converged") is True, r
    # REAL flexure — this is the case the old y-force audit silently got wrong.
    assert r["max_abs_element_rotation_rad"] > 0.01, r
    assert r["bending_stress_proxy_in_plane_mpa"] < 1500.0, r


def test_notch_hinge_audit_ok_false_when_over_stressed():
    """ok must be False when in-plane stress exceeds STRESS_CEILING_MPA (1500 MPa).

    Uses a larger target rotation (0.15 rad ≈ 8.6°) to push the default hinge
    into the over-stress regime while still converging.
    """
    import flexure_designer_gen3.builder  # noqa: F401
    from flexure_designer_gen3.builder.modules.notch_hinge import _audit
    p = {"notch_thickness_mm": 0.4, "notch_length_mm": 3.0, "lug_length_mm": 6.0,
         "rest_angle_deg": 0.0, "out_of_plane_thickness_mm": 3.0, "n_seg": 8}
    r = _audit(p, target_output_stroke_mm=0.15)
    print(f"[audit over-stress] params={p}, target_rot=0.15 rad, "
          f"converged={r.get('converged')}, ok={r.get('ok')}, "
          f"bending_stress_in_plane={r.get('bending_stress_proxy_in_plane_mpa'):.1f} MPa")
    # Must converge (solver can reach large rotations) but ok must be False.
    assert r.get("converged") is True, r
    assert r["bending_stress_proxy_in_plane_mpa"] > 1500.0, (
        f"Expected stress > 1500 MPa at 0.15 rad target; got "
        f"{r.get('bending_stress_proxy_in_plane_mpa')} MPa — pick a thinner notch "
        f"or larger target if needed."
    )
    assert r.get("ok") is False, r


def test_notch_hinge_kinematic_swings():
    import flexure_designer_gen3.builder  # noqa: F401
    kin = resolve_model("notch_hinge.kinematic")
    p = {"notch_thickness_mm": 0.4, "notch_length_mm": 3.0, "lug_length_mm": 6.0,
         "rest_angle_deg": 0.0, "out_of_plane_thickness_mm": 3.0}
    rest = kin(0.0, p)["deformed_outline_local"]
    flexed = kin(2.0, p)["deformed_outline_local"]
    # lug-B ring (index 2) must move when the hinge flexes; lug-A ring (index 0) must NOT.
    assert flexed[2] != rest[2], "lug B should swing when flexed"
    assert flexed[0] == rest[0], "lug A (fixed side) must not move"


# ---------------------------------------------------------------------------
# Task 6: composition audit — two-bar with notch_hinge in the middle
# ---------------------------------------------------------------------------

def test_notch_hinge_composition_audits():
    """A rigid_link → notch_hinge → rigid_link two-bar must pass audit_composition.

    Proves:
    - §1.6 transmission edge propagates reachability THROUGH the hinge
      (hinge.port_a → hinge.port_b), so link_in is not an orphan.
    - The lowering fragment-merge fuses the three modules at their coincident
      port-pairs into a single connected NonlinearModel.
    - The coupled FE solve converges (rigid arms + compliant notch, y-drive).
    """
    import flexure_designer_gen3.builder  # noqa: F401
    from flexure_designer_gen3.builder.audit import audit_composition

    comp = _hinge_two_bar_comp()
    r = audit_composition(comp)

    assert r.coupled_converged is True, (
        f"Two-bar with notch_hinge did NOT converge. "
        f"badge={r.badge!r}, "
        f"failure_reason={r.coupled_failure_reason!r}, "
        f"issues={list(r.composition_issues)}"
    )
    # No orphan: §1.6 transmission edge must carry reachability through the hinge.
    assert not any("orphan" in i.lower() for i in r.composition_issues), (
        f"Orphan detected — §1.6 transmission edge did not propagate through hinge: "
        f"{list(r.composition_issues)}"
    )
