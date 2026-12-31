"""Shared trial limits for the offline replay and user-requested MCP prompt."""

import math

from mcp.shared.exceptions import MCPError
from mcp.types import INVALID_PARAMS

WIDTHS_MM = (0.7, 0.45, 0.4)


def validate_plan(widths_mm: tuple[float, ...], budget: int) -> None:
    if type(budget) is not int or not 1 <= budget <= len(widths_mm):
        raise ValueError("Choose a budget from 1 to the number of proposed widths.")
    if any(type(w) not in (int, float) or not math.isfinite(w) or w <= 0 for w in widths_mm):
        raise ValueError("Choose finite positive widths in mm.")
    if len(set(widths_mm)) != len(widths_mm):
        raise ValueError("Choose distinct widths in mm.")


def explore_parallel_guide(
    widths_mm: str = ",".join(map(str, WIDTHS_MM)),
    budget: str | None = None,
    max_force_n: str = "5",
    max_stress_mpa: str = "150",
) -> str:
    """Compare parallel guides. Supply comma-separated left blade widths in mm,
    an optional trial budget (default all widths), and force and stress limits.
    """
    try:
        widths = tuple(float(value) for value in widths_mm.split(","))
        count = len(widths) if budget is None else int(budget)
        force, stress = float(max_force_n), float(max_stress_mpa)
    except ValueError as exc:
        raise MCPError(
            code=INVALID_PARAMS,
            message="Use numeric widths and limits and a whole-number budget.",
        ) from exc
    try:
        validate_plan(widths, count)
        if not all(math.isfinite(x) and x > 0 for x in (force, stress)):
            raise ValueError("Choose finite positive force and stress limits.")
    except ValueError as exc:
        raise MCPError(INVALID_PARAMS, str(exc)) from exc

    trials = ", ".join(str(w) for w in widths[:count])
    return (
        f"Use the Flexure Designer MCP tools for up to {count} trials. "
        f"Try left_blade thickness_mm values in this order (mm): {trials}. "
        "Count rejected attempts toward the budget. For each trial start an independent "
        "parallel_guide with freeform_new. Pass its revision to freeform_update_module. "
        "Change only left_blade thickness_mm, keeping right_blade, anchors, material and "
        "depth fixed. Run validate_freeform with the design_id and wire_edm, then read "
        "back with freeform_get. Reject stale or incomplete evidence. "
        "At +0.10 mm X input require same-direction X output, 1:1 travel within 5%, "
        f"at most {force} N input force and {stress} MPa peak stress. "
        "Mark missing targets unresolved. Rank only eligible designs by lowest input force. "
        "Report each ID, revision, evidence type, limits and rejection reasons. "
        "Stop at the budget. A changed brief requires a fresh comparison. "
        "Do not claim a verified export or operate machinery."
    )
