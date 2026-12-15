"""Audit the current canonical seed pool against the refined-fidelity policy.

For each canonical pool member (production + reserve + reference, per
the include flags), this script runs the refined-ratio + refined-stress
audit and reports gate clearance against the family's declared policy
(see :data:`FAMILY_GATE_POLICY` in `canonical_seed_pool.py`):

  - sign gate: refined_signed_ratio sign matches policy.expected_sign
  - ratio gate: |refined_signed_ratio| in policy.ratio_band
  - stress gate: refined max stress (per policy.authoritative_stress_field
    — "bending" / "axial" / "combined") <= policy.max_stress_mpa
  - n_seg fidelity: audit retained level >= policy.n_seg_required

Families with ``policy["acceptance_tier"] == "surrogate"`` are audited
via :func:`_audit_family_surrogate` instead of re-running the CR solver.
Surrogate-tier audits read stored seed fields (``finite_signed_ratio`` and
``in_plane_stress_mpa``) and emit D4 schema rows (see
``docs/superpowers/specs/2026-05-15-gen3-surrogate-audit-contract-design.md``).

Usage::

    PYTHONPATH=src .venv/bin/python scripts/audit_canonical_pool.py
    PYTHONPATH=src .venv/bin/python scripts/audit_canonical_pool.py --include-reference
    PYTHONPATH=src .venv/bin/python scripts/audit_canonical_pool.py --json out.json

The audit walks every family in `FAMILY_GATE_POLICY` via
`load_canonical_seed_pool(family_id, ...)` and dispatches per
``acceptance_tier``; it is the canonical "where does the pool stand today
against the policy" report. Refined-tier cost is ~1 s per seed;
surrogate-tier is near-zero (reads stored fields only).

Day 59: productized the canonical-pool workflow as a user-facing recipe
(originally lever_then_lever-only). Day 88 reviewer F1 (P2): extended to
multi-family per FAMILY_GATE_POLICY post Day 85 parallel_guide promotion.
Day 99: refactored main() to dispatch per-family on acceptance_tier;
extracted _audit_family_refined and _audit_family_surrogate workers;
extended JSON artifact with family_summaries + families_by_tier (D4).
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from flexure_designer_gen3.canonical_seed_pool import (  # noqa: E402
    CANONICAL_SEED_POOL_LEVER_THEN_LEVER,
    FAMILY_GATE_POLICY,
    derive_family_ratio_band,
    load_canonical_seed_pool,
)
from flexure_designer_gen3.compiler import compile_candidate  # noqa: E402
from flexure_designer_gen3.nonlinear_compiler import (  # noqa: E402
    CompileMode,
    compile_nonlinear_model,
)
from flexure_designer_gen3.nonlinear_finite_stroke import (  # noqa: E402
    verify_finite_stroke,
)
from flexure_designer_gen3.nonlinear_refinement import refine_nonlinear_model  # noqa: E402
from flexure_designer_gen3.search import _load_architecture_candidate  # noqa: E402
from flexure_designer_gen3.spec import spec_from_json  # noqa: E402
from flexure_designer_gen3.track_b_stress_diagnostic import (  # noqa: E402
    _resolve_input_output_dofs,
    _resolve_loads_and_fixed,
    run_stress_diagnostic,
)

POLICY_RATIO_BAND = (70.0, 130.0)  # legacy: lever_then_lever band; new code reads FAMILY_GATE_POLICY
DEFAULT_TARGET_YIELD_MPA = 1200.0


def _sanitize_for_json(value):
    """Recursively replace non-finite floats with None in a JSON-safe structure.

    Strict JSON tooling (browsers, many parsers) rejects literal NaN /
    Infinity / -Infinity. This walk converts those to None so the artifact
    can be written with allow_nan=False; gate booleans (e.g.,
    surrogate_ratio_magnitude_in_band) and the *_clears summary fields
    capture the failure separately, so dropping the bad float to None
    does not hide it.
    """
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


def _audit_one(
    ref, *, target_yield_mpa: float, n_steps: int, policy: dict | None = None,
    ratio_lo_override: float | None = None, ratio_hi_override: float | None = None,
) -> dict:
    arch_path = ref.candidate_dir / "architecture.json"
    spec_path = ref.archive_path / "problem_spec.json"
    spec = spec_from_json(spec_path.read_text())
    candidate = _load_architecture_candidate(arch_path)

    # ---- Refined finite-stroke ratio (n_seg=16) -------------------------
    compiled = compile_candidate(spec, candidate)
    base_model = compile_nonlinear_model(compiled, mode=CompileMode.PARAMETRIC)
    model = refine_nonlinear_model(base_model, 16)
    in_dof, out_dof = _resolve_input_output_dofs(model, spec)
    base_loads, fixed_dofs = _resolve_loads_and_fixed(model, spec, in_dof)
    target = (
        float(spec.motion_targets[0].target_mm)
        if spec.motion_targets else 0.01
    )
    t0 = time.perf_counter()
    fs = verify_finite_stroke(
        model, input_dof=in_dof, output_dof=out_dof,
        target_output_stroke_mm=target,
        base_loads=base_loads, fixed_dofs=fixed_dofs, n_steps=n_steps,
    )
    ratio_wall = time.perf_counter() - t0

    # ---- Refined stress (use the diagnostic at policy n_seg_required) ------
    # F1 fix (2026-05-15 reviewer packet, P1): force policy n_seg_required
    # into the always-sampled levels so the audit reports at the
    # policy-contracted fidelity. Previously the call used
    # n_seg_conditional=16, which only fires for non-converged seeds; for
    # converged_at_2 seeds (e.g., lever_then_lever_cand_0067) n_seg=16 never
    # ran and the audit silently fell back to level 8. The reviewer F1
    # finding required forcing the target level unconditionally and
    # raising on missing-target so a refined-tier seed cannot report
    # all_3_gates_clear=True at audit_n_seg < n_seg_required.
    target_n_seg = policy["n_seg_required"] if policy else 16
    base_levels = (1, 2, 4, 8)
    n_seg_levels = (
        base_levels if target_n_seg in base_levels
        else tuple(sorted(set(base_levels) | {target_n_seg}))
    )
    t0 = time.perf_counter()
    diag = run_stress_diagnostic(
        spec, candidate,
        candidate_metadata={"candidate_id": ref.candidate_id, "tier": ref.tier},
        n_seg_levels=n_seg_levels,
        n_seg_conditional=None,  # target_n_seg is always-sampled above
        n_steps=n_steps,
        target_yield_mpa=target_yield_mpa,
    )
    stress_wall = time.perf_counter() - t0

    levels_by_n = {lvl.n_seg: lvl for lvl in diag.per_level_results}
    if target_n_seg not in levels_by_n:
        # F1 fix: do NOT silently fall back. The diagnostic failed to
        # produce the policy-required level — surface this as an audit
        # error so the caller's try/except converts it to an audit_error
        # row and prod_failures fires exit_nonzero for production-tier
        # seeds.
        raise ValueError(
            f"diagnostic did not produce n_seg={target_n_seg} level for "
            f"{ref.candidate_id}; got levels {sorted(levels_by_n.keys())}. "
            f"Policy n_seg_required={target_n_seg} cannot be evaluated."
        )
    chosen_lvl = levels_by_n[target_n_seg]
    chosen_n_seg = chosen_lvl.n_seg
    fs_blob = chosen_lvl.final_step

    # Day 88 reviewer F1: select the authoritative stress field per family.
    # lever_then_lever → bending; parallel_guide → combined (max of bending,
    # axial). Default to "bending" when no policy provided (legacy callers).
    stress_field = policy["authoritative_stress_field"] if policy else "bending"
    if stress_field == "bending":
        max_stress = float(fs_blob["max_bending_stress_proxy_mpa"])
        stress_field_key = "max_bending_stress_proxy_mpa"
    elif stress_field == "axial":
        max_stress = float(fs_blob.get("max_axial_stress_proxy_mpa", 0.0))
        stress_field_key = "max_axial_stress_proxy_mpa"
    elif stress_field == "combined":
        bending = float(fs_blob.get("max_bending_stress_proxy_mpa", 0.0))
        axial = float(fs_blob.get("max_axial_stress_proxy_mpa", 0.0))
        max_stress = float(fs_blob.get(
            "max_combined_stress_proxy_mpa", max(bending, axial),
        ))
        stress_field_key = "max_combined_stress_proxy_mpa"
    else:
        raise ValueError(f"unknown stress_field {stress_field!r}")

    vol_frac = (fs_blob.get("vol_frac_above") or {}).get(str(int(target_yield_mpa)))

    # ---- Gate decisions --------------------------------------------------
    ratio = fs.finite_transform_signed_ratio
    # Day 92 reviewer F1: three-level fallback chain for the ratio band:
    #   1. explicit CLI override (--ratio-lo / --ratio-hi args)
    #   2. spec-aware derive_family_ratio_band(family_id, spec) — uses the
    #      family's ratio_band_multiplier if declared; for WLI v0 (100:1)
    #      produces (70.0, 130.0) byte-identical to the legacy hardcoded
    #      band; for WLI 50:1 → (35.0, 65.0); for WLI 200:1 → (140.0,
    #      260.0); for parallel_guide target=1.0 → (0.5, 2.0) (same as
    #      the hardcoded band since multiplier = (0.5, 2.0) × 1.0).
    #   3. legacy hardcoded policy["ratio_band"] (pre-Day-90 behaviour,
    #      used when no policy provided to _audit_one).
    # The spec was already loaded above so this is a no-op cost-wise.
    if ratio_lo_override is not None and ratio_hi_override is not None:
        ratio_lo, ratio_hi = float(ratio_lo_override), float(ratio_hi_override)
    elif policy is not None:
        ratio_lo, ratio_hi = derive_family_ratio_band(ref.family_id, spec)
    else:
        ratio_lo, ratio_hi = POLICY_RATIO_BAND  # legacy lever-shape default
    in_band = (
        ratio is not None
        and ratio_lo <= abs(float(ratio)) <= ratio_hi
    )
    # Day 88 reviewer F1: sign matches policy.expected_sign (default +1
    # for legacy callers). The cheap solve already produces sign_ok via
    # the spec's motion_transforms[0].sign comparison; cross-check against
    # expected_sign for honesty.
    expected_sign = policy["expected_sign"] if policy else +1
    raw_sign_ok = bool(fs.finite_transform_sign_ok) if fs.finite_transform_sign_ok is not None else None
    if ratio is not None:
        actual_sign = 1 if float(ratio) > 0 else -1
        sign_matches_policy = (actual_sign == expected_sign)
    else:
        sign_matches_policy = None
    sign_ok = (
        bool(raw_sign_ok) and bool(sign_matches_policy)
        if raw_sign_ok is not None and sign_matches_policy is not None
        else None
    )
    stress_ok = max_stress <= target_yield_mpa
    all_gates = bool(sign_ok) and bool(in_band) and bool(stress_ok)

    return {
        "candidate_id": ref.candidate_id,
        "tier": ref.tier,
        "family_id": ref.family_id,
        "audit_n_seg": chosen_n_seg,
        "convergence_verdict": diag.convergence_verdict,
        "refined_signed_ratio": ratio,
        "refined_sign_ok": sign_ok,
        # Day 88: legacy field name `refined_in_band_70_130` retained for
        # backward compat with test fixtures; new code should read
        # `refined_in_band` (same value).
        "refined_in_band_70_130": in_band,
        "refined_in_band": in_band,
        "refined_max_bending_stress_proxy_mpa": max_stress,
        # Day 88: also surface which field was authoritative + Day 73
        # axial / combined values so consumers can audit the choice.
        "refined_authoritative_stress_field": stress_field,
        "refined_authoritative_stress_field_key": stress_field_key,
        "refined_max_axial_stress_proxy_mpa":
            float(fs_blob.get("max_axial_stress_proxy_mpa", 0.0)),
        "refined_max_combined_stress_proxy_mpa": float(
            fs_blob.get(
                "max_combined_stress_proxy_mpa",
                max(
                    float(fs_blob.get("max_bending_stress_proxy_mpa", 0.0)),
                    float(fs_blob.get("max_axial_stress_proxy_mpa", 0.0)),
                ),
            )
        ),
        "refined_vol_frac_above_target_yield": vol_frac,
        "stress_gate_clear": stress_ok,
        "all_3_gates_clear": all_gates,
        "policy_ratio_band": [ratio_lo, ratio_hi],
        "policy_expected_sign": expected_sign,
        "policy_authoritative_stress_field": stress_field,
        "ratio_wall_s": ratio_wall,
        "stress_wall_s": stress_wall,
        # Static reference values (what the pool docstring claims)
        "claim_refined_signed_ratio": ref.refined_signed_ratio,
        "claim_refined_max_bending_stress_proxy_in_plane_mpa":
            ref.refined_max_bending_stress_proxy_in_plane_mpa,
        "claim_refined_vol_frac_above_1200": ref.refined_vol_frac_above_1200,
    }


def _audit_family_refined(family_id, policy, pool, args) -> list[dict]:
    """Refined-tier per-family audit worker.

    Iterates the pool and calls _audit_one per seed. Returns the
    accumulated row dicts (one per seed). Console rendering matches
    the pre-refactor main() output exactly.
    """
    rows: list[dict] = []
    # Per-family header — render the spec-aware band for the first seed's
    # archive (every seed in the family shares the same band today;
    # mixed-target families like WLI 100:1 + 50:1 in lever_then_lever
    # render the per-seed band inline below).
    if pool:
        _first_spec_path = pool[0].archive_path / "problem_spec.json"
        if _first_spec_path.exists():
            _hdr_spec = spec_from_json(_first_spec_path.read_text())
            hdr_lo, hdr_hi = derive_family_ratio_band(family_id, _hdr_spec)
        else:
            hdr_lo, hdr_hi = policy["ratio_band"]
        print(
            f"[{family_id}] policy: ratio in [{hdr_lo}, {hdr_hi}] "
            f"@ n_seg>={policy['n_seg_required']}, "
            f"stress_field={policy['authoritative_stress_field']!r} "
            f"@ <={policy['max_stress_mpa']} MPa, "
            f"expected_sign={policy['expected_sign']:+d}"
        )

    for ref in pool:
        try:
            row = _audit_one(
                ref, target_yield_mpa=args.target_yield_mpa,
                n_steps=args.n_steps, policy=policy,
                ratio_lo_override=args.ratio_lo,
                ratio_hi_override=args.ratio_hi,
            )
        except Exception as exc:  # noqa: BLE001
            row = {
                "candidate_id": ref.candidate_id,
                "tier": ref.tier,
                "family_id": ref.family_id,
                "audit_error": f"{type(exc).__name__}: {exc}",
            }
        row["acceptance_tier"] = "refined"
        # F1 invariant: refined-tier admission requires audit_n_seg >=
        # n_seg_required. A row that claims all_3_gates_clear=True at
        # a lower n_seg violates the policy fidelity contract; mark
        # it as an audit_error so prod_failures fires.
        if (
            "audit_error" not in row
            and row.get("all_3_gates_clear") is True
            and row.get("audit_n_seg") is not None
            and row["audit_n_seg"] < policy["n_seg_required"]
        ):
            row["audit_error"] = (
                f"F1 invariant violation: audit_n_seg="
                f"{row['audit_n_seg']} < policy n_seg_required="
                f"{policy['n_seg_required']}; refined-tier seed "
                f"cannot clear gates below contracted fidelity"
            )
            row["all_3_gates_clear"] = False
        rows.append(row)

        if "audit_error" in row:
            print(f"  [{row['tier']:11s}] {row['candidate_id']:34s}  "
                  f"ERROR: {row['audit_error']}")
            continue
        in_band_value = row.get("refined_in_band")
        if in_band_value is None:
            in_band_value = row.get("refined_in_band_70_130")
        gates = "✓✓✓" if row["all_3_gates_clear"] else (
            ("✓" if row["refined_sign_ok"] else "✗") +
            ("✓" if in_band_value else "✗") +
            ("✓" if row["stress_gate_clear"] else "✗")
        )
        max_render = row.get("refined_max_bending_stress_proxy_mpa")
        seed_band = row.get("policy_ratio_band")
        if seed_band and len(seed_band) == 2:
            band_render = f"in [{seed_band[0]:g}, {seed_band[1]:g}]"
        else:
            band_render = ""
        print(
            f"  [{row['tier']:11s}] {row['candidate_id']:34s}  "
            f"ratio={row['refined_signed_ratio']:>6.2f} {band_render} "
            f"max={max_render:>7.0f} MPa "
            f"vol_frac={row['refined_vol_frac_above_target_yield']!r:>6} "
            f"gates={gates} [{row['convergence_verdict']}]"
        )

    return rows


def _audit_family_surrogate(family_id, policy, pool, args) -> list[dict]:
    """Surrogate-tier per-family audit worker (D4).

    Reads stored CanonicalSeedRef.finite_signed_ratio and
    CanonicalSeedRef.in_plane_stress_mpa directly (does NOT re-run the
    surrogate scorer). Loads each seed's problem_spec.json to compute
    the per-spec ratio band. Persists the artifact schema from
    docs/superpowers/specs/2026-05-15-gen3-surrogate-audit-contract-design.md
    D4 with the F4 axial/combined-unmeasured gap fields.
    """
    rows: list[dict] = []
    max_stress = policy["max_stress_mpa"]
    expected_sign = policy["expected_sign"]
    surrogate_n_seg = policy.get("surrogate_n_seg_required", 1)
    policy_stress_field = policy["authoritative_stress_field"]

    print(
        f"[{family_id}] policy: SURROGATE tier @ n_seg={surrogate_n_seg} "
        f"(PARAMETRIC compile, no refinement); stress gate bending-only "
        f"@ <={max_stress} MPa; policy_authoritative_stress_field="
        f"{policy_stress_field!r} UNMEASURED at this tier"
    )

    if not pool:
        print("  (no production seeds in pool; surrogate audit emits no rows)")
        return rows

    for ref in pool:
        spec_path = ref.archive_path / "problem_spec.json"
        try:
            if args.ratio_lo is not None and args.ratio_hi is not None:
                ratio_lo, ratio_hi = float(args.ratio_lo), float(args.ratio_hi)
            else:
                if spec_path.is_file():
                    spec = spec_from_json(spec_path.read_text())
                    ratio_lo, ratio_hi = derive_family_ratio_band(family_id, spec)
                else:
                    ratio_lo, ratio_hi = policy["ratio_band"]
        except Exception as exc:  # noqa: BLE001
            rows.append({
                "candidate_id": ref.candidate_id,
                "tier": ref.tier,
                "family_id": ref.family_id,
                "acceptance_tier": "surrogate",
                "audit_error": f"spec_load: {type(exc).__name__}: {exc}",
            })
            print(f"  [{ref.tier:11s}] {ref.candidate_id:34s}  "
                  f"ERROR loading spec: {exc}")
            continue

        finite_ratio = ref.finite_signed_ratio
        in_plane_stress = ref.in_plane_stress_mpa
        ratio_in_band = (
            finite_ratio is not None
            and ratio_lo <= abs(finite_ratio) <= ratio_hi
        )
        if finite_ratio is None:
            sign_ok: bool | None = None
        elif expected_sign == +1:
            sign_ok = finite_ratio > 0
        elif expected_sign == -1:
            sign_ok = finite_ratio < 0
        else:
            sign_ok = None
        stress_below_gate = (
            in_plane_stress is not None and in_plane_stress <= max_stress
        )
        admission_clears = bool(ratio_in_band) and bool(sign_ok) and bool(stress_below_gate)

        row = {
            "candidate_id": ref.candidate_id,
            "tier": ref.tier,
            "family_id": ref.family_id,
            "acceptance_tier": "surrogate",
            "archive_path": str(ref.archive_path),
            "surrogate_finite_signed_ratio": finite_ratio,
            "surrogate_ratio_magnitude_in_band": bool(ratio_in_band),
            "surrogate_sign_ok": bool(sign_ok) if sign_ok is not None else None,
            "surrogate_in_plane_stress_mpa": in_plane_stress,
            "surrogate_stress_below_gate": bool(stress_below_gate),
            "surrogate_admission_clears": admission_clears,
            "policy_ratio_band": [ratio_lo, ratio_hi],
            "policy_expected_sign": expected_sign,
            # F4 gap fields (per-seed redundancy of the top-level header
            # so downstream consumers reading any seed row see the gap).
            "surrogate_stress_field_checked": "bending_only",
            "surrogate_authoritative_stress_checked": False,
            "policy_authoritative_stress_field": policy_stress_field,
            # F1 fidelity metadata.
            "surrogate_model_fidelity": "parametric",
            "surrogate_n_seg": surrogate_n_seg,
        }
        rows.append(row)

        gates = "✓✓✓" if admission_clears else (
            ("✓" if sign_ok else "✗")
            + ("✓" if ratio_in_band else "✗")
            + ("✓" if stress_below_gate else "✗")
        )
        ratio_render = f"{finite_ratio:>6.4f}" if finite_ratio is not None else "  None"
        stress_render = f"{in_plane_stress:>7.1f} MPa" if in_plane_stress is not None else "    None"
        print(
            f"  [{ref.tier:11s}] {ref.candidate_id:34s}  "
            f"finite_ratio={ratio_render} in [{ratio_lo:g}, {ratio_hi:g}] "
            f"bending={stress_render} "
            f"gates={gates} [surrogate]"
        )

    return rows


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--include-reserve", action="store_true",
                   help="Audit reserve-tier seeds (default: production only).")
    p.add_argument("--include-reference", action="store_true",
                   help="Audit reference-tier seeds (default: production only).")
    p.add_argument("--target-yield-mpa", type=float, default=DEFAULT_TARGET_YIELD_MPA,
                   help="Stress gate threshold (MPa). Default 1200.")
    p.add_argument("--n-steps", type=int, default=20,
                   help="CR continuation steps. Default 20.")
    p.add_argument("--json", type=Path, default=None,
                   help="Optional path to write JSON results.")
    # Day 92 F1: explicit ratio band overrides. When set, they take
    # precedence over the spec-derived derive_family_ratio_band value for
    # every family audited. Intended for ad-hoc gate experiments; the
    # normal path (omit both flags) auto-derives from the spec.
    p.add_argument("--ratio-lo", type=float, default=None,
                   help="Override ratio lower bound for ALL families (default: "
                        "auto-derive from spec via derive_family_ratio_band).")
    p.add_argument("--ratio-hi", type=float, default=None,
                   help="Override ratio upper bound for ALL families (default: "
                        "auto-derive from spec via derive_family_ratio_band).")
    args = p.parse_args()

    print(f"[audit] auditing {len(FAMILY_GATE_POLICY)} families "
          f"(target_yield_mpa={args.target_yield_mpa}, n_steps={args.n_steps})")
    print()

    # Per-family dispatch on acceptance_tier. Refined-tier families
    # call _audit_family_refined (re-runs CR + stress diagnostic per seed).
    # Surrogate-tier families call _audit_family_surrogate (reads stored
    # seed fields; does NOT re-run the surrogate scorer).
    all_rows: list[dict] = []
    family_summaries: dict[str, dict] = {}
    for family_id in sorted(FAMILY_GATE_POLICY.keys()):
        policy = FAMILY_GATE_POLICY[family_id]
        tier = policy["acceptance_tier"]
        pool = load_canonical_seed_pool(
            family_id,
            include_reserve=args.include_reserve,
            include_reference=args.include_reference,
        )
        if tier == "refined":
            family_rows = _audit_family_refined(family_id, policy, pool, args)
        elif tier == "surrogate":
            family_rows = _audit_family_surrogate(family_id, policy, pool, args)
        elif tier == "unsupported":
            # Mechanism-family workbench reframe Commit 3 (2026-05-15):
            # "unsupported" families have no canonical seeds by policy.
            # Emit a single summary row confirming the pool is empty (the
            # canonical-pool admission test enforces this constraint; this
            # audit path surfaces it in the audit artifact for completeness).
            assert len(pool) == 0, (
                f"unsupported family {family_id!r} should have an empty pool "
                f"but has {len(pool)} entries — the admission test should have "
                f"caught this; fix before re-running the audit"
            )
            print(f"[audit] family={family_id!r} tier=unsupported "
                  f"pool=empty (captured-negative reference; no audit run)")
            family_rows = []
        else:
            raise ValueError(
                f"unknown acceptance_tier {tier!r} for family {family_id!r}; "
                f"expected one of 'refined' / 'surrogate' / 'unsupported'"
            )
        all_rows.extend(family_rows)
        family_summaries[family_id] = {
            "acceptance_tier": tier,
            "seeds_audited": len(family_rows),
            "refined_all_3_gates_clear": sum(
                1 for r in family_rows if r.get("all_3_gates_clear")
            ),
            "surrogate_admission_clears": sum(
                1 for r in family_rows if r.get("surrogate_admission_clears")
            ),
        }
        print()

    rows = all_rows
    n_total = len(rows)
    n_refined_clear = sum(1 for r in rows if r.get("all_3_gates_clear"))
    n_surrogate_clear = sum(1 for r in rows if r.get("surrogate_admission_clears"))
    print(f"[audit] {n_refined_clear + n_surrogate_clear}/{n_total} cleared "
          f"admission gates "
          f"({n_refined_clear} refined / {n_surrogate_clear} surrogate)")
    print(f"[audit] families audited: {sorted(FAMILY_GATE_POLICY.keys())}")

    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        legacy_lever_band = list(
            FAMILY_GATE_POLICY.get("lever_then_lever", {}).get(
                "ratio_band", POLICY_RATIO_BAND
            )
        )
        family_policies_serialized = {
            fam: {
                "ratio_band": list(p["ratio_band"]),
                "max_stress_mpa": p["max_stress_mpa"],
                "max_vol_frac_above_target": p["max_vol_frac_above_target"],
                "n_seg_required": p["n_seg_required"],
                "expected_sign": p["expected_sign"],
                "authoritative_stress_field": p["authoritative_stress_field"],
                "acceptance_tier": p["acceptance_tier"],
                "surrogate_n_seg_required": p.get("surrogate_n_seg_required"),
            }
            for fam, p in FAMILY_GATE_POLICY.items()
        }
        # Artifact deviation from spec D4: per-seed rows live in a flat top-level
        # `results[]` array (preserving the pre-2026-05-15 schema shape across
        # tiers); D4 sketched a nested `seeds[]` array per family. Rows are
        # tagged with `acceptance_tier` for tier-aware queries; `family_summaries`
        # carries per-family roll-ups.
        out = {
            "audit_utc": _dt.datetime.utcnow().isoformat() + "Z",
            "target_yield_mpa": args.target_yield_mpa,
            # Legacy field — lever_then_lever's band; kept for back-compat.
            "ratio_band": legacy_lever_band,
            # Day 88: declarative per-family policy snapshot.
            "family_policies": family_policies_serialized,
            "family_summaries": family_summaries,
            "n_steps": args.n_steps,
            "results": rows,
            "summary": {
                "total_audited": n_total,
                # Day 88 / pre-Day-99: legacy key retained for back-compat.
                # Consumers reading refined-only artifacts expect this field;
                # new code should read refined_all_3_gates_clear (same value).
                "all_3_gates_clear": n_refined_clear,
                "refined_all_3_gates_clear": n_refined_clear,
                "surrogate_admission_clears": n_surrogate_clear,
                "families_audited": sorted(FAMILY_GATE_POLICY.keys()),
                "families_by_tier": {
                    "refined": [
                        f for f, p in FAMILY_GATE_POLICY.items()
                        if p["acceptance_tier"] == "refined"
                    ],
                    "surrogate": [
                        f for f, p in FAMILY_GATE_POLICY.items()
                        if p["acceptance_tier"] == "surrogate"
                    ],
                },
            },
        }
        sanitized = _sanitize_for_json(out)
        args.json.write_text(
            json.dumps(sanitized, indent=2, default=str, allow_nan=False)
        )
        print(f"[audit] wrote {args.json}")

    # Exit nonzero if any production-tier member fails — this script is
    # the reviewer-grade health check and should signal in CI / scripts.
    prod_failures = []
    for r in rows:
        if r.get("tier") != "production":
            continue
        row_tier = r.get("acceptance_tier", "refined")
        if row_tier == "refined" and not r.get("all_3_gates_clear", False):
            prod_failures.append(r)
        elif row_tier == "surrogate" and not r.get("surrogate_admission_clears", False):
            prod_failures.append(r)
    if prod_failures:
        print(f"[audit] FAIL: {len(prod_failures)} production-tier member(s) "
              f"do not clear admission gates")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
