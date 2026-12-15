"""Regression for the First Physical Part kit generator (scripts/make_first_part_kit.py).

The kit is the project's first physical validation: predictions are committed to git
BEFORE any real measurement exists (preregistration). This test pins that `build_kit`
produces every promised artifact, that the predictions record is a well-formed
schema-v2 record with an EMPTY measured half (no fabricated data), and that the
generated protocol document actually carries a predicted number plus the fidelity
disclaimer -- not just placeholder prose.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT / "scripts"))

from make_first_part_kit import build_kit  # noqa: E402

WINNER_RECIPE = {
    "id": "serpentine",
    "builder": "build_serpentine",
    "params": {
        "n_folds": 3,
        "blade_len_mm": 24.0,
        "blade_t_mm": 0.9,
        "pitch_mm": 10.0,
        "strand_sep_mm": 18.0,
        "out_of_plane_mm": 4.0,
    },
    "material": "pla",
    "tolerance": {
        "yield_frac": 0.27,
        "nominal": {"parasitic": 2.9931921057175847e-08, "stress_mpa": 13.268559743025726},
        "spec": {"max_parasitic_frac": 0.01},
    },
}

KIT_FILENAMES = (
    "flexure_fdm.svg",
    "flexure_fdm.dxf",
    "predictions.json",
    "PROTOCOL.md",
    "protocol.html",
    "README.md",
)


def test_build_kit_writes_all_six_kit_files(tmp_path):
    manifest = build_kit(WINNER_RECIPE, tmp_path / "kit", measurements_base=tmp_path / "measurements")
    for name in KIT_FILENAMES:
        p = tmp_path / "kit" / name
        assert p.exists(), f"missing kit file: {name}"
    assert set(manifest["files"]) == {
        "svg", "dxf", "predictions_json", "protocol_md", "protocol_html", "readme_md",
        "measurement_record",
    }


def test_predictions_json_is_schema_v2_with_empty_measured(tmp_path):
    build_kit(WINNER_RECIPE, tmp_path / "kit", measurements_base=tmp_path / "measurements")
    record = json.loads((tmp_path / "kit" / "predictions.json").read_text())
    assert record["schema_version"] == 2
    assert record["kind"] == "flexure_measurement_record"
    assert all(v is None for v in record["measured"].values())
    # predictions must be genuinely populated, not a stub
    assert record["predicted"]["input_stiffness_n_per_mm"] > 0
    assert record["predicted"]["oop_stiffness_n_per_mm"] > 0


def test_measurement_record_also_saved_to_measurements_base(tmp_path):
    manifest = build_kit(WINNER_RECIPE, tmp_path / "kit", measurements_base=tmp_path / "measurements")
    saved = Path(manifest["files"]["measurement_record"])
    assert saved.exists()
    assert saved.parent == tmp_path / "measurements"
    on_disk = json.loads(saved.read_text())
    assert on_disk["schema_version"] == 2
    assert all(v is None for v in on_disk["measured"].values())


def test_svg_bytes_are_well_formed(tmp_path):
    build_kit(WINNER_RECIPE, tmp_path / "kit", measurements_base=tmp_path / "measurements")
    svg_bytes = (tmp_path / "kit" / "flexure_fdm.svg").read_bytes()
    assert svg_bytes.startswith(b"<?xml") or svg_bytes.startswith(b"<svg")


def test_protocol_md_carries_predicted_stiffness_and_fidelity_caveat(tmp_path):
    build_kit(WINNER_RECIPE, tmp_path / "kit", measurements_base=tmp_path / "measurements")
    text = (tmp_path / "kit" / "PROTOCOL.md").read_text()
    record = json.loads((tmp_path / "kit" / "predictions.json").read_text())
    k_in = record["predicted"]["input_stiffness_n_per_mm"]
    assert f"{k_in:.4f}" in text
    assert "NOT a validated sign-off" in text


def test_protocol_html_is_self_contained_and_matches_protocol_md_numbers(tmp_path):
    build_kit(WINNER_RECIPE, tmp_path / "kit", measurements_base=tmp_path / "measurements")
    html = (tmp_path / "kit" / "protocol.html").read_text()
    record = json.loads((tmp_path / "kit" / "predictions.json").read_text())
    k_in = record["predicted"]["input_stiffness_n_per_mm"]
    assert "<style>" in html and "</style>" in html
    assert "http://" not in html and "https://" not in html
    assert f"{k_in:.4f}" in html
    assert "NOT a validated sign-off" in html


def test_hang_mass_schedule_stays_inside_elastic_regime(tmp_path):
    """Codex H1 + L5: the previous fixed 100/200/300/500 g schedule predicted ~7.7 mm of
    in-plane deflection for this part against a 2.0 mm rated stroke -- well past the
    elastic/rated regime the protocol claims to stay inside. The derived schedule must keep
    every predicted in-plane deflection under the rated stroke, and every predicted
    out-of-plane deflection under the 2 mm OOP cap."""
    from make_first_part_kit import (
        IN_PLANE_DEFLECTION_CAP_FRAC, OOP_DEFLECTION_CAP_MM, _predicted_content,
        _rebuild_composition,
    )

    comp, material = _rebuild_composition(WINNER_RECIPE)
    pv = _predicted_content(WINNER_RECIPE, comp, material, "hang-mass-probe")
    rated_stroke_mm = pv["record"]["rated_stroke_mm"]

    assert len(pv["hang_masses_in_g"]) >= 4
    for d in pv["deflections_in_mm"].values():
        assert d < rated_stroke_mm
        assert d <= IN_PLANE_DEFLECTION_CAP_FRAC * rated_stroke_mm + 1e-9

    assert len(pv["hang_masses_oop_g"]) >= 4
    for d in pv["deflections_oop_mm"].values():
        assert d <= OOP_DEFLECTION_CAP_MM + 1e-9

    # regenerated protocol text carries both tables' stop-early warnings.
    build_kit(WINNER_RECIPE, tmp_path / "kit", measurements_base=tmp_path / "measurements")
    text = (tmp_path / "kit" / "PROTOCOL.md").read_text()
    assert "Stop before" in text
    assert "SOFT direction" in text
    assert "6-7 stacked 1-euro coins" in text
    assert "~10 stacked 1-euro coins" not in text


def test_readme_states_preregistration_and_submission_paths(tmp_path):
    manifest = build_kit(WINNER_RECIPE, tmp_path / "kit", measurements_base=tmp_path / "measurements")
    text = (tmp_path / "kit" / "README.md").read_text()
    assert "before any measurement existed" in text
    assert manifest["label"] in text
    # Codex H2 minor: the git-anchor phrasing must replace the vaguer "un-fudgeable" claim.
    assert "tamper-evident record" in text
    assert "un-fudgeable" not in text


def test_build_kit_refuses_to_recapture_without_force_even_with_no_measured_data(tmp_path):
    """Codex H2: a prediction record must not silently drift once captured -- even BEFORE any
    measurement exists, re-running the kit generator for the same recipe must require an
    explicit --force (build_kit's `force` kwarg), not just when real measured data is present
    (that narrower guard is save_record's own, tested separately)."""
    import pytest

    meas_base = tmp_path / "measurements"
    build_kit(WINNER_RECIPE, tmp_path / "kit", measurements_base=meas_base)
    with pytest.raises(FileExistsError):
        build_kit(WINNER_RECIPE, tmp_path / "kit2", measurements_base=meas_base)
    # force=True recaptures cleanly.
    manifest = build_kit(WINNER_RECIPE, tmp_path / "kit2", measurements_base=meas_base,
                         force=True)
    assert Path(manifest["files"]["measurement_record"]).exists()


def test_predictions_json_is_strict_json(tmp_path):
    """predictions.json must round-trip through strict JSON (no bare Infinity/NaN tokens) --
    Codex M3."""
    manifest = build_kit(WINNER_RECIPE, tmp_path / "kit", measurements_base=tmp_path / "measurements")
    raw = Path(manifest["files"]["predictions_json"]).read_text()
    assert "Infinity" not in raw
    assert "NaN" not in raw
    record = json.loads(raw)
    assert record["schema_version"] == 2


def test_build_kit_refuses_to_clobber_measured_data_without_force(tmp_path):
    """Re-running the kit generator must never silently erase a real measured value
    already recorded under measurements_base (mirrors save_record's overwrite guard)."""
    import pytest

    from flexure_designer_gen3.builder.measurements import load_records

    meas_base = tmp_path / "measurements"
    build_kit(WINNER_RECIPE, tmp_path / "kit", measurements_base=meas_base)
    records = load_records(base=meas_base)
    assert len(records) == 1
    records[0]["measured"]["input_stiffness_n_per_mm"] = 0.61
    # seed a real measured value using the same overwrite guard save_record itself uses
    from flexure_designer_gen3.builder.measurements import save_record

    save_record(records[0], base=meas_base, force=True)
    with pytest.raises(FileExistsError):
        build_kit(WINNER_RECIPE, tmp_path / "kit", measurements_base=meas_base)
