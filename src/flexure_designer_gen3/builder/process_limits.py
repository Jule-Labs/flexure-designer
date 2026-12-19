"""Editable process limits: the narrowest feature and slot a user's process can make.

The built-in values are the nominal screening floors in ``fabrication._PROCESS_FLOOR_MM``.
They are assumptions, not a machine specification, so a user can replace them. The same
``ProcessLimits`` object goes to the manufacturability gate, the slot plate, the plate FEA
and the export, so all of them describe one part.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from flexure_designer_gen3.builder.fabrication import _PROCESS_FLOOR_MM

PROCESSES = tuple(_PROCESS_FLOOR_MM)
MAX_LIMIT_MM = 10.0  # input guard only: a larger value is a typing error, not a process


@dataclass(frozen=True)
class ProcessLimits:
    """``min_feature_mm`` applies to material (blades, hinges, webs), ``min_slot_mm`` to cuts and gaps."""

    min_feature_mm: float
    min_slot_mm: float
    custom: bool = False

    def to_dict(self) -> dict:
        return {
            "min_feature_mm": self.min_feature_mm,
            "min_slot_mm": self.min_slot_mm,
            "custom": self.custom,
        }


def resolve_limits(
    process: str, min_feature_mm: float | None = None, min_slot_mm: float | None = None
) -> ProcessLimits:
    """The built-in limits of ``process`` with the given values replaced.

    Raises ``ValueError`` for an unknown process or a value outside (0, ``MAX_LIMIT_MM``].
    """
    if process not in _PROCESS_FLOOR_MM:
        raise ValueError(f"unknown process {process!r}; choose from {list(PROCESSES)!r}")
    floor = _PROCESS_FLOOR_MM[process]
    values = []
    for name, value in (("min_feature_mm", min_feature_mm), ("min_slot_mm", min_slot_mm)):
        if value is None:
            values.append(floor)
            continue
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            or not 0 < value <= MAX_LIMIT_MM
        ):
            raise ValueError(f"{name} must be a number above 0 and at most {MAX_LIMIT_MM:g} mm")
        values.append(float(value))
    return ProcessLimits(*values, custom=any(v != floor for v in values))
