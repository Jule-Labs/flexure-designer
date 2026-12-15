from pathlib import Path

from flexure_designer.encoding import Candidate, Slot
from flexure_designer.exporters.dxf import export_candidate_dxf
from flexure_designer.spec import load_spec

FIXTURES = Path(__file__).parent / "fixtures"


def test_export_candidate_dxf(tmp_path: Path) -> None:
    spec = load_spec(FIXTURES / "toy-flexure.yaml")
    cand = Candidate(cuts=[Slot(center=(50.0, 40.0), length=20.0, width=1.0)])
    out = tmp_path / "cand.dxf"
    export_candidate_dxf(cand, spec, out)
    assert out.exists()
    text = out.read_text(errors="ignore")
    assert "SECTION" in text  # DXF marker
