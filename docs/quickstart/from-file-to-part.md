# From file to part

*Checked on Flexure Designer 0.1.0 (main at e660da5), 19 December 2026, macOS.*

A design has passed its checks, and you want to cut it. This quick start takes the 3 mm aluminum guide from a passing check to a file, a test coupon and a list of questions for your shop. It also shows how much a small width error matters. It takes about ten minutes, without the cutting.

Start the app as described in the [README](../../README.md#run-locally). New to the checks? Read [Reading the checks](reading-the-checks.md) first.

## 1. Export a passing design

Open the [6061 guide](http://127.0.0.1:8078/studio?example=aluminum) in Point design and choose **Run verification**. It took 30 seconds on the machine used for this page.

![The guide passes, and the export buttons are enabled](../images/quickstart/part-verified.png)

Choose **DXF**, **Simulation report** and **Save brief**. Keep the three files together, so that you can always tell which prediction belongs to which part.

## 2. Check the file before you send it

Open `flexure-auto-plate.dxf` in your CAD or CAM program and check three things.

| Check | This file |
|---|---|
| **Scale** | 150 × 90 mm overall. The unit is millimetres. |
| **Contours** | Eight closed contours on the layer `CUT`: the outside edge, four mounting holes and three cut-outs |
| **Thinnest web** | 0.6 mm between two cuts |

The outline is nominal. It shows the part you want, not the path of the tool.

For a DXF paired with stock thickness, mounting coordinates and a revision check, follow the [verified guide handoff](../guide-handoff.md).

## 3. Cut a coupon first

The app assumes that a laser can hold a 0.6 mm web. That is an assumption for screening, not a fact about your machine. Test it before you cut the part.

The [width coupon](../../examples/guide-6061-width-coupon.svg) is a 60 × 30 mm plate with four slots. They leave three webs.

![The width coupon, enlarged, with its three webs](../images/quickstart/part-coupon.png)

Save a copy of the [blank measurement CSV](../../examples/guide-6061-width-coupon.csv) as `measurements.csv`. The top, middle and bottom rows match the drawing. Check the stock and process fields against your actual setup.

1. Cut it from the same sheet, on the same machine and with the same settings as the part.
2. Check the overall size, to catch a scaling error.
3. Measure each web at three places. Write down the resolution of your instrument.
4. Record a missing web as a failure. The 0.5 mm web is below the assumed minimum on purpose.

Now you know two numbers: the thinnest web that survives, and the **width error**, which is the measured width minus the drawn width. The coupon does not test fatigue life.

### Compare leaf and notch widths on one plate

To test your own widths, run this command from the repository root. Choose a new output directory for each run so you keep previous measurements.

```sh
uv run flexure-designer width-coupon --process laser --thickness 3 \
  --widths 0.3 0.4 0.5 0.6 0.8 1.0 --out coupon-run-01
```

Open `coupon-run-01/coupon.svg` and check that it imports at **156 × 45 mm** for this example. Each column has an 18 mm straight leaf web above a pair of opposed 3 mm radius notches. The label gives the minimum nominal width in mm. Repeat a width in the list to include another specimen.

For CAD import, add `--dxf` to the command to also write `coupon.dxf`. Import the DXF at 1:1 in millimetres. Check the same 156 × 45 mm outline and the 0.3 mm gap between the first pair of facing semicircles. The `CUT` layer uses closed lightweight polylines with circular arc segments. The `ENGRAVE` layer uses editable text. If your importer flattens the arcs or drops text, check the throat dimensions and specimen IDs against the SVG and CSV. Use one drawing per job to avoid duplicate contours.

- Assign black outlines in the `cut` group to cutting. Blue text in `engrave` is for marking only. Convert the text to paths if your importer requires it, or omit it and use the column order in the CSV. Check the operation preview before machining.
- Choose `laser`, `waterjet` or `wire_edm`. Process and sheet thickness in mm are recorded for traceability. The drawing is nominal, with no kerf adjustment, lead-ins or start holes. Review those in CAM for your setup.
- Fill in `measurements.csv` using the engraved IDs. Record the material, machine settings, instrument resolution, survival and any damage or warping. Take three readings along each leaf (L). For a notch (N), repeat the measurement at the narrowest throat three times. If a web is missing, record failed survival and leave the widths blank.

Compare each profile separately. A surviving specimen alone cannot establish a reliable process minimum. The command leaves the application's process limits unchanged.

### Match the measurement sheet to the drawing

Before interpreting the readings, check that the CSV still describes the original coupon.

```sh
uv run flexure-designer check-width-coupon coupon-run-01/coupon.svg coupon-run-01/measurements.csv
```

If you also exported the DXF, check all three files together before editing the drawing.

```sh
uv run flexure-designer check-width-coupon coupon-run-01/coupon.svg \
  coupon-run-01/measurements.csv --dxf coupon-run-01/coupon.dxf
```

The optional check regenerates the CAD layout from the SVG. It compares millimetre units, insertion base, layer visibility, cut vertices, notch arcs and engraved labels in the original entity order. A CAD program can reorder or rewrite entities, so use the original export. Keep the SVG and CSV for the process and stock thickness. Two jobs can share the same DXF layout.

The example should match 12 specimens. The command checks each engraved ID, profile, nominal width, process and sheet thickness. Sorting rows, reordering columns and adding readings or notes are fine. Keep rows for specimens that did not survive. If a row is missing or mismatched, check the engraved ID and the original export before changing your records.

Use the original SVG from the same exporter version. The command reconstructs the nominal drawing and rejects edits, including CAD reformatting. It reads both files without changing them. Matching confirms the nominal layout only. Identical layouts from different runs are indistinguishable. The check cannot confirm how a part was cut, validate readings or set a process minimum.

To check the drawing and review the readings in one step, run

```sh
uv run flexure-designer review-widths coupon-run-01/measurements.csv --drawing coupon-run-01/coupon.svg
```

A mismatch or an invalid reading stops the command before it prints a report. A successful review shows the number of matched specimens. Add `--json` to include `drawing_check.matched_specimens` alongside the individual readings. A blank sheet can match the drawing while every measurement remains unrecorded. For custom sheets such as the three-web guide example, omit `--drawing`.

## 4. Kerf and width error

When the laser manufacturability check flags a thin web between cuts, the message gives the two closest points as (x, y) in plate coordinates in mm. The red box in the SVG overlay marks that spot on the plate. If several webs tie, the check shows one. It compares separate cut loops, including the outer edge, and can miss a narrow neck formed by a single loop. These widths are nominal, before kerf compensation.

**Kerf** is the width of material the cutter removes. If the tool runs along the middle of the line, it takes half a kerf from each side. A web between two cuts then ends up one kerf too thin. With a 0.25 mm kerf, the value Moving stage starts with, a 0.6 mm web would be 0.35 mm.

The fix is to move the tool path half a kerf into the waste. This is called compensation. Agree who does it, you or the shop. If both do it, every web is too thick. If nobody does, every web is too thin.

After compensation a small error remains, and flexures feel it. **Ranked alternatives** for this guide shows how strongly: 0.6 mm blades need 1.145 N, and 0.8 mm blades need 2.681 N. The blade is a third thicker and the force is 2.3 times as high.

If your coupon shows that 0.6 mm does not survive, do not cut this design. Design again with thicker blades.

## 5. Put the error in the brief

The [indexer](http://127.0.0.1:8078/builder#indexer) can include the width error in the design. Open it and choose **Test both limits** under **How sensitive is the cut?** With ± 0.015 mm on its 0.306 mm leaves, the thicker limit reaches 612.9 MPa and misses the 600 MPa limit.

Now choose **±15 µm example**. It loads a larger design with 0.362 mm leaves that passes at both limits.

![The ±15 µm example passes at both width limits](../images/quickstart/indexer-width.png)

| Leaf width | Push, plate, up / down | Return, plate, up / down |
|---|---|---|
| 0.347 mm | 6.99 / 7.26 N | 1.55 / 1.80 N |
| 0.362 mm | 7.64 / 7.97 N | 1.46 / 1.79 N |
| 0.377 mm | 8.27 / 8.70 N | 1.30 / 1.72 N |

A 15 µm error is about 4 % of the leaf width. It changes the push by 8 to 9 %.

±15 µm is an example, not what a laser or a mill holds. Use the error from your coupon. In the indexer, enter it as **Leaf width error**. In Moving stage, use **Test a neck width tolerance**. Point design has no width-error test.

## 6. Laser, wire EDM or CNC milling

| Process | What the app assumes | What to check |
|---|---|---|
| **Laser** | 0.6 mm minimum web and slot in Point design | Kerf and compensation, heat damage, and thin webs that burn through or warp ([#10](https://github.com/Jule-Labs/flexure-designer/issues/10)). Look for all of these on the coupon. |
| **Wire EDM** | 0.35 mm minimum web and slot in Point design. Moving stage checks whether the wire can reach each slot for the kerf you enter. | A starting hole for each inner cut-out, and the inside radius the wire leaves |
| **CNC milling** | Nothing. There is no milling option. | Cutter diameter against the narrowest slot, inside corner radii, and how the thin blades are supported while they are cut |

A milling cutter cannot make a slot narrower than itself, and it leaves its own radius in every inside corner. In this DXF the two motion slots narrow to about 1.75 mm, measured from the file. A wider cutter does not fit through. Ask your shop which cutter it can use at your sheet thickness before you choose milling. A larger radius at the end of a blade also shortens the part that bends, so the blade is stiffer than the model.

The workshop ZIP of the indexer has a drawing with the thin leaves, the clamped edges and possible starting points for the wire marked. It is a good example of what a shop needs to see.

![The workshop drawing of the ±15 µm example](../images/quickstart/part-workshop-drawing.png)

## 7. Material and grain

- **Use the material you designed for.** The app uses 69 GPa and 276 MPa nominal yield for 6061-T6. These are registry values, not a test of your sheet. Ask for the alloy and the temper.
- **Measure the thickness.** In the model, force follows thickness directly: a sheet 5 % thicker needs about 5 % more force.
- **Write down the grain direction.** The model treats the material as the same in every direction, so it cannot tell you which direction is better. Cut the coupon and the part in the same direction, and record it with the results.
- **Wood is different.** For the plywood examples the face grain must run along the blades. The app has no wood material, so read the [plywood note](../../examples/plywood-stand-in-note.md) first.

## Send this to the shop

1. The DXF, the overall size and the sheet thickness.
2. The material, the temper and the grain direction.
3. "The outline is nominal, with no kerf compensation", and who adds it.
4. The thinnest web, where the thin blades are, and the width error you can accept.
5. The coupon, to be cut first from the same sheet.

## After cutting

Measure the blades at both ends and in the middle, then measure travel and force. Compare them with the simulation report. The [3 mm guide study](../experiments/2026-12-17-guide-stock.md#collecting-evidence) lists what to record and has a CSV header for it. No measured part has confirmed this design yet, so your first part is a test.

See [What a passing design means](../validation.md) for what the checks cover.

## Review coupon readings

Use one UTF-8 CSV per coupon. Keep the header and give each specimen a unique ID.
Record stock thickness, material, process (`laser`, `waterjet` or `wire_edm`),
machine settings in `setup` and instrument resolution in mm. Keep rows for missing webs.

- Enter `yes` in `survived` for an intact web. Record three widths in mm along a
  `leaf` or three readings at the narrowest throat of a `notch`.
- Enter `no` for a failed web and leave the widths empty. Leave survival blank
  until inspected. Record damage or warping even when the web survives.
- Run the review from the directory containing your copy.

```sh
uv run flexure-designer review-widths measurements.csv
uv run flexure-designer review-widths measurements.csv --json
```

The report separates processes, materials, stock thicknesses, setups, profiles and
nominal widths. For each survivor with three readings it shows the range and the
mean measured width minus the nominal width. A negative error means an undersized
web. Damage remains visible alongside the numbers. JSON retains each reading,
including blanks as `null`. A question mark in the text report means the material
or setup is missing.

When at least two surviving specimens in a group have all three readings,
the report shows the lowest and highest signed mean errors and every ID tied
at either end. Each specimen contributes one mean. For example, two synthetic
0.60 mm leaves with mean widths of 0.58 and 0.61 mm give a range of −0.02 to
+0.01 mm. These endpoints describe the observed specimens only.

The JSON field `repeat_errors.count` counts complete survivors. With fewer
than two, `range_mm` is null and both lists of extreme IDs are empty.
`damaged_ids` lists included specimens with a nonblank damage note. Check
those notes and confirm that stock and settings match, especially when
material or setup is blank. Failed and incomplete specimens remain listed.

Review failures, damage, instrument resolution and repeatability before choosing
a minimum web. The command leaves the CSV and application settings unchanged.
