"""Tests for the PNG raster exporter."""

from __future__ import annotations


def test_png_exporter_writes_valid_image(tmp_path):
    """export_candidate_png writes a valid PNG with expected dimensions."""
    from PIL import Image

    from flexure_designer.exporters.png import export_candidate_png
    from flexure_designer.optimizer import seed_parallel_double_blade
    from flexure_designer.spec import load_spec

    spec = load_spec("tests/fixtures/toy-flexure.yaml")
    cand = seed_parallel_double_blade(spec)
    out = tmp_path / "x.png"
    export_candidate_png(cand, spec, out)

    assert out.exists(), "PNG file was not written"
    img = Image.open(out)
    assert img.size[0] == 800, f"Expected width 800, got {img.size[0]}"
    assert img.size[1] > 100, f"Expected height > 100, got {img.size[1]}"


def test_png_exporter_custom_width(tmp_path):
    """export_candidate_png respects the width_px argument."""
    from PIL import Image

    from flexure_designer.exporters.png import export_candidate_png
    from flexure_designer.optimizer import seed_parallel_double_blade
    from flexure_designer.spec import load_spec

    spec = load_spec("tests/fixtures/toy-flexure.yaml")
    cand = seed_parallel_double_blade(spec)
    out = tmp_path / "small.png"
    export_candidate_png(cand, spec, out, width_px=400)

    img = Image.open(out)
    assert img.size[0] == 400, f"Expected width 400, got {img.size[0]}"
