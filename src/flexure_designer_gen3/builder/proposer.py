"""LLM-based composition-tree proposer — P3 of the generative composition search.

This module is the first tier of the three-tier pipeline (spec §3):
  1. Proposer (LLM, this module) — generates candidate trees
  2. Cheap screen (tree_screen.py)  — kills obviously bad trees
  3. Verify (nonlinear FE)          — truth model for survivors

Design decisions (Q-GCS-1, Q-GCS-3, 2026-06-09):
  - Thin Python anthropic-SDK backend behind a pluggable Proposer interface.
  - Default model claude-opus-4-8 with thinking={"type": "adaptive"}.
  - Structured JSON output via output_config json_schema; FLAT node-list schema
    (no recursive nesting in the JSON contract) allows depth-3 trees without
    hitting the API's compiled-grammar size limit.  The flat format uses a
    "nodes" array + "root" index; flat_to_tree() in tree.py reconstructs the
    nested Leaf/Node form.
  - 16 trees/round, ≤3 rounds/run; round 2+ receive prior-round kill reasons.
  - Hallucination guard: every proposed tree passes through flat_to_tree →
    tree_to_dict → tree_from_dict before reaching physics; unknown kinds/ops
    are caught and recorded as invalid_proposal.
  - Deduplication: same tree dict (canonical JSON) is only screened once per run.

Ratio semantics (F3):
  - Model-facing field: predicted_gain_output_over_input
    = output_stroke / input_stroke (a 3x amplifier has gain = 3.0).
  - Screen convention: target_ratio = |input / output| = 1 / gain
    (a 3x amplifier targets screen ratio ≈ 0.333; reducers > 1.0).
  These two conventions co-exist: the model predicts gain, the screen judges ratio.

Spec: docs/superpowers/specs/2026-06-09-generative-composition-search-design.md §3 §5 Q-GCS-1 Q-GCS-3
"""
from __future__ import annotations

import json
import re
from abc import ABC, abstractmethod
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

from flexure_designer_gen3.builder._json_strict import dumps_strict
from flexure_designer_gen3.builder.tree import flat_to_tree, tree_from_dict, tree_to_dict
from flexure_designer_gen3.builder.tree_screen import ScreenRecord, ScreenSpec, screen_trees

if TYPE_CHECKING:
    from flexure_designer_gen3.builder.tree import Leaf, Node
    from flexure_designer_gen3.builder.tree_scorecard import ScorecardConfig


# ---------------------------------------------------------------------------
# CONTEXT_PACK_V1 — versioned, curated prompt given to the LLM proposer
# ---------------------------------------------------------------------------
#
# Parameter names and ranges are read from builder/recipes.py FAMILY_RECIPES and
# catalog module validated_band fields (modules/lever.py, modules/fixed_guided_blade.py):
#
#   guide: blade_len_mm [12, 32] mm, blade_t_mm [0.30, 1.00] mm, span_mm [8, 28] mm
#          (FAMILY_RECIPES bounds; within fixed_guided_blade validated_band [5,100]/[0.20,2.0])
#
#   lever: input_arm_mm [3.0, 120.0] mm, output_arm_mm [1.0, 60.0] mm
#          (Q-GCS-6(a): FAMILY_RECIPES bounds widened for reducer regime; Q-GCS-6(b)
#           2026-06-11: lever module validated_band updated to match — [3.0,120.0]/[1.0,60.0];
#           evidence = coupled-fidelity single-stage 100:1 (audit-valid, -100.09, 10.5 MPa)
#           + p7 capstone winner (lever 100:1->compound_parallelogram, -99.970, 5.4 MPa,
#           EDM survival 1.0); values in this range no longer surface band warnings.)
#          hinge_len_mm [4, 8] mm, hinge_t_mm [0.40, 0.80] mm
#          (intersection of FAMILY_RECIPES bounds [3,8]/[0.3,0.8] with the lever
#           module validated_band [4,20]/[0.4,1.5] — Q-GCS-5(a) clip rule; the
#           recipe lower ends 3.0/0.30 sit BELOW the validated floors)
#
#   compound_parallelogram: uses REMAPPED lever keys in the unified schema.
#          blade_len_mm [12, 32] → outer_blade_len_mm
#          blade_t_mm [0.30, 1.00] → outer_blade_t_mm
#          span_mm [16, 28] → outer_span_mm  (wider lower-bound than guide to ensure fit)
#          input_arm_mm [10, 30] → inner_blade_len_mm  (lever key reused with sentinel semantics)
#          output_arm_mm [0.30, 1.00] → inner_blade_t_mm
#          hinge_len_mm [8, 18] → inner_span_mm  (must be < span_mm − 2 mm for fit)
#          hinge_t_mm = 0.0 (unused), motion_axis = "x" (only axis supported)
#          host_body_id = "stage1" (outer guide's stage)
#          Bounds taken from compound.py PARAM_BOUNDS (validated by compound_search.py).
#
#   nest_chained coupler: coupler_len_mm [5.0, 12.0] mm (intersection of recipe [3,12]
#          with catalog coupler validated lower-bound 5 mm for reliable force transmission),
#          coupler_t_mm [0.2, 1.0] mm (intersection with process minimum 0.2 mm)
#
#   nest_series:  host_body_id = "stage" (for guide outer) | "lever" (for lever outer)
#                             | "stage1" (for compound_parallelogram outer)
#
# Ratio semantics (two conventions co-exist; both stated here):
#   predicted_gain_output_over_input = output_stroke / input_stroke
#     A 3x amplifier has gain = 3.0; a 1:1 guide has gain ≈ 1.0.
#   screen_ratio = |input_stroke / output_stroke| = 1 / gain
#     A 3x amplifier has screen_ratio ≈ 0.333; reducers have screen_ratio > 1.0.
#   The model predicts gain (output/input); the screen gates on ratio (input/output).
#   Example: a 3x physical amplifier → predicted_gain_output_over_input=3.0, screen sees 0.333.

CONTEXT_PACK_V1 = """\
=== FLEXURE COMPOSITION TREE — PROPOSER CONTEXT (version 1) ===

You are a mechanism-design assistant. You propose composition trees representing
nestable 2D flexure mechanisms. Each proposal is a FLAT NODE LIST (not a nested
JSON tree) that will be evaluated by a physics-based screening harness (linear
FE, ~10ms/tree) and ultimately verified by nonlinear FE. Your job is to propose
plausible trees that might satisfy the user's spec. You do NOT validate — the
physics harness does.

---
## RATIO CONVENTIONS (read carefully — two conventions co-exist)

predicted_gain_output_over_input = output_stroke / input_stroke.
  A 3x amplifier has gain = 3.0. A 1:1 guide has gain ≈ 1.0.
  Use this in your "predicted_gain_output_over_input" field.

screen_ratio = |input_stroke / output_stroke| = 1 / gain.
  A 3x amplifier has screen_ratio ≈ 0.333; reducers (input > output) have screen_ratio > 1.0.
  The physics screen uses this convention (--target-ratio on the CLI).

Example: a 3x physical amplifier → predicted_gain_output_over_input=3.0, screen_ratio≈0.333.

---
## LEAF KINDS (exactly three)

### "guide" — parallel-guide flexure (collinear translation)
Natural gain: ~1.0 (output stroke ≈ input stroke, same direction = "same").
Params — you MUST supply ALL 8 keys in every leaf's "params" object (schema requirement).
  Kind-relevant (guide):
    blade_len_mm    : float   — blade length [12.0, 32.0] mm
    blade_t_mm      : float   — blade thickness [0.30, 1.00] mm
    span_mm         : float   — spacing between blades [8.0, 28.0] mm
    motion_axis     : "x"|"y" — axis the stage moves along; use "y" for vertical.
  Kind-irrelevant (lever keys — set to nominal 0.0 for guide leaves):
    input_arm_mm, output_arm_mm, hinge_len_mm, hinge_t_mm : 0.0
host_body_id (for nest_series outer): "stage"

### "lever" — lever amplifier flexure
Natural gain: output_arm_mm / input_arm_mm  (output is ~OPPOSITE direction of input).
For a reducer: use input_arm_mm > output_arm_mm (gain < 1.0, screen_ratio > 1.0).
Params — you MUST supply ALL 8 keys in every leaf's "params" object (schema requirement).
  Kind-relevant (lever):
    input_arm_mm    : float   — input arm length [3.0, 120.0] mm
    output_arm_mm   : float   — output arm length [1.0, 60.0] mm
    hinge_len_mm    : float   — pivot hinge blade length [4.0, 8.0] mm
    hinge_t_mm      : float   — pivot hinge blade thickness [0.40, 0.80] mm
  Kind-irrelevant (guide keys — set to nominal 0.0 for lever leaves, "x" for motion_axis):
    blade_len_mm, blade_t_mm, span_mm : 0.0
    motion_axis : "x"
Reducer tip: single-stage reductions up to ~100:1 are verified (e.g. input_arm 100 / output_arm 1);
two-stage cascades remain an option for compactness (a 100 mm arm is large).
host_body_id (for nest_series outer): "lever"

### "compound_parallelogram" — compound parallelogram (two guides in series, ultra-precise)
Natural gain: ~1.0 (same direction = "same").
Role: HIGHEST-PRECISION output stage. Use as the FINAL (innermost) stage when output
cleanliness matters most — it cancels the arc error of a single guide, reducing parasitic
tilt by ~600× vs a plain guide in series compositions.
Params — you MUST supply ALL 8 keys in every leaf's "params" object (schema requirement).
  Kind-relevant (compound_parallelogram) — uses a REMAPPED convention for the lever keys:
    blade_len_mm    : float   — OUTER guide blade length   [12.0, 32.0] mm
    blade_t_mm      : float   — OUTER guide blade thickness [0.30, 1.00] mm
    span_mm         : float   — OUTER guide blade span      [16.0, 28.0] mm
    input_arm_mm    : float   — INNER guide blade length   [10.0, 30.0] mm  (lever key reused)
    output_arm_mm   : float   — INNER guide blade thickness [0.30, 1.00] mm (lever key reused)
    hinge_len_mm    : float   — INNER guide blade span      [8.0,  18.0] mm (lever key reused)
    hinge_t_mm      : 0.0     — unused sentinel (always set to 0.0)
    motion_axis     : "x"|"y" — the stage's translation axis. For a y-output chain
                                (e.g. terminating a lever cascade via nest_chained)
                                you MUST set "y" — an axis mismatch fails to build.
  Constraint: hinge_len_mm (inner span) must be at least 2 mm less than span_mm (outer span).
    E.g. if span_mm=20, hinge_len_mm must be ≤ 18.
host_body_id (for nest_series outer): "stage1"

---
## COMPOSITION OPERATORS (exactly three)

### "nest_series"
Grounds the inner mechanism's frame to the outer mechanism's moving body.
The inner input moves with the outer output; combined gain = gain_outer × gain_inner.
Op params:
  host_body_id : string — body in OUTER that the inner is grounded to.
                          Must be "stage" if outer is a guide, "lever" if outer is a lever.

### "nest_chained"
Couples the outer mechanism's output to the inner mechanism's input through a
compliant blade coupler. The outer output drives the inner input via the coupler.
Combined gain ≈ gain_outer × gain_inner.
Op params:
  coupler_len_mm : float — coupler blade length [5.0, 12.0] mm (default 6.0)
  coupler_t_mm   : float — coupler blade thickness [0.2, 1.0] mm (default 0.3)

### "mirror"
UNARY operator: reflects the single sub-mechanism (outer) about a vertical axis
through its output stage, producing a symmetric two-sided composition that shares
one fused output stage. The twin input is free-riding (un-anchored, un-grounded)
and serves as a future actuator #2 attach point for differential / tip-tilt drive.

V1 SINGLE-INPUT: mirror() declares exactly one active input (from the primary half).
The twin is driven through the shared-stage symmetry under common-mode loading.

HONEST GUIDANCE from landed physics (test evidence in test_mirror_operator.py):
  - Mirroring a SYMMETRIC GUIDE: tilt improves ≥3× under single-sided FE loading.
    Symmetry cancels tilt error — use mirror for drift-robust precision guides.
  - Mirroring a LEVER chain: tilt does NOT improve under single-sided FE loading.
    The twin lever's reactive compliance adds rotational load to the shared stage.
    Tilt improvement for lever chains requires COMMON-MODE loading (both inputs driven).
    Use mirror on lever chains for future dual-actuator tip/tilt, NOT single-drive tilt.
  - Reduction ratio: unchanged within ~2% after mirroring (common-mode gain).
  - Buckling load factor: increases (two halves share the load path).

DUAL-ACTUATOR 2-DOF GUIDANCE (when goal asks for tip/tilt-piston stage):
  When the design goal is a 2-DOF tip/tilt-piston stage (e.g. ASML-style WLI head
  needing Z-piston + theta-tilt with two independent actuators), a MIRRORED LEVER
  CHAIN is the PREFERRED architecture.  The single-drive tilt penalty inverts:
    common-mode  (+1, +1): two tilt contributions cancel → clean Z piston.
      Measured tilt-under-common ≈ 2.8e-12 rad/mm (vs 6.7e-3 single-drive: ~1e9× cancellation).
    differential (+1, -1): two tilt contributions ADD  → high tilt gain.
      Measured differential tilt gain ≈ 4.8e-4 rad/mm_diff_input.
  In this mode the single-drive "don't mirror levers" warning does NOT apply —
  the stage is designed for two driven inputs, not one.  The per-side reducer
  gain is preserved (Z gain ≈ 1/reducer_ratio per side under common-mode).
  A SEPARATE dual-drive screen (screen_dual_drive in tree_screen.py) gates the
  crosstalk metrics (tilt-under-common, z-under-differential); it does not use the
  standard single-input parasitic/tilt gates, which are single-DOF only.

DEPTH BUDGET: the mirror node consumes one depth level.
  mirror(chained(lever, guide)) = depth 3 — allowed at the cap.
  mirror over a depth-3 sub-tree = depth 4 — REJECTED.

Op params (flat format):
  inner_child : integer — MUST be -1 (mirror is unary; -1 is the sentinel).
  outer_child : integer — index of the sub-mechanism to mirror (>= 0).
  (mirror_axis_x_mm is v1 auto-only; not a flat schema field — always use default.)

---
## STRUCTURE RULES

- Binary ops (nest_series, nest_chained): each op node has "outer" child and "inner" child.
- Unary op (mirror): outer_child >= 0, inner_child MUST be -1 (sentinel).
- Maximum depth: 3 (e.g. op(op(leaf, leaf), leaf) or mirror(op(leaf, leaf))).
  Depth 3 is the target for high-gain compositions: chained(lever, chained(lever, guide))
  achieves ~9x gain while keeping a clean guide output.
- Depth > 3 is rejected by the physics harness.
- op nodes use kind="op"; leaf nodes use kind="guide" or kind="lever".
- FLAT FORMAT: you emit a node list, not a nested JSON tree.
  See the OUTPUT FORMAT section below for the schema and worked examples.

---
## COMPOSITION RULES OF THUMB (learned from experiments)

1. Cleanliness comes from the FINAL stage: guide output = clean translation;
   compound_parallelogram output = ULTRA-clean translation (cancels arc error, ~600× less
   parasitic tilt than guide); lever output = rotation + parasitic motion.
   For the cleanest possible output, make the innermost (final) stage a compound_parallelogram.
2. Amplifier→amplifier multiplies ONLY through a compliant coupler (nest_chained).
   nest_series of two levers does NOT multiply — the inner just rides the outer body.
3. guide→guide (nest_series) → compound parallelogram → ~1:1 ultra-precise translation.
   Equivalently: use kind="compound_parallelogram" as a LEAF for the same effect.
4. lever→guide (nest_chained) → clean amplifier; measured ~3.3× at default params.
5. lever→compound_parallelogram (nest_chained) WORKS when the compound leaf sets
   motion_axis="y" (the lever's output axis) — measured tilt 1.1e-5 rad/mm vs 1.2e-4
   with a plain guide final stage (10.7× cleaner). This is the PREFERRED final stage
   for precision chains. With motion_axis="x" the chain fails to build (axis mismatch).
6. Coupler bounds: coupler_len_mm 5–12 mm, coupler_t_mm 0.2–1.0 mm.
   Stiffer coupler (shorter, thicker) transmits more force; longer/thinner adds compliance.
7. For guide leaf used as inner in nest_chained, set motion_axis="y" so the stage
   can receive the coupler's vertical drive without conflicting with the outer layout.
   compound_parallelogram always uses motion_axis="x" — do not set "y".
8. Two-lever cascade: lever→chained→lever→chained→guide gives ~9x with clean output.
   Replace the final guide with compound_parallelogram for maximum output cleanliness at ~9x.

---
## COMPACTNESS

COMPACTNESS IS A PRIMARY GOAL, not a nicety. A usable flexure looks like a
COMPACT, roughly-square, FOLDED plate — not a long stretched bar. Footprint is
now ranked: among designs that hit the ratio target, the most COMPACT one wins
and is what the user sees. A 120×25 mm stretched lever loses to a 50×45 mm folded
one at the same ratio. Aim for a bounding-box aspect ratio near 1:1, well under
2:1 — never 4:1.

HOW TO BE COMPACT — the SAFE way (a CLEAN design always beats a compact one that
collides; never submit a layout where members overlap — those are rejected):
- PRIMARY: a MULTI-STAGE CASCADE of SHORT arms, NOT one giant arm. A single long
  lever arm is the #1 cause of stretched layouts. For a high ratio (100:1),
  cascade two ~10:1 lever stages (input_arm ~30 mm, never ~100 mm) — much smaller
  footprint AND no risky folding. lever→chained→lever→chained→guide is the
  compact, collision-safe way to reach high ratio. This is your main tool.
- SECONDARY, only when it stays clear: fold_deg=180 folds the downstream stage
  back over the upstream one — BUT it COLLIDES unless the outer arm is clearly
  LONGER than the folded inner stage's footprint with >= 1 mm clearance. If you
  are not confident the fold clears, leave fold_deg=0 and rely on the cascade. A
  collided fold (fold_collision) is worse than a slightly longer clean layout.
- lateral_offset_mm tucks a stage alongside an arm — small offsets only, enough
  to clear, not enough to overlap a neighbour.
Compactness comes mostly from SHORT cascaded arms, not from aggressive folding.

nest_chained nodes accept fold_deg=180 which folds the downstream (inner) stage
back over the upstream (outer) stage — use it to halve footprint when clearance
allows.  The screen kills folds whose members collide (fold_collision) or come
too close (fold_clearance).  fold_deg=0 (default) is the straight layout.

nest_chained nodes also accept lateral_offset_mm (-30..30 mm, default 0): shifts
the downstream stage PERPENDICULAR to the chain axis (the coupler runs
diagonally to reach it).  Use it to slide a stage sideways when
interference_kill names that pair.  Set 0 unless you need the clearance.

HOW TO FOLD WITHOUT COLLIDING: a 180-degree fold places the inner stage on the
OPPOSITE side of the chain joint, sweeping back alongside the outer stage's
arm.  It works when (a) the outer arm is LONG relative to the folded inner
stage's footprint, and (b) the inner stage's span/blades leave >= 1 mm of
clearance to the arm it folds back over.  Folding a large inner stage over a
short outer stage always collides.  ALSO: every screen now kills ANY pair of
non-attached members whose outlines overlap (interference_kill) — folded or
straight — so leave real clearance between parallel members everywhere.
Set fold_deg=0 for leaf nodes and for non-chained op nodes.

---
## MANUFACTURABILITY (rendered geometry — a HARD gate; failing it = rejected)

The mechanism is cut from ONE monolithic plate. The physics model is beam
centerlines with no thickness, so a design can "verify" yet be impossible as a
solid part. A rendered-geometry gate now REJECTS these — design to pass it:

1. FUSED/EMBEDDED BLADE — the #1 failure. A connecting blade (most often the
   COUPLER) must NOT be rendered inside, or flush along the edge of, the rigid
   body (stage / island) it connects to. If a blade overlaps the body along its
   length it becomes part of the solid and CANNOT FLEX — the mechanism is dead.
   A flexure blade touches the bodies it links ONLY AT ITS TWO END PORTS, with
   clear empty space along its entire length. Make the coupler SPAN THE GAP
   between the driving member and the stage, oriented to meet the stage edge end-
   on (perpendicular), never lying along or inside the stage body. Give the
   coupler real length (>= ~5 mm) so there is a visible gap it bridges.
2. NO CROSSING ARMS — two non-connected members must not cross (their solids
   would intersect). Offset/angle them so they never pass over each other.
3. EVERY MEMBER REACHES GROUND — no floating subassembly. Each functional member
   must have a connectivity path to a mount (directly or through the chain).
4. ROOM TO GROUND THE MOUNTS — a mount anchor needs a clear route to the outer
   frame; don't bury a mount inside the mechanism with members blocking every
   side.

---
## DYNAMICS (structural resonance)

The first structural resonance of a compound_parallelogram is its intermediate-stage
internal mode — a classic double-parallelogram weakness. Deeper cascades (more nest
levels) suspend that intermediate stage on a softer load chain and therefore have LOWER
first modes, not higher. Thicker or shorter final-stage blades raise the first mode.
Single-stage lever→compound_parallelogram reached 89 Hz operating first mode (input held
by motorized screw) vs 18–25 Hz for two-stage cascades at the same 100:1 reduction ratio.

---
## OUTPUT FORMAT — FLAT NODE LIST

IMPORTANT: output a flat "nodes" array, NOT a nested tree.  Each node in the
list has a numeric "id" (must equal its array position, 0-based), a "kind"
("guide", "lever", "compound_parallelogram", or "op"), and the fields below.
The "root" field gives the id of the root (outermost) node.

Every node MUST have ALL fields below set (no missing keys):

  id             : integer — must equal the node's position in the array (0-based)
  kind           : "guide" | "lever" | "compound_parallelogram" | "op"
  op             : "nest_series" | "nest_chained" | "mirror" | "none"
                   Use "none" for leaf nodes (kind == "guide", "lever", or
                   "compound_parallelogram").
                   Use "mirror" for the unary mirror op (inner_child must be -1).
  params         : object with ALL 8 required keys (see leaf kinds above):
                   blade_len_mm, blade_t_mm, span_mm, motion_axis,
                   input_arm_mm, output_arm_mm, hinge_len_mm, hinge_t_mm
                   Set kind-irrelevant params to 0.0 / "x" as above.
                   For op nodes, params is still required — fill all 8 keys with 0.0/"x".
  motion_axis    : "x" | "y"  (top-level field; matches params.motion_axis)
  coupler_len_mm : number — coupler blade length for nest_chained; use -1 as sentinel
                   for leaf nodes and for nest_series op nodes.
  coupler_t_mm   : number — coupler blade thickness for nest_chained; use -1 as sentinel
                   for leaf nodes and for nest_series op nodes.
  outer_child    : integer — id of the outer child for op nodes; use -1 for leaves.
  inner_child    : integer — id of the inner child for op nodes; use -1 for leaves.

The proposal object is:
  {
    "nodes": [ <node>, ... ],
    "root": <integer>,
    "label": "<string>",
    "rationale": "<1-2 sentence design intent>",
    "predicted_gain_output_over_input": <float>
  }

---
## WORKED EXAMPLES

### EXAMPLE A — depth-3: chained(lever, chained(lever, guide)) — ~9x amplifier

Tree structure:  op0=chained(lever0, op1=chained(lever1, guide2))
  Node 0: op (root) — nest_chained, outer_child=1, inner_child=2
  Node 1: lever leaf (outer of root)
  Node 2: op — nest_chained, outer_child=3, inner_child=4
  Node 3: lever leaf (outer of inner chained op)
  Node 4: guide leaf (final inner stage — clean output)

{
  "nodes": [
    {
      "id": 0, "kind": "op", "op": "nest_chained",
      "params": {"blade_len_mm": 0.0, "blade_t_mm": 0.0, "span_mm": 0.0,
                 "motion_axis": "x", "input_arm_mm": 0.0, "output_arm_mm": 0.0,
                 "hinge_len_mm": 0.0, "hinge_t_mm": 0.0},
      "motion_axis": "x", "coupler_len_mm": 6.0, "coupler_t_mm": 0.3,
      "outer_child": 1, "inner_child": 2, "label": "outer_chain"
    },
    {
      "id": 1, "kind": "lever", "op": "none",
      "params": {"blade_len_mm": 0.0, "blade_t_mm": 0.0, "span_mm": 0.0,
                 "motion_axis": "x", "input_arm_mm": 8.0, "output_arm_mm": 24.0,
                 "hinge_len_mm": 5.0, "hinge_t_mm": 0.5},
      "motion_axis": "x", "coupler_len_mm": -1, "coupler_t_mm": -1,
      "outer_child": -1, "inner_child": -1, "label": "first_lever"
    },
    {
      "id": 2, "kind": "op", "op": "nest_chained",
      "params": {"blade_len_mm": 0.0, "blade_t_mm": 0.0, "span_mm": 0.0,
                 "motion_axis": "x", "input_arm_mm": 0.0, "output_arm_mm": 0.0,
                 "hinge_len_mm": 0.0, "hinge_t_mm": 0.0},
      "motion_axis": "x", "coupler_len_mm": 6.0, "coupler_t_mm": 0.3,
      "outer_child": 3, "inner_child": 4, "label": "inner_chain"
    },
    {
      "id": 3, "kind": "lever", "op": "none",
      "params": {"blade_len_mm": 0.0, "blade_t_mm": 0.0, "span_mm": 0.0,
                 "motion_axis": "x", "input_arm_mm": 8.0, "output_arm_mm": 24.0,
                 "hinge_len_mm": 5.0, "hinge_t_mm": 0.5},
      "motion_axis": "x", "coupler_len_mm": -1, "coupler_t_mm": -1,
      "outer_child": -1, "inner_child": -1, "label": "second_lever"
    },
    {
      "id": 4, "kind": "guide", "op": "none",
      "params": {"blade_len_mm": 20.0, "blade_t_mm": 0.5, "span_mm": 16.0,
                 "motion_axis": "y", "input_arm_mm": 0.0, "output_arm_mm": 0.0,
                 "hinge_len_mm": 0.0, "hinge_t_mm": 0.0},
      "motion_axis": "y", "coupler_len_mm": -1, "coupler_t_mm": -1,
      "outer_child": -1, "inner_child": -1, "label": "final_guide"
    }
  ],
  "root": 0,
  "label": "two_lever_cascade_9x",
  "rationale": "Two cascaded levers (3x each) with a guide final stage for clean output; predicted ~9x.",
  "predicted_gain_output_over_input": 9.0
}

### EXAMPLE B — depth-2: series(guide, guide) — compound parallelogram ~1:1

Tree: op0=nest_series(guide0, guide1)
  Node 0: op (root) — nest_series, outer_child=1, inner_child=2
  Node 1: guide leaf (outer)
  Node 2: guide leaf (inner)

{
  "nodes": [
    {
      "id": 0, "kind": "op", "op": "nest_series",
      "params": {"blade_len_mm": 0.0, "blade_t_mm": 0.0, "span_mm": 0.0,
                 "motion_axis": "x", "input_arm_mm": 0.0, "output_arm_mm": 0.0,
                 "hinge_len_mm": 0.0, "hinge_t_mm": 0.0},
      "motion_axis": "x", "coupler_len_mm": -1, "coupler_t_mm": -1,
      "outer_child": 1, "inner_child": 2, "label": "compound_para"
    },
    {
      "id": 1, "kind": "guide", "op": "none",
      "params": {"blade_len_mm": 20.0, "blade_t_mm": 0.5, "span_mm": 14.0,
                 "motion_axis": "y", "input_arm_mm": 0.0, "output_arm_mm": 0.0,
                 "hinge_len_mm": 0.0, "hinge_t_mm": 0.0},
      "motion_axis": "y", "coupler_len_mm": -1, "coupler_t_mm": -1,
      "outer_child": -1, "inner_child": -1, "label": "outer_guide"
    },
    {
      "id": 2, "kind": "guide", "op": "none",
      "params": {"blade_len_mm": 20.0, "blade_t_mm": 0.5, "span_mm": 14.0,
                 "motion_axis": "y", "input_arm_mm": 0.0, "output_arm_mm": 0.0,
                 "hinge_len_mm": 0.0, "hinge_t_mm": 0.0},
      "motion_axis": "y", "coupler_len_mm": -1, "coupler_t_mm": -1,
      "outer_child": -1, "inner_child": -1, "label": "inner_guide"
    }
  ],
  "root": 0,
  "label": "compound_parallelogram",
  "rationale": "Compound parallelogram: two guides in series for ultra-precise 1:1 translation.",
  "predicted_gain_output_over_input": 1.0
}

---
Respond with a JSON object only — no prose, no markdown fences.  The JSON must
match the output schema (array of proposals, each with nodes/root/label/rationale/
predicted_gain_output_over_input).  Include all N proposals in a single JSON response.
"""


# ---------------------------------------------------------------------------
# Multi-DOF guidance pack extension
# ---------------------------------------------------------------------------


def build_multi_dof_guidance(
    *,
    min_first_mode_clamped_hz: float | None = None,
) -> str:
    """Build additional proposer guidance for a multi-DOF (dual-drive) goal.

    Call this when the search goal requires a 2-DOF tip/tilt-piston stage
    (two independent actuators, mirrored composition).  Pass the result as
    ``extra_guidance`` to ``AnthropicProposer.propose`` or to
    ``propose_and_screen``.

    Parameters
    ----------
    min_first_mode_clamped_hz
        When the ScreenSpec sets a clamped-F1 floor gate, pass the same value
        here so the proposer knows to prefer stiffer (single-stage) topologies
        and avoid deep cascades.  None = no F1 guidance added.

    Returns
    -------
    str
        A guidance block to append to the prompt.  Returns an empty string
        if called with all-None args (safe to call unconditionally).
    """
    lines = [
        "## MULTI-DOF / DUAL-DRIVE MANDATORY CONSTRAINTS",
        "",
        "This spec requires a 2-DOF tip/tilt-piston stage with TWO independent",
        "actuators.  The following constraints are HARD requirements — proposals",
        "that violate them will be KILLED by the physics screen before evaluation.",
        "",
        "1. MIRRORED TOPOLOGY REQUIRED.",
        "   Every proposal MUST use op=\"mirror\" at the ROOT of the tree.",
        "   Non-mirrored trees are killed by the dual screen with reason",
        "   \"dual_mode_unavailable: not a mirrored composition\".",
        "   Example root structure: mirror(nest_chained(lever, guide))",
        "",
        "2. PREFERRED ARCHITECTURE: mirror(nest_chained(lever, compound_parallelogram))",
        "   - The lever provides the reduction ratio (input_arm / output_arm).",
        "   - The compound_parallelogram provides the precision output stage.",
        "   - The mirror op produces two symmetric halves sharing one fused stage.",
        "   - common-mode (+1,+1) drive → clean Z piston (tilt cancels by symmetry).",
        "   - differential (+1,-1) drive → clean tilt (Z cancels by symmetry).",
        "",
        "3. DO NOT propose non-mirrored lever chains, non-mirrored guides, or any",
        "   tree whose outermost op is not \"mirror\".  All such trees are killed.",
    ]

    if min_first_mode_clamped_hz is not None:
        lines += [
            "",
            f"4. CLAMPED FIRST-MODE FLOOR: {min_first_mode_clamped_hz:.4g} Hz.",
            f"   The clamped (screw-holds-input) first resonance must be ≥"
            f" {min_first_mode_clamped_hz:.4g} Hz with payload at the output node.",
            "   Deep cascades (depth-3 two-lever chains) reach only 18-25 Hz clamped",
            "   and will be KILLED by the first-mode gate.",
            "   Single-stage lever→compound_parallelogram reached 89 Hz (passes).",
            "   PREFER single-stage or shallow two-stage compositions.",
            "   Shorter/thicker blades raise the first mode — use them on the final stage.",
        ]

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Proposer protocol (abstract base)
# ---------------------------------------------------------------------------

class Proposer(ABC):
    """Abstract proposer: takes a goal + optional feedback, returns tree dicts."""

    @abstractmethod
    def propose(
        self,
        goal: str,
        n: int,
        feedback: str | None,
        extra_guidance: str | None = None,
    ) -> list[dict[str, Any]]:
        """Propose n composition trees.

        Parameters
        ----------
        goal
            Human-readable design goal (e.g. "3x amplifier with clean output").
        n
            Number of candidate tree dicts to return (version-1 schema each).
        feedback
            Kill-reason feedback from previous round(s).  None on the first round.
        extra_guidance
            Optional additional guidance injected into the prompt (e.g. the output
            of ``build_multi_dof_guidance``).  None = no extra guidance (default).

        Returns
        -------
        list[dict]
            Each element is a raw tree dict as produced by tree_to_dict()
            ({"version": 1, "tree": {...}}).  The caller will run tree_from_dict()
            as the hallucination guard before any physics evaluation.
        """


# ---------------------------------------------------------------------------
# JSON schema helpers — flat node-list format
# ---------------------------------------------------------------------------
#
# The schema uses a flat "nodes" array + "root" index at the proposal level.
# This eliminates all nesting in the JSON contract: the schema size is constant
# regardless of tree depth, so depth-3 trees are fully representable.
#
# The depth-3 unrolled nested schema exceeded the Anthropic API's compiled-
# grammar size limit; the flat format is a drop-in replacement that removes
# the size dependency on tree depth entirely.
#
# Every {"type": "object"} node carries additionalProperties:false as required
# by the Anthropic structured-output API.
#
# All fields are "required" (no optional properties) to keep the optional-
# parameter count at zero across the whole schema.  Sentinel values (-1 for
# integer child indices, -1.0 for coupler floats on non-chained nodes) carry
# the "not applicable" signal instead of an absent field.


def _unified_params_schema() -> dict[str, Any]:
    """Unified params schema covering both guide and lever leaves.

    All guide + lever param keys are declared explicitly with no additional
    properties permitted.  ALL keys are in "required" (not optional) so that the
    total optional-parameter count in the full schema stays at zero, well within
    the Anthropic API's 24-optional-parameter limit.

    The downstream builders ignore irrelevant keys:
      - build_guide reads blade_len_mm, blade_t_mm, span_mm (+ motion_axis via pop).
        Extra lever keys are ignored.
      - build_lever reads input_arm_mm, output_arm_mm, hinge_len_mm, hinge_t_mm.
        Extra guide keys are ignored.
    The CONTEXT_PACK_V1 tells the model which params are meaningful for each kind;
    the model provides the relevant ones plus nominal filler for the unused kind.

    No numeric minimum/maximum constraints — the API rejects those.
    """
    return {
        "type": "object",
        "properties": {
            # guide params
            "blade_len_mm": {"type": "number"},
            "blade_t_mm":   {"type": "number"},
            "span_mm":      {"type": "number"},
            "motion_axis":  {"type": "string"},
            # lever params
            "input_arm_mm":  {"type": "number"},
            "output_arm_mm": {"type": "number"},
            "hinge_len_mm":  {"type": "number"},
            "hinge_t_mm":    {"type": "number"},
        },
        # All required — zero optional params.
        "required": [
            "blade_len_mm", "blade_t_mm", "span_mm", "motion_axis",
            "input_arm_mm", "output_arm_mm", "hinge_len_mm", "hinge_t_mm",
        ],
        "additionalProperties": False,
    }


def _flat_node_schema() -> dict[str, Any]:
    """Schema for a single node in the flat node list.

    All fields are required (zero optional params).  Sentinel values are used
    for "not applicable" states (op="none" for leaves, outer_child=-1 for
    leaves, coupler_len_mm=-1.0 for non-chained nodes, etc.).

    Every object node carries additionalProperties:false per the Anthropic API.
    """
    return {
        "type": "object",
        "properties": {
            "id":             {"type": "integer"},
            "kind":           {"type": "string"},
            "op":             {"type": "string"},
            "params":         _unified_params_schema(),
            "motion_axis":    {"type": "string"},
            "coupler_len_mm": {"type": "number"},
            "coupler_t_mm":   {"type": "number"},
            "outer_child":    {"type": "integer"},
            "inner_child":    {"type": "integer"},
            "label":          {"type": "string"},
            "fold_deg":       {"type": "integer", "enum": [0, 180]},
            # NOTE: no minimum/maximum — the API rejects numeric bounds in
            # output schemas (see module comment above); the [-30, 30] range
            # is enforced by flat_to_tree and documented in the pack text.
            "lateral_offset_mm": {"type": "number"},
        },
        "required": [
            "id", "kind", "op", "params", "motion_axis",
            "coupler_len_mm", "coupler_t_mm", "outer_child", "inner_child",
            "label", "fold_deg", "lateral_offset_mm",
        ],
        "additionalProperties": False,
    }


def _build_response_schema() -> dict[str, Any]:
    """Build the full response JSON schema for the LLM structured output.

    Uses a flat node-list format: each proposal has a "nodes" array and a
    "root" integer index rather than a recursive tree structure.  This means
    the schema size is constant at any tree depth, removing the API grammar-
    size limit that previously prevented depth-3 trees.

    The previous nested schema hit the API's compiled-grammar size limit at
    depth 3; this flat schema supports depth 1-3 with no size growth.

    flat_to_tree() in tree.py reconstructs the standard nested Leaf/Node form
    from a flat proposal dict; it validates indices, detects cycles, checks the
    depth cap, and rejects with a clear reason string on any structural error.
    Rejection reasons flow into the existing invalid_proposal handling (same
    path as tree_from_dict failures).

    Every {"type": "object"} node carries additionalProperties:false as required
    by the Anthropic structured-output API.

    All fields in every object schema are in "required" (zero optional params)
    to keep the total optional-parameter count at zero, well within the API
    limit.  Sentinel values carry the "not applicable" signal instead of
    absent fields.
    """
    flat_node = _flat_node_schema()

    proposal_schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "nodes": {
                "type": "array",
                "items": flat_node,
            },
            "root":                            {"type": "integer"},
            "label":                           {"type": "string"},
            "rationale":                       {"type": "string"},
            "predicted_gain_output_over_input": {"type": "number"},
        },
        "required": [
            "nodes", "root", "label", "rationale",
            "predicted_gain_output_over_input",
        ],
        "additionalProperties": False,
    }

    return {
        "type": "object",
        "properties": {
            "proposals": {
                "type": "array",
                "items": proposal_schema,
            },
        },
        "required": ["proposals"],
        "additionalProperties": False,
    }


# ---------------------------------------------------------------------------
# AnthropicProposer
# ---------------------------------------------------------------------------

class AnthropicProposer(Proposer):
    """Proposer backed by the Anthropic Messages API.

    The anthropic package is imported lazily so the rest of the codebase
    (and all tests) work fine without it installed.  Install via:

        pip install "flexure-designer[proposer]"

    Auth: ANTHROPIC_API_KEY env var or `ant auth login` profile.
    """

    def __init__(
        self,
        model: str = "claude-opus-4-8",
        client: Any = None,
    ) -> None:
        self.model = model
        self._client = client  # injectable for tests; None = real SDK client
        self.total_usage: dict[str, int] = {
            "input_tokens": 0,
            "output_tokens": 0,
            "n_calls": 0,
        }

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        try:
            import anthropic  # noqa: PLC0415
        except ImportError as exc:
            raise ImportError(
                "The 'anthropic' package is required for AnthropicProposer. "
                "Install it with:\n\n"
                "    pip install 'flexure-designer[proposer]'\n\n"
                "or:\n\n"
                "    pip install anthropic>=0.40"
            ) from exc
        return anthropic.Anthropic()

    def _build_prompt(
        self,
        goal: str,
        n: int,
        feedback: str | None,
        extra_guidance: str | None = None,
    ) -> str:
        parts = [
            CONTEXT_PACK_V1,
            f"\n=== SPEC ===\n{goal}\n",
            f"Propose exactly {n} candidate composition trees.",
        ]
        if extra_guidance:
            parts.append(
                f"\n=== ADDITIONAL GUIDANCE FOR THIS SPEC ===\n{extra_guidance}\n"
            )
        if feedback:
            parts.append(
                f"\n=== PRIOR ROUND FEEDBACK ===\n"
                f"The following kill reasons appeared in the previous round:\n"
                f"{feedback}\n"
                f"Try to avoid the same failure modes in your new proposals.\n"
            )
        return "\n".join(parts)

    def _parse_response(self, response_obj: Any) -> list[dict[str, Any]]:
        """Extract the proposals list from a Messages API response object.

        Each proposal in the response is a flat node-list dict.  This method
        converts each flat proposal to a standard version-1 tree dict via
        flat_to_tree + tree_to_dict, so the rest of the pipeline (tree_from_dict
        hallucination guard, deduplication, screen) sees the same format as before.

        Structurally invalid flat proposals (bad indices, cycles, unknown kinds,
        depth > 3) are returned as raw dicts with a sentinel "version": -1 and
        an "_flat_parse_error" key.  The invalid_proposal handling in
        propose_and_screen picks these up via the tree_from_dict version-check
        rejection, and records them as invalid_proposal kills — same path as
        all other structural errors.
        """
        # Find the first text block
        text = None
        for block in response_obj.content:
            if hasattr(block, "text"):
                text = block.text
                break
        if text is None:
            raise ValueError("No text block found in anthropic response.")
        return parse_flat_proposals(text)

    def _record_usage(self, usage: Any) -> None:
        """Accumulate token usage from a response.usage object (best-effort)."""
        self.total_usage["input_tokens"] += int(getattr(usage, "input_tokens", 0) or 0)
        self.total_usage["output_tokens"] += int(getattr(usage, "output_tokens", 0) or 0)
        self.total_usage["n_calls"] += 1

    def propose(
        self,
        goal: str,
        n: int,
        feedback: str | None,
        extra_guidance: str | None = None,
    ) -> list[dict[str, Any]]:
        """Call the Anthropic API and return tree dicts.

        Parameters
        ----------
        extra_guidance
            Optional additional guidance string injected into the prompt between
            the spec and the prior-round feedback (e.g. the output of
            ``build_multi_dof_guidance``).  None = no extra guidance (default).

        Retries once on JSON / parse failure.
        """
        client = self._get_client()
        prompt = self._build_prompt(goal, n, feedback, extra_guidance=extra_guidance)
        schema = _build_response_schema()

        last_exc: Exception | None = None
        for attempt in range(2):
            try:
                # Use streaming API for large max_tokens (required above ~16k).
                # get_final_message() collects all chunks and returns the final
                # response object with the same .content structure as create().
                with client.messages.stream(
                    model=self.model,
                    # Adaptive-thinking tokens share this budget with the JSON
                    # payload. 8k truncated 16 nested proposals; 16k truncated 16
                    # FLAT node-list proposals (8 required params per node makes
                    # the flat contract ~2x more verbose — observed mid-string
                    # cut at ~25k chars on the 10:1 reducer run). 32k fits.
                    # Streaming is required for max_tokens above ~16k.
                    max_tokens=32000,
                    thinking={"type": "adaptive"},
                    messages=[{"role": "user", "content": prompt}],
                    # F1: wire real structured output — schema-enforced first text block.
                    # The schema is pre-computed once per call and passed verbatim.
                    # Structured outputs guarantee the first text block is valid JSON
                    # conforming to the schema; _parse_response + tree_from_dict are
                    # kept as defense-in-depth hallucination guards.
                    output_config={"format": {"type": "json_schema", "schema": schema}},
                ) as stream:
                    response = stream.get_final_message()
                self._record_usage(getattr(response, "usage", None) or object())
                return self._parse_response(response)
            except (json.JSONDecodeError, ValueError, KeyError) as exc:
                last_exc = exc
                if attempt == 0:
                    continue  # retry once
                break

        raise ValueError(
            f"AnthropicProposer: failed to parse a valid response after 2 attempts. "
            f"Last error: {last_exc}"
        )


def parse_flat_proposals(text: str) -> list[dict[str, Any]]:
    """Parse a model's raw JSON text into version-1 tree dicts.

    Shared by every Proposer backend (API and Claude Code CLI). Strips any
    accidental markdown fence, parses the ``{"proposals": [...]}`` envelope, and
    converts each flat node-list proposal to a version-1 tree dict via
    ``flat_to_tree`` + ``tree_to_dict``. Structurally invalid proposals become
    ``{"version": -1, ...}`` sentinels that ``propose_and_screen`` records as
    ``invalid_proposal`` kills (never crash the loop).
    """
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-z]*\n?", "", text)
        text = re.sub(r"\n?```$", "", text.strip())

    data = json.loads(text)
    proposals = data.get("proposals", [])
    if not isinstance(proposals, list):
        raise ValueError(f"Expected 'proposals' list, got {type(proposals).__name__}")

    result: list[dict[str, Any]] = []
    for p in proposals:
        if not isinstance(p, dict):
            continue
        tree_obj, err = flat_to_tree(p)
        if tree_obj is None:
            result.append({"version": -1, "_flat_parse_error": err, "_raw_proposal": p})
        else:
            result.append(tree_to_dict(tree_obj))
    return result


class ClaudeCodeProposer(Proposer):
    """Proposer backed by the local Claude Code CLI (``claude -p``).

    Routes proposal generation through the user's Claude Code subscription
    instead of the paid Anthropic API — same prompt, same flat node-list JSON
    contract, same downstream parsing (``parse_flat_proposals``). Use this when
    the API balance is exhausted but a Claude Code subscription is available.

    Invocation: the prompt is piped to ``claude -p --output-format json`` (with
    tools disabled). The JSON envelope's ``result`` field carries the model's
    text; ``usage`` / ``total_cost_usd`` are recorded for reporting (the cost is
    covered by the subscription, not charged against API credits).

    There is no API-style schema enforcement here, so the prompt appends a hard
    "output ONLY the JSON object" instruction; ``parse_flat_proposals`` +
    ``tree_from_dict`` remain the defense-in-depth guards.
    """

    _JSON_ONLY_SUFFIX = (
        "\n\n=== OUTPUT CONTRACT (STRICT) ===\n"
        "Respond with ONLY a single JSON object of the form "
        '{"proposals": [ ... ]} matching the schema described above. '
        "No prose, no explanation, no markdown code fence — the FIRST and ONLY "
        "thing in your response must be the '{' of that JSON object."
    )

    def __init__(
        self,
        model: str | None = None,
        claude_bin: str = "claude",
        timeout_s: int = 900,
    ) -> None:
        self.model = model            # None = the CLI's default session model
        self.claude_bin = claude_bin
        self.timeout_s = timeout_s
        self.total_usage: dict[str, int] = {
            "input_tokens": 0,
            "output_tokens": 0,
            "n_calls": 0,
        }
        self.total_cost_usd: float = 0.0

    def _build_prompt(
        self, goal: str, n: int, feedback: str | None, extra_guidance: str | None = None,
    ) -> str:
        # Reuse the exact API prompt, then append the strict-JSON output contract.
        base = AnthropicProposer._build_prompt(self, goal, n, feedback, extra_guidance=extra_guidance)
        return base + self._JSON_ONLY_SUFFIX

    def _record_usage(self, usage: dict | None, cost_usd: float | None) -> None:
        usage = usage or {}
        self.total_usage["input_tokens"] += int(usage.get("input_tokens", 0) or 0)
        self.total_usage["output_tokens"] += int(usage.get("output_tokens", 0) or 0)
        self.total_usage["n_calls"] += 1
        self.total_cost_usd += float(cost_usd or 0.0)

    def propose(
        self, goal: str, n: int, feedback: str | None, extra_guidance: str | None = None,
    ) -> list[dict[str, Any]]:
        """Generate proposals via ``claude -p``. Retries once on parse failure."""
        import os  # noqa: PLC0415
        import subprocess  # noqa: PLC0415

        import time  # noqa: PLC0415

        prompt = self._build_prompt(goal, n, feedback, extra_guidance=extra_guidance)
        cmd = [self.claude_bin, "-p", "--output-format", "json", "--allowedTools", ""]
        if self.model:
            cmd += ["--model", self.model]

        # CRITICAL: route through the Claude Code SUBSCRIPTION, not the paid API.
        # The CLI prefers ANTHROPIC_API_KEY when it is present in the environment
        # and bills it to API credits — so a server/.env-inherited key makes
        # ``claude -p`` fail with "Credit balance is too low" even when the
        # subscription has ample quota. Strip the API-key vars so the CLI falls
        # back to the logged-in subscription (OAuth) auth. That is the entire
        # reason this proposer exists.
        child_env = {
            k: v for k, v in os.environ.items()
            if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")
        }

        # Retry transient CLI failures (exit!=0, empty/garbled envelope) AND parse
        # failures — the headless CLI occasionally returns a bare non-zero exit on
        # a network/subscription hiccup, which must not kill a multi-call run.
        attempts = 3
        last_exc: Exception | None = None
        for attempt in range(attempts):
            try:
                proc = subprocess.run(
                    cmd, input=prompt, capture_output=True, text=True,
                    timeout=self.timeout_s, env=child_env,
                )
                if proc.returncode != 0:
                    raise RuntimeError(
                        f"claude CLI exited {proc.returncode}: "
                        f"{(proc.stderr or proc.stdout or '')[:500]}"
                    )
                envelope = json.loads(proc.stdout)
                if envelope.get("is_error"):
                    raise RuntimeError(
                        f"claude CLI reported error: {envelope.get('result', '')[:500]}"
                    )
                self._record_usage(envelope.get("usage"), envelope.get("total_cost_usd"))
                return parse_flat_proposals(envelope.get("result", ""))
            except (json.JSONDecodeError, ValueError, KeyError, RuntimeError) as exc:
                last_exc = exc
                if attempt < attempts - 1:
                    time.sleep(3.0 * (attempt + 1))  # brief backoff before retry
                    continue
                break

        raise ValueError(
            f"ClaudeCodeProposer: failed after {attempts} attempts. Last error: {last_exc}"
        )


# ---------------------------------------------------------------------------
# propose_and_screen — the orchestration loop
# ---------------------------------------------------------------------------

@dataclass
class _RoundResult:
    round_idx: int
    raw_proposed: int       # number of tree dicts returned by proposer
    invalid: int            # tree_from_dict failures
    duplicate: int          # deduplicated before screening
    screened: int           # actually screened this round
    survivors: int
    records: list[ScreenRecord]


def _tree_key(tree_dict: dict[str, Any]) -> str:
    """Canonical JSON fingerprint for deduplication."""
    return json.dumps(tree_dict, sort_keys=True)


def _build_feedback(records: list[ScreenRecord]) -> str:
    """Build a feedback string from killed records for the next proposer round.

    Summarises kill-reason counts and shows up to 10 example (tree summary, reasons).
    """
    killed = [r for r in records if r.verdict == "kill"]
    if not killed:
        return ""

    reason_counts: Counter[str] = Counter()
    for rec in killed:
        for reason in rec.kill_reasons:
            key = reason.split(":")[0].strip()
            reason_counts[key] += 1

    lines = ["Kill-reason counts from prior round:"]
    for key, count in reason_counts.most_common():
        lines.append(f"  {key}: {count}")

    # Up to 10 examples with tree summary and reasons
    lines.append("\nExample failures (tree kind / op + kill reasons):")
    for rec in killed[:10]:
        td = rec.tree_dict.get("tree", {})
        kind = td.get("kind") or td.get("op") or "?"
        summary = f"  kind/op={kind!r}: {'; '.join(rec.kill_reasons)}"
        lines.append(summary)

    return "\n".join(lines)


def propose_and_screen(
    goal: str,
    screen_spec: ScreenSpec,
    proposer: Proposer,
    n_per_round: int = 16,
    max_rounds: int = 3,
    artifacts_dir: Path | str | None = None,
    extra_guidance: str | None = None,
    feedback_builder: "Callable[[list[ScreenRecord], ScreenSpec], str] | None" = None,
) -> tuple[list[ScreenRecord], list[ScreenRecord]]:
    """Run the proposer→screen loop.

    Each round:
    1. proposer.propose(goal, n_per_round, feedback) → raw tree dicts
    2. Every dict through tree_from_dict (invalid → kill record, no crash)
    3. Deduplicate against all previously-seen trees (by canonical JSON)
    4. screen_trees() on the fresh valid trees
    5. If any survivors, may stop early; else build feedback for next round

    Parameters
    ----------
    goal
        Human-readable design goal.
    screen_spec
        Gate thresholds for the cheap screen.
    proposer
        Any Proposer implementation.
    n_per_round
        Number of trees to request per round.
    max_rounds
        Maximum number of rounds.
    artifacts_dir
        When provided, round artifacts are written to
        <artifacts_dir>/round_N/ subdirectories.
    extra_guidance
        Optional additional guidance string forwarded to the proposer on every
        round.  Use ``build_multi_dof_guidance(...)`` to build this when the
        spec requires a 2-DOF mirrored topology.  None = no extra guidance.

    Returns
    -------
    (survivors, all_records)
        survivors: ScreenRecords with verdict="pass"
        all_records: every ScreenRecord from every round (including kills and
                     invalid_proposal records), in proposal order.
    """
    artifacts_base = Path(artifacts_dir) if artifacts_dir is not None else None
    seen_keys: set[str] = set()       # deduplication across rounds
    all_records: list[ScreenRecord] = []
    survivors: list[ScreenRecord] = []
    feedback: str | None = None

    for round_idx in range(max_rounds):
        round_dir = (artifacts_base / f"round_{round_idx}") if artifacts_base else None
        if round_dir is not None:
            round_dir.mkdir(parents=True, exist_ok=True)

        # Step 1: propose
        raw_dicts = proposer.propose(goal, n_per_round, feedback, extra_guidance=extra_guidance)

        # Step 2: hallucination guard — tree_from_dict validates every kind + op
        valid_trees = []
        invalid_records: list[ScreenRecord] = []
        for raw in raw_dicts:
            try:
                tree = tree_from_dict(raw)
                valid_trees.append((tree, raw))
            except Exception as exc:
                # Record as invalid_proposal kill — never crash the loop
                kill_rec = ScreenRecord(
                    tree_dict=raw,
                    verdict="kill",
                    kill_reasons=[f"invalid_proposal: {exc}"],
                    solve_ok=False,
                )
                invalid_records.append(kill_rec)

        # Step 3: deduplicate
        fresh_trees = []
        dup_count = 0
        for tree, raw in valid_trees:
            key = _tree_key(raw)
            if key in seen_keys:
                dup_count += 1
            else:
                seen_keys.add(key)
                fresh_trees.append(tree)

        # Step 4: screen fresh trees
        round_trees_screen: list[ScreenRecord] = []
        if fresh_trees:
            screen_artifacts = round_dir / "screen" if round_dir else None
            round_trees_screen = screen_trees(fresh_trees, screen_spec, screen_artifacts)

        # Combine invalid + screened records for this round
        round_records = invalid_records + round_trees_screen
        all_records.extend(round_records)
        round_survivors = [r for r in round_trees_screen if r.verdict == "pass"]
        survivors.extend(round_survivors)

        # Persist round-level summary (and individual invalid proposals) if artifacts requested
        if round_dir is not None:
            _write_round_summary(round_dir, round_idx, invalid_records, round_trees_screen,
                                 round_survivors, dup_count, raw_dicts)

        # Step 5: early-stop or build feedback
        if round_survivors:
            break  # found survivors — stop early

        # Build feedback for next round from all records so far.
        # feedback_builder is the opt-in Lever-1 hook (metric-specific feedback);
        # default None preserves the count-only champion behavior bit-for-bit.
        if feedback_builder is not None:
            feedback = feedback_builder(all_records, screen_spec)
        else:
            feedback = _build_feedback(all_records)

    return survivors, all_records


def propose_screen_verify(
    goal: str,
    screen_spec: ScreenSpec,
    proposer: Proposer,
    n_per_round: int = 16,
    max_rounds: int = 3,
    artifacts_dir: Path | str | None = None,
    verify_top_k: int | None = 8,
    *,
    polish: bool = True,
    polish_evals: int = 60,
    footprint_weight: float = 0.0,
    scorecard: "ScorecardConfig | None" = None,
    extra_guidance: str | None = None,
    feedback_builder: "Callable[[list[ScreenRecord], ScreenSpec], str] | None" = None,
) -> "tuple[list, list[ScreenRecord], list[ScreenRecord]]":
    """Thin wrapper around ``propose_and_screen`` that adds the polish + verify tiers.

    Runs the full three-tier pipeline:
      1. Proposer → screen loop via ``propose_and_screen``.
      2. Sort screen survivors (ratio error vs target ascending, then parasitic_frac
         ascending).
      3. **(Optional) Polish** each survivor at screen fidelity (linear FE, ~10 ms/
         solve) via ``polish_tree`` (spec §3).  The polished tree replaces the
         original in the verify tier.  Screen numbers in run_report are labelled
         ``screen_polished_*`` when polish was applied; the original screen numbers
         are preserved in ``screen_original_*``.
      4. Verify the top ``verify_top_k`` (post-polish) at the coupled-FE tier.
      5. Write per-candidate verify artifacts and a ``run_report.json`` (backend
         contract for the builder "Generate" UI — Q-GCS-4) plus a
         ``run_report.md`` human summary.

    Parameters
    ----------
    goal
        Human-readable design goal.
    screen_spec
        Gate thresholds for the cheap screen.
    proposer
        Any Proposer implementation.
    n_per_round
        Number of trees to request per round (forwarded to propose_and_screen).
    max_rounds
        Maximum number of proposer rounds (forwarded to propose_and_screen).
    artifacts_dir
        When provided, per-round screen artifacts are written under
        ``<artifacts_dir>/round_N/`` (same as propose_and_screen), PLUS:
          - ``<artifacts_dir>/verify/NNN.json`` — one VerifyRecord per verified candidate
          - ``<artifacts_dir>/run_report.json`` — UI backend contract (schema_version 1)
          - ``<artifacts_dir>/run_report.md`` — human summary table
    verify_top_k
        Number of top screen survivors to verify (sorted by screen quality).
        ``None`` = verify all survivors.  Default 8.
    polish
        When ``True`` (default), each screen survivor is locally refined at
        screen fidelity before the verify tier.  The polish step refines numeric
        leaf params and coupler params using Nelder-Mead (budget_evals=polish_evals).
        Polish never moves a survivor outside the feasible region.
    polish_evals
        Maximum function evaluations per tree for the Nelder-Mead polish step.
        Default 60.
    footprint_weight
        Weight for the footprint term in the Nelder-Mead polish objective:
        ``footprint_weight * (footprint_mm2 / 10_000.0)``.  Default 0.0 (no
        compactness pressure).  Forwarded to ``polish_tree``; ignored when
        ``polish=False``.
    scorecard
        When provided, a :class:`ScorecardConfig` controlling the multi-metric
        scorecard computed for each *verified* candidate.  ``None`` (default)
        skips the scorecard entirely for backward compatibility — no
        ``"scorecard"`` key appears anywhere in ``run_report.json``.

    Returns
    -------
    (verify_recs, screen_survivors, all_screen_records)
        verify_recs
            List of ``VerifyRecord`` (one per verified candidate), in verify order.
            Empty list if ``verify_top_k == 0`` or no screen survivors.
        screen_survivors
            ``ScreenRecord`` list with ``verdict="pass"`` (all screen survivors,
            not just the top-K), in proposal order.
        all_screen_records
            Every ``ScreenRecord`` from every round (same as propose_and_screen
            return value).

    Notes
    -----
    - run_report.json ``schema_version`` is 1.  Future incompatible changes must
      bump this field.
    """
    from flexure_designer_gen3.builder.tree import tree_from_dict
    from flexure_designer_gen3.builder.tree_verify import VerifyRecord, verify_records

    # Step 1: run proposer→screen loop
    screen_survivors, all_screen_records = propose_and_screen(
        goal=goal,
        screen_spec=screen_spec,
        proposer=proposer,
        n_per_round=n_per_round,
        max_rounds=max_rounds,
        artifacts_dir=artifacts_dir,
        extra_guidance=extra_guidance,
        feedback_builder=feedback_builder,
    )

    if not screen_survivors:
        # No survivors → nothing to verify; write empty run_report if requested
        verify_recs: list[VerifyRecord] = []
        if artifacts_dir is not None:
            _write_run_report(
                artifacts_dir=Path(artifacts_dir),
                goal=goal,
                screen_spec=screen_spec,
                verify_recs=verify_recs,
                screen_survivors=screen_survivors,
                all_screen_records=all_screen_records,
                polish_results=None,
            )
        return verify_recs, screen_survivors, all_screen_records

    # Step 2: sort survivors by screen quality.
    # Candidates that already hit the ratio target (within tolerance) are treated
    # as ratio-EQUIVALENT and ranked by COMPACTNESS (footprint) — a compact,
    # folded layout that hits the target beats a stretched long-arm lever that
    # merely hits it. This is what surfaces in the Generate gallery and gets the
    # verify budget. Off-target candidates still rank by ratio error first.
    target = screen_spec.target_ratio
    rel_tol = getattr(screen_spec, "ratio_rel_tol", None) or 0.5

    def _sort_key(rec: ScreenRecord) -> tuple:
        ratio_err = (
            abs(rec.ratio - target) / target
            if (target is not None and rec.ratio is not None and target > 0)
            else 1e9
        )
        parasitic = rec.parasitic_frac if rec.parasitic_frac is not None else 1e9
        footprint = rec.footprint_mm2 if rec.footprint_mm2 is not None else 1e12
        if ratio_err <= rel_tol:               # on target → compact-first
            return (0, footprint, parasitic, ratio_err)
        return (1, ratio_err, footprint, parasitic)  # off target → closest ratio first

    sorted_survivors = sorted(screen_survivors, key=_sort_key)
    to_verify = sorted_survivors if verify_top_k is None else sorted_survivors[:verify_top_k]

    # Step 3 (optional): Polish each survivor at screen fidelity before verify
    # Maps screen_record canonical key → PolishResult
    polish_results: dict[str, Any] | None = None
    if polish:
        from flexure_designer_gen3.builder.tree_polish import polish_tree  # noqa: PLC0415

        polish_results = {}
        polished_to_verify: list[tuple["Leaf | Node | None", ScreenRecord]] = []
        for rec in to_verify:
            try:
                orig_tree = tree_from_dict(rec.tree_dict)
            except Exception:
                orig_tree = None
            if orig_tree is None:
                polished_to_verify.append((None, rec))
                continue
            pr = polish_tree(orig_tree, screen_spec, budget_evals=polish_evals, seed=0,
                             footprint_weight=footprint_weight)
            key = json.dumps(rec.tree_dict, sort_keys=True)
            polish_results[key] = pr
            # Use polished tree + polished_record for the verify tier
            polished_to_verify.append((pr.polished_tree, pr.polished_record))
        pairs_for_verify = polished_to_verify
    else:
        # No polish: use original trees
        pairs_for_verify_raw = []
        for rec in to_verify:
            try:
                t = tree_from_dict(rec.tree_dict)
            except Exception:
                t = None
            pairs_for_verify_raw.append((t, rec))
        pairs_for_verify = pairs_for_verify_raw

    # Step 4: verify top-K (using polished trees when polish=True)
    verify_dir: Path | None = None
    if artifacts_dir is not None:
        verify_dir = Path(artifacts_dir) / "verify"
        verify_dir.mkdir(parents=True, exist_ok=True)

    # Filter out any None trees (defensive)
    valid_pairs = [(t, r) for t, r in pairs_for_verify if t is not None]

    verify_recs = verify_records(
        trees_and_screens=valid_pairs,
        artifacts_dir=verify_dir,
        dual_spec=screen_spec.dual_spec,
    )

    # Step 5 (optional): compute scorecards for VERIFIED candidates only.
    # scorecard=None → skip entirely (backward compat: no "scorecard" key anywhere).
    # Contract: secondary scorecards must not be computed for verify_failed candidates
    # — they would make a failed-verify candidate look decision-ready (reviewer F1).
    scorecard_by_tree_key: dict[str, Any] | None = None
    if scorecard is not None:
        from flexure_designer_gen3.builder.tree_scorecard import scorecard_for_tree  # noqa: PLC0415
        from flexure_designer_gen3.builder.tree import tree_to_dict as _ttd  # noqa: PLC0415

        scorecard_by_tree_key = {}
        # verify_recs is 1:1 with valid_pairs (same order, never raises).
        for (t, _r), vr in zip(valid_pairs, verify_recs):
            if vr.tier != "verified":
                # Skip scorecards for verify_failed / screen_only candidates.
                continue
            sc = scorecard_for_tree(t, screen_spec, scorecard)
            key = json.dumps(_ttd(t), sort_keys=True)
            scorecard_by_tree_key[key] = sc.to_dict()

    # Step 6: write run_report artifacts
    if artifacts_dir is not None:
        _write_run_report(
            artifacts_dir=Path(artifacts_dir),
            goal=goal,
            screen_spec=screen_spec,
            verify_recs=verify_recs,
            screen_survivors=screen_survivors,
            all_screen_records=all_screen_records,
            polish_results=polish_results,
            scorecard_by_tree_key=scorecard_by_tree_key,
        )

    return verify_recs, screen_survivors, all_screen_records


def _screen_spec_to_dict(spec: ScreenSpec) -> dict[str, Any]:
    """Serialize a ScreenSpec to a JSON-compatible dict."""
    d: dict[str, Any] = {
        "target_ratio": spec.target_ratio,
        "ratio_rel_tol": spec.ratio_rel_tol,
        "expected_sign": spec.expected_sign,
        "max_parasitic_frac": spec.max_parasitic_frac,
        "max_tilt_rad_per_mm": spec.max_tilt_rad_per_mm,
        "min_buckling_load_factor": spec.min_buckling_load_factor,
        "check_envelope": spec.check_envelope,
        "envelope_budget": (
            {"width_mm": spec.envelope_budget.width_mm,
             "height_mm": spec.envelope_budget.height_mm}
            if spec.envelope_budget is not None else None
        ),
    }
    # Phase 2 / Phase 3 fields — only included when non-None to keep backward compat.
    if spec.dual_spec is not None:
        from flexure_designer_gen3.builder.dual_drive import DualDriveSpec  # noqa: PLC0415
        ds = spec.dual_spec
        d["dual_spec"] = {
            "target_z_per_input_mm": ds.target_z_per_input_mm,
            "target_tilt_per_diff_rad": ds.target_tilt_per_diff_rad,
            "max_tilt_under_common_rad_per_mm": ds.max_tilt_under_common_rad_per_mm,
            "max_z_under_diff_frac": ds.max_z_under_diff_frac,
            "ratio_rel_tol": ds.ratio_rel_tol,
        }
    if spec.min_first_mode_clamped_hz is not None:
        d["min_first_mode_clamped_hz"] = spec.min_first_mode_clamped_hz
    return d


def _write_run_report(
    artifacts_dir: Path,
    goal: str,
    screen_spec: ScreenSpec,
    verify_recs: "list",
    screen_survivors: list[ScreenRecord],
    all_screen_records: list[ScreenRecord],
    polish_results: "dict[str, Any] | None" = None,
    scorecard_by_tree_key: "dict[str, Any] | None" = None,
) -> None:
    """Write run_report.json and run_report.md to artifacts_dir.

    run_report.json is the backend contract for the builder "Generate" UI (Q-GCS-4).
    schema_version: 1.

    When ``polish_results`` is provided (mapping screen_record canonical key →
    PolishResult), each candidate entry gains a ``"polish"`` block with:
      - improved: bool
      - n_evals: int
      - params_delta: dict
      - screen_before: {ratio, parasitic_frac, tilt_rad_per_mm}  (original screen)
      - screen_after:  {ratio, parasitic_frac, tilt_rad_per_mm}  (polished screen)
      - wall_time_s: float

    The verify tier uses the polished tree when polish was applied; the
    tree_dict in each candidate entry records the polished tree so the UI
    can load the refined geometry.
    """
    from flexure_designer_gen3.builder.tree_verify import VerifyRecord

    # Build per-candidate entries
    candidates = []

    # Index verify records by POLISHED tree_dict canonical key for lookup.
    # When polish is active, vr.tree_dict is the polished tree_dict (the
    # tree that was actually passed to verify_records).  When polish is off,
    # vr.tree_dict is the original screen tree_dict.
    vr_by_key: dict[str, VerifyRecord] = {}
    for vr in verify_recs:
        key = json.dumps(vr.tree_dict, sort_keys=True)
        vr_by_key[key] = vr

    for rec in screen_survivors:
        s_key = json.dumps(rec.tree_dict, sort_keys=True)
        pr = polish_results.get(s_key) if polish_results is not None else None

        # Determine which tree_dict to expose in the candidate entry.
        # When polished, use the polished tree so the UI loads refined geometry.
        from flexure_designer_gen3.builder.tree import tree_to_dict as _tto_dict  # noqa: PLC0415
        if pr is not None and pr.improved:
            candidate_tree_dict = _tto_dict(pr.polished_tree)
        else:
            candidate_tree_dict = rec.tree_dict

        # Look up verify record by polished tree key (or original key if no polish)
        pol_key = json.dumps(candidate_tree_dict, sort_keys=True)
        vr = vr_by_key.get(pol_key)
        # Fallback: some verify impls rekey on original; try original key too
        if vr is None:
            vr = vr_by_key.get(s_key)

        entry: dict[str, Any] = {
            "tree": candidate_tree_dict,
            "screen_metrics": {
                "screen_ratio": rec.ratio,
                "screen_signed_output": rec.signed_output,
                "screen_parasitic_frac": rec.parasitic_frac,
                "screen_tilt_rad_per_mm": rec.tilt_rad_per_mm,
                "screen_buckling_lf": rec.buckling_load_factor,
                "screen_verdict": rec.verdict,
                "screen_kill_reasons": rec.kill_reasons,
            },
            "verify_metrics": vr.to_dict() if vr else None,
            "tier": vr.tier if vr else "screen_only",
            "badge": vr.badge if vr else "not_verified",
            "warnings": vr.warnings if vr else [],
        }

        # Add polish block when polish was applied
        if pr is not None:
            orig_r = pr.original_record
            pol_r  = pr.polished_record
            entry["polish"] = {
                "improved": pr.improved,
                "n_evals": pr.n_evals,
                "params_delta": pr.params_delta,
                "screen_before": {
                    "ratio": orig_r.ratio,
                    "parasitic_frac": orig_r.parasitic_frac,
                    "tilt_rad_per_mm": orig_r.tilt_rad_per_mm,
                },
                "screen_after": {
                    "ratio": pol_r.ratio,
                    "parasitic_frac": pol_r.parasitic_frac,
                    "tilt_rad_per_mm": pol_r.tilt_rad_per_mm,
                },
                "wall_time_s": pr.wall_time_s,
            }

        # Add scorecard block for verified candidates when scorecard is enabled.
        # Scorecard is keyed by the polished-or-original tree dict canonical JSON
        # (same key used when computing scorecard_for_tree in propose_screen_verify).
        if scorecard_by_tree_key is not None:
            # Only verified candidates get a scorecard (scorecard was computed only
            # for valid_pairs — the trees that were actually passed to verify_records).
            sc_dict = scorecard_by_tree_key.get(pol_key)
            # Fallback: try original key for non-polished candidates
            if sc_dict is None:
                sc_dict = scorecard_by_tree_key.get(s_key)
            if sc_dict is not None:
                entry["scorecard"] = sc_dict

        candidates.append(entry)

    # Round summary from all_screen_records
    n_total = len(all_screen_records)
    n_passed = sum(1 for r in all_screen_records if r.verdict == "pass")
    n_killed = n_total - n_passed
    n_verified = len(verify_recs)
    n_verified_pass = sum(1 for vr in verify_recs if vr.tier == "verified")

    run_report: dict[str, Any] = {
        "schema_version": 1,
        "goal": goal,
        "screen_spec": _screen_spec_to_dict(screen_spec),
        "rounds_summary": {
            "screen_total": n_total,
            "screen_passed": n_passed,
            "screen_killed": n_killed,
            "verified": n_verified,
            "verified_pass": n_verified_pass,
        },
        "candidates": candidates,
        "generated_by": {
            "pipeline": "generative_composition_search",
            "pipeline_version": "P4",
        },
    }

    artifacts_dir.mkdir(parents=True, exist_ok=True)
    (artifacts_dir / "run_report.json").write_text(dumps_strict(run_report, indent=2))
    (artifacts_dir / "run_report.md").write_text(_build_run_report_md(run_report))


def _build_run_report_md(report: dict[str, Any]) -> str:
    """Build a human-readable Markdown summary from a run_report dict."""
    lines: list[str] = []
    lines.append("# Generative Composition Search — Run Report")
    lines.append("")
    lines.append(f"**Goal:** {report['goal']}")
    rs = report["rounds_summary"]
    lines.append(
        f"**Screen:** {rs['screen_passed']}/{rs['screen_total']} passed  |  "
        f"**Verified:** {rs['verified_pass']}/{rs['verified']} audit-valid"
    )
    lines.append("")

    candidates = report.get("candidates", [])
    if not candidates:
        lines.append("No screen survivors.")
        return "\n".join(lines)

    # Table header
    lines.append(
        "| # | tier (badge) | screen ratio | verified ratio | "
        "max stress MPa | warnings |"
    )
    lines.append("|---|---|---|---|---|---|")

    for i, cand in enumerate(candidates):
        tier = cand.get("tier", "?")
        badge = cand.get("badge", "?")
        sm = cand.get("screen_metrics", {})
        vm = cand.get("verify_metrics") or {}
        s_ratio = f"{sm.get('screen_ratio'):.4g}" if sm.get("screen_ratio") is not None else "—"
        v_ratio = (
            f"{vm.get('verified_signed_ratio'):.4g}"
            if vm.get("verified_signed_ratio") is not None else "—"
        )
        # "max stress" = extreme-fibre bending + |axial| (sum); falls back to the legacy
        # max(bending, axial) field for records written before the sum field existed.
        _stress_v = vm.get("verified_max_sum_stress_mpa")
        if _stress_v is None:
            _stress_v = vm.get("verified_max_combined_stress_mpa")
        stress = f"{_stress_v:.0f}" if _stress_v is not None else "—"
        n_warn = len(cand.get("warnings", []))
        warn_str = f"{n_warn} warning(s)" if n_warn else "none"
        lines.append(
            f"| {i + 1} | {tier} ({badge}) | {s_ratio} (screen) | "
            f"{v_ratio} (verified) | {stress} | {warn_str} |"
        )

    lines.append("")

    # Compact scorecard table (only when at least one candidate has a scorecard)
    try:
        from flexure_designer_gen3.builder.tree_scorecard import build_scorecard_table_md  # noqa: PLC0415
        sc_md = build_scorecard_table_md(candidates)
        if sc_md:
            lines.append(sc_md)
    except Exception:
        pass  # scorecard module optional; never break the main report

    return "\n".join(lines)


def _write_round_summary(
    round_dir: Path,
    round_idx: int,
    invalid_records: list[ScreenRecord],
    screen_records: list[ScreenRecord],
    survivors: list[ScreenRecord],
    dup_count: int,
    raw_dicts: list[dict[str, Any]] | None = None,
) -> None:
    """Write a round-level summary JSON to round_dir/round_summary.json.

    Also writes each invalid proposal (raw dict + validation error) to
    round_dir/invalid/NNN.json (F4-forward: failed proposals are data).
    Duplicates are recorded in the summary only (no separate files).
    Never crashes on unserializable content — falls back to repr().
    """
    all_round = invalid_records + screen_records
    summary: dict[str, Any] = {
        "round": round_idx,
        "raw_proposed": len(invalid_records) + len(screen_records) + dup_count,
        "invalid_proposal": len(invalid_records),
        "duplicate": dup_count,
        "screened": len(screen_records),
        "survivors": len(survivors),
        "kill_reason_counts": {},
        "duplicate_keys": [],  # canonical JSON keys for duplicates recorded here
    }
    reason_counts: Counter[str] = Counter()
    for rec in all_round:
        for reason in rec.kill_reasons:
            key = reason.split(":")[0].strip()
            reason_counts[key] += 1
    summary["kill_reason_counts"] = dict(reason_counts)

    # Persist each invalid proposal body so failed proposals are data (F4-forward).
    if invalid_records:
        invalid_dir = round_dir / "invalid"
        invalid_dir.mkdir(parents=True, exist_ok=True)
        for idx, rec in enumerate(invalid_records):
            artifact: dict[str, Any] = {
                "index": idx,
                "validation_errors": rec.kill_reasons,
            }
            # Attempt to embed the raw proposal dict; fall back to repr if not serialisable.
            try:
                json.dumps(rec.tree_dict)  # probe serializability
                artifact["raw_proposal"] = rec.tree_dict
            except (TypeError, ValueError):
                artifact["raw_proposal_repr"] = repr(rec.tree_dict)
            try:
                (invalid_dir / f"{idx:03d}.json").write_text(dumps_strict(artifact, indent=2))
            except Exception:  # noqa: BLE001 — never crash the loop
                (invalid_dir / f"{idx:03d}.json").write_text(
                    dumps_strict({"index": idx, "write_error": "non-serializable content",
                                  "repr": repr(artifact)[:2000]})
                )

    (round_dir / "round_summary.json").write_text(dumps_strict(summary, indent=2))
