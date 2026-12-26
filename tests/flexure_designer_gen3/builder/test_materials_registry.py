import math, pathlib, re
from flexure_designer_gen3.builder.materials import (
    MATERIALS, MATERIAL_DENSITY_KG_M3, material_E_mpa, material_props, with_material,
    COMPLIANT_MODULE_IDS)
from flexure_designer_gen3.builder.examples import get_example
from flexure_designer_gen3.builder.lowering import lower_composition_to_model
from flexure_designer_gen3.nonlinear_linear_solve import solve_linear_frame

MODULES_DIR = pathlib.Path("src/flexure_designer_gen3/builder/modules")

def test_registry_has_all_legacy_materials_and_density_matches():
    for name in ("spring_steel", "Al6061T6", "Ti6Al4V", "PEEK", "pla", "petg"):
        m = material_props(name)
        assert m.E_mpa > 0 and m.yield_mpa > 0 and m.density_kg_m3 > 0
        assert MATERIAL_DENSITY_KG_M3[name] == m.density_kg_m3
    assert material_E_mpa("pla") == 3500.0

def test_no_compliant_module_hardcodes_youngs_modulus():
    offenders = []
    for f in MODULES_DIR.glob("*.py"):
        src = f.read_text()
        if re.search(r"^_E_MPA\s*=", src, re.M) or re.search(r"^_MATERIALS\s*=", src, re.M):
            offenders.append(f.name)
    assert offenders == [], f"modules still define their own E / material table: {offenders}"

def _k_input(comp):
    lo = lower_composition_to_model(comp)
    res = solve_linear_frame(lo.model, loads=lo.base_loads, fixed_dofs=lo.fixed_dofs,
                             moment_springs=getattr(lo.model, "pivot_moment_springs", ()))
    n, d = lo.input_dof
    return 1.0 / abs(float(res.displacements_mm[res.dof_map[n][d]]))

def test_with_material_changes_lever_stiffness_by_modulus_ratio():
    comp = get_example("precision_reducer")   # contains a lever + blades
    k_steel = _k_input(with_material(comp, "spring_steel"))
    k_pla = _k_input(with_material(comp, "pla"))
    ratio = k_steel / k_pla
    expected = material_E_mpa("spring_steel") / material_E_mpa("pla")
    assert abs(ratio - expected) / expected < 0.02, (ratio, expected)

def test_with_material_tags_every_compliant_module():
    comp = with_material(get_example("flexure_pivot"), "petg")
    for m in comp.modules:
        if m.module_id in COMPLIANT_MODULE_IDS:
            assert m.parameters.get("material") == "petg", m.module_id

def test_stress_and_fatigue_ceiling_follow_non_default_material():
    from flexure_designer_gen3.builder.audit import _stress_ceiling_mpa, _fatigue_ceiling_mpa

    # A single notch_hinge (no fixed_guided_blade) tagged PLA must be gated
    # against PLA's yield/fatigue, not the spring-steel fallback.
    pla_pivot = with_material(get_example("flexure_pivot"), "pla")
    assert _stress_ceiling_mpa(pla_pivot) == 50.0
    assert _fatigue_ceiling_mpa(pla_pivot) == 15.0

    # Untouched spring-steel composition must be unchanged.
    steel_reducer = get_example("precision_reducer")
    assert _stress_ceiling_mpa(steel_reducer) == 1500.0
    assert _fatigue_ceiling_mpa(steel_reducer) == 750.0


# ---------------------------------------------------------------------------
# F8 — registry completeness: oop_frame's nu and dynamics_fatigue's yield/
# endurance anchors must come from the SAME materials registry every other
# module reads, instead of hardcoded spring-steel constants.
# ---------------------------------------------------------------------------

def _pla_serpentine():
    from flexure_designer_gen3.builder.serpentine import build_serpentine
    return with_material(build_serpentine({}), "pla")


def test_verify_out_of_plane_resolves_nu_from_material_pla():
    from flexure_designer_gen3.builder.oop_frame import verify_out_of_plane

    r = verify_out_of_plane(_pla_serpentine(), payload_kg=0.0)
    assert r["ok"] is True
    assert r["nu_used"] == 0.36                 # pla's registered nu (materials.py)

    steel = verify_out_of_plane(get_example("precision_reducer"), payload_kg=0.0)
    assert steel["ok"] is True
    assert steel["nu_used"] == 0.30              # spring_steel's registered nu, unchanged


def test_oop_frame_nu_actually_changes_the_solved_torsion_response():
    # Isolate the nu effect from the E effect (which also changes between
    # materials): call _solve_3d directly on the SAME lowered model with
    # nu=0.30 vs nu=0.36 for one unit Mx (torsion-sensitive) load at the
    # output node, and assert the resulting rx rotation differs. This is
    # the direct regression for "PLA's torsional terms were wrong by
    # several percent because nu was hardcoded to 0.3".
    from flexure_designer_gen3.builder.oop_frame import _solve_3d, _fixed_dofs_3d
    from flexure_designer_gen3.builder.lowering import lower_composition_to_model
    from flexure_designer_gen3.nonlinear_compiler import get_pivot_grounded_dofs

    comp = _pla_serpentine()
    lo = lower_composition_to_model(comp)
    model = lo.model
    fixed_2d = list(dict.fromkeys(list(lo.fixed_dofs) + list(get_pivot_grounded_dofs(model))))
    fixed3d = _fixed_dofs_3d(fixed_2d)
    out_node, _axis2d = lo.output_dof
    mx_load = {out_node: (0.0, 0.0, 0.0, 1.0, 0.0, 0.0)}

    u_030, dm_030 = _solve_3d(model, fixed3d, mx_load, 0.30)
    u_036, dm_036 = _solve_3d(model, fixed3d, mx_load, 0.36)
    rx_030 = u_030[dm_030[out_node] + 3]
    rx_036 = u_036[dm_036[out_node] + 3]
    assert rx_030 != rx_036
    assert abs(rx_036 - rx_030) / abs(rx_030) > 0.01   # a few-percent-scale difference, not noise

    # And end to end through verify_out_of_plane, the PLA composition's
    # (nu=0.36) oop_stiffness_n_per_mm differs from the same model solved at
    # spring-steel's nu=0.30 (isolating nu, not also changing E).
    from flexure_designer_gen3.builder.oop_frame import verify_out_of_plane
    r_pla = verify_out_of_plane(comp, payload_kg=0.0)
    u_fz_030, dm_fz_030 = _solve_3d(model, fixed3d, {out_node: (0.0, 0.0, 1.0, 0.0, 0.0, 0.0)}, 0.30)
    oop_k_030 = 1.0 / abs(u_fz_030[dm_fz_030[out_node] + 2])
    assert r_pla["oop_stiffness_n_per_mm"] != oop_k_030


def test_spring_steel_oop_stiffness_with_rectangular_torsion(monkeypatch):
    from flexure_designer_gen3.builder import oop_frame

    comp = get_example("precision_reducer")
    r = oop_frame.verify_out_of_plane(comp, payload_kg=0.1)
    assert r["ok"] is True
    assert r["nu_used"] == 0.30
    assert math.isclose(r["oop_stiffness_n_per_mm"], 145.752297, rel_tol=1e-6)

    # Isolate the #30 change by restoring only the former thin-strip approximation.
    monkeypatch.setattr(
        oop_frame, "rectangular_torsion_constant", lambda t, h: max(t, h) * min(t, h)**3 / 3
    )
    old = oop_frame.verify_out_of_plane(comp, payload_kg=0.1)
    assert old["nu_used"] == r["nu_used"]
    assert math.isclose(old["oop_stiffness_n_per_mm"], 146.595081, rel_tol=1e-6)


def test_dynamics_fatigue_report_names_material_and_anchors():
    from flexure_designer_gen3.builder.dynamics_fatigue import dynamics_fatigue_report

    d_pla = dynamics_fatigue_report(_pla_serpentine())
    assert d_pla["material"]["name"] == "pla"
    assert d_pla["material"]["endurance_mpa"] == 15.0
    assert d_pla["material"]["yield_mpa"] == 50.0
    assert d_pla["fatigue"]["material"] == "pla"
    assert d_pla["fatigue"]["endurance_mpa"] == 15.0

    d_steel = dynamics_fatigue_report(get_example("precision_reducer"))
    assert d_steel["material"]["name"] == "spring_steel"
    assert d_steel["material"]["endurance_mpa"] == 750.0
    assert d_steel["fatigue"]["endurance_mpa"] == 750.0
