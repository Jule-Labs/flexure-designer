"""Check an optional coupon DXF against the original SVG and sheet."""

import ezdxf
import pytest

from flexure_designer_gen3.cli import main


@pytest.fixture
def coupon(tmp_path):
    folder = tmp_path / "coupon"
    args = [
        "width-coupon",
        "--process",
        "laser",
        "--thickness",
        "3",
        "--widths",
        "0.4",
        "0.6",
        "0.4",
        "--out",
        str(folder),
        "--dxf",
    ]
    assert main(args) == 0
    return folder / "coupon.svg", folder / "measurements.csv", folder / "coupon.dxf"


def _check(svg, sheet, drawing):
    return main(["check-width-coupon", str(svg), str(sheet), "--dxf", str(drawing)])


def test_matching_coupon_is_read_only(coupon):
    original = [path.read_bytes() for path in coupon]
    assert _check(*coupon) == 0
    assert [path.read_bytes() for path in coupon] == original


@pytest.mark.parametrize(
    "change",
    ["units", "base", "invisible", "arc", "label", "hidden", "missing", "extra", "invalid"],
)
def test_rejects_mismatched_dxf(coupon, capsys, change):
    drawing = coupon[2]
    doc = ezdxf.readfile(drawing)
    space = doc.modelspace()
    if change == "units":
        doc.units = ezdxf.units.IN
    elif change == "base":
        doc.header["$INSBASE"] = (0, 5, 0)
    elif change == "invisible":
        space.query("TEXT")[0].dxf.invisible = 1
    elif change == "arc":
        notch = next(cut for cut in space.query("LWPOLYLINE") if cut.has_arc)
        notch.set_points(notch.get_points("xy"), format="xy")
    elif change == "label":
        space.query("TEXT")[0].dxf.text = "L1 0.9 mm"
    elif change == "hidden":
        doc.layers.get("CUT").off()
    elif change == "missing":
        space.delete_entity(space[0])
    elif change == "extra":
        space.add_line((1, 1), (2, 2), dxfattribs={"layer": "CUT"})
    if change == "invalid":
        drawing.write_text("invalid drawing", encoding="ascii")
    else:
        doc.saveas(drawing)
    capsys.readouterr()
    assert _check(*coupon) == 2
    assert "DXF" in capsys.readouterr().err
