# Force & travel indexer

*Checked on Flexure Designer 0.1.0 (main at 3567edc), 18 December 2026, macOS.*

This quick start takes a three-position indexer from brief to workshop ZIP. An indexer holds a pad in three positions, one step apart, with no separate spring or slide. You set how far it steps, how hard it is to push and how firmly it holds. Then you compare layouts, allow for cutting error and download the files. It takes about ten minutes.

Start the app as described in the [README](../../README.md#run-locally). New to the status words? Read [Your first part](first-part.md) and [Reading the checks](reading-the-checks.md) first.

## 1. Open the example

Open the [indexer](http://127.0.0.1:8078/builder#indexer). It is one of the studies under **Force & travel…** in Freeform. The first time, it solves an example for 3 mm sheet and shows the result.

Choose **Down**, **Centre** and **Up** under the drawing, or **Play motion**.

![The pad held one step down](../images/quickstart/indexer-down.png)

The grey frame is clamped along its two outside edges. The orange pad is the output. The thin green lines are the leaves that bend. At each of the three positions the readout says 0 N drive: the pad stays there by itself.

## 2. Step, Push and Return

Three numbers describe how an indexer feels.

| Term | In the brief | Example | Meaning |
|---|---|---|---|
| **Step** | **Step from centre** | 2 mm | Distance from the centre to the next position, one way |
| **Push** | **Push to leave centre** | 8 N | Peak force to move the pad out of the centre |
| **Return** | **Min. return effort** | 1 N | Least force needed to leave an outer position. Higher holds more firmly. |

![The brief](../images/quickstart/indexer-brief.png)

Step and Push are targets with a tolerance, here ± 0.1 mm and ± 1.2 N. Return is a minimum. The tolerances, elastic modulus and stress limit are under **Material, tolerances & cutting limits**. The example uses 200 GPa and an illustrative 600 MPa limit. Set the limit for your own stock.

**What the drive feels** shows all three on one curve.

![Force against travel, beam model and whole plate](../images/quickstart/indexer-force.png)

- **Step** is the distance between the dots. A dot marks a rest, where the force crosses zero while rising.
- **Push** is the first peak on either side of the centre.
- **Return** is the smaller peak you pass on the way back from an outer dot.

Between a peak and the next rest the force changes sign. The mechanism pulls the drive along there, so the drive must also hold back.

## 3. Read the plate check

**Check the actual outline** compares the target with two models.

![Target, beam and plate values](../images/quickstart/indexer-plate.png)

**Beam** treats the frame as rigid. **Plate** bends the whole cut shape, once upwards and once downwards. For this example the plate gives a step of 1.948 mm up and 1.992 mm down, where the beam gives 2 mm. Return drops from 2.18 N to 1.56 N. Both still meet the brief.

*Recorded simulation* means the app shipped with the plate result for this exact outline. **Recompute plate** runs it on your computer. A new design has no recording, so its button says **Run plate check**. Allow 1 to 3 minutes for each leaf width.

## 4. Compare five layouts

Choose **Compare five layouts**.

![Five layouts for the same brief](../images/quickstart/indexer-layouts.png)

The app sizes five leaf shapes for the same brief and selects the narrowest one that passes. **Return** is the lower of the two directions.

| Checks | Meaning |
|---|---|
| **Meets both** | The beam check and both plate meshes pass. |
| **Beam only** | The beam check passes. The plate check has not run yet. |
| **Check widths** | The plate passes at nominal width. The plate checks at the width limits have not run yet. |
| **Beam miss**, **Width miss** | The beam model misses a target, at nominal width or at a width limit. |
| **Plate miss** | The plate check ran and missed a target. Here Gentle bend returns at 0.81 N, below the 1 N minimum. |
| **No plate verdict** | The plate check did not find all the rests or could not finish. |
| **Unresolved** | The beam model found no usable design for this brief. |

Select **Open frame**. Its beam values match the S-curve, but the plate finds no rest above the centre, because the open rails spread. The workshop ZIP is locked for this layout.

## 5. Allow for cutting error

Leaf width changes Push and stress quickly. Select **S-curve**. Under **How sensitive is the cut?** keep ± 0.015 mm and choose **Test both limits**. The thicker leaf reaches 612.9 MPa, over the 600 MPa limit.

Choose **Compare with this error** to make that error part of the brief. The app now checks each layout at three widths. S-curve changes to **Width miss**, and **Wider leaves** is selected.

![Wider leaves meet the brief at both width limits](../images/quickstart/indexer-width.png)

It needs a larger blank, 121.66 × 97.74 mm instead of 101.54 × 85.64 mm. Use the error your cutter holds, not the example value.

## 6. Download the workshop ZIP

**Download workshop ZIP** is available when the beam check and the plate check pass for the same design. The file is named after the layout and the sheet, here `indexer-wide-3mm-review.zip`.

| File | Use |
|---|---|
| `shop-checklist.txt` | Start here. Predicted values, what to check before cutting, how to clamp and measure |
| `workshop-drawing.svg` | Annotated drawing for review |
| `nominal-mm.dxf` | Cut outline in millimetres, with no kerf compensation |
| `trace.csv` | Predicted force and energy against travel, from the beam model |
| `measurement-template.csv` | Travel positions with an empty force column for your measurements |
| `recipe.json` | The brief, dimensions and full results |

## Try your own numbers

1. Set the step, push, return effort and sheet thickness. Set your elastic modulus, stress limit and thinnest leaf under **Material, tolerances & cutting limits**.
2. Set **Leaf width error** to what your cutter holds.
3. Choose **Compare five layouts**. New designs show **Beam only**.
4. Choose **Check finalists until one passes**. It runs the plate checks from the narrowest layout up. You can stop it at any time.

If every layout misses, read the message above the table. It names the limit that failed. **Project** saves the brief and dimensions. A reopened design needs a fresh check.

## Before you cut

A pass is a prediction. This design has no physical test data yet.

- The outline is nominal. Add kerf compensation, and check that your cutter can hold leaves this thin: 0.306 mm for S-curve and 0.362 mm for Wider leaves.
- Each leaf has a small designed bow, 16.8 µm for Wider leaves. Check that the cut keeps it.
- The width check changes all leaves together. An error in one leaf is not tested.
- Fatigue, out-of-plane motion and the dynamics of the snap are not simulated.
- Cut one part. Measure both directions slowly from the centre, and compare with `trace.csv`.

The [indexer study](../experiments/2026-12-15-series-indexer.md) has the derivation and failure cases. [What a passing design means](../validation.md#follow-one-result) follows one result through the checks.
