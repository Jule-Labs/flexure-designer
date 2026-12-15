"""precision_xy — a precision-carrying 2-DOF XY stage (Option A's first composable win).

A `coupled_mirror_guide` (two mirrored parallelogram chains sharing one rigid plate → a
stiff, straight, accessible, parasitic-cancelled 1:1 precision output) carries a plain
guide on its plate. Unlike plain `xy_stage` (guide⊕guide), one axis here is a high-
precision mirror-cancelled stage, so this is a genuinely distinct architecture class.

Validated at the 0.3 mm FINE mesh (canonical;
`docs/experiments/artifacts/2026-06-16-option-a-mirror-guide-fine-mesh.json`, 139827 nodes):
gate-clean (authoritative `gate_manufacturability`), independence **0.988**, suppression
**2.93×**, balance **0.984**, base-drive y-dominant / top-drive x-dominant. (Screening
context: 0.5 mm gave 0.984 / 2.91× / 0.87 — the fine mesh is slightly more balanced.) Built
via the generative `stack_stages` operator — the precision base stacks DIRECTLY (its output
is already a stiff platform), no `add_guided_output` needed.
"""
from __future__ import annotations

from flexure_designer_gen3.builder.coupled_mirror_guide import (
    build_coupled_mirror_guide, PARAM_BOUNDS as _CM_BOUNDS,
)
from flexure_designer_gen3.builder.recipes import build_guide
from flexure_designer_gen3.builder.stack import stack_stages
from flexure_designer_gen3.builder.composition import Composition

# The validated default config (mirror-guide param-bound midpoints + a 16 mm guide top).
_DEFAULT_TOP = {"blade_len_mm": 18.0, "blade_t_mm": 0.5, "span_mm": 16.0}


def _cm_defaults() -> dict:
    return {k: (v[0] + v[1]) / 2 for k, v in _CM_BOUNDS.items()}


def build_precision_xy(params: dict | None = None) -> Composition:
    """Build a precision-carrying XY: a coupled mirror guide (precision Y) carrying a
    guide (X). ``params`` may carry ``mirror`` (mirror-guide params) and ``top`` (the
    carried guide params); both default to the validated config. Anchors:
    ``drive_base`` (precision Y input), ``drive_top`` (guide X input), ``output``.
    """
    params = params or {}
    mirror = {**_cm_defaults(), **(params.get("mirror") or {})}
    top_params = {**_DEFAULT_TOP, **(params.get("top") or {})}
    base = build_coupled_mirror_guide(mirror)            # precision Y output on a stiff plate
    top = build_guide(top_params, motion_axis="x")       # carried guide, X
    return stack_stages(base, top)
