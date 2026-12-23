# What a passing design means

A pass means that a specific model met the requested limits for the cases it evaluated. The project is a research preview. Treat a drawing as a starting point for engineering and manufacturing review.

## Follow one result

Open the [three-position indexer](http://127.0.0.1:8078/builder#indexer). Choose **Compare five layouts**, then **Open frame**. In the beam model the rails are rigid. In the plate model the rails spread and the upper rest disappears from the sampled path. Compare the S-curve, where a tie closes the frame.

Now choose **±15 µm example**. Each row below is a separate geometrically nonlinear plate calculation at the finer mesh resolution. The target is a 2 ± 0.1 mm step, 8 ± 1.2 N peak push, and at least 1 N return effort. Each direction starts at the unloaded centre.

| Uniform finished leaf width | Step up / down, mm | Push up / down, N | Return up / down, N |
|---|---|---|---|
| 0.347 mm | 1.985 / 2.009 | 6.99 / 7.26 | 1.55 / 1.80 |
| 0.362 mm | 1.957 / 1.987 | 7.64 / 7.97 | 1.46 / 1.79 |
| 0.377 mm | 1.925 / 1.962 | 8.27 / 8.70 | 1.30 / 1.72 |

These are predictions. The study also checks a coarser plate mesh at all three widths. The designed leaf bow is only about 17 µm. A common width bias cannot represent a change of curvature, a machining defect or an error confined to one leaf. See [derivation, failure cases and reproduction](experiments/2026-12-15-series-indexer.md).

## Use the right model

| Question | What the tool checks | What to verify separately |
|---|---|---|
| How far does a torsion hinge turn? | [Two collinear bars under a pure couple](experiments/2026-12-20-torsion-bar.md) | Warping restraint, bending loads and attachment stress |
| Will a guide or lever reach its target? | [Point placement](experiments/2026-12-14-interface-design.md), beam response and supported plate comparisons | Load case, fixture compliance and full-stroke clearance |
| Does a moving face stay level? | [Stage comparisons](experiments/2026-12-14-stage-decisions.md) including motion at different points on the rail | Three-dimensional stiffness, actuator seats and preload |
| Will it latch or snap? | [Stable equilibria](experiments/2026-12-14-bistable-equilibria.md) and [force curves](experiments/2026-12-14-force-design.md) under stated constraints | Snap dynamics, capture, friction and material behaviour |
| How much will a flat spring tilt? | [Radial legs with a rigid hub](experiments/2026-12-21-radial-spring.md) under a normal load | Root compliance, plate deformation and large travel |
| Does a device show hysteresis? | [Cycle and measurement analysis](experiments/2026-12-14-switching-cycles.md) | Real loading and unloading data from the same fixture |
| Can it be cut? | Nominal contours and workflow-specific feature and gap checks | Kerf compensation, tool access, corner radii, actual stock properties, fatigue and process planning |

The beam model treats a blade as narrow. A deep blade is a little stiffer, because its depth keeps it from curving across its width. See [blade depth from 1 to 20 mm](experiments/2026-12-17-blade-depth.md) for the size of that difference.

For a flat sheet that folds about a hinge, the [symmetric LET joint study](experiments/let-joint.md) estimates small-angle rotation under a pure moment.

## Reproduce the checks

Run `uv run python scripts/benchmark_indexer.py wide` from the checkout. Add `--bias -0.015` or `--bias 0.015` for the two width endpoints. Recalculation can take several minutes. Only use `--save` when deliberately replacing a reference trace. Recheck both the expected passes and the open-frame failure after solver changes.

The [element tests](../tests/flexure_designer_gen3/builder/test_plane_motion.py) check the plate formulation. The [modal tests](../tests/flexure_designer_gen3/test_modal.py) compare beam frequencies and masses with independent calculations. For example, a 30 mm leaf divided into eight segments has a 26.25 mm flexible length when its last segment is treated as a rigid attachment. The corresponding ideal guided mode is about 753 Hz. The model omits the physical mass of that rigid attachment, which matters for an unloaded device.

The [force-curve tests](../tests/flexure_designer_gen3/builder/test_force_curve.py) compare the Freeform force trace with two separate solves of the same beam model. On the parallel guide the force at stroke agrees with the coupled audit's load-stepped result within 0.1 %. On the plywood switch the peak force and the second zero-force crossing agree with `verify_bistable`. A further test records a known limit: a coarse step follows a different branch, and the half-step check does not catch it. These checks compare solvers with each other. No measured force curve is available yet.

The [second-state tests](../tests/flexure_designer_gen3/builder/test_bistable_second_state.py) compare the stability that `verify_bistable` reports with the curvature of the strain energy, which the test computes from the element deformations without the solver's tangent. On the plywood switch both are positive (stable). On the toggle with a free apex both are negative (unstable). This is numerical evidence for the in-plane beam model only.

For a physical comparison, retain the input design and predicted trace, document the as-built dimensions and fixture, and import measurements using the exported CSV template. Record departures from the model even when the design meets the target.

## Curved blades

The [circular blade study](experiments/2026-12-20-circular-arc.md) checks small-displacement compliance against a continuous arc under a transverse tip load.
