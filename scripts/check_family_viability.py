#!/usr/bin/env python
"""Pre-search viability gate for Gen 3 mechanism families.

PURPOSE: This is a **default-genome kinematic smoke** — it compiles the
default (unoptimized) candidate of a family spec at PARAMETRIC fidelity,
runs the Track A surrogate scorer, and emits a viability verdict. This gate
is useful as a new-family scaffold smoke, NOT as a universal family-status
oracle. For mature families with existing canonical seeds (e.g.
lever_then_lever with 4 production seeds achieving 70–100× amplification),
an UNSUPPORTED verdict means only that the default midpoint genome does not
reach the target — NOT that the family is unsupported by current primitives.
The authoritative per-family status registry is
FAMILY_GATE_POLICY[family_id]["acceptance_tier"] in
src/flexure_designer_gen3/canonical_seed_pool.py.

Generalizes the M5-v1-2.5 kinematic smoke (commit e968f4a) into a reusable
per-family pre-search gate, per the mechanism-family workbench reframe
(commit 0d3e6c9, docs/family-library.md).

Usage:
    PYTHONPATH=src python scripts/check_family_viability.py \\
        --spec-module flexure_designer_gen3.bridge_compound_v1 \\
        [--family-id lever_then_lever] \\
        [--viability-multiplier 2.0] \\
        [--n-steps 20] \\
        [--target-r-override 0.5] \\
        [--json out.json]

Notes on --family-id:
    When the spec module's ENABLED_COMPOSITES tuple has exactly one entry,
    --family-id is auto-resolved. When it has more than one entry (e.g.
    wli_v0 enables compound_only, lever_then_compound, lever_then_lever,
    compound_then_lever, stacked_compound), --family-id is REQUIRED to
    select which composite family to check.

Exit codes:
    0 = VIABLE       (compiled, converged, sign_ok, |R| in viability band)
    1 = UNSUPPORTED  (compiled, converged, but sign_ok=False or |R| far from target)
    2 = INCONCLUSIVE (compile error, non-convergence, NaN, missing spec module,
                      or --family-id required but not provided)
"""
from __future__ import annotations

import argparse
import importlib
import json
import math
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))


# Near-unity bypass veto threshold (reviewer F1 from
# docs/reviewer/2026-05-15-mechanism-family-workbench-reframe-reviewer-packet.md).
# When the target ratio is meaningfully different from 1.0 (i.e., the family
# is supposed to do *something* non-trivial), an achieved |R| within
# ±_NEAR_UNITY_TOLERANCE of 1.0 is suspicious of a kinematic-path-bypass
# failure mode (the M5 v0 + v1 evidence: rigid-frame skeletons transmit
# motion at unity, regardless of intended geometric leverage). Veto VIABLE
# in that case even if the broad multiplicative band would admit it.
_NEAR_UNITY_TOLERANCE = 0.1


def _sanitize_for_json(value):
    """Recursively replace non-finite floats with None for strict JSON output."""
    import math
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {k: _sanitize_for_json(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_sanitize_for_json(v) for v in value]
    if isinstance(value, tuple):
        return [_sanitize_for_json(v) for v in value]
    return value


def _is_near_unity_bypass(abs_R: float, abs_target_R: float) -> bool:
    """Return True if ``abs_R`` is suspiciously close to 1.0 while the
    target is meaningfully different from 1.0.

    Catches the kinematic-path-invariance failure mode that M5 v0 + v1
    surfaced (commit ``e968f4a``): families whose primitives produce a
    rigid skeleton transmitting motion at ~unity regardless of the
    intended geometric advantage. Without this veto the broad
    multiplicative band would classify R≈1.0 as VIABLE for an
    amplifier (target_R≈0.5) or a reducer (target_R≈2.0) — exactly the
    bypass the reframe was created to reject.
    """
    if abs(abs_target_R - 1.0) <= _NEAR_UNITY_TOLERANCE:
        # Target itself is near unity (parallel_guide-class 1:1 family).
        # The bypass check is moot — R≈1 is the intended result here.
        return False
    return abs(abs_R - 1.0) <= _NEAR_UNITY_TOLERANCE


def _viability_verdict(
    *,
    reached: bool,
    converged: bool,
    signed_ratio: float | None,
    sign_ok: bool | None,
    target_R: float,
    multiplier: float,
) -> tuple[str, str]:
    """Return (verdict, rationale_string)."""
    if not reached:
        return "INCONCLUSIVE", "surrogate did not reach (compile gate failed)"
    if not converged:
        return "INCONCLUSIVE", "surrogate did not converge (CR solver failed)"
    if signed_ratio is None:
        return "INCONCLUSIVE", "signed_ratio is None (NaN or noise-floor case)"
    if not math.isfinite(signed_ratio):
        return "INCONCLUSIVE", f"signed_ratio is non-finite ({signed_ratio!r})"
    if sign_ok is not True:
        if sign_ok is False:
            return "UNSUPPORTED", "sign_ok=False: achieved sign opposite of expected — family does not encode requested transform"
        return "INCONCLUSIVE", "sign_ok=None: sign verdict missing — gate cannot make a confident assertion"
    abs_R = abs(signed_ratio)
    abs_target = abs(target_R)
    if abs_target <= 0:
        return "INCONCLUSIVE", "target_R is zero; cannot evaluate band"

    # Near-unity bypass veto (reviewer F1). Check BEFORE the band check so
    # a target=0.5 family with achieved |R|≈1.0 is rejected even though
    # 1.0 sits within the broad [0.25, 1.0] multiplier band.
    if _is_near_unity_bypass(abs_R, abs_target):
        return "UNSUPPORTED", (
            f"near-unity bypass: |R|={abs_R:.6f} within ±{_NEAR_UNITY_TOLERANCE} "
            f"of 1.0 while target |R|={abs_target} is non-unity. The compiled "
            f"mechanism appears to transmit motion at unity regardless of the "
            f"family's intended geometric advantage (M5 v0 + v1 failure mode; "
            f"see docs/family-library.md)."
        )

    band_lo = abs_target / multiplier
    band_hi = abs_target * multiplier
    if band_lo <= abs_R <= band_hi:
        return "VIABLE", (
            f"|R|={abs_R:.6f} within band [{band_lo:.4f}, {band_hi:.4f}] "
            f"(target |R|={abs_target}, multiplier={multiplier})"
        )
    return "UNSUPPORTED", (
        f"|R|={abs_R:.6f} outside band [{band_lo:.4f}, {band_hi:.4f}] "
        f"(target |R|={abs_target}, multiplier={multiplier})"
    )


def _build_default_candidate(spec_module_name: str, family_id_override: str | None = None):
    """Resolve spec_fn + family_id + spec from a spec module name.

    ``family_id_override`` may be set to an explicit composite family ID
    (from the ``--family-id`` CLI flag). When the spec module exposes more
    than one ENABLED_COMPOSITES entry, the override is required; passing
    ``None`` in that situation raises a ``ValueError`` instead of silently
    selecting the first entry.
    """
    spec_mod = importlib.import_module(spec_module_name)
    # Pattern: a module flexure_designer_gen3.<basename> exposes <basename>_spec().
    basename = spec_module_name.rsplit(".", 1)[-1]
    spec_fn_name = f"{basename}_spec"
    if not hasattr(spec_mod, spec_fn_name):
        raise AttributeError(
            f"spec module {spec_module_name!r} has no callable {spec_fn_name}()"
        )
    spec = getattr(spec_mod, spec_fn_name)()
    # Family ID resolution:
    #   - If the module declares ENABLED_COMPOSITES with 1 entry: auto-resolve.
    #   - If it has >1 entry: require explicit family_id_override.
    #   - If the attribute is missing: fall back to spec.name.
    enabled_attr = f"{basename.upper()}_ENABLED_COMPOSITES"
    if hasattr(spec_mod, enabled_attr):
        enabled = getattr(spec_mod, enabled_attr)
        if len(enabled) == 0:
            family_id = spec.name
        elif len(enabled) == 1:
            family_id = enabled[0]
        else:
            # Multi-composite: explicit override required.
            if family_id_override is None:
                raise ValueError(
                    f"spec module {spec_module_name!r} enables {len(enabled)} "
                    f"composites: {list(enabled)}. Pass --family-id to select one."
                )
            if family_id_override not in enabled:
                raise ValueError(
                    f"--family-id {family_id_override!r} not in spec module's "
                    f"enabled composites: {list(enabled)}."
                )
            family_id = family_id_override
    else:
        family_id = spec.name
    return spec, family_id


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--spec-module", required=True,
        help="Dotted-path module exposing <basename>_spec()",
    )
    parser.add_argument(
        "--family-id", default=None,
        help=(
            "Explicit composite family ID. Required when the spec module's "
            "ENABLED_COMPOSITES tuple has more than one entry; otherwise "
            "auto-resolves to that single entry."
        ),
    )
    parser.add_argument(
        "--viability-multiplier", type=float, default=2.0,
        help="|R| viability band = [target_R/mult, target_R*mult]. Default 2.0.",
    )
    parser.add_argument("--n-steps", type=int, default=20)
    parser.add_argument(
        "--target-r-override", type=float, default=None,
        help="Override spec's declared MotionTransform.ratio_input_to_output.",
    )
    parser.add_argument(
        "--json", type=Path, default=None,
        help="Optional path to write the full diagnostic as JSON.",
    )
    args = parser.parse_args()

    # Resolve spec module + family ID
    try:
        spec, family_id = _build_default_candidate(
            args.spec_module, family_id_override=args.family_id
        )
    except ValueError as exc:
        # Multi-composite module without --family-id, or invalid --family-id.
        print(
            f"[viability] ERROR: {exc}",
            file=sys.stderr,
        )
        return 2
    except Exception as exc:  # noqa: BLE001
        print(f"[viability] ERROR resolving spec module {args.spec_module!r}: "
              f"{type(exc).__name__}: {exc}")
        return 2

    # Lazy imports of compiler / scorer (deferred to keep --help fast)
    from flexure_designer_gen3.families import build_composite_candidate
    from flexure_designer_gen3.compiler import compile_candidate
    from flexure_designer_gen3.nonlinear_compiler import (
        CompileMode, compile_nonlinear_model,
    )
    from flexure_designer_gen3.finite_stroke_surrogate import (
        run_finite_stroke_surrogate,
    )

    target_R = (
        args.target_r_override
        if args.target_r_override is not None
        else float(spec.motion_transforms[0].ratio_input_to_output)
    )

    # Compile
    print("=" * 70)
    print(f"[viability] family: {family_id!r} spec: {spec.name!r}")
    print(f"  declared ratio_input_to_output = {spec.motion_transforms[0].ratio_input_to_output}")
    print(f"  effective target R             = {target_R} "
          f"({'override' if args.target_r_override is not None else 'spec'})")
    print(f"  declared sign                  = {spec.motion_transforms[0].sign!r}")
    print(f"  motion target                  = {spec.motion_targets[0].target_mm} mm "
          f"on {spec.motion_targets[0].port!r}.{spec.motion_targets[0].dof}")
    print(f"  domain                         = {spec.domain_width_mm} x {spec.domain_height_mm} "
          f"x {spec.plate_thickness_mm} mm")
    print(f"  viability multiplier           = {args.viability_multiplier}")
    print("=" * 70)

    artifact = {
        "tool": "scripts/check_family_viability.py",
        "spec_module": args.spec_module,
        "family_id": family_id,
        "spec_name": spec.name,
        "viability_multiplier": args.viability_multiplier,
        "target_R": target_R,
        "n_steps": args.n_steps,
    }

    try:
        cand = build_composite_candidate(family_id, spec=spec)
        compiled = compile_candidate(spec, cand)
        model = compile_nonlinear_model(compiled, mode=CompileMode.PARAMETRIC)
    except Exception as exc:  # noqa: BLE001
        print(f"\n[viability] compile FAILED: {type(exc).__name__}: {exc}")
        artifact["verdict"] = "INCONCLUSIVE"
        artifact["rationale"] = f"compile error: {type(exc).__name__}: {exc}"
        if args.json:
            args.json.parent.mkdir(parents=True, exist_ok=True)
            args.json.write_text(json.dumps(_sanitize_for_json(artifact), indent=2, allow_nan=False))
        return 2

    xs = [n.x_mm for n in model.nodes]
    ys = [n.y_mm for n in model.nodes]
    domain_contained = (
        0 <= min(xs) and max(xs) <= spec.domain_width_mm
        and 0 <= min(ys) and max(ys) <= spec.domain_height_mm
    )

    print(f"\n[compile] n_bodies={len(cand.bodies)} n_edges={len(cand.flexures)} "
          f"n_nodes={len(model.nodes)} n_elements={len(model.elements)}")
    print(f"  x range: [{min(xs):.3f}, {max(xs):.3f}]")
    print(f"  y range: [{min(ys):.3f}, {max(ys):.3f}]")
    print(f"  domain contained: {'YES' if domain_contained else 'NO'}")
    artifact["compile"] = {
        "n_bodies": len(cand.bodies),
        "n_edges": len(cand.flexures),
        "n_nodes": len(model.nodes),
        "n_elements": len(model.elements),
        "x_range": [min(xs), max(xs)],
        "y_range": [min(ys), max(ys)],
        "domain_contained": domain_contained,
    }

    # Surrogate run
    try:
        res = run_finite_stroke_surrogate(spec, compiled, n_steps=args.n_steps)
    except Exception as exc:  # noqa: BLE001
        print(f"\n[viability] surrogate FAILED: {type(exc).__name__}: {exc}")
        artifact["verdict"] = "INCONCLUSIVE"
        artifact["rationale"] = f"surrogate error: {type(exc).__name__}: {exc}"
        if args.json:
            args.json.parent.mkdir(parents=True, exist_ok=True)
            args.json.write_text(json.dumps(_sanitize_for_json(artifact), indent=2, allow_nan=False))
        return 2

    print(f"\n[surrogate] reached={res.reached} converged={res.converged} "
          f"n_steps_used={res.n_steps_used} wall_time_s={res.wall_time_s:.4f}")
    sr = res.finite_transform_signed_ratio
    abs_R = abs(sr) if (sr is not None and math.isfinite(sr)) else None
    g_phys = (1.0 / abs_R) if (abs_R is not None and abs_R > 1e-12) else None
    print(f"  signed_ratio R          = {sr!r}")
    print(f"  |R|                     = {abs_R!r}")
    print(f"  physical gain G=1/|R|   = {g_phys!r}")
    print(f"  sign_ok                 = {res.finite_transform_sign_ok!r}")
    print(f"  bending_stress (MPa)    = {res.bending_stress_proxy_in_plane_mpa!r}")
    print(f"  q35_unwrapped_warn      = {res.q35_unwrapped_warn}")
    print(f"  max_abs_element_rotation_rad = {res.max_abs_element_rotation_rad!r}")
    print(f"  arc_error_to_stroke_ratio    = {res.arc_error_to_stroke_ratio!r}")
    artifact["surrogate"] = {
        "reached": res.reached,
        "converged": res.converged,
        "n_steps_used": res.n_steps_used,
        "wall_time_s": res.wall_time_s,
        "signed_ratio": sr,
        "abs_R": abs_R,
        "physical_gain_G": g_phys,
        "sign_ok": res.finite_transform_sign_ok,
        "bending_stress_proxy_in_plane_mpa": res.bending_stress_proxy_in_plane_mpa,
        "q35_unwrapped_warn": res.q35_unwrapped_warn,
        "max_abs_element_rotation_rad": res.max_abs_element_rotation_rad,
        "arc_error_to_stroke_ratio": res.arc_error_to_stroke_ratio,
    }

    verdict, rationale = _viability_verdict(
        reached=res.reached,
        converged=res.converged,
        signed_ratio=sr,
        sign_ok=res.finite_transform_sign_ok,
        target_R=target_R,
        multiplier=args.viability_multiplier,
    )
    artifact["verdict"] = verdict
    artifact["rationale"] = rationale

    band_lo = abs(target_R) / args.viability_multiplier
    band_hi = abs(target_R) * args.viability_multiplier
    print(f"\n[viability] band: [{band_lo:.4f}, {band_hi:.4f}] "
          f"(target |R|={abs(target_R)}, multiplier={args.viability_multiplier})")
    print(f"[viability] VERDICT = {verdict}")
    print(f"[viability] rationale: {rationale}")

    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(_sanitize_for_json(artifact), indent=2, allow_nan=False))
        print(f"[viability] wrote {args.json}")

    if verdict == "VIABLE":
        return 0
    elif verdict == "UNSUPPORTED":
        return 1
    else:
        return 2


if __name__ == "__main__":
    sys.exit(main())
