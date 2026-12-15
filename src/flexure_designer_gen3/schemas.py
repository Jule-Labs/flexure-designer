"""Parameter schemas for primitive flexure families.

Each schema is a dict[name -> ParameterRange]. Used by:
- search.py to mutate within bounds
- families.py to default-initialize new candidates
- compiler.py to validate before geometry construction
"""
from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal, Mapping


@dataclass(frozen=True)
class ParameterRange:
    lo: float
    hi: float
    kind: Literal["continuous", "integer"] = "continuous"

    def default(self) -> float:
        return 0.5 * (self.lo + self.hi)

    def contains(self, value: float) -> bool:
        return self.lo <= value <= self.hi


PARALLEL_BLADE_SCHEMA: Mapping[str, ParameterRange] = MappingProxyType(
    {
        "blade_length_mm": ParameterRange(10.0, 60.0),
        "blade_thickness_mm": ParameterRange(0.4, 2.0),
        "n_blade_pairs": ParameterRange(2, 4, kind="integer"),
        # Q-Day98-PG-spacing (2026-05-12): default tightened from (20, 60)
        # to (2, 6) so factory-default `blade_spacing_mm` (5×_pair − 1 × value)
        # no longer renders absurd cross-workspace blade stacks. FEA ignores
        # this parameter (per nonlinear_compiler.py:576), so the change does
        # not affect any verified candidate's stress/ratio metrics — it only
        # tames new candidates' rendered geometry. Existing archives keep
        # their stored values; the manufacturable-view renderer caps them
        # at a workspace-fraction limit (cosmetic safety net).
        "blade_spacing_mm": ParameterRange(2.0, 6.0),
    }
)

FOLDED_BEAM_SCHEMA: Mapping[str, ParameterRange] = MappingProxyType(
    {
        "leg_length_mm": ParameterRange(10.0, 50.0),
        "leg_thickness_mm": ParameterRange(0.4, 2.0),
        "fold_clearance_mm": ParameterRange(2.0, 10.0),
    }
)

COMPOUND_PARALLELOGRAM_SCHEMA: Mapping[str, ParameterRange] = MappingProxyType(
    {
        "blade_length_mm": ParameterRange(10.0, 60.0),
        "blade_thickness_mm": ParameterRange(0.4, 2.0),
        "carrier_height_mm": ParameterRange(5.0, 30.0),
        "n_blade_pairs": ParameterRange(2, 4, kind="integer"),
    }
)

DOUBLE_COMPOUND_SCHEMA: Mapping[str, ParameterRange] = MappingProxyType(
    {
        "blade_length_mm": ParameterRange(10.0, 50.0),
        "blade_thickness_mm": ParameterRange(0.4, 1.5),
        "inner_carrier_height_mm": ParameterRange(5.0, 20.0),
        "outer_carrier_height_mm": ParameterRange(10.0, 30.0),
    }
)

BRIDGE_SCHEMA: Mapping[str, ParameterRange] = MappingProxyType(
    {
        "v_arm_length_mm": ParameterRange(15.0, 45.0),
        "v_arm_angle_deg": ParameterRange(5.0, 35.0),
        "v_arm_thickness_mm": ParameterRange(0.5, 2.5),
        "n_arm_pairs": ParameterRange(1, 2, kind="integer"),
    }
)

LEVER_SCHEMA: Mapping[str, ParameterRange] = MappingProxyType(
    {
        "input_arm_mm": ParameterRange(5.0, 50.0),
        "output_arm_mm": ParameterRange(2.0, 30.0),
        "pivot_thickness_mm": ParameterRange(0.3, 1.5),
        "lever_thickness_mm": ParameterRange(2.0, 8.0),
    }
)

RIGID_LINK_SCHEMA: Mapping[str, ParameterRange] = MappingProxyType(
    {
        # Range chosen so ParameterRange.default() midpoint = 3.0, matching
        # the Q-CP-1 Option B sketch's documented default. These params are
        # frozen via genome_active_params=() on every rigid_link edge the
        # factory emits, so the search never sees them; the range exists
        # only for schema validation and explicit-value bounds checking.
        "cross_section_width_mm": ParameterRange(2.0, 4.0),
        "cross_section_height_mm": ParameterRange(2.0, 4.0),
    }
)

FAMILY_SCHEMAS: Mapping[str, Mapping[str, ParameterRange]] = MappingProxyType(
    {
        "parallel_blade": PARALLEL_BLADE_SCHEMA,
        "folded_beam": FOLDED_BEAM_SCHEMA,
        "compound_parallelogram": COMPOUND_PARALLELOGRAM_SCHEMA,
        "double_compound": DOUBLE_COMPOUND_SCHEMA,
        "bridge": BRIDGE_SCHEMA,
        "lever": LEVER_SCHEMA,
        "rigid_link": RIGID_LINK_SCHEMA,
    }
)


def sample_default_params(family: str) -> dict[str, float]:
    if family not in FAMILY_SCHEMAS:
        raise ValueError(f"unknown family '{family}'")
    return {name: rng.default() for name, rng in FAMILY_SCHEMAS[family].items()}


def validate_params(family: str, params: Mapping[str, float]) -> None:
    if family not in FAMILY_SCHEMAS:
        raise ValueError(f"unknown family '{family}'")
    schema = FAMILY_SCHEMAS[family]
    for name in schema:
        if name not in params:
            raise ValueError(f"missing parameter '{name}' for family '{family}'")
    for name, value in params.items():
        if name not in schema:
            raise ValueError(f"unknown parameter '{name}' for family '{family}'")
        rng = schema[name]
        if not rng.contains(value):
            raise ValueError(
                f"{name}={value} outside range [{rng.lo}, {rng.hi}] for family '{family}'"
            )
