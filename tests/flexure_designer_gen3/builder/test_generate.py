"""Tests for the generative composer (generate.py).

The engine enumerates guide-on-guide stacks and SELECTS the realized-valid ones
via physics (response-Jacobian rank + the manufacturability gate), not by hand-
picking. These pin the honest selection behavior.
"""
from __future__ import annotations

from flexure_designer_gen3.builder.generate import (
    generate_2dof_translation, BALANCE_MIN,
)


BLADES = {"blade_len_mm": 20.0, "blade_t_mm": 0.5, "span_mm": 20.0}


def test_engine_selects_the_orthogonal_xy_pairs():
    cands = generate_2dof_translation(BLADES)
    targets = [c for c in cands if c.is_target]
    # The genuine, gate-clean 2-DOF stages are exactly the two CROSS-AXIS pairs:
    # x-base+y-top and y-base+x-top (the latter closed by the placement search in
    # stack_stages). The same-axis pairs are not 2-DOF.
    assert {(t.base_axis, t.top_axis) for t in targets} == {("x", "y"), ("y", "x")}, \
        [c.summary() for c in cands]
    for t in targets:
        assert t.gate_passed
        assert t.independence is not None and t.independence > 0.9
        # Not just independent but BALANCED (both DOFs actually move) — the
        # magnitude/balance floor (reviewer P2) must not reject a real winner.
        assert t.balance is not None and t.balance >= BALANCE_MIN, t.summary()
        assert all(n is not None and n > 0 for n in t.response_norms)
    # A target ranks first (ahead of every rejected same-axis pair).
    assert cands[0].is_target


def test_xy_gallery_extracts_winner_fields(monkeypatch):
    # generate_xy_gallery is a thin wrapper: for each param dict it keeps the best
    # is_target winner and extracts (recipe, independence, balance, response_norms,
    # footprint). Pin that extraction WITHOUT re-running FEA by mocking the engine.
    import flexure_designer_gen3.builder.generate as gen

    class _Env:
        width_mm = 60.0
        height_mm = 70.0

    class _Comp:
        envelope = _Env()

    win = gen.GeneratedCandidate(recipe="guide[x] (+) guide[y]", base_axis="x", top_axis="y",
                                 composition=_Comp(), is_target=True, independence=1.0,
                                 balance=0.5, response_norms=(8.5e-3, 1.6e-2))
    loser = gen.GeneratedCandidate(recipe="guide[x] (+) guide[x]", base_axis="x", top_axis="x",
                                   is_target=False, reject_reason="rank-deficient")
    monkeypatch.setattr(gen, "generate_2dof_translation", lambda params, **kw: [win, loser])

    g = gen.generate_xy_gallery([{"span_mm": 20.0}, {"span_mm": 24.0}])
    assert len(g) == 2
    for e in g:
        assert e["recipe"] == "guide[x] (+) guide[y]"
        assert e["independence"] == 1.0 and e["balance"] == 0.5
        assert e["response_norms"] == [8.5e-3, 1.6e-2]
        assert e["footprint_mm"] == [60.0, 70.0]


def test_xy_gallery_records_no_winner(monkeypatch):
    import flexure_designer_gen3.builder.generate as gen
    loser = gen.GeneratedCandidate(recipe="x", base_axis="x", top_axis="x",
                                   is_target=False, reject_reason="rank-deficient")
    monkeypatch.setattr(gen, "generate_2dof_translation", lambda params, **kw: [loser])
    g = gen.generate_xy_gallery([{"span_mm": 20.0}])
    assert g[0]["winner"] is None and "rank-deficient" in g[0]["reject"]


_PRECISION_PARAMS = {"blade_len_mm": 21.0, "blade_t_mm": 0.65, "span_mm": 24.0,
                     "plate_w_mm": 21.0, "plate_h_mm": 7.0, "top_span": 16.0}


def _run_precision_gallery(monkeypatch, *, gate_ok, standalone, base_vec, top_vec):
    """Run generate_precision_xy_gallery for one config with mocked FEA/gate (the geometry
    build + stack run for real, fast). Returns the single result dict."""
    import flexure_designer_gen3.builder.generate as gen

    class _G:
        passed = gate_ok
        failures = []

    def _fake_vc(comp, *, drives, output_id, mesh_size=None):
        if len(drives) == 1:                       # standalone precision-base drive
            d = drives[0]
            return {"matrix": {f"{d[0]}/{d[1]}": {"out_x": standalone[0], "out_y": standalone[1]}}}
        return {"matrix": {"drive_base/y": {"out_x": base_vec[0], "out_y": base_vec[1]},
                           "drive_top/x": {"out_x": top_vec[0], "out_y": top_vec[1]}}}

    monkeypatch.setattr(gen, "gate_manufacturability", lambda *a, **k: _G())
    monkeypatch.setattr(gen, "verify_coupling", _fake_vc)
    g = gen.generate_precision_xy_gallery([dict(_PRECISION_PARAMS)])
    assert len(g) == 1 and "error" not in g[0], g
    return g[0]


def test_generate_multidof_catalog_aggregates_classes(monkeypatch):
    # The unified catalog runs each architecture-class generator and aggregates. Mock both
    # galleries (no FEA) and check the catalog keys + validated counts per class.
    import flexure_designer_gen3.builder.generate as gen
    monkeypatch.setattr(gen, "generate_xy_gallery",
                        lambda grid, **k: [{"recipe": "guide[x] (+) guide[y]"}, {"winner": None}])
    monkeypatch.setattr(gen, "generate_precision_xy_gallery",
                        lambda grid, **k: [{"validated": True}, {"validated": False}, {"validated": True}])
    cat = gen.generate_multidof_catalog()
    assert cat["architecture_classes"] == ["guide_xy", "precision_xy"]
    assert cat["classes"]["guide_xy"]["n_validated"] == 1      # one has a recipe
    assert cat["classes"]["precision_xy"]["n_validated"] == 2  # two validated
    assert cat["n_validated_total"] == 3
    assert cat["classes"]["precision_xy"]["builder"] == "precision_xy"


def test_precision_gallery_positive(monkeypatch):
    # base y-dominant, top x-dominant, suppression 2x, gate ok -> validated.
    e = _run_precision_gallery(monkeypatch, gate_ok=True, standalone=(1e-4, 2e-3),
                               base_vec=(1e-5, 1e-3), top_vec=(1e-3, 1e-5))
    assert e["validated"] is True
    assert e["independence"] > 0.9 and e["suppression"] <= 5.0
    assert e["base_y_dominance"] > 0.9 and e["top_x_dominance"] > 0.9


def test_precision_gallery_rejects_gate_fail(monkeypatch):
    e = _run_precision_gallery(monkeypatch, gate_ok=False, standalone=(1e-4, 2e-3),
                               base_vec=(1e-5, 1e-3), top_vec=(1e-3, 1e-5))
    assert e["validated"] is False and e["gate_passed"] is False


def test_precision_gallery_rejects_high_suppression(monkeypatch):
    # standalone base moves a lot; stacked base barely moves -> suppression >> 5 -> reject.
    e = _run_precision_gallery(monkeypatch, gate_ok=True, standalone=(1e-5, 2e-3),
                               base_vec=(1e-7, 1e-4), top_vec=(1e-3, 1e-5))
    assert e["suppression"] > 5.0 and e["validated"] is False


def test_precision_gallery_rejects_wrong_axis_dominance(monkeypatch):
    # base drive comes out mostly x (NOT y-dominant) -> reject even if balanced/independent.
    e = _run_precision_gallery(monkeypatch, gate_ok=True, standalone=(1e-3, 1e-4),
                               base_vec=(1e-3, 1e-5), top_vec=(1e-5, 1e-3))
    assert e["base_y_dominance"] < 0.9 and e["validated"] is False


def test_process_is_threaded_into_stack_stages(monkeypatch):
    # reviewer P1: the engine's `process` must reach stack_stages' internal placement
    # search, so search-selection and the final gate agree on the process. Capture the
    # kwarg (raise to skip the FEA path — we only assert the contract).
    import flexure_designer_gen3.builder.generate as gen
    seen = []

    def fake_stack(base, top, **kw):
        seen.append(kw.get("process"))
        raise RuntimeError("stop before FEA")

    monkeypatch.setattr(gen, "stack_stages", fake_stack)
    gen.generate_2dof_translation(BLADES, process="fdm")
    assert seen and all(p == "fdm" for p in seen), seen


def test_engine_rejects_redundant_same_axis_by_rank():
    # guide[x]+guide[x] and guide[y]+guide[y] are compliant 1-DOF series, NOT 2-DOF.
    # Their per-drive cross-talk is low, so ONLY the rank (independence) test catches
    # them. This pins that the engine rejects them for the right reason.
    cands = generate_2dof_translation(BLADES)
    same = {(c.base_axis, c.top_axis): c for c in cands
            if c.base_axis == c.top_axis}
    assert ("x", "x") in same and ("y", "y") in same
    for c in same.values():
        assert not c.is_target
        assert c.independence is not None and c.independence < 0.5
        assert "rank-deficient" in (c.reject_reason or "")
