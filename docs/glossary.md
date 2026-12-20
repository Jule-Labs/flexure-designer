# Glossary

One line for each term the app uses. Terms in *italics* have their own line. See the [quick starts](quickstart/README.md) for worked examples.

## Parts of a flexure

- **Blade, leaf.** A thin strip that bends to let the mechanism move.
- **Hinge, notch hinge, neck.** A short thin section that lets two parts rotate relative to each other.
- **Rigid island, body.** A thick part that hardly bends, such as a stage, a lever arm or a frame.
- **Stage, platform, shuttle.** The rigid island that carries the motion you want.
- **Lever, arm.** A rigid island that turns about a hinge to change the size of a motion.
- **Coupler, link.** A part that carries motion from one lever to the next.
- **Mount, ground, support (A, B).** The part fixed to your machine. Ground markers show clamped regions.
- **Input.** Where you push or pull. Shown in blue in Point design and green in Freeform.
- **Output.** The point whose motion you care about. Shown in green in Point design and red in Freeform.
- **Anchor, port.** A point on a part where a mount, input or output attaches.
- **Mounting hole.** A bolt hole in the plate. Holes change the plate geometry, but bolt contact is not simulated.
- **Frame.** The outer material around the mechanism that holds the mounts together.
- **Web.** The narrowest material left between two cuts.
- **Slot.** A cut that frees one part from another.

## Motion

- **Stroke, input stroke.** How far the input moves, in mm. 1 mm = 1,000 µm.
- **Travel.** How far the output moves.
- **Travel ratio, reduction.** Input travel divided by output travel. 15:1 means 15 units in for 1 out.
- **Gain.** Output travel divided by input travel, the inverse of a reduction. A negative gain means the output moves the other way, shown as *inverting*.
- **Guide, translation guide.** A 1:1 mechanism that moves a stage in a straight line.
- **Lever reducer.** A mechanism of one or more levers that makes the output motion smaller than the input motion.
- **Folded, straight.** Whether the second lever of a reducer comes back over the first or continues in line.
- **Moving stage, rail.** A stage with a full moving face opposite a fixed face.
- **Drift, lateral drift.** Sideways output motion as a percentage of output travel.
- **Parasitic motion.** Any motion in a direction you did not ask for, including drift and rotation.
- **Beam motion, Play motion, Deform.** Animations of the predicted motion. Deform enlarges the drawing only, not the readouts.
- **Rest position, stable position.** A position the mechanism returns to after a small disturbance, with no drive force.
- **Bistable, toggle, latch.** A mechanism with two stable positions.
- **Snap.** A sudden jump from one position to another when a force limit is passed.
- **Rise.** How far the middle of a toggle's curved blade sits above its ends.
- **Detent, indexer.** A mechanism that holds several positions, three in the app's examples.
- **Step.** The distance between two positions of an indexer or detent.
- **Push, return effort, brake.** Indexer forces. Push is the peak drive force for a step. Return effort is the push needed to leave an outer stop. Brake is the force the drive must hold back when the mechanism starts to assist it.
- **Hysteresis.** A difference between the loading and unloading paths.
- **Remote-centre pivot.** A rotation about a point away from the flexures.

## Forces and stiffness

- **Input force, actuator load.** The force needed to drive the input through the stroke.
- **Stiffness.** Force per unit of motion, in N/mm.
- **Cross-axis, X / Y stiffness.** Stiffness across the travel direction divided by stiffness along it. Higher means straighter motion.
- **Out-of-plane, Z / Y stiffness.** Stiffness out of the plate divided by stiffness along travel. Below 1 the output is softer out of the plane than along travel.
- **Rotational stiffness.** Torque per angle of a moving face, in N·m/rad.
- **Preload.** Force already applied at installation.
- **Free stroke.** A piezo stack's rated extension with no load.
- **Constant-force clamp.** A mechanism whose force stays within a band over a range of travel.
- **Gravity compensation.** A spring that holds up a weight so it can move with little force.
- **Peak stress.** The largest stress in the part at full stroke, in MPa.
- **Stress limit, Max. stress.** The highest stress you allow. Your choice, for your material and duty.
- **Nominal yield.** The registry value of the stress at which the material starts to deform permanently.
- **Buckling λ.** The factor by which the declared load could grow before a blade buckles. Above 1 is safe at beam fidelity.
- **First mode, 1st mode.** The lowest in-plane natural frequency, in Hz.

## Making the part

- **Brief.** The inputs to a design: plate, motion, material, process and limits.
- **Envelope, plate.** The outer size you have room for.
- **Keep-out.** An area the mechanism must not use.
- **Interface: fixed, bounded, free.** How far the search may move a mount, input or output: not at all, within ±X and ±Y, or anywhere.
- **Sheet thickness, depth.** The thickness of the plate, which is the blade depth.
- **Material.** Spring steel or 6061-T6 aluminum in Point design, more in Freeform. Freeform also takes [your own values](guide.md#use-your-own-material-in-freeform) with their sources.
- **Cutting process.** Wire EDM or laser cutting. It sets the assumed minimum web and slot.
- **Process limits, min feature, min slot.** Freeform: the narrowest material and the narrowest cut your process can make. You can edit them.
- **Kerf.** The width of material the cutter removes. Exported outlines have no kerf compensation.
- **Nominal outline.** The exact designed shape, before any tolerance or compensation.
- **Width error, bias.** A uniform error in every blade's width, such as ±15 µm.
- **Coupon.** A small test cut that checks what your cutter can hold before you cut the part.
- **Footprint.** The plate area the mechanism uses.
- **SVG, DXF.** Exported outline files in millimetres.
- **Workshop ZIP.** The indexer's export: review drawing, DXF, model data and a measurement CSV template.
- **Project, `.flexure.json`.** A saved file with designs, settings and earlier results.

## Checks

- **Beam model, beam estimate.** A fast model that treats blades as ideal beams and islands as rigid. Used to search and rank.
- **Plate check, plate FEA, simulation.** A finite-element solve of the actual cut outline, meshed into triangles.
- **Gmsh.** The mesher the local app uses for the plate check.
- **Mesh.** The triangles a plate check divides the outline into. Two meshes that agree give more confidence.
- **Linear, nonlinear.** Whether a model assumes small motion or follows the part as its shape changes.
- **Coupled FE.** Freeform's nonlinear solve of the whole mechanism at full stroke.
- **Validate, Run verification.** Buttons that run the checks.
- **VERIFIED.** Freeform: the coupled solve converged and its checks passed.
- **PRECISION.** Freeform: only the linear solve passed, as expected for nanometre-scale strokes.
- **PLACEMENT ONLY.** Freeform: not every anchor is connected yet.
- **INVALID.** Freeform: the coupled solve failed or a stress was over the limit.
- **Manufacturing-ready.** Freeform: VERIFIED, and every width meets the selected process limits.
- **Below the limits.** Freeform: a blade, hinge or gap is narrower than a process limit. The mechanical result still describes the part as drawn.
- **UNCHECKED.** Freeform: nothing validated yet.
- **Validated band.** The range of dimensions a building block was validated for on its own. Outside it the app adds a caveat.
- **Simulation passed, Outside target limits.** Point design: the result against the brief.
- **STALE, outdated.** The design changed after the check. Run it again.
- **Direction unchecked.** The design does not declare which way the output should move, so the direction is reported, not checked.
- **No budget set.** No limit was given, so the value is shown but not judged.

See [Reading the checks](quickstart/reading-the-checks.md) for how far to trust each result.
