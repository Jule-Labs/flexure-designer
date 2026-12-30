"""Saved Evolve controls must reproduce each strategy without editing the run."""

import json
import shutil
import sys
from unittest.mock import patch

import pytest

from flexure_designer_gen3.builder import guide_evolution as evolution
from flexure_designer_gen3.builder import guide_replay


@pytest.fixture(scope="module")
def original(tmp_path_factory):
    folder = tmp_path_factory.mktemp("replay") / "guide"
    argv = ["evolve", str(folder), "--seed", "42", "--generations", "2", "--lock-ba"]
    with patch.object(sys, "argv", argv):
        evolution.main()
    return folder


@pytest.fixture
def saved_run(tmp_path, original):
    return shutil.copytree(original, tmp_path / "guide") / "run.json"


@pytest.fixture
def seed17_locked_run(tmp_path):
    folder = tmp_path / "seed17"
    argv = ["evolve", str(folder), "--seed", "17", "--generations", "1", "--lock-ba"]
    with patch.object(sys, "argv", argv):
        evolution.main()
    return folder / "run.json"


def _snapshot(folder):
    return {p.name: (p.stat().st_mtime_ns, p.read_bytes()) for p in folder.iterdir()}


def test_replay_preserves_report_gallery_and_projects(saved_run):
    before = _snapshot(saved_run.parent)
    summary = guide_replay.replay(saved_run)
    assert summary["recorded_version"] == evolution.__version__
    assert [r["screens"] for r in summary["runs"]] == [8, 8, 8]
    saved = json.loads(saved_run.read_text(encoding="utf-8"))
    for result, run in zip(summary["runs"], saved["runs"], strict=True):
        assert result["final_survivors"] == run["survivors"][-1]
    assert _snapshot(saved_run.parent) == before


@pytest.mark.parametrize(
    "change", ["order", "width", "parent", "budget", "lock", "boolean ID", "metric"]
)
def test_changed_run_rejected(saved_run, change):
    data = json.loads(saved_run.read_text(encoding="utf-8"))
    run = data["runs"][0]
    child = run["trials"][4]
    if change == "order":
        run["survivors"][1].reverse()
    elif change == "width":
        child["widths"]["bB"] += 0.01
    elif change == "parent":
        child["parent"] = (child["parent"] + 1) % 4
    elif change == "budget":
        data["budget_per_mode"] += 4
    elif change == "lock":
        data["locked"] = []
    elif change == "boolean ID":
        run["trials"][0]["id"] = False
    elif change == "metric":
        child["metrics"]["stress"] += 1
    saved_run.write_text(json.dumps(data), encoding="utf-8")
    before = _snapshot(saved_run.parent)
    with pytest.raises(ValueError):
        guide_replay.replay(saved_run)
    assert _snapshot(saved_run.parent) == before


def test_replay_stops_after_inconclusive_starts(tmp_path, monkeypatch):
    def unresolved(*args):
        raise ValueError("unresolved displacement")

    monkeypatch.setattr(evolution.guides, "_check", unresolved)
    folder = tmp_path / "stopped"
    monkeypatch.setattr(sys, "argv", ["evolve", str(folder), "--generations", "2"])
    evolution.main()
    path = folder / "run.json"
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert all(run["survivors"] == [[]] for run in saved["runs"])
    assert isinstance(guide_replay.replay(path), dict)


def test_version_and_legacy_records(saved_run):
    data = json.loads(saved_run.read_text(encoding="utf-8"))
    data["software_version"] = "different"
    saved_run.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="version"):
        guide_replay.replay(saved_run)
    del data["software_version"]
    saved_run.write_text(json.dumps(data), encoding="utf-8")
    assert guide_replay.replay(saved_run)["recorded_version"] is None


def test_repeated_seed_rejected(saved_run):
    text = saved_run.read_text(encoding="utf-8")
    saved_run.write_text(text.replace("{", '{"seed": 1,', 1), encoding="utf-8")
    with pytest.raises(ValueError, match="Repeated"):
        guide_replay.replay(saved_run)


def test_branch_rebuilds_earlier_survivor_with_extra_locks(saved_run, tmp_path, monkeypatch):
    from flexure_designer_gen3.builder import guide_branch

    expected = json.loads((saved_run.parent / "protected-0.flexure.json").read_text())
    original = next(d for d in expected["designs"] if d["id"] == 2)
    before = _snapshot(saved_run.parent)
    output = tmp_path / "branch.flexure.json"
    argv = [
        "branch",
        str(saved_run),
        str(output),
        "--mode",
        "protected",
        "--generation",
        "0",
        "--trial",
        "2",
        "--lock",
        "bB",
        "--lock",
        "bA",
    ]
    monkeypatch.setattr(sys, "argv", argv)
    guide_branch.main()
    project = json.loads(output.read_text())
    (design,) = project["designs"]
    assert design["id"] == project["active"] == 2
    data = design["data"]
    assert data["composition"] == original["data"]["composition"]
    assert data["source"]["beamBrief"] == original["data"]["source"]["beamBrief"]
    assert data["settings"]["tuning"]["locked"] == ["bA", "bB"]
    assert data["source"]["search"]["locked"] == ["bA", "bB"]
    assert data["source"]["settings"] == data["settings"]
    assert _snapshot(saved_run.parent) == before
    content = output.read_bytes()
    with pytest.raises(SystemExit) as exc:
        guide_branch.main()
    assert exc.value.code == 2 and output.read_bytes() == content


def test_branch_cli_reports_screen_status_and_misses(saved_run, tmp_path, monkeypatch, capsys):
    from flexure_designer_gen3.builder import guide_branch

    failed_output = tmp_path / "failed.flexure.json"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "branch", str(saved_run), str(failed_output), "--mode", "protected",
            "--generation", "0", "--trial", "2",
        ],
    )
    guide_branch.main()
    failed_text = capsys.readouterr().out
    failed_project = json.loads(failed_output.read_text(encoding="utf-8"))
    assert "beam screen: failed" in failed_text
    assert "missed: stress" in failed_text
    assert failed_project["active"] == failed_project["designs"][0]["id"] == 2

    passing_output = tmp_path / "passing.flexure.json"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "branch", str(saved_run), str(passing_output), "--mode", "protected",
            "--generation", "0", "--trial", "0",
        ],
    )
    guide_branch.main()
    passing_text = capsys.readouterr().out
    assert "beam screen: promising" in passing_text
    assert "missed:" not in passing_text


def test_branch_cli_expands_z_miss_for_seed17_structural_start(
    seed17_locked_run, tmp_path, monkeypatch, capsys
):
    from flexure_designer_gen3.builder import guide_branch

    output = tmp_path / "structural-1.flexure.json"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "branch", str(seed17_locked_run), str(output), "--mode", "structural",
            "--generation", "0", "--trial", "1",
        ],
    )

    guide_branch.main()

    text = capsys.readouterr().out
    assert "beam screen: failed" in text
    assert "Checks missed: z (out-of-plane stiffness ratio)" in text
    project = json.loads(output.read_text(encoding="utf-8"))
    assert project["active"] == project["designs"][0]["id"] == 1


def test_branch_rejects_missing_blades_and_non_survivors(saved_run, monkeypatch):
    from flexure_designer_gen3.builder import guide_branch

    replayed = guide_replay.reproduce(saved_run)
    monkeypatch.setattr(guide_branch, "reproduce", lambda path: replayed)
    with pytest.raises(ValueError, match="in_cA"):
        guide_branch.branch(saved_run, "protected", 0, 2, ["in_cA"])
    with pytest.raises(ValueError, match="completed generation"):
        guide_branch.branch(saved_run, "protected", -1, 0)
    run = replayed[2]["protected"]
    discarded = next(i for i in range(len(run["trials"])) if i not in run["survivors"][1])
    with pytest.raises(ValueError, match="surviving"):
        guide_branch.branch(saved_run, "protected", 1, discarded)


def test_branch_rejects_modified_record_before_writing(saved_run, tmp_path, monkeypatch):
    from flexure_designer_gen3.builder import guide_branch

    record = json.loads(saved_run.read_text())
    record["runs"][2]["trials"][0]["widths"]["bA"] = 0.9
    saved_run.write_text(json.dumps(record))
    output = tmp_path / "branch.flexure.json"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "branch",
            str(saved_run),
            str(output),
            "--mode",
            "dimensions",
            "--generation",
            "0",
            "--trial",
            "0",
        ],
    )
    with pytest.raises(SystemExit) as exc:
        guide_branch.main()
    assert exc.value.code == 2 and not output.exists()
