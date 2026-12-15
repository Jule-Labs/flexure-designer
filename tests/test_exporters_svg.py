from pathlib import Path

from flexure_designer.encoding import Candidate, Slot
from flexure_designer.exporters.svg import render_spec_svg, render_candidate_svg
from flexure_designer.spec import load_spec

FIXTURES = Path(__file__).parent / "fixtures"


def test_render_spec_returns_svg(tmp_path: Path) -> None:
    spec = load_spec(FIXTURES / "toy-flexure.yaml")
    out = tmp_path / "spec.svg"
    render_spec_svg(spec, out)
    text = out.read_text()
    assert text.startswith("<?xml") or text.startswith("<svg")
    assert "</svg>" in text
    # The plate (80x80 mm) should be in the viewBox.
    assert "viewBox" in text


def test_render_candidate_includes_cuts(tmp_path: Path) -> None:
    spec = load_spec(FIXTURES / "toy-flexure.yaml")
    cand = Candidate(cuts=[Slot(center=(50.0, 40.0), length=20.0, width=1.0)])
    out = tmp_path / "cand.svg"
    render_candidate_svg(cand, spec, out)
    text = out.read_text()
    # At least one path element representing the cut polygon
    assert text.count("<path") >= 1 or text.count("<polygon") >= 1
