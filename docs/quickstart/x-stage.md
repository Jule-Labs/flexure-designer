# A small X stage

*Checked on Flexure Designer 0.1.0 (main at e660da5), 19 December 2026, macOS.*

This quick start designs a stage that moves 0.5 mm along X, cut from one 100 × 100 × 4 mm plate. You bolt down the left edge, and the whole right edge moves. You set travel and stiffness targets, check the motion you did not ask for, and download a DXF. It takes about ten minutes.

Start the app as described in the [README](../../README.md#run-locally). New to the status words? Read [Your first part](first-part.md) and [Reading the checks](reading-the-checks.md) first.

## 1. Enter the plate and the travel

Open the [Moving stage wizard](http://127.0.0.1:8078/stage?new=1), or choose **New design** in Moving stage.

![The first wizard step, with the left edge fixed](../images/quickstart/stage-wizard.png)

| Step | Field | Value |
|---|---|---|
| **Plate** | **Plate width** × **Plate height** × **Thickness** | 100 × 100 × 4 mm |
| | **Fixed edge** | Left. The right edge then moves along X. |
| **Actuator** | | External actuator |
| **Travel** | **Available drive stroke** | 500 µm |
| | **Wanted output travel** | 500 µm |

The wizard shows *1:1 direct motion*. Choose **Continue**, then **Generate designs** on the **Review** step.

Moving stage has no material field. It calculates with spring steel, and the default stress limit is 750 MPa. Set **Max. stress** under **Search limits** for your own stock.

## 2. See why travel alone is not enough

**Ranked alternatives** lists three designs. All three travel 500 µm, and all three say **Within beam limits**.

![Three designs with the same travel and very different stiffness](../images/quickstart/stage-first-search.png)

Look at **Rotational stiffness** and **Loaded spread**. The design with one guide row has 0.447 N·m/rad, against 666 and 1,041 N·m/rad for the designs with two rows. It moves straight when nothing pushes on it, but a small load near one end of the face turns it. It still passes, because the app was not given a stiffness target.

## 3. Set stiffness targets

Open **Search limits** in the left panel and set two values.

| Limit | Value | Meaning |
|---|---|---|
| **Min. rotational stiffness** | 500 N·m/rad | How hard the moving face resists turning in the plane of the plate |
| **Max. loaded spread** | 10 µm/N | How much travel may differ along the face when 1 N pushes at one point |

These are example values. Take yours from the load on your stage and where it acts. Zero turns a limit off.

Choose **Generate designs** again. All three designs now have two guide rows and more than 1,200 N·m/rad. Their blades are 0.206, 0.308 and 0.272 mm thick.

In **Compare**, choose design 2, the one with 0.308 mm blades. Step 6 shows why. Tick **Beam deformation** to see the shape. The label gives the scale of the drawing.

![Design 2 under drive, with the motion enlarged](../images/quickstart/stage-motion.png)

## 4. Check the parasitic motion

Parasitic motion is any motion you did not ask for. Choose **Run plate cross-check**. It takes a few seconds.

![Beam and plate results side by side](../images/quickstart/stage-plate.png)

Compare each row with the limit in the left panel. Both models meet every limit.

| Row | Meaning | Beam | Plate | Limit |
|---|---|---:|---:|---:|
| **Worst lateral drift** | Sideways motion of the face, as a share of travel | ≈0 % | 1.37e-4 % | 5 % |
| **Face tilt** | Rotation of the face | ≈0 µrad | 0.004 µrad | 100 µrad |
| **Face bow** | Bending of the face | ≈0 µm | 0.01 µm | 1 µm |
| **Loaded travel spread** | Uneven travel under a 1 N load | 3.321 µm/N | 2.942 µm/N | 10 µm/N |
| **Rotational stiffness** | | 1,203 N·m/rad | 1,366 N·m/rad | at least 500 N·m/rad |

The first three are almost zero because the model is perfectly symmetric. A real part is not. The last two tell you more, because they show what an off-centre load does. **Moving-face load tests** below the table lists the tilt and spread for a load near each end and at the centre.

**Web thickness sensitivity** makes one blade 0.01 mm thicker. Here that alone turns the face by 0.738 µrad. The app notes that this is not a tolerance bound.

So the parasitic motion is acceptable if three things hold: every row meets its limit, the limits suit your job, and the spread times your real off-centre load is still small enough.

## 5. Read the force warning

The app warns that the drive force differs by 60 % between the models: 2.696 N for the beam, 1.688 N for the plate.

The beam value is calculated at full travel. The plate check is linear: its **Model notes** say that it excludes finite travel. The blades are held at both ends, so they must stretch as well as bend, and the force rises faster than the travel. For the same brief with only 0.05 mm of travel, the two models agree within 3 %.

Choose an actuator for the higher number, with margin.

## 6. Check the plate you will cut

Choose **Slotted plate & DXF**, then **Compare plates**. The slotted plate keeps most of the stock and cuts only the slots the stage needs. Each blade becomes a thick link with a thin neck at both ends.

![The slotted plate, with its clearance and neck stress](../images/quickstart/stage-slotted.png)

This is the outline in the DXF, so read its results again. The app says **Within checked in-plane limits**.

- **Drive force** is 2.556 N, up from 1.688 N. This is a linear result too, so expect more at full travel.
- **Est. neck stress** is 186.8 MPa, against the 750 MPa limit.
- **Sampled clearance** is 225 µm at full travel. Nothing touches.

Open **Test a neck width tolerance**, keep ± 10 µm and choose **Check both widths**.

| Design | Neck | −10 µm | +10 µm |
|---|---:|---|---|
| 1 | 0.206 mm | *The perturbed neck falls below the requested minimum web* | Within limits, 1.124 N |
| 2 | 0.308 mm | Within limits, 2.319 N | Within limits, 2.807 N |

Design 1 has no room for a cutting error above the 0.2 mm **Min. flexure thickness**. Design 2 does. Set that field to what your process can reliably make, and test the error your cutter holds.

## 7. Download the files

- **Download DXF** or **Download SVG** saves the nominal outline in millimetres, `stage-nominal.dxf` or `.svg`. Set **Kerf** first. The app then checks that the wire can reach every slot. It does not change the outline.
- **Save stage**, on the main page, saves the settings and the chosen design. Opening the file repeats the search.
- **Download results** saves the numbers, including the checks you ran.

Moving stage lets you download the drawing even if a check fails, so read the result before you send the file.

## Before you cut

A pass is a prediction for the model, not a measured part.

- The drawing is meant for wire EDM. A 0.308 mm neck is thinner than the minimum web Point design assumes, 0.35 mm for wire EDM and 0.6 mm for a laser. Ask your shop, or raise **Min. flexure thickness** and search again.
- The width test changes all necks together. One wrong neck breaks the symmetry and is not covered.
- The plate check covers motion in the plane only. Out-of-plane stiffness is a beam estimate for the original outline, not for the slotted plate.
- Preload, fatigue, the clamp and the actuator's side load are not simulated.

Next, read [From file to part](from-file-to-part.md). The [connected-stage study](../experiments/2026-12-14-connected-stage.md) explains how the beam and plate models of the stage were compared.
