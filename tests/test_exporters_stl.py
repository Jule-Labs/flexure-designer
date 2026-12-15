from pathlib import Path

from flexure_designer.encoding import Candidate, Slot
from flexure_designer.exporters.stl import export_candidate_stl
from flexure_designer.spec import load_spec

FIXTURES = Path(__file__).parent / "fixtures"


def test_export_candidate_stl(tmp_path: Path) -> None:
    spec = load_spec(FIXTURES / "toy-flexure.yaml")
    cand = Candidate(cuts=[Slot(center=(50.0, 40.0), length=20.0, width=1.0, angle_deg=0.0)])
    out = tmp_path / "cand.stl"
    export_candidate_stl(cand, spec, out)
    assert out.exists()
    # Binary STL minimum size: 80 byte header + 4 bytes count + 50 per triangle
    assert out.stat().st_size > 84
