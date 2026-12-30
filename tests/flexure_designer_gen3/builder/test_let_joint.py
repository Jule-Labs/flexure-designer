"""Numerical checks of the LET spring reduction. No measured specimens."""

import json
import sys
from pathlib import Path

import pytest

from flexure_designer_gen3.builder.let_joint import let_joint, main

EXAMPLE = Path(__file__).resolve().parents[3] / "examples/let-joint.json"
INPUT = json.loads(EXAMPLE.read_text(encoding="utf-8"))


def test_wilding_symmetric_let_reference():
    # Wilding 2011, Table 3.2 and Eqs. 3.1–3.3. Square section, J = 0.140833... mm^4.
    result = let_joint(**INPUT)
    assert result["torsion_stiffness_n_mm_per_rad"] == pytest.approx(2.68508134)
    assert result["bending_stiffness_n_mm_per_rad"] == pytest.approx(1400 / 48)
    stiffness = result["joint_stiffness_n_mm_per_rad"]
    assert stiffness == pytest.approx(2.56692583)
    # Table 3.3 reports a separate shell FEA at 30 degrees.
    assert stiffness / 2.593 - 1 == pytest.approx(-0.010056, abs=1e-6)
    assert result["rotation_rad"] == pytest.approx(0.00389571)
    assert result["torsion_compliance_fraction"] == pytest.approx(0.95599556)


@pytest.mark.parametrize("moment", [-0.01, 0, 0.01])
def test_sign_equilibrium_and_energy(moment):
    result = let_joint(**(INPUT | {"moment_n_mm": moment}))
    assert 2 * result["branch_moment_n_mm"] == -result["reaction_n_mm"] == moment
    assert result["rotation_rad"] == pytest.approx(moment / result["joint_stiffness_n_mm_per_rad"])
    energy = (
        4 * result["torsion_stiffness_n_mm_per_rad"] * result["twist_per_bar_rad"] ** 2
        + 2 * result["bending_stiffness_n_mm_per_rad"] * result["bend_per_strip_rad"] ** 2
    ) / 2
    assert energy == pytest.approx(moment * result["rotation_rad"] / 2)


def test_bending_axis_is_fixed_even_when_strip_is_narrower_than_sheet():
    base = let_joint(**INPUT)
    changed = let_joint(
        **(INPUT | {"bending_width_mm": 0.5, "thickness_mm": 2, "torsion_width_mm": 0.5})
    )
    assert changed["bending_stiffness_n_mm_per_rad"] == pytest.approx(
        4 * base["bending_stiffness_n_mm_per_rad"]
    )
    swapped = let_joint(**(INPUT | {"torsion_width_mm": 2, "thickness_mm": 0.5}))
    assert changed["torsion_stiffness_n_mm_per_rad"] == pytest.approx(
        swapped["torsion_stiffness_n_mm_per_rad"]
    )


@pytest.mark.parametrize("field", INPUT)
def test_invalid_inputs(field):
    values = [False, "1", float("nan"), float("inf")]
    if field != "moment_n_mm":
        values.extend([0, -1])
    for value in values:
        with pytest.raises(ValueError):
            let_joint(**(INPUT | {field: value}))


def test_json_entrypoint(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(sys, "argv", ["let_joint", str(EXAMPLE)])
    main()
    assert json.loads(capsys.readouterr().out) == let_joint(**INPUT)
    invalid = tmp_path / "bad.json"
    invalid.write_text(json.dumps(INPUT | {"legs": 4}))
    monkeypatch.setattr(sys, "argv", ["let_joint", str(invalid)])
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 2
    assert "legs" in capsys.readouterr().err
