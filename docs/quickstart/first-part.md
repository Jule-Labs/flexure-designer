# Your first part

*Checked on Flexure Designer 0.1.0 (main at 8ea41e6), 18 December 2026, macOS.*

This quick start designs a 15:1 lever reducer for 3 mm 6061-T6 aluminum on a laser cutter. You enter a brief, let Point design find layouts, read the checks, run the plate simulation and download a DXF. It takes about ten minutes.

Start the app as described in the [README](../../README.md#run-locally). The first time you open it, the bar shows a **Your first part** link to this page.

![The first-open link in the workspace bar](../images/quickstart/first-part-link.png)

## 1. Enter the brief

Open [Point design](http://127.0.0.1:8078/studio). The left card holds the brief.

| Field | Value | Meaning |
|---|---|---|
| **Width** × **Height** | 130 × 52 mm | The plate you have room for |
| **Travel axis** | Y axis | The direction of the input and output motion |
| **Input stroke** | 1 mm | How far you push the input |
| **Travel ratio** | 15 × ± 10 % | The output moves 1/15 of the input, so about 0.067 mm |
| **Material** | 6061-T6 aluminum | |
| **Cutting process** | Laser cutting | The app assumes a 0.6 mm minimum web and slot and adds no kerf compensation |
| **Sheet thickness** | 3 mm | |
| **Max. stress** | 138 MPa | Under **Performance limits** |

Keep the other limits at their defaults: 5 N input force, 5 × cross-axis and 0.5 × out-of-plane stiffness, 5 % lateral drift.

The stress limit is your choice, not the app's. The steel default of 750 MPa is above the 276 MPa nominal yield the app lists for 6061-T6. If you leave it, **Design for me** stops with *Value must be less than or equal to 276*. 138 MPa is half that nominal yield, the example value used in the [3 mm guide study](../experiments/2026-12-17-guide-stock.md). Use a limit that suits your stock and how often the part will move.

![The brief in the Design constraints card](../images/quickstart/first-part-brief.png)

## 2. Design for me, and read a fail

Choose **Design for me** above the empty plate. Point design places the input, the output and the two supports, compares layouts and sizes the hinges. This takes a few seconds.

![The first result is outside the stress limit](../images/quickstart/first-part-outside-limits.png)

The **Verification** card shows one row for each limit, with the result and the target under it. A green check passes. A red cross fails. Here the peak stress is 140.5 MPa against the 138 MPa limit, so the card says **Outside target limits**. The heading says *preliminary estimates*: these numbers come from the fast beam model, before any plate simulation.

A fail tells you which limit to work on. The hinges are already at the 0.6 mm laser minimum, so they cannot get thinner. A longer lever bends its hinges less for the same stroke, and a wider plate gives room for one.

## 3. Give it more room

Set **Width** to 160 mm. Choose **New sketch**, then **Design for me** again.

![Four designs that meet all limits in the beam model](../images/quickstart/first-part-designs.png)

Every limit now has a green check, and the card says **Beam estimate**. **Ranked alternatives** at the bottom lists the designs it found, best first. **Preview design** under the drawing switches between them. Each row gives the hinge thickness, ratio, input force, stiffness ratios, drift and stress for that design.

Tick **Beam motion** under the drawing and choose **Play**, or drag the slider. The purple outline shows the predicted motion at true scale. Zoom in to see the hinges bend.

![Beam motion at full stroke](../images/quickstart/first-part-motion.png)

## 4. Run the plate simulation

Choose **Run verification**. The app meshes the cut outline of the plate on your computer and solves it twice, at two mesh sizes. On the machine used for this page it took about 15 seconds. Allow up to a minute.

![Simulation passed](../images/quickstart/first-part-verified.png)

**Simulation passed** means the plate and beam checks both met the brief. The first row is now **Linear plate ratio**, 14.92:1, from the plate simulation. **Ratio at stroke** under **Additional model checks** is the nonlinear beam value, 14.91:1. Here the two agree to about 0.1 %. [Reading the checks](reading-the-checks.md) explains each check and its limits.

Read the notes under **Additional model checks** too. For this design the beam model predicts a softer output in Z, out of the plane, than along travel.

## 5. Download the files

After a pass, the buttons at the bottom of the card are enabled.

- **DXF** and **SVG** download the nominal cut outline in millimetres, `flexure-auto-plate.dxf` or `.svg`.
- **Simulation report** downloads the inputs and the numerical results, `flexure-auto-report.json`.
- **Save brief**, at the top right, downloads `flexure-auto-project.json`. **Open brief** reopens it at the same size. Run verification again before you export.

If you change a field after a pass, the card says *Previous results are outdated* and the export buttons disappear until the design is checked again.

## Before you cut

A pass is a prediction for the model, not a measured part.

- The outline is nominal. Add kerf compensation for your cutter, and check that a 0.6 mm web survives on your machine. The [width coupon](../../examples/guide-6061-width-coupon.svg) from the guide study tests that.
- The 6061 properties are registry values. Fatigue life is unchecked.
- Fixture compliance, bolt preload and out-of-plane modes are not simulated.
- Cut one part and measure its travel and force before you rely on it.

[From file to part](from-file-to-part.md) covers the coupon, kerf and material. See [What a passing design means](../validation.md) for the evidence behind the checks.
