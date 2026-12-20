"""Closed-form references for the variable-section tests, read from docs/formulas/flexure_formulas.json
(the repo's cited formula table) rather than retyped."""

from __future__ import annotations

import importlib.util
import sys
from functools import lru_cache
from pathlib import Path

_SCRIPTS = Path(__file__).resolve().parents[3] / "scripts"


@lru_cache(maxsize=1)
def _ff():
    if "flexure_formulas" in sys.modules:
        return sys.modules["flexure_formulas"]
    if str(_SCRIPTS) not in sys.path:
        sys.path.insert(0, str(_SCRIPTS))
    spec = importlib.util.spec_from_file_location(
        "flexure_formulas", _SCRIPTS / "flexure_formulas.py"
    )
    mod = importlib.util.module_from_spec(spec)
    sys.modules["flexure_formulas"] = mod
    spec.loader.exec_module(mod)
    return mod


def circular_notch_rotation_compliance(
    r_mm: float, t_mm: float, E_mpa: float, depth_mm: float
) -> float:
    """Lobontiu, Compliant Mechanisms 2nd ed., Eq. (A3.1), p. 135 (entry
    ``circular_notch_rotation_compliance``), in rad / (N mm)."""
    ff = _ff()
    entry = ff.formulas()["circular_notch_rotation_compliance"]
    si = ff.evaluate(
        entry, {"E": E_mpa * 1e6, "w": depth_mm * 1e-3, "t": t_mm * 1e-3, "r": r_mm * 1e-3}
    )
    return si * 1e-3  # rad/(N m) -> rad/(N mm)
