"""Size limits on compositions, searches and request bodies (issue #96).

The server trusts its local user, but a design file can come from someone else, and
loading one starts the validation at once. These limits refuse work that is far
larger than any shipped design before it starts. Each limit can be changed with an
environment variable, set before ``flexure-designer serve``, in the same way as the
plate check limits in ``builder/plate_limits.py``.

How the defaults were chosen (measured at the commit that added this file):

* Moving stage designs are the largest compositions the app makes. Over 1304 stages
  built from the search seeds (two drives, five plate sizes, four fixed faces, one
  and two rows and banks, plain and profiled stock), the largest had 95 modules,
  26 groups, 4 anchors and 10 extra snap points on a module, in 44.5 KB of JSON.
  An evolved pattern in the tests has 102 modules. The largest shipped Freeform
  example, ``static/tuning-example.json``, has 35 modules.
* The module limit is about three times the largest real design. Real designs
  check quickly (the 102-module stage audits in 0.5 s), but the audit of a hostile
  file of stacked copies grows faster than the module count: 12 s for 35 modules,
  50 s for 100 and 209 s for 140 on a development laptop. The limit bounds that
  case but does not make it fast.
* ``pop_size`` 2-500 and ``n_gen`` 1-200 are the ranges that the search forms in
  ``static/index.html`` already allow.
* 8 MiB is more than 180 times the largest composition measured.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, fields

# Field, environment variable, default and what is counted.
_SETTINGS = (
    ("max_modules", "FLEXURE_MAX_MODULES", 300, "modules"),
    ("max_anchors", "FLEXURE_MAX_ANCHORS", 50, "anchors"),
    ("max_connections", "FLEXURE_MAX_CONNECTIONS", 200, "connections"),
    ("max_groups", "FLEXURE_MAX_GROUPS", 100, "groups"),
    ("max_mounting_holes", "FLEXURE_MAX_MOUNTING_HOLES", 100, "mounting holes"),
    ("max_snap_points", "FLEXURE_MAX_SNAP_POINTS", 32, "extra snap points"),  # per module
    ("max_bolt_holes", "FLEXURE_MAX_BOLT_HOLES", 32, "bolt holes"),  # per anchor
    ("max_pop_size", "FLEXURE_MAX_POP_SIZE", 500, "pop_size"),
    ("max_n_gen", "FLEXURE_MAX_N_GEN", 200, "n_gen"),
    ("max_request_bytes", "FLEXURE_MAX_REQUEST_BYTES", 8 * 1024 * 1024, "bytes"),
)
ENVIRONMENT = {name: env for name, env, _, _ in _SETTINGS}
_WHAT = {name: what for name, _, _, what in _SETTINGS}

MIN_POP_SIZE = 2
MIN_N_GEN = 1


@dataclass(frozen=True)
class SizeLimits:
    max_modules: int = _SETTINGS[0][2]
    max_anchors: int = _SETTINGS[1][2]
    max_connections: int = _SETTINGS[2][2]
    max_groups: int = _SETTINGS[3][2]
    max_mounting_holes: int = _SETTINGS[4][2]
    max_snap_points: int = _SETTINGS[5][2]
    max_bolt_holes: int = _SETTINGS[6][2]
    max_pop_size: int = _SETTINGS[7][2]
    max_n_gen: int = _SETTINGS[8][2]
    max_request_bytes: int = _SETTINGS[9][2]

    def __post_init__(self):
        for field in fields(self):
            value = getattr(self, field.name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"{ENVIRONMENT[field.name]} must be a positive whole number.")

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> SizeLimits:
        """Defaults, overridden by any of the variables above that is set."""
        environ = os.environ if environ is None else environ
        values = {}
        for name, env, _, _ in _SETTINGS:
            text = environ.get(env, "").strip()
            if not text:
                continue
            try:
                values[name] = int(text)
            except ValueError:
                raise ValueError(f"{env} must be a whole number, not {text!r}.") from None
        return cls(**values)

    def excess(self, name: str, count: int, where: str = "") -> str:
        """A message for ``count`` items over the limit ``name``, or ``""`` when within it."""
        limit = getattr(self, name)
        if count <= limit:
            return ""
        return (f"{where}{count} {_WHAT[name]}, more than the limit of {limit}"
                f" ({ENVIRONMENT[name]})")


def current() -> SizeLimits:
    """The limits for this request; the environment is read each time so tests and
    a restarted server see a change at once."""
    return SizeLimits.from_env()
