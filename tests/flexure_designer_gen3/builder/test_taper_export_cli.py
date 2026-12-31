"""Exercise the tapered plate command and read back its cut geometry."""

import subprocess
import sys

import ezdxf
import pytest
from shapely.geometry import Polygon


def export(path, *options):
    return subprocess.run(
        [
            sys.executable,
            "scripts/export_taper_plate.py",
            str(path),
            "--process",
            "laser",
            "--length-mm",
            "20",
            "--start-mm",
            "0.4",
            "--end-mm",
            "1.2",
            *options,
        ],
        capture_output=True,
        text=True,
        check=False,
    )


def test_nominal_taper_and_advisory_stock(tmp_path):
    path = tmp_path / "plate.dxf"
    result = export(
        path,
        "--min-feature-mm",
        "0.4",
        "--slot-mm",
        "1",
        "--margin-mm",
        "3",
        "--reference",
        "fixed_fixed_blade",
        "--stock-mm",
        "0.8",
    )
    assert result.returncode == 0, result.stderr
    assert "out_of_plane_thickness_mm" in result.stderr
    assert "material 0.4, slot 0.6" in result.stdout
    drawing = ezdxf.readfile(path)
    assert drawing.units == ezdxf.units.MM
    lower, frame, upper = sorted(
        (Polygon(entity.get_points("xy")) for entity in drawing.modelspace()),
        key=lambda ring: ring.centroid.y,
    )
    assert frame.bounds == pytest.approx((-3, -4.6, 23, 4.6))
    assert upper.equals(Polygon([(0, 0.2), (20, 0.6), (20, 1.6), (0, 1.6)]))
    assert lower.distance(upper) == pytest.approx(0.4)
    original = path.read_bytes()
    assert export(path, "--min-feature-mm", "0.4").returncode == 2
    assert path.read_bytes() == original


@pytest.mark.parametrize(
    ("options", "message"),
    [
        ([], "blade thickness"),
        (["--min-feature-mm", "0.4", "--min-slot-mm", "2.1"], "slot width"),
        (["--stock-mm", "1"], "requires --reference"),
        (["--reference", "fixed_guided_blade", "--stock-mm", "nan"], "finite and positive"),
    ],
)
def test_refusal_leaves_no_drawing(tmp_path, options, message):
    path = tmp_path / "plate.dxf"
    result = export(path, *options)
    assert result.returncode == 2
    assert message in result.stderr and "Traceback" not in result.stderr
    assert not path.exists()
