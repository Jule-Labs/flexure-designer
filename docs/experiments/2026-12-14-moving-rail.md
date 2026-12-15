# Can mirrored levers guide the entire output face?

Research probe, 14 December 2026. **No plate or fabrication verdict.** The active Studio design was left unchanged.

![Three beam models](artifacts/2026-12-14-moving-rail/comparison.svg)

## Question and setup

Studio selected a folded reducer for a 130 × 52 mm plate with 1 mm Y drive, input (62.66, 15.30) and output (62.44, 36.59). Replaying the coordinates reproduced all four beam candidates. The best missed only the drift limit. Its input moved 73.85 µm sideways and the output moved 7.87 µm sideways. Joining the tips of duplicate levers directly would restrain those motions. In a preliminary symmetric half model with both tips on X = 62.55 and both tips restrained in X and rotation, the elastic model estimated over 300 N total drive force. That is far outside the valid stress range and serves only as a rejection.

The probe compares mirrored lever drives and a parallel guide with the aim of translating the full output face.

## Results

The new graph has two explicit branches with compliant connections at the input and output and four horizontal guide blades. Both central pads can move and rotate. The plate depth changed from 4 to 2.5 mm, the first lever split from 3.979 to 6.45 mm and the hinges from 0.5 to 0.35 mm. The 7 mm input links are 0.16 mm thick. The unequal case increases the left link alone to 0.17 mm. These comparisons include all of those changes. The guide roots and pivot roots are independently fixed.

| Readout | Input / output | Drive N | X/Y | Z/Y | Drift | Beam stress proxy MPa |
|---|---:|---:|---:|---:|---:|---:|
| Target | 13.5–16.5 | ≤5 | ≥5 | ≥0.5 | ≤5% | ≤750 |
| Original point | 15.733 | 2.402 | 20.83 | 0.541 | 12.386% | 409 |
| Guided pair, original point | 15.308 | 4.612 | 6.72 | 0.723 | ≈0% | 622 |
| Unequal pair, original point | 15.308 | 4.665 | 6.68 | 0.719 | 0.017% | 623 |
| Unequal pair, top rail midpoint | 15.307 | 4.665 | 0.61 | 0.176 | 0.046% | 623 |

The last case adds a 130 × 6 mm rail connected at a single stem. Under drive alone it travels 65.231, 65.330 and 65.430 µm at left, middle and right. The end difference is 0.199 µm, equivalent to about 1.53 µrad of tilt. This is a sensitivity example, not a manufacturing tolerance bound. The unloaded free ends do not exercise bending under payload. The stiffness ratios use separate unit loads at the listed readout with the drive free. Both ratios fail at the rail midpoint despite excellent drift.

## What to change in the generator

Represent a fixed mounting face and a moving face, with optional subspans, an actuator interface and a payload location. Allow the faces to exchange roles. Generate a guide for the moving body and synthesize the reducer and coupling together. Compare a single guided drive with a balanced pair. Track mean displacement, worst local drift, rigid rotation and residual bow across the face. Exercise off-center loads and dimensional mismatches. Require every ground to have a continuous path to the specified base and every moving boundary to clear it throughout travel.

The probe assumes ideal clamps even for the inner guide roots. A closed lever loop can trap those roots on isolated material. There is no demonstrated load path to a bottom-only fixture. The 0.16 mm webs, root stress, out-of-plane model, clearance, tolerances and plate geometry all need independent validation. Studio currently creates a surrounding frame and ordinarily constrains mount discs in the plate solver. It cannot certify the moving-rail case.

The probe solves four unloaded beam graphs at a matched 1 mm input, samples end-of-stroke stress, and estimates linear stiffness at rest. Displacement vectors are X and Y in mm followed by rotation in radians. To try the connected-plate implementation, see the [moving-stage experiment](2026-12-14-connected-stage.md).
