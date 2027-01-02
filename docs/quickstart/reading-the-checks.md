# Reading the checks

*Checked on Flexure Designer 0.1.0 (main at 8ea41e6), 18 December 2026, macOS.*

Every result in the app comes from a model. This page says which model made a number, what the status words mean, and how far to trust a pass before you cut. It uses the part from [Your first part](first-part.md) and the Freeform **Parallel guide (1:1 stage)** example.

## Two models

| | Beam model | Plate check |
|---|---|---|
| What it solves | Each blade as an ideal beam, islands as rigid bodies | The actual cut outline, meshed into small triangles and solved as a flat plate |
| Speed | Fast enough to try about a hundred designs in a few seconds | Seconds to a minute for one design |
| Where it runs | Every search and every live preview | **Run verification** in Point design, **Run plate FEA** and the plate checks in Freeform and Moving stage |
| Labels | **Beam estimate**, beam ratio, *preliminary estimates* | **Simulation**, plate ratio, **Linear plate ratio** |

The plate check meshes the outline with [Gmsh](https://gmsh.info) on your computer, in the locally installed app. Point design solves it at two mesh sizes.

The beam model is good at ranking candidates. It can miss what happens where a blade meets an island, and it treats a blade as narrow. The plate check sees the real corners and the real width, but it is a small-displacement, in-plane solve. Neither model knows your fixture, your cutter or your stock.

## Point design

The **Verification** card has one heading and one row per limit.

![Beam estimate that missed the stress limit](../images/quickstart/first-part-outside-limits.png)

| Heading | Meaning |
|---|---|
| **Beam estimate** | Every limit met in the beam model. The plate has not been checked yet. |
| **Outside target limits** · *preliminary estimates* | A beam result missed a limit. The red cross shows which one. |
| **Outside target limits** · *simulation checks* | The plate check ran, and a result missed a limit. |
| **Simulation passed** | Plate and beam checks both met the brief. Export is enabled. |
| *Previous results are outdated* | A field changed after the check. Check again. |

![Simulation passed, with the plate ratio first](../images/quickstart/first-part-verified.png)

After a pass, compare **Linear plate ratio** at the top with **Ratio at stroke** under **Additional model checks**. The first is the plate check. The second is the nonlinear beam model at full stroke. Read the bullet notes as well. They report results that are not limits, such as a soft Z direction or a flag from another model test.

Export works only for the exact design that passed, in the same server session. Restart the app or reopen a brief, and you run verification again.

## Removed plate material in Studio and Evolve

In the simulation details, an **interior slug** is material cut free inside
the plate. For example, the default [Evolve](evolve.md) Compound #0 guide
leaves one such cutout. The plate model removes it without cutting into
the moving guide. Plan how to handle the loose piece during cutting.

A request to review disconnected material means the checks could not
establish that distinction. Inspect the cut outline and geometry checks
before fabrication. These notes leave the mechanical verdict unchanged.

## Freeform builder

Freeform shows one status word in the **Validation** card. Choose **Validate** to fill it.

![VERIFIED, with the beam and plate ratios side by side](../images/quickstart/checks-freeform-verified.png)

| Word | Colour | Meaning |
|---|---|---|
| **UNCHECKED** | grey | Nothing has been validated yet. |
| **PLACEMENT ONLY** | amber | Not every anchor is connected. Connect them and validate again. |
| **VERIFIED** | green | The coupled finite-element solve converged and the stress and direction checks passed. |
| **PRECISION** | blue | Only the linear solve passed. This is expected for nanometre-scale strokes, such as a precision reducer's output, where the coupled solve cannot converge. It is never shown in green. |
| **INVALID** | red | The coupled solve failed or a stress was over the limit, and no linear result rescues it. The note says why. |

**PRECISION · params outside validated bands** means the linear solve of the whole mechanism passed, but one or more building blocks use dimensions outside the range they were validated for on their own. The app lists them as caveats. Treat each one as a question to check, not as a fail.

The status word is the mechanical result. The **MANUFACTURING** row in the same card is separate: it compares the drawn widths with the limits of the selected process, so a design can be VERIFIED and **✕ below the limits** at once. Only **✓ manufacturing-ready** means that both passed. See [Set your process limits](../guide.md#set-your-process-limits).

**Run plate FEA** in the same card solves the cut geometry and puts the plate ratio next to the beam ratio. If they differ by more than 10 %, the card says *do not trust the beam ratio*. If you edit the design afterwards, the result turns **STALE**. Run it again.

Below the ratios, a check mark means a row met its limit. **no budget set** means you gave no limit, so the value is shown but not judged. **direction unchecked** means the design does not declare which way the output should move, so the app reports the direction it found without checking it. The buckling and first-mode rows carry their own notes on which model they use. The first mode is in-plane only.

## Force & travel studies

The [indexer](http://127.0.0.1:8078/builder#indexer) in Force & travel runs a beam check, then a plate check at two mesh resolutions. The workshop ZIP is only available after the beam check and both plate meshes pass for the same dimensions. Reopened designs need a fresh check. See the [indexer quick start](indexer.md) and [What a passing design means](../validation.md#follow-one-result) for a worked case: with the open frame, the plate check loses a rest position that the beam model, with its rigid rails, still shows.

## When to trust the number

Use a result for what its model can see.

- **Beam estimate only.** Compare and rank designs. Do not cut from it.
- **Plate check passed.** The outline meets the brief in the model, at nominal size, with ideal clamps. This is the point to start a drawing review.
- **Beam and plate disagree** by more than a few percent. Believe neither until you know why. Look at the corners and the shortest blades first.
- **Before cutting**, check what no model here covers: kerf compensation and the smallest web your cutter can hold, the real stock thickness and condition, fixture stiffness and bolt preload, clearance over the whole stroke, out-of-plane modes and fatigue.
- **After cutting**, measure travel and force on the first part, or on a coupon, and compare with the prediction. The [3 mm guide study](../experiments/2026-12-17-guide-stock.md#collecting-evidence) lists what to record.

The [validation notes](../validation.md) list the evidence for each check and what to verify separately.
