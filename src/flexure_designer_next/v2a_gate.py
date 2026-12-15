"""V2(a) Gate 1 evaluator helpers shared across testbed gate scripts.

Centralizes the missing-key-fails contract and ratio-with-signs check so that
foundation, bridge, and lever evaluators stay in lockstep on metric semantics
(historically the source of three gate-contract bugs in V2(a)-foundation).
"""
from __future__ import annotations

from typing import Any


def gate_check_metric_required(
    metrics: dict[str, Any],
    *,
    key: str,
    check_id: int | str,
    name: str,
    threshold: float,
    comparator: str,
) -> dict[str, Any]:
    """Return a Gate 1 check dict for a single-metric threshold check.

    If `key` is missing from `metrics`, the check FAILS with an explicit
    `error: "missing required metric: <key>"` field. This enforces the
    missing-key-fails contract — never default to a passing value.

    Comparator semantics:
      "<"   metric < threshold  → pass
      ">"   metric > threshold  → pass
      "<="  metric <= threshold → pass
      ">="  metric >= threshold → pass
    """
    if key not in metrics:
        return {
            "id": check_id,
            "name": name,
            "metric": None,
            "threshold": threshold,
            "comparator": comparator,
            "passed": False,
            "error": f"missing required metric: {key}",
        }
    metric_value = float(metrics[key])
    if comparator == "<":
        passed = metric_value < threshold
    elif comparator == ">":
        passed = metric_value > threshold
    elif comparator == "<=":
        passed = metric_value <= threshold
    elif comparator == ">=":
        passed = metric_value >= threshold
    else:
        raise ValueError(f"unknown comparator: {comparator!r}")
    return {
        "id": check_id,
        "name": name,
        "metric": metric_value,
        "threshold": threshold,
        "comparator": comparator,
        "passed": passed,
    }


def gate_check_ratio_with_signs(
    metrics: dict[str, Any],
    *,
    num_key: str,
    denom_key: str,
    check_id: int | str,
    name: str,
    threshold_low: float,
    threshold_high: float,
) -> dict[str, Any]:
    """Return a Gate 1 check dict for a ratio gate with sign-agreement requirement.

    PASS iff:
      - both keys present in metrics
      - signs of num and denom agree (num * denom > 0)
      - abs(num) / abs(denom) ∈ [threshold_low, threshold_high]
    """
    if num_key not in metrics or denom_key not in metrics:
        missing = [k for k in (num_key, denom_key) if k not in metrics]
        return {
            "id": check_id,
            "name": name,
            "metric": None,
            "threshold_low": threshold_low,
            "threshold_high": threshold_high,
            "comparator": f"in[{threshold_low},{threshold_high}] AND signs agree",
            "passed": False,
            "error": f"missing required metric(s): {', '.join(missing)}",
        }
    num = float(metrics[num_key])
    denom = float(metrics[denom_key])
    if abs(denom) < 1e-12:
        ratio = 0.0
        signs_agree = False
    else:
        ratio = abs(num) / abs(denom)
        signs_agree = (num * denom) > 0
    in_band = threshold_low <= ratio <= threshold_high
    return {
        "id": check_id,
        "name": name,
        "metric": ratio,
        "threshold_low": threshold_low,
        "threshold_high": threshold_high,
        "comparator": f"in[{threshold_low},{threshold_high}] AND signs agree",
        "signs_agree": signs_agree,
        "passed": in_band and signs_agree,
    }
