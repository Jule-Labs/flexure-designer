"""DesignScorecard / Diagnostic / Num: fail-closed result types for evaluate() (A2).

Distinct from tree_scorecard.Scorecard (MC/thermal/modal bundle).
Invariants enforced at construction (not by the caller):
  * any None/NaN/inf gate input or diagnostic value => verdict "error";
  * only tier "full" may carry "pass"; tier "fast" can never carry pass/fail (=> "unjudgeable");
  * "pass" cannot coexist with a failing diagnostic (margin_frac < 0).
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from typing import Any

from flexure_designer_gen3.builder._json_strict import dumps_strict

VERDICTS = ("pass", "fail", "error", "unjudgeable")
TIERS = ("fast", "full")
# Fidelity labels named in spec 4.2; two are parameterised.
FIDELITY_KINDS = ("gate-geometry", "beam-linear-isotropic", "linear-fe-lumped-mass", "closed-form",
                  "beam-coupled-CR(n_seg=N)", "realized-CST-linear(mesh=h)", "realized-T6-graded(across=N)")
_FID_RE = re.compile(
    r"^(gate-geometry|beam-linear-isotropic|linear-fe-lumped-mass|closed-form"
    r"|beam-coupled-CR\(n_seg=\d+\)|realized-CST-linear\(mesh=\d+(\.\d+)?\)|realized-T6-graded\(across=\d+\))$")


def validate_fidelity(label: str) -> str:
    if not isinstance(label, str) or not _FID_RE.match(label):
        raise ValueError(f"unknown fidelity label {label!r}; expected one of {FIDELITY_KINDS}")
    return label


def _finite(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


@dataclass(frozen=True)
class Num:
    """A number that always carries its unit and fidelity. value None/NaN/inf is representable
    (so a missing gate input can be recorded) but forces the scorecard to verdict 'error'."""
    value: float | None
    unit: str
    fidelity: str

    def __post_init__(self) -> None:
        validate_fidelity(self.fidelity)

    @property
    def finite(self) -> bool:
        return _finite(self.value)

    def to_dict(self) -> dict:
        return {"value": self.value if self.finite else None, "unit": self.unit,
                "fidelity": self.fidelity}

    @classmethod
    def from_dict(cls, d: dict) -> "Num":
        _strict_keys(d, ("value", "unit", "fidelity"), "Num")
        return cls(d["value"], d["unit"], d["fidelity"])


@dataclass(frozen=True)
class Diagnostic:
    gate: str                      # "G0".."G5", "G1b"
    metric: str
    value: float | None
    limit: float | None
    margin_frac: float | None      # signed, normalised; negative = failing
    offending_ids: tuple[str, ...]
    fidelity: str
    hint: str                      # templated from check_id/reason, never model free text

    def __post_init__(self) -> None:
        validate_fidelity(self.fidelity)

    @property
    def finite(self) -> bool:
        return all(_finite(x) for x in (self.value, self.limit, self.margin_frac))

    def to_dict(self) -> dict:
        f = lambda x: x if _finite(x) else None  # noqa: E731
        return {"gate": self.gate, "metric": self.metric, "value": f(self.value),
                "limit": f(self.limit), "margin_frac": f(self.margin_frac),
                "offending_ids": list(self.offending_ids), "fidelity": self.fidelity,
                "hint": self.hint}

    @classmethod
    def from_dict(cls, d: dict) -> "Diagnostic":
        _strict_keys(d, ("gate", "metric", "value", "limit", "margin_frac", "offending_ids",
                         "fidelity", "hint"), "Diagnostic")
        return cls(d["gate"], d["metric"], d["value"], d["limit"], d["margin_frac"],
                   tuple(d["offending_ids"]), d["fidelity"], d["hint"])


def _strict_keys(d: dict, expected: tuple[str, ...], what: str) -> None:
    got, exp = set(d), set(expected)
    if got != exp:
        raise ValueError(f"{what}: keys mismatch; missing {sorted(exp - got)}, unknown {sorted(got - exp)}")


@dataclass(frozen=True)
class DesignScorecard:
    spec_id: str
    tier: str                                   # "fast" | "full"
    verdict: str                                # see VERDICTS; may be downgraded at construction
    gate_inputs: dict[str, Num] = field(default_factory=dict)   # e.g. {"G3.max_combined": Num(...)}
    diagnostics: tuple[Diagnostic, ...] = ()
    graded: dict[str, Num] = field(default_factory=dict)        # only meaningful on pass
    not_checked: tuple[str, ...] = ()           # e.g. gate deferred_checks: reported, never pass
    notes: tuple[str, ...] = ()                 # reasons incl. any construction-time downgrade

    def __post_init__(self) -> None:
        if self.tier not in TIERS:
            raise ValueError(f"unknown tier {self.tier!r}; expected one of {TIERS}")
        if self.verdict not in VERDICTS:
            raise ValueError(f"unknown verdict {self.verdict!r}; expected one of {VERDICTS}")
        v, notes = self.verdict, list(self.notes)
        bad = [k for k, n in list(self.gate_inputs.items()) + list(self.graded.items()) if not n.finite]
        bad += [f"diagnostic:{d.gate}:{d.metric}" for d in self.diagnostics if not d.finite]
        if bad:
            v = "error"
            notes.append(f"non-finite/missing gate input(s): {sorted(bad)}")
        elif v == "pass":
            if self.tier != "full":
                v = "unjudgeable"
                notes.append("fast tier cannot carry a verdict; downgraded from pass")
            elif any(d.margin_frac is not None and d.margin_frac < 0 for d in self.diagnostics):
                v = "error"
                notes.append("pass contradicts a failing diagnostic (margin_frac < 0)")
            elif self.not_checked:
                v = "unjudgeable"
                notes.append(f"gate checks not run: {sorted(self.not_checked)}")
        elif v == "fail" and self.tier != "full":
            v = "unjudgeable"
            notes.append("fast tier cannot carry a verdict; downgraded from fail")
        object.__setattr__(self, "verdict", v)
        object.__setattr__(self, "notes", tuple(notes))

    def to_dict(self) -> dict:
        return {"spec_id": self.spec_id, "tier": self.tier, "verdict": self.verdict,
                "gate_inputs": {k: n.to_dict() for k, n in self.gate_inputs.items()},
                "diagnostics": [d.to_dict() for d in self.diagnostics],
                "graded": {k: n.to_dict() for k, n in self.graded.items()},
                "not_checked": list(self.not_checked), "notes": list(self.notes)}

    def to_json(self) -> str:
        return dumps_strict(self.to_dict(), sort_keys=True)

    @classmethod
    def from_dict(cls, d: dict) -> "DesignScorecard":
        _strict_keys(d, ("spec_id", "tier", "verdict", "gate_inputs", "diagnostics", "graded",
                         "not_checked", "notes"), "DesignScorecard")
        return cls(d["spec_id"], d["tier"], d["verdict"],
                   {k: Num.from_dict(v) for k, v in d["gate_inputs"].items()},
                   tuple(Diagnostic.from_dict(x) for x in d["diagnostics"]),
                   {k: Num.from_dict(v) for k, v in d["graded"].items()},
                   tuple(d["not_checked"]), tuple(d["notes"]))

    @classmethod
    def from_json(cls, s: str) -> "DesignScorecard":
        return cls.from_dict(json.loads(s))


# --- ranking of PASSING designs (the one place designs are compared) -------------------------------------
# primary_metric name -> key in DesignScorecard.graded (default: the same name)
GRADED_KEY = {"output_rotation": "output_rotation_rad"}
# Resolution floor per primary metric: values at or below it count as equal. A mirror-symmetric guide reads
# output rotation ~1e-16 rad, which is numerical noise, so anything under 1e-6 rad ties.
RESOLUTION_FLOOR = {"output_rotation": 1e-6}


def rank_key(primary_metric: str, graded: dict) -> tuple[float, float]:
    """Sort key (smaller = better) for a passing design: (primary value with the resolution floor applied and the
    sign flipped for higher-is-better metrics, footprint mm2 as tie-break). ``graded`` maps name -> {"value": ..}
    (scorecard.to_dict form) or name -> Num. Raises KeyError when a needed graded value is missing."""
    from flexure_designer_gen3.builder.design_bench.requirements import HIGHER_IS_BETTER  # noqa: PLC0415

    def val(k):
        g = graded[k]
        return float(g["value"] if isinstance(g, dict) else g.value)

    v = val(GRADED_KEY.get(primary_metric, primary_metric))
    v = max(v, RESOLUTION_FLOOR.get(primary_metric, 0.0)) if primary_metric not in HIGHER_IS_BETTER else v
    if primary_metric in HIGHER_IS_BETTER:
        v = -v
    return (v, val("footprint"))
