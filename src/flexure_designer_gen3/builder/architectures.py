"""Registry of realized-FEA-validated flexure ARCHITECTURES the workbench can
generate.

The generic direction (2026-06-16): the workbench is not a single-mechanism
generator — it composes and VALIDATES flexures across many architecture classes,
each verified on its realized (manufacturable) geometry by the realized-FEA oracle
(``realized_fea.verify_realized`` for 1-DOF, ``verify_coupling`` for multi-axis
translation, ``verify_rotary`` for rotation). This registry is the catalog of
distinct architecture classes that have been generated AND realized-FEA-validated.

Each entry: a parametric builder, its motion kind + DOF, the realized-FEA
validator, and the measured realized metric (see
docs/experiments/2026-06-15-generic-multidof-xy-stage.md).
"""
from __future__ import annotations

import math

from flexure_designer_gen3.builder.xy_stage import build_xy_stage
from flexure_designer_gen3.builder.rotary_stage import build_rotary_stage
from flexure_designer_gen3.builder.xytheta_stage import build_xytheta_stage
from flexure_designer_gen3.builder.xytheta_parallel_stage import build_xytheta_parallel_stage
from flexure_designer_gen3.builder.bell_crank import build_bell_crank
from flexure_designer_gen3.builder.precision_xy import build_precision_xy
from flexure_designer_gen3.builder.fact_synthesis import DOFSpec, synthesize_from_dof
from flexure_designer_gen3.builder.mechanism_synthesis import build_synth_inverter


# ---------------------------------------------------------------------------
# FACT (Freedom & Constraint Topologies) DOF→topology synthesizer adapters.
#
# FACT is spec-driven (a desired DOF -> a blade placement), so each adapter pins a
# DOF-spec KIND and exposes a few geometry knobs through the registry's flat
# ``params`` dict (so ``/api/builder/build_architecture`` + ``get_builder`` work
# unchanged). The primary spec-driven API stays ``fact_synthesis.synthesize_from_dof``
# / ``verify_fact``. These are CORRECT-BY-CONSTRUCTION + realized-FEA-verifiable;
# for standard specs they reproduce KNOWN families (novel-to-tool, not -to-field).
# ---------------------------------------------------------------------------

def build_fact_y_guide(params: dict | None = None):
    """1-DOF rectilinear guide via FACT (reproduces the catalog parallel_guide).

    params (optional): ``angle_deg`` (motion direction off +x; default 90 = +y),
    ``blade_len_mm``, ``spacing_mm``, ``stage_center`` (x,y)."""
    p = params or {}
    ang = math.radians(float(p.get("angle_deg", 90.0)))
    return synthesize_from_dof(DOFSpec(
        kind="translation", direction=(math.cos(ang), math.sin(ang)),
        stage_center=tuple(p.get("stage_center", (60.0, 60.0))),
        blade_len_mm=float(p.get("blade_len_mm", 22.0)),
        spacing_mm=float(p.get("spacing_mm", 30.0))))


def build_fact_rcc(params: dict | None = None):
    """1-DOF rotation about a remote point via FACT (reproduces the catalog
    rcc_pivot / cartwheel — converging blades through the remote centre).

    params (optional): ``remote_point`` (px,py; default (60,20)), ``blade_len_mm``,
    ``fan_half_angle_deg``, ``n_blades``."""
    p = params or {}
    return synthesize_from_dof(DOFSpec(
        kind="rotation", point=tuple(p.get("remote_point", (60.0, 20.0))),
        blade_len_mm=float(p.get("blade_len_mm", 30.0)),
        fan_half_angle_deg=float(p.get("fan_half_angle_deg", 24.0)),
        n_blades=int(p.get("n_blades", 2))))


def build_fact_coupled_translate_rotate(params: dict | None = None):
    """COUPLED 2-DOF (translate +y AND rotate about a remote point) via FACT — a
    single horizontal blade at the remote height. NON-catalog (novel-to-tool).

    params (optional): ``remote_point`` (px,py; default (40,20)), ``blade_len_mm``,
    ``stage_center`` (x,y)."""
    p = params or {}
    return synthesize_from_dof(DOFSpec(
        kind="translate_and_remote_rotation",
        point=tuple(p.get("remote_point", (40.0, 20.0))),
        stage_center=tuple(p.get("stage_center", (60.0, 60.0))),
        blade_len_mm=float(p.get("blade_len_mm", 22.0))))


ARCHITECTURES = (
    {
        "name": "xy_stage",
        "builder": build_xy_stage,
        "kind": "translation",
        "dof": 2,
        "validator": "verify_coupling",
        "validated_metric": "decoupled — cross-talk 0.4–0.5%",
    },
    {
        "name": "rotary_stage",
        "builder": build_rotary_stage,
        "kind": "rotation",
        "dof": 1,
        "validator": "verify_rotary",
        "validated_metric": "clean rotation — parasitic translation 4.2%",
    },
    {
        "name": "xytheta_stage",
        "builder": build_xytheta_stage,
        "kind": "planar_xytheta",
        "dof": 3,
        "validator": "verify_coupling (X/Y) + verify_rotary common/rotational (θ)",
        # X/Y are measured-clean + durable (artifacts/2026-06-16-xytheta-response.json).
        # θ is NOT clean (rotor centre wanders ~4.5x rotation) but the cause is pinned
        # to the COMPLIANT SUPPORT CHAIN, not the rotor: nested held controls give
        # open 4.54 -> base-held 2.27 -> frame-held 0.002 (rotor intrinsically clean).
        # Fix = stiffer/symmetric support, not a rotor redesign. See Q-MD-ROTARY-PROBE.
        "validated_metric": "X/Y decoupled (0.85%/1.0%, durable); θ NOT clean "
                            "(support-chain compliance; rotor intrinsically clean 0.002)",
        "status": "X/Y validated; θ imperfect (support-chain compliance, characterized)",
    },
    {
        "name": "bell_crank",
        "builder": build_bell_crank,
        "kind": "redirection",
        "dof": 1,
        "validator": "verify_coupling (input X -> output Y)",
        # First force/motion-REDIRECTION architecture. Realized-FEA caught a
        # kinematic bug the gate missed (backwards anchors -> X-force radial, no
        # torque -> redirection 0.56 = NO redirect); corrected to Y-dominant. The
        # partial-redirect CAUSE (corner translation in the soft pivot) was confirmed
        # by a corner-held control (rigid corner -> 28x clean), driving the fix:
        # the DEFAULT pivot is now a 4-fold-symmetric 4-blade hub pivot, redirect
        # 1.8 (2-blade) -> 4.05 (4-blade). Still PARTIAL vs the 28x ceiling.
        "validated_metric": "redirects X->Y, Y-dominant (4-blade default uy/ux ~4.05; "
                            "2-blade legacy ~1.8); PARTIAL vs the 28x rigid-corner ceiling",
        "status": "redirects (gate-passing); 4-blade improved but still partial",
    },
    {
        "name": "xytheta_parallel_stage",
        "builder": build_xytheta_parallel_stage,
        "kind": "planar_xytheta",
        "dof": 3,
        "validator": "verify_coupling_3dof",
        # Arc 3 (2026-06-17): parallel-kinematic XYθ where all 3 DOF ground independently.
        # 3×3 coupling matrix measured at realized continuum-FEA fidelity (225k nodes,
        # 0.3mm mesh, wire_edm). θ→X = 0.69%, θ→Y = 1.16% — both decisively below the
        # 10% kill criterion. Improvement vs serial xytheta_stage: 500× (θ→X) and 2543×
        # (θ→Y). X/Y cross-coupling also small (0.53%/0.57%). Gate passes (no failures;
        # 4 mount_tab_blocked warnings for θ-blade interior mounts — FEA valid, physical
        # grounding relies on outer frame). Honest tier: research-scaffold (no NSGA-II
        # search, θ-mount grounding risk open). Artifact:
        # docs/experiments/artifacts/2026-06-17-arc3-decoupled-xytheta.json
        "validated_metric": "θ→X 0.69%, θ→Y 1.16% (parallel vs serial 346%/2951%); "
                            "500× / 2543× improvement; gate-clean (wire_edm); 225k nodes",
        "status": "research-scaffold — θ-coupling decisively decoupled; θ-mount grounding "
                  "risk open (interior mounts, no fabrication tab); no canonical seed",
    },
    {
        "name": "precision_xy",
        "builder": build_precision_xy,
        "kind": "translation",
        "dof": 2,
        "validator": "verify_coupling",
        # Option A's FIRST composable NON-guide multi-DOF (2026-06-16): a coupled mirror
        # guide (two mirrored parallelogram chains sharing one rigid plate -> a stiff,
        # straight, parasitic-cancelled 1:1 PRECISION output) carries a guide on its plate.
        # Distinct from xy_stage (guide+guide): one axis is a precision mirror-cancelled
        # stage. Stacks DIRECTLY via stack_stages (precision base = a ready stiff platform).
        # Re-confirmed at the 0.3mm fine mesh (139827 nodes): gate-clean, independence
        # 0.988, suppression 2.93x, balance 0.984, base-y/top-x dominant. See
        # docs/experiments/2026-06-16-option-a-first-win-precision-carrying.md.
        "validated_metric": "precision-carrying XY — gate-clean, independence 0.988, "
                            "suppression 2.93x, balance 0.984 (0.3mm fine mesh)",
        "status": "validated (realized-FEA, fine mesh) — Option A first win",
    },
    {
        "name": "fact_y_guide",
        "builder": build_fact_y_guide,
        "kind": "translation",
        "dof": 1,
        "validator": "fact_synthesis.verify_fact (directional freedom/constrained ratio)",
        # FACT DOF->topology synthesizer (2026-06-18). The 1-DOF guide spec is
        # CORRECT-BY-CONSTRUCTION (reciprocity residual 0) and reproduces the catalog
        # parallel_guide. Realized-FEA: gate-pass (wire_edm), freedom(y)/constrained(x)
        # compliance ratio ~580, cross-coupling ~3e-8. Novel-to-tool only (the
        # axis-aligned variant IS the catalog family). Artifact:
        # docs/experiments/artifacts/2026-06-18-fact-productization.json
        "validated_metric": "freedom/constrained compliance ratio ~580 (gate-clean, "
                            "wire_edm); reproduces parallel_guide (correct-by-construction)",
        "status": "validated (realized-FEA) — FACT synthesizer; reproduces a known family",
    },
    {
        "name": "fact_rcc",
        "builder": build_fact_rcc,
        "kind": "rotation",
        "dof": 1,
        "validator": "fact_synthesis.verify_fact (directional freedom/constrained ratio)",
        # FACT rotation spec = converging blades through the remote point, reproduces
        # the catalog rcc_pivot. The productization shaped the moving-stage island
        # (catalog tall-interior-attach idiom) so it GATE-PASSES (the research probe
        # left a ~3.7 mm² grazing overlap that failed the gate). Realized-FEA:
        # gate-pass, freedom(x-tangent)/constrained(y-radial) ratio ~60, cross ~2e-4.
        "validated_metric": "freedom/constrained ratio ~60 (gate-clean, wire_edm) — "
                            "island-shaping fix; reproduces rcc_pivot (correct-by-construction)",
        "status": "validated (realized-FEA) — FACT synthesizer; reproduces a known family",
    },
    {
        "name": "fact_coupled_translate_rotate",
        "builder": build_fact_coupled_translate_rotate,
        "kind": "coupled_translation_rotation",
        "dof": 2,
        "validator": "fact_synthesis.verify_fact (directional freedom/constrained ratio)",
        # NON-CATALOG single-blade coupled 2-DOF (translate +y AND rotate about a
        # remote point): a single horizontal blade at the remote-point height is
        # reciprocal to BOTH twists (residuals 0 — algebraically correct-by-
        # construction). Realized-FEA evidence covers the TRANSLATIONAL DOF ONLY
        # (gate-pass, freedom(y)/constrained(x) ratio ~9221, cross ~8e-4); the
        # ROTATIONAL DOF is algebraically correct but NOT yet realized-measured (a
        # rim/moment angular-compliance probe is future work — Codex P2). Novel-to-
        # tool (no recombination generator emits it) but a standard screw-theory result.
        "validated_metric": "translational freedom/constrained ratio ~9221 (gate-clean, "
                            "wire_edm); rotational DOF algebraic-only (not realized-measured)",
        "status": "FACT synthesizer; non-catalog placement; translational DOF realized-"
                  "verified, rotational DOF algebraic (correct-by-construction, unmeasured)",
    },
    {
        "name": "synth_inverter",
        "builder": build_synth_inverter,
        "kind": "inversion",
        "dof": 1,
        "validator": "mechanism_synthesis.synthesize_mechanism (sign-aware realized-FEA inversion)",
        # Blade-native GROUND-STRUCTURE topology SYNTHESIS (2026-06-18, productized from
        # the controller-verified probe ground_structure_v2.py). INVENTS — not recombines —
        # the displacement inverter (push +x -> output -x) from scratch via the Sigmund MPE
        # formulation (output work-resistance spring + analytic adjoint + OC/SIMP). 8 welded
        # blades, gate-passes (wire_edm), inverts at realized continuum fidelity
        # (signed advantage +0.995, 109k-node mesh). The build path returns geometry
        # (verify=False, fast); the durable realized evidence is the signed inversion
        # solve in synthesize_mechanism + the artifact
        # docs/experiments/artifacts/2026-06-18-mechanism-synthesis.json.
        # NARROW: validated for the inverter target ONLY — ratio/guide/redirector targets
        # are captured negatives (the API fails closed). Novel-to-tool, not novel-to-field
        # (the inverter is a textbook compliant mechanism).
        "validated_metric": "signed realized inversion advantage +0.995 (gate-clean, "
                            "wire_edm, 109k nodes); INVENTED topology (Sigmund inverter, "
                            "from scratch in blade-space)",
        "status": "validated (realized-FEA) — ground-structure topology SYNTHESIS; "
                  "NARROW (inverter only; fails closed on other targets); novel-to-tool",
    },
)


def list_architectures() -> list[dict]:
    """Public, serializable view of the registry (no builder callables)."""
    return [{k: v for k, v in a.items() if k != "builder"} for a in ARCHITECTURES]


def get_builder(name: str):
    for a in ARCHITECTURES:
        if a["name"] == name:
            return a["builder"]
    raise KeyError(name)
