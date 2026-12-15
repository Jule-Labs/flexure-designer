"""A4: PNG renderer for the design agent (rest + deformed + offenders)."""
from __future__ import annotations

import pytest
from PIL import Image

from flexure_designer_gen3.builder.examples import get_example
from flexure_designer_gen3.design_agent import render as R
from flexure_designer_gen3.design_agent.render import render_composition_png

FIXTURES = ["serpentine", "compound_parallelogram", "precision_xy"]


@pytest.mark.parametrize("name", FIXTURES)
def test_render_exists_size_deterministic_highlight(name, tmp_path):
    comp = get_example(name)
    a = render_composition_png(comp, tmp_path / "a.png", title=name)
    b = render_composition_png(comp, tmp_path / "b.png", title=name)
    assert a.exists()
    im = Image.open(a)
    assert im.width == 1000 and 400 <= im.height <= 1800
    assert a.read_bytes() == b.read_bytes()          # deterministic
    hl = render_composition_png(comp, tmp_path / "h.png", title=name,
                                highlight_ids=[comp.modules[1].instance_id])
    assert hl.read_bytes() != a.read_bytes()         # highlight changes pixels


def test_deformation_unavailable_banner_not_fake(tmp_path, monkeypatch):
    comp = get_example("serpentine")
    ok = render_composition_png(comp, tmp_path / "ok.png")
    monkeypatch.setattr(
        "flexure_designer_gen3.builder.fe_preview.fe_preview",
        lambda c, s: {"preview_model": "prbm_fallback", "failure_reason": "boom", "per_module": []},
    )
    bad = render_composition_png(comp, tmp_path / "bad.png")
    assert bad.exists() and bad.read_bytes() != ok.read_bytes()
    def blue(path):  # legend swatch contributes a constant ~400 px
        return sum(1 for p in Image.open(path).convert("RGB").getdata()
                   if all(abs(p[i] - R._DEFORM[i]) < 12 for i in range(3)))
    assert blue(bad) < 600 < blue(ok)               # no deformed outline drawn
