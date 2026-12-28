"""Exercise the standalone circular blade export as a user would."""

import subprocess
import sys
from pathlib import Path

import ezdxf
import pytest

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "export_arc_blade.py"


def export(path, *options, sweep="-90"):
    return subprocess.run(
        [sys.executable, str(SCRIPT), str(path), "--radius-mm", "20", f"--sweep-deg={sweep}",
         "--process", "laser", *options],
        capture_output=True, text=True, check=False,
    )


def test_default_laser_floor_and_existing_file(tmp_path):
    path = tmp_path / "blade.dxf"
    result = export(path, "--thickness-mm", "0.4")
    assert result.returncode == 2 and "below laser default minimum feature 0.6 mm" in result.stderr
    assert not path.exists()
    result = export(path, "--thickness-mm", "0.6")
    assert result.returncode == 0, result.stderr
    original = path.read_bytes()
    assert export(path, "--thickness-mm", "0.8").returncode != 0
    assert path.read_bytes() == original


def test_custom_floor_preserves_nominal_geometry(tmp_path):
    path = tmp_path / "blade.dxf"
    result = export(path, "--thickness-mm", "0.4", "--min-feature-mm", "0.35")
    assert result.returncode == 0, result.stderr
    assert "custom minimum feature 0.35 mm" in result.stdout
    assert "Width only" in result.stdout
    (outline,) = ezdxf.readfile(path).modelspace()
    arcs = [e for e in outline.virtual_entities() if e.dxftype() == "ARC"]
    assert sorted(e.dxf.radius for e in arcs) == pytest.approx([19.8, 20.2])
    assert all(e.dxf.center.y == pytest.approx(-20) for e in arcs)


def test_short_arc_warns_but_exports_and_accepts_negative_scientific_notation(tmp_path):
    path = tmp_path / "short-arc.dxf"
    result = export(path, "--thickness-mm", "0.6", sweep="-5e-1")
    assert result.returncode == 0, result.stderr
    assert path.exists()
    assert "arc length 0.174533 mm is below the selected minimum feature 0.6 mm" in result.stderr


@pytest.mark.parametrize("floor", ["nan", "0", "0.61"])
def test_invalid_or_stricter_floor_creates_no_file(tmp_path, floor):
    path = tmp_path / "blade.dxf"
    assert export(path, "--thickness-mm", "0.6", "--min-feature-mm", floor).returncode == 2
    assert not path.exists()
