# Guided pairs driving pivoted levers

14 December 2026 · Investigation

## Hypothesis

A pivoted transmission can vary gain independently of the stack inclination. Keeping the separate guided seats and supporting their blades directly from the base may improve the earlier braced prototype. Compare using the same two stacks, plate envelope, motion and limits as the guided pair experiment. Require nonlinear beam and refined plate agreement on passing the requested limits.

## Setup and method

Use the [guided pair settings](2026-12-14-guided-pair.md) on 130 × 60 × 4 mm spring steel. The lower edge is fixed. Two 30 × 6 mm stacks have 20 µm free stroke each, 40,000 N/mm stiffness and 20 N assumed balanced preload. The upper rail moves as the output. The example limits include 10% ratio tolerance, 100 N incremental force per stack, 2 µm transverse motion at the seat centers, 1 µm gap variation, 1 µm bow and 25 µm/N loaded spread. Gain uses mean axial extension under load. Keep the existing beam and plate limits for both examples.

The [2× comparison](http://127.0.0.1:8078/stage?example=pairedCrank) fixes the angle at 67° from output travel. Compare straight links to the rail against pivoted levers, both with guided seats. The [3× experiment](http://127.0.0.1:8078/stage?example=crankAmplifier) restricts the transmission to pivoted levers and lets the search pick stack inclination. Choose **Generate designs** and **Run plate cross-check** on the leading result. Both use seed 87 and four generations. Compare shortlisted designs after the nonlinear beam solve. Count a result as provisional if its plate meshes disagree or any available plate limit fails.

The moving seat slides on two parallel blades attached to a post rising from the base. Its axial link drives the lever tangent to a circle about the pivot. A blade at the other end connects to the full moving rail. Each pivot returns load through a gusset to the outer wall. Green highlights the levers and gold highlights the seats. Search can insert or remove both levers together while retaining stack inclination, seat guide thickness, link thickness and rail guide row count. The pockets and spans change to fit. The search adjusts output arm length using the measured ratio, then adjusts input radius when the mirror limits arm length. This is a bounded set of symmetric layouts.

## Results

At 67° the search evaluated 95 patterns across four architectures including 23 structural trials. Both shortlisted cranks passed the beam checks. Both straight designs missed the ratio, with the closer one reaching about 2.26×. The leading crank used an 8 mm input radius, 16.871 mm output arm, 0.25 mm pivot, 7 × 0.25 mm seat guides and a 4 × 0.22 mm axial link. Its nonlinear beam estimate was 39.78 µm. For the unequal case below, rerun `stage_check.isolated_check` on this same pattern with `mismatch_pct=5`.

The 3× search evaluated 127 patterns and returned three beam matches. The leader used 60°, a 6.209 mm input radius, 20.474 mm output arm, 0.35 mm pivot, 7 × 0.2 mm seat guides, 3 × 0.2 mm axial links and two rows of 37 × 0.795 mm rail guides. The following values come from the refined linear plate model.

| Case | Mean travel (µm) | Gain | Larger force change (N) | Drift (%) | Bow (µm) | Spread (µm/N) | Max transverse motion (µm) | Max gap variation (µm) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 67°, 2× | 40.55 | 2.035 | 2.94 | 0.214 | 0.787 | 22.68 | 0.087 | 0.320 |
| 67°, B stroke reduced by 5% | 39.54 | 2.035 | 3.38 | 2.236 | 0.770 | 22.68 | 0.086 | 0.342 |
| 60°, 3× | 60.72 | 3.052 | 4.24 | 0.163 | 0.934 | 23.22 | 0.017 | 0.289 |

The first 3× comparison at four and seven elements per web failed the mesh test. The leading design's face motion changed by 0.00236 µm, above the 0.001 µm tolerance. For cranks only, a failed comparison now triggers a third solve at ten elements per web. The final two levels must pass the same criteria. The initial comparison is retained in the plate result. The leading design passed narrowly at 0.000946 µm change. All three shortlisted 3× designs had inconclusive initial comparisons. Only the leader was verified on the third mesh here.

## Analysis and limitations

Lever geometry gives a useful adjustment when packaging fixes the inclination. When the angle is free, the previous 62.1° straight guided design at 2× has higher cross stiffness and lower loaded spread. At 3× the crank has little margin to the example bow and spread limits. Reducing one stack stroke breaks symmetry and increases drift and tilt even when both seats remain within limits.

The beam and plate estimates differ on small residuals such as transverse seat motion (0.006 vs 0.087 µm for the nominal 2× case). Mesh agreement checks numerical sensitivity within the linear model. Preload stress, contact, side forces, fatigue, buckling, assembly, cut access and a physical prototype remain unverified. These are exploratory designs.

Reproduce geometry and search checks with `tests/flexure_designer_gen3/builder/test_stage_crank*.py`. The refinement regression is in `test_stage_pair_fea.py`. With Studio running, `scripts/ui_smoke/stage_crank_smoke.py` exercises the comparison, plate check, save and reload, mobile width and 3× preset.
