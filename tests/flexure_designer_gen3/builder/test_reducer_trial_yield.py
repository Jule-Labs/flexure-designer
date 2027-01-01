import sys

import pytest

from flexure_designer_gen3.builder import reducer_mutations, reducer_yield, tolerance


def test_matched_population_draws(monkeypatch):
    original = tolerance._perturb
    draws = []

    def recording_perturb(comp, rng, in_tol, oop_delta):
        result = original(comp, rng, in_tol, oop_delta)
        ids = [m.instance_id for m in comp.modules if m.module_id in tolerance.COMPLIANT_MODULE_IDS]
        draws.append((dict(zip(ids, result[1], strict=True)), oop_delta))
        return result

    monkeypatch.setattr(tolerance, "_perturb", recording_perturb)
    run = reducer_mutations.generation(17)
    report = reducer_yield.compare_trials(17, samples=2, seed=7)
    assert report["search_seed"] == 17 and report["seed"] == 7
    assert report["samples_per_trial"] == 2
    assert report["spec_sha256"] == run["spec_sha256"]
    for row, trial in zip(report["rows"], run["parents"] + run["children"], strict=True):
        assert row["id"] == trial["id"]
        assert row["parent"] == trial.get("parent")
        assert row["composition"] == trial["composition"]
        assert row["analysis"]["n_samples"] == 2
    assert len(draws) == 9 * 2
    assert len(draws[0][0]) == 8  # two lever hinges, two couplers and four guide blades
    assert draws[0] != draws[1]
    assert draws == draws[:2] * 9


def test_reordered_modules_are_rejected_before_sampling(monkeypatch):
    run = reducer_mutations.generation(17)
    run["children"][-1]["composition"]["modules"].reverse()
    monkeypatch.setattr(reducer_yield, "generation", lambda seed: run)
    with pytest.raises(ValueError, match="module order"):
        reducer_yield.compare_trials(17, samples=1)


def test_compare_trials_rejects_invalid_inputs(monkeypatch):
    with pytest.raises(ValueError):
        reducer_yield.compare_trials(17, samples=0)
    with pytest.raises(ValueError):
        reducer_yield.compare_trials(17, seed=-1)
    monkeypatch.setattr(sys, "argv", ["study", "0.35", "--search-seed", "17"])
    with pytest.raises(SystemExit) as exc:
        reducer_yield.main()
    assert exc.value.code == 2
