"""Strict JSON sanitiser for artifact writers.

Problem: json.dumps with allow_nan=True (the Python default) silently emits
NaN/Infinity literals that are not valid JSON (RFC 8259).  Earlier audit
scripts in this project (m3_audit_leaderboard.py, check_family_viability.py,
etc.) each carry a private _sanitize_for_json(); this module is the single
authoritative copy for all generations.

Public API
----------
sanitize(obj)
    Recursively replace non-finite floats (NaN, +Inf, -Inf) with None.
    Also converts numpy ndarrays and numpy scalar types to Python primitives
    so the result is always safe to pass to json.dumps(allow_nan=False).

dumps_strict(obj, **kwargs) -> str
    Convenience wrapper: sanitize(obj) then json.dumps(allow_nan=False, **kwargs).
    Raises ValueError if the sanitised object still can't be serialised.
"""
from __future__ import annotations

import json
import math
from typing import Any


def sanitize(obj: Any) -> Any:
    """Recursively convert non-JSON types to JSON-safe Python primitives.

    Handles:
    - float NaN / Infinity  → None
    - dict                  → dict (recursed on values)
    - list / tuple          → list (recursed on elements)
    - numpy.ndarray         → list via .tolist() (imported lazily)
    - numpy scalar types    → Python int/float via .item() (imported lazily)
    - everything else       → returned as-is (must be a JSON primitive)
    """
    # Plain float check first (fast path, no numpy import needed)
    if isinstance(obj, float):
        if math.isnan(obj) or math.isinf(obj):
            return None
        return obj
    if isinstance(obj, dict):
        return {k: sanitize(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [sanitize(v) for v in obj]

    # Lazy numpy handling — only import if the type actually looks numpy-ish
    # (avoids adding a hard numpy import to a module that may be loaded without it)
    type_name = type(obj).__module__
    if type_name is not None and type_name.startswith("numpy"):
        try:
            import numpy as np  # noqa: PLC0415
            if isinstance(obj, np.ndarray):
                return sanitize(obj.tolist())
            if isinstance(obj, np.floating):
                val = float(obj)
                if math.isnan(val) or math.isinf(val):
                    return None
                return val
            if isinstance(obj, np.integer):
                return int(obj)
        except ImportError:
            pass

    return obj


def dumps_strict(obj: Any, **kwargs: Any) -> str:
    """Sanitise obj and serialise to strict JSON (allow_nan=False).

    ``kwargs`` are forwarded to json.dumps (e.g. indent=2, sort_keys=True).
    Raises ValueError if the result is still not serialisable after sanitising.
    """
    kwargs["allow_nan"] = False
    clean = sanitize(obj)
    return json.dumps(clean, **kwargs)


def dump_strict(obj: Any, stream: Any, **kwargs: Any) -> None:
    """Write strict JSON to a text stream."""
    kwargs["allow_nan"] = False
    json.dump(sanitize(obj), stream, **kwargs)
