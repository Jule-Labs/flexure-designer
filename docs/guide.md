# Flexure Designer user guide

Design a mechanism from mounting and motion points, search for a stage with a full moving face, or assemble individual flexures in the Freeform builder. Point design supports verified plate export. Moving stage supports plate comparisons and nominal wire EDM drawings for review.

See the [README](../README.md#run-locally) to install and start the local server. Example links below open in the running app.

New here? Start with the [quick starts](quickstart/README.md): [what a flexure is](quickstart/what-is-a-flexure.md), [your first part](quickstart/first-part.md), [reading the checks](quickstart/reading-the-checks.md), the [Force & travel indexer](quickstart/indexer.md), [a small X stage](quickstart/x-stage.md) and [from file to part](quickstart/from-file-to-part.md). The [glossary](glossary.md) defines the terms used below.

- [Three-position indexer](#a-first-design-in-a-few-minutes)
- [Mounting and motion interfaces](#design-around-the-mounting-and-motion-interfaces)
- [Workspaces and project files](#move-between-workspaces)
- [Force and travel studies](#design-for-force-and-travel)
- [Flexure tuning](#tune-an-edited-design)
- [Moving stages](#try-a-moving-stage)
- [Point design](#try-a-point-design)
- [Scripting](#script-the-local-server)
- [Model limits](#model-limits)

## A first design in a few minutes

Open [Start here](http://127.0.0.1:8078/studio#start) from any workspace. Choose the motion or job you have in mind. Each sketch explains what to enter and what to check.

For a hands-on example, open the [one-piece indexer](http://127.0.0.1:8078/builder#indexer). It holds an output in three positions using two pairs of curved leaf rows cut into one blank.

1. Choose **Play motion**. The orange pad moves relative to the blue frame. Watch which leaves bend in each direction. **Energy** shows a valley at each predicted rest.
2. **Compare five layouts**. Choose **Open frame**. Removing one tie leaves the beam prediction unchanged, yet the plate simulation loses an outer stop. Switch back to **S-curve** for the closed version.
3. Try **Test both limits** at ±0.015 mm, then **Compare with this error**. The narrow design exceeds the example stress limit. **±15 µm example** loads a wider design that meets the same motion and force brief at the three sampled widths.
4. To try your own dimensions, set your sheet, step and force, expand **Material, tolerances & cutting limits** and enter a stress limit appropriate to your material. Compare again. **Check finalists until one passes** runs any missing whole-plate comparisons in order of blank width. A custom solve can take several minutes per width. The Stop button cancels it.
5. The workshop ZIP includes a review drawing, nominal millimetre DXF, model data and a CSV template. **Project** keeps editable settings. Reopened designs need a fresh check. Measurements stay in your browser.
6. If the beam check passes but the plate check was not run or could not finish, **Download unverified outline** gives the nominal DXF with a notice that the plate check has not verified it. A plate check that finished and missed the brief gives no download.

The [study and controls](experiments/2026-12-15-series-indexer.md) explain what the simulations can establish. The design has no physical test data yet. Width limits represent a uniform bias across all leaves. Review individual variations, corner geometry, mounting, material, fatigue and out-of-plane behaviour separately.

### Plate check limits

The plate check refuses an outline that is too large to mesh, and stops a mesh that is too large or too slow to solve. The reason names the limit, the value and the environment variable. Set the variables before `flexure-designer serve` to raise or lower a limit on your own computer. A limit only decides whether a check runs, so changing one never changes a finished result or the recorded examples.

| Variable | Default | Limits |
|---|---:|---|
| `FLEXURE_PLATE_MAX_EXTENT_MM` | 300 | largest outline width or height, mm |
| `FLEXURE_PLATE_MAX_VERTICES` | 3000 | outline vertices |
| `FLEXURE_PLATE_MAX_PERIMETER_MM` | 5000 | outline perimeter, mm |
| `FLEXURE_PLATE_MAX_NODES` | 36000 | mesh nodes, per mesh |
| `FLEXURE_PLATE_MAX_ELEMENTS` | 17500 | mesh elements, per mesh |
| `FLEXURE_PLATE_MAX_SECONDS` | 150 | solve time, seconds per mesh |

Meshing takes about a second. The node count sets the cost, and it grows with span and with thinner leaves more than with perimeter. In [the benchmark on issue #8](https://github.com/Jule-Labs/flexure-designer/issues/8#issuecomment-7857814797) the finer mesh of the 3253 mm aluminium layout had 27 852 nodes and took 45 s, and a 59 222-node mesh took 87 s and 951 MiB. A plate result notes each mesh that took more than half of the time limit or used more than 90% of the node or element limit. The finer meshes of the shipped examples use 71–93% of the node limit.

### Design and request size limits

The server refuses a design, a search or a request that is far larger than any shipped example before any work starts. The message names the count, the limit and the variable. Set the variables before `flexure-designer serve` to change a limit.

| Variable | Default | Limits |
|---|---:|---|
| `FLEXURE_MAX_MODULES` | 300 | modules in a Freeform composition |
| `FLEXURE_MAX_ANCHORS` | 50 | anchors in a composition |
| `FLEXURE_MAX_CONNECTIONS` | 200 | explicit connections in a composition |
| `FLEXURE_MAX_GROUPS` | 100 | groups in a composition |
| `FLEXURE_MAX_MOUNTING_HOLES` | 100 | frame mounting holes in a composition |
| `FLEXURE_MAX_SNAP_POINTS` | 32 | extra snap points, per module |
| `FLEXURE_MAX_BOLT_HOLES` | 32 | bolt holes, per mount anchor |
| `FLEXURE_MAX_POP_SIZE` | 500 | population size of a search run (smallest 2) |
| `FLEXURE_MAX_N_GEN` | 200 | generations of a search run (smallest 1) |
| `FLEXURE_MAX_REQUEST_BYTES` | 8388608 | request body, bytes (8 MiB) |

Moving stage designs are the largest compositions the app makes: up to about 100 modules, 26 groups and 10 extra snap points on a module, in under 50 KB. The module limit is about three times that. A real design checks quickly (a 102-module stage takes about half a second), but a file made to be slow, for example many stacked copies of the same modules, takes longer than in proportion to its size: 50 s at 100 modules and 209 s at 140 on a development laptop. The limit bounds such a file but does not make it fast, so open design files only from people you trust. The search limits are the ranges of the search forms.

## Design around the mounting and motion interfaces

Open [Design from interfaces](http://127.0.0.1:8078/builder#interfaces) to try a 15:1 reducer. From an existing sketch in **Point design**, choose **Set interface limits**. In **Freeform builder**, choose **Interfaces** to resume a brief or import canvas anchors.

Select either ground point, the input or the output. Drag it or type its position in millimetres from the lower-left corner. **Fixed** holds that point exactly. **Bounded** allows movement by the specified ±X and ±Y. **Free** lets the search place it. Try fixing the input and output and leaving both ground points free. Add rectangular keep-outs, choose a motion target and click **Search designs**. Choose **Edit in Freeform** to edit or tune an independent copy. Use Back to revisit your sketch.

For a [full output rail](http://127.0.0.1:8078/stage?example=railStiffness), choose the fixed face in **Moving stage**. The opposite face moves. Use **Input placement & keep-outs** to set an external drive point or select a stack arrangement from the current design or sampled layouts. Limits on a piezo apply to both seat centers and optionally the stack angle.

Initial placement checks the resting outline and actuator pockets. Refined slotted stage checks also sample movement relative to keep-outs. Point design still requires a separate motion review. The [interface experiment](experiments/2026-12-14-interface-design.md) covers search limits, a blocked input and the effect of allowing one coordinate to vary.

## Move between workspaces

Switch between **Point design**, **Moving stage** and **Freeform builder** in one browser tab. Each workspace keeps its live edits, results and undo history while you switch. Use the workspace bar or browser Back and Forward. When you open several copies in the same workspace, the menu beside the workspace bar lets you return to any of them. Save projects before reloading or closing the tab. You can still Ctrl-click or Cmd-click a workspace link to open a separate session.

Use **Project → Save project** in any workspace to download one `.flexure.json` file with the open designs, selected candidates, source drawings, edits, analysis settings and previous results. **Project → Open project** opens it alongside the current project. Switch projects in the panel. Designs load as you visit them. Save manually before closing the tab. Undo history and in-progress solver jobs stay in the current session. **Save stage**, **Save brief** and the Builder composition download still write single-editor files.

### Compare an edited hinge with its source

1. Open the [3× slotted example](http://127.0.0.1:8078/stage?example=marginRail) and choose **Edit in Freeform**.
2. Open **Project**. Click a flexure on the map or select its name. The highlighted necks change together. Try changing the first 0.210 mm neck to 0.215 mm. Choose **Apply thickness**.
3. Choose **Recheck against source** to compare both plates with the original drive, load and fixed interfaces. **Open source copy** creates an independent Freeform copy of the starting geometry.
4. Save the project, reopen it in a fresh tab and recheck. The old comparison is historical. A fresh comparison uses the original recipe and checks the saved contour and actuator pockets when available. Moving a mount or changing a link length invalidates the linked model. An independent, single-input Freeform check only estimates linear beam behaviour.

**Point design** can send a selected design to **Freeform builder** with **Edit in Builder**. In **Moving stage**, choose **Edit in Freeform** to copy a generated mechanism as named, grouped primitives. You can edit individual bodies, links and flexures, compare them with the full-scale outline and save them as a Freeform composition. Angled corners and profiled links are approximate. Paired piezo seats become attachment points. Use **Tune flexures** in linked mode to retain paired drives and full-rail measurements.

With a linked piezo stage, drag **Free stroke** in the bottom bar. The range is ± the specified free stroke in mm. Positive commands extend the stack, negative commands contract it. The A/B readings in µm show predicted axial extension under the flexure load. **Rail travel** is the mean displacement away from the fixed edge. **Gain** divides that displacement by the commanded free stroke. **Deform** scales only the drawing. Click **0** for the rest position and attachment points.

The [piezo preview](experiments/2026-12-14-piezo-slider.md) uses the linked linear beam model with axial spring stiffness and configured mismatch. It assumes maintained contact and excludes payload. **Project → Recheck against source** runs plate checks. After edits beyond linked thickness changes, undo them or switch the drive selector to **Freeform** and define an independent input.

Choose **Trace in Freeform** to bring the outline and stack pockets into a blank canvas at the same dimensions. Add primitives over the locked reference, hide it, remove it or use **Reopen original** to rerun the original search and restore the selection. Traced drawings stay outside the saved composition. Editable stage copies save a link to their generating requirements, the lock selection and tuning settings.

## Design for force and travel

Open [Force & travel](http://127.0.0.1:8078/builder#force-design) in Freeform and choose **Search dimensions**. The first two studies use 3 mm sheet, fixed mounts and an ideal vertical guide that keeps the apex upright.

- **Latch** searches for two locally stable unloaded positions and a first force limit. Try 6 ± 0.3 mm spacing and 100 ± 5 N. Under **Reference toggles**, the 4 and 7 mm rise examples lose stability before their apparent switching peaks.
- **Clamp, preload & gravity → Constant-force clamp** searches for a flat drive reaction across the specified interval. Try 100 ± 5 N from 1 to 2 mm. The dashed curve removes the parallel spring. Change the tolerance to 1.5 N and choose **Recheck saved dimensions** to see how mesh refinement affects the verdict.

Close the panel and use **Project** to save both studies with their targets, dimensions and curves. After reopening, choose **Recheck saved dimensions** for a fresh verdict. **Open toggle in Freeform** copies only the blades and anchors. Edits to that copy leave the guided study unchanged.

These are [experimental nonlinear beam predictions](experiments/2026-12-14-force-design.md). The guide and spring are external. Switching dynamics, capture, cyclic hysteresis, yielding and plate clearance remain unverified.

### Three-position detent

Open the [detent study](http://127.0.0.1:8078/builder#detent) and click **Size pair**. Two opposed toggles share a compression spring. An ideal linkage takes their midpoint as the output. Click **Up**, **Centre** or **Down**, or scrub the slider. Switch to **Stored energy** to see where the mechanism can rest without an external drive force.

The defaults target a 1.25 mm step and 20 N peak effort. Change **Push & brake limit** to 15 N and choose **Check these dimensions**. The mechanism retains its three local minima, but the specified drive cannot control the transitions. The model requires position control and braking in both directions. The spring, guides and midpoint linkage still need physical design.

### Self-guiding detent plate

Open [Self-guiding plate](http://127.0.0.1:8078/builder#detent-plate) and click **Find plate**. Two rows of leaves guide each shuttle. Watch the motion through all three positions, then choose **As cut** to see the unloaded outline. The example uses a 600 MPa beam stress limit for comparison. Set a limit appropriate to your material. Enter 7 in **Use stock** to adjust the span for 7 mm sheet.

**Find plate** starts from the step and effort targets. **Search from this pair** uses the edited reference dimensions instead. **Check this multiplier** evaluates a single span. Try 1.5 mm end margin on the selected example. The shuttle hits the frame, and the DXF becomes unavailable.

The [plate experiment](experiments/2026-12-14-detent-carriage.md) checks two beam meshes and sampled gaps. **Nominal DXF** contains the frame, eight leaves and two shuttles in one plate. The compression spring, its seats and the output linkage still need physical design. The drawing omits kerf compensation, threading holes, mounting details and corner radii.

### Preload and gravity compensation

Open [Preload spring](http://127.0.0.1:8078/builder#preload) to specify installed compression, further travel and the desired force band. Open [Gravity compensation](http://127.0.0.1:8078/builder#gravity) to enter moving mass, installed travel and lift and lowering strokes. Choose **Search dimensions**. The net force is upward support minus weight. The model assumes a direct connection and an externally controlled position. A small net force alone cannot establish that the released load will stay in place.

### Remote-centre pivot

Open the [pivot study](http://127.0.0.1:8078/builder#pivot) and choose **Check pivot**. Scrub the angle to compare geometrically aimed leaves and a pair aimed to correct the centre at rest. The limit applies to displacement of the chosen virtual point on the moving body. The separate instantaneous centre plot shows where the rotation axis moves. Try ±0.5° with a 0.0044 mm limit, then ±5° with a 0.02 mm limit.

**Project** preserves the application inputs. Recheck a saved detent or pivot to obtain current results. The original guided pair and pivot use ideal constraints and have no plate export. See the [application study and controls](experiments/2026-12-14-application-studies.md) for reproduction and limitations.

### Switching and hysteresis

Open [Switching & hysteresis](http://127.0.0.1:8078/builder#cycles) in **Force & travel**. Choose **Switching example** and **Run cycle**. Switch the plot from **Drive force** to **Apex travel** to see how far the apex moves during each jump. Select **Stiff drive** and run again. Both examples use the same toggle. You can also select a saved latch or clamp from the other tabs.

The command moves the far end of a push-pull drive spring. The default 20 N/mm drive predicts jumps at 3.92 and 2.76 mm of command, with 49.74 mJ of drive work per cycle. At 80 N/mm the predicted return path retraces the loading path. The model assumes capture after each jump. These are uncalibrated estimates, and the actuator and guide matter.

Use **Choose CSV** for a recorded cycle, or try either synthetic example. Mechanical data give signed work in mJ. Piezo data give the largest displacement gap at equal voltage in µm. **Download simulated drive CSV** produces a mechanical example you can import. The project saves the accepted CSV, its file name and the drive settings. Reopening recalculates imported metrics and requires a fresh simulation.

See [CSV examples, checks and limitations](experiments/2026-12-14-switching-cycles.md). To compare with the drive model, measure force and displacement at the same drive port and match the load, stiffness and command range.

### Inspect an unguided toggle

[Open the legacy toggle](http://127.0.0.1:8078/builder#bistable) and toggle **2nd equilibrium**. The apex can rotate here. The default second equilibrium at 6.12 mm is unstable. To change the span or rise, open **Generate** and choose **Bistable** under **Synthesize from a goal**. See the [two-rise comparison](experiments/2026-12-14-bistable-equilibria.md) for the distinction between a peak and an unloaded position. For a script, `verify_bistable` and `/api/builder/bistable_states` also give the peak beam stress along the snap (`max_path_stress_mpa`) and the displacement where it occurs, which is usually between the two unloaded positions. `trace_end` and `traced_u_mm` name the same end: the second unloaded position when the trace reached it, otherwise the last solved state. After the second position the solver runs on to its step budget; `solver_end_u_mm` and `solver_steps` give that extent. If `trace_end` is `step_budget`, the trace stopped before a second unloaded position. Raise `max_arc_steps` (`?max_arc_steps=600` on the route). `bistable_result` sums up the search: `bistable` when a stable second position was found, `not_found_within_limits` when the trace found none, and `unresolved` when the trace failed or a position could not be classified. When the path returns to zero force more than once, the first stable position is reported. `not_found_within_limits` does not show that a design is not bistable, because the trace follows one path to a finite length. Raise `max_arc_steps`, or in Python lower `arc_length_ds`, to look further. The stress has no concentration factor at the blade roots.

### Trace the force against the input

In Freeform, run **Validate**, then choose **Trace curve** under **FORCE · DISPLACEMENT** in the result card. The trace gives the input force at each step up to the declared stroke of the input anchor that the audit drives, or 1 mm when none is set. With several inputs, the card names the driven one; the others are left free. The output is unloaded. It uses the audit's beam model, mounts, pivots and material. An arc-length solver follows the path past a force maximum, so a snap, a flat-force band or a falling force shows up. **+** drives the input in the direction the audit uses, and **−** drives it the other way, for example towards a snap. The card shows a plot and a table and offers a CSV download. Script it with `POST /api/builder/force_curve` and `{"composition": …, "direction": 1, "n_points": 40}`.

**Force (current − pinned)** compares signed forces along the selected drive at the shared input. For example, −2 N on the current trace and +1 N on the pinned trace give −3 N. The difference appears only where each trace has exactly one crossing. When a trace folds back, inspect the individual readings instead.

**Output (current − pinned)** compares signed travel along the same model axis at the shared input. For example, a current output of 0.3 mm and a pinned output of 0.5 mm give −0.2 mm. Check that the named anchor still represents the same measurement point after editing. Both traces need the same output anchor ID and linear axis, one crossing each and two available readings. You can still compare forces if the outputs differ.

Choose **Pin trace**, edit the design or change the point count, then validate and trace again. The solid curve is current and the dashed curve is pinned. The driven anchor ID, axis and direction must match. **Clear pinned trace** removes the reference. Reloading the page also clears it.

**Shared range** shows the input interval reached by both traces. The cursor starts halfway through that interval, even if one trace stops early. For example, traces reaching 8 mm and 1 mm from zero open at 0.5 mm. A fold can put the largest input before the final step. If the traces meet at only one displacement, the cursor starts there. With no overlap it starts at the first current sample and the card reports **No shared input**.

Type a displacement in **Shared input** or move the slider to inspect force in N and output travel in mm. **Current end** and **Pinned end** jump to the last sample of each trace. On a folded path this can differ from the largest displacement. Enter a value within the combined input range. The small tracks show signed displacement along each indicated output axis on a common scale. The tick marks zero. Each crossing of a folded curve appears in path order. Values between adjacent steps are linear estimates. Beyond a trace’s reach the card shows **outside trace**. Check both stopping reasons and half-step checks before interpreting a difference. A force zero alone does not establish stability.

**Previous sample** and **Next sample** move to the nearest lower or higher input recorded by either trace. When retracing with more points, the buttons group ordinary samples within one billionth of the combined input span to skip rounding noise. Trace ends, turning points and repeated inputs keep their exact positions. The underlying data and manual input stay unchanged. At that input the card still shows every crossing in trace order. The other trace may have an interpolated reading or show **outside trace** if it stopped early.

Each trace runs twice, the second time at half the step. The card warns if the peak force changes by more than 1 %, and reports the check as inconclusive if the half-step trace stops or ends before the peak. Near a force maximum the path can branch, and a coarse step can follow the other branch at both step sizes. On the [plywood switch](../examples/plywood-bistable-switch-3mm.flexure.json), driven down over 8 mm, 80 points give the 35.79 N peak and the 7.15 mm zero-force crossing that its check script reports. At 16 points both steps follow a branch with a 37.02 N peak. When the force falls, retrace with more points and compare. A zero-force point is a crossing, not a confirmed stable state. The trace models no contact, friction, hysteresis or plate effects.

When a trace visits the same input more than once, read the numbered crossings in order. **Input increasing** and **input decreasing** follow displacement along the selected drive, including a reverse drive. **Input maximum** and **input minimum** mark local turns at sampled points. **Repeated input** means consecutive samples share that displacement. An **isolated sample** has no adjacent valid step. These labels describe the sampled path and give no evidence of stability.

## Read Freeform strength checks

For an isolated blade, hinge, lever or cross-spring pivot, a converged solve can still fall short of the target. The isolation check requires the achieved output magnitude to be within 5% of the requested travel or rotation. At the final state, it adds bending and absolute axial stress on each element and compares the largest sum with the material limit. The result retains bending alone for comparison. An isolated plywood module cannot establish grain alignment, so check the assembled design with the correct sheet thickness and orientation.

The tolerance study uses a separate linear bending estimate. A stress requirement can tighten the weakest material limit. A higher target, including the preset steel value, cannot raise it. Inspect the returned `spec.max_stress_mpa` for the effective limit. Unknown strength prevents a yield estimate.

## Use your own material in Freeform

**Material** in the left panel sets the material of every flexure. For published values of common sheet stock with their sources and test conditions, see [Sheet material data](materials.md). The fatigue values of annealed 304 and SAE 1008 sheet are shown for reference only. The app calculates no fatigue life or margin from them.

Choose **Define…** to enter your own. Only Young's modulus is required. Give each value a status (**measured**, **published** or **estimated**) and a source. Leave a value empty if you do not know it. No value from another material replaces it.

| Missing value | Result |
|---|---|
| Yield stress or strain limit | Motion, force and stress are solved. The design stays unchecked, and manufacturability is not run |
| Poisson's ratio | No 3D out-of-plane, plate modal or coupling check |
| Density | No natural frequencies |

Strength is a yield stress, or a strain limit in percent. With a strain limit the stress limit is E × strain. A fatigue stress needs its conditions (cycles, stress ratio, specimen). It is shown for reference only, and no life or fatigue margin is calculated for a user-supplied material. Enter the sheet thickness that the values belong to, and the result warns when the design uses another thickness.

**Validate** lists the values with their status and source under **User-supplied material**. The designer does not check them. The model is isotropic and linear elastic, so it does not cover grain, ply layup, creep or moisture.

The definition is saved with the project. Its id includes a hash of the values, so **Edit…** makes a new material and leaves other designs unchanged. A file whose definition was edited by hand is refused. For a script, `POST /api/builder/materials` checks a definition and returns it with its id:

```json
{"name": "Test sheet",
 "E_mpa": {"value": 10000, "status": "estimated", "source": "example only"},
 "strain_limit_percent": {"value": 0.5, "status": "estimated", "source": "example only"}}
```

Put the returned `definition` in the composition's `user_materials` list and its `id` in each flexure's `parameters.material`. In Python, use `user_material` from `flexure_designer_gen3.builder.user_materials`. Point design, the linked-stage tuner and the MCP server do not accept user-supplied materials.

### Plywood (experimental)

**Birch plywood 4 mm, 3-ply (experimental)** in the **Material** list is a first estimate for in-plane motion, force and stress. It treats the sheet as one isotropic material with the modulus along the face grain. The values come from the *Handbook of Finnish Plywood* (Finnish Forest Industries Federation, 2002):

| Property | Value | Status and source |
|---|---|---|
| Young's modulus, along the face grain | 10,694 MPa | Published mean, tension and compression, Table 3-2, p. 19 |
| Stress limit, along the face grain | 31.8 MPa | Published characteristic compression strength, Table 3-2, p. 19. Not a design value |
| Density | 680 kg/m³ | Published mean, Table 3-1, p. 18 |
| Panel shear modulus | 620 MPa | Published mean, Table 3-7, p. 20. For reference only |
| Poisson's ratio, fatigue | Unknown | No value is used |

- **Stock.** The values belong to 3-ply sheet from 3.5 to 4.1 mm thick (Table 2-3, p. 16). Set the sheet thickness of each flexure to the measured value. The mean is 3.6 mm. With another thickness or ply count, the result warns that motion and force are extrapolated, and strength is not checked. Nothing is scaled. There are no values for 3 mm sheet.
- **Face grain.** Every flexure is assumed to run along the face grain. If the sheet orientation is fixed, choose **Edit…** and enter the face-grain angle counterclockwise from +X. For example, 90° and −90° both describe vertical grain. The check compares every blade axis to the grain using the existing 1° direction tolerance. This tolerance groups directions in the model and has no physical validation. A mismatch withholds the strength check. With a specified sheet angle, the report names each misaligned module and gives its largest offset from the face grain. For example, a vertical blade on a sheet set to 91.01° is 1.01° off grain. A crossed pivot can have several blade directions, so the check uses every beam element before reporting the largest offset. With the field blank, the app suggests the midpoint of the blade directions only when all axes fit within a single 1° span, including across 0°/180°. If the axes are unreadable, the strength check is unavailable.
- **Compare flexures.** In Freeform, expand **Plywood values and sources** in the validation card. The **Maximum offset from face grain** table lists every measured flexure by module ID, including aligned ones. The same table appears in the exported requirements report. A crossed pivot gets one row showing its largest offset. If the sheet angle is unset or the flexure directions are unavailable, the table is omitted. Read the stock warnings alongside the angles.
- **Report data.** In Python, each plywood entry from `plywood.material_reports(comp)` includes `grain_offsets_deg`. It maps blade module IDs to their largest unsigned offset from the specified face grain, from 0° to 90°. Aligned blades are included. A vertical blade with grain at 91.01° reports about 1.01°. If the sheet angle is unspecified or blade directions are unavailable, the field is `None` (JSON `null`). The offsets describe geometry only.
- **Example.** Blades at 89.25°, 90° and 90.75° span 1.5°, so the app withholds the strength check when the field is blank. If the sheet has a known 90° face grain, each blade is within 0.75° of it and passes the direction check. Other stock requirements still apply.
- **Shear and out of plane.** The beam model leaves out shear deflection, which matters more in plywood than in metal. The 3D out-of-plane, plate ratio, plate modal and coupling checks are unavailable.
- **Tolerance samples.** A simulated sheet outside the source range counts as a stock failure in `fail_breakdown.stock`. It stays in the total sample count and contributes no predicted motion or stress. If no samples can be solved, the report withholds the yield estimate. A stock failure means the material data do not apply. It does not establish that a physical part would fail.
- **Life.** No fatigue life or margin is given. Creep and moisture changes are not modelled.

A plywood design is never **verified**. The status stays **unchecked**, also when the stress is below the limit. No plywood part has been measured against this model.

For another plywood, choose **Define…** and enter the ply count that the values belong to and the ply count of your sheet. Poisson's ratio is refused for plywood.

## Read the Freeform Requirements check

Choose **Requirements → Check** to compare the design with your targets.
The resonance estimate covers in-plane motion with a free input and a
point mass at the output. A pass leaves out-of-plane payload modes unchecked.

Batch yield counts simulated samples that pass under manufacturing variation.
A nominal blade at the process minimum can fall below it when sampled.
The note under the results shows the passing count and counts by failed check.
One sample can fail multiple checks. Unsolved samples count against yield. **Export report** includes the same explanation.

## Compare grounded supports

Use the [grounded joint study](grounded-joints.md) in Python to compare pins, clamps, axis-aligned sliders and pins in straight slots on a Freeform frame. It reports motion and support reactions under a signed input force.

## Tune an edited design

[Try the slotted example with one link locked](http://127.0.0.1:8078/builder#tune-example). Click **Run tuning** to compare the original with a plate-guided proposal. Click a flexure on the map or in the list to lock or unlock it. Gold means fixed. **Apply changes** updates only the proposed thicknesses in one undoable step. Use **Save** to keep the result.

For your own design, choose **Edit in Freeform** or **Edit slotted links in Freeform**, then **Tune flexures**. The linked search accepts changes to blade thickness and keeps your original requirements. **Guide search with plate analysis** checks the original and up to two alternatives. With this off, **Verify plate** checks the quick proposal. **Download DXF** exports the checked nominal outline.

For a hand-built design or changes beyond thickness, choose **Freeform beams**. Provide mounts, one input and one output. This mode adjusts guided blades and notch hinges and uses a linear point-output estimate. **Refine** remains a separate geometry optimizer. [Read about the two models, results and limitations](experiments/2026-12-14-freeform-tuning.md).

For a stack between two moving ports, use the [linear paired actuator example](paired-actuator.md) to estimate the opposing loads and gain from prescribed gap change or from free stroke and stiffness in Python or on the command line.

## Set your process limits

In Freeform, the process follows **Export → For**. Under the **Validation** card, **Limits** shows the narrowest feature and the narrowest slot that process is assumed to make:

| Process | Built-in minimum feature and slot |
|---|---:|
| Wire EDM | 0.35 mm |
| Laser | 0.6 mm |
| FDM | 0.8 mm |

These are nominal screening values, not the limits of your machine. Enter your own, for example from a test coupon. **Reset** restores the built-in values. The limits are kept per process and saved with the project.

For **Slot plate — laser**, check the web and slot limits against your material and sheet thickness. DXF and SVG contain nominal contours. Set kerf compensation in CAM and check pierces, lead-ins, loose cutouts that could tip, and heat effects near thin webs. These checks remain with the shop even when the gate passes.

The download message counts internal contours in the final outline, including holes. Outer boundaries are excluded. When there are internal cuts, the message also locates the one enclosing the smallest nominal area. It gives the area in square millimetres and the lower-left and upper-right corners of the cut’s bounding box in plate coordinates (+Y up), even for an SVG download. Areas rounded to six decimal places in mm² are ordered by bounding box coordinates when tied. If the smallest contour matches a default or specified mounting hole, the message identifies it and also locates the smallest remaining cut after excluding all matching holes. If every internal cut is a mounting hole, the message says so. Use this location to inspect a small cutout in CAM. Area alone cannot predict tipping, and the other cutouts still need review. Your CAM strategy determines the pierce count. Scripts can read the same note in the `X-Flexure-Laser-Review` response header, independently of any `X-Flexure-Limit-Warning`.

The card reports two separate results. The status word is the mechanical result for the part as drawn. The **MANUFACTURING** row compares the part with the limits. **✕ below the limits** lists each blade, hinge or gap with its width and the limit. Only a design that passes both reads **✓ manufacturing-ready**. The slots of a slot plate are never drawn narrower than **min slot**.

You can continue below a limit. **Run plate FEA**, the **Realized FEA** view and the first-mode estimate solve the plate as drawn and say so. Remember that a blade your process cannot make may fuse or drop out, so the real part can behave differently from that solve.

To script it, add `process`, `min_feature_mm` and `min_slot_mm` to the query of `/api/builder/validate` or `/api/builder/export/{dxf,svg,3mf,stl}`. The validate response has `badge`, `manufacturing_ready` and `manufacturability_gate`. An export below the limits has an `X-Flexure-Limit-Warning` header. `/api/builder/plate_ratio` takes `"limits": {"min_feature_mm": …, "min_slot_mm": …}` in its body and returns `limit_failures`.

## Limit travel with a one-sided stop

The [one-sided stop example](output-stop.md) shows how a Freeform output first
touches a rigid or spring-backed stop, carries a reaction and releases under unloading. Run the study
in Python or on the command line with a composition JSON file.

## Export a Freeform design for 3D printing

In Freeform, choose a technique under **Export → For**, then **Download 3MF (3D print)** or **Download STL**. The file holds the same outline as the DXF of that technique, extruded to the sheet thickness. The outline lies in XY and the thickness runs along +Z, so each blade prints as a vertical wall that bends about Z. Each separate part becomes its own object.

The 3MF is in millimetres. It records the material name, sheet thickness and technique, but the material name does not change the print. The STL has no unit or material, so its file name gives the thickness and material, for example `flexure-3mm-petg.stl`. Neither file contains print settings. Choose walls, infill and layer height in the slicer.

For PLA and PETG, expand the warning count in the validation card. The model assumes isotropic material at 100% infill. The generic stiffness and yield estimates have no recorded print orientation. A passing fatigue margin only compares stress with a placeholder. It cannot establish cycle life.

The **Requirements** scorecard and printable report flag creep under constant load and loss of holding force at fixed deflection. The dynamics API returns these notes in `print_warnings`.

In **Requirements**, a PLA or PETG flexure leaves the fatigue target unassessed, even in a mixed-material design. If another target fails, the scorecard and printable report show **DOES NOT MEET REQUIREMENTS**. If all other targets pass, they show **INCOMPLETE**. For example, a small stroke can put the estimated stress below the placeholder endurance limit. That does not demonstrate infinite life. The dynamics API keeps the raw estimate in `fatigue` for comparison. Read `checks.fatigue.pass` (null here) and `checks.fatigue.reason` for the target decision.

For a flat blade bending in its own plane, compare the model with the X-Y column. Z describes loading across layers. The print notes include these typical values from Polymaker’s test specimens alongside the estimates used by the solver.

| Filament | Young’s modulus X-Y / Z (MPa) | Tensile strength X-Y / Z (MPa) |
| --- | --- | --- |
| [PolyLite PLA](https://wiki.polymaker.com/polymaker-products/more-about-our-products/documents/technical-data-sheets/pla/polylite-tm-pla) | 3426.9 / 3064.9 | 52.3 / 40.5 |
| [PolyLite PETG](https://wiki.polymaker.com/polymaker-products/more-about-our-products/documents/technical-data-sheets/petg-pet/polylite-tm-petg) | 2116.8 / 1898.7 | 50.8 / 42.8 |

These tensile strengths cannot establish the yield stress of your part. Rotating a part in the slicer leaves the solver inputs unchanged.

If the part carries a steady load, creep can increase its deflection. If a stop holds it deflected, stress relaxation can reduce its holding force. Freeform does not predict either effect or infer a sustained load from the stroke setting. See the Open University’s [introduction to polymer viscoelasticity](https://www.open.edu/openlearn/science-maths-technology/chemistry/introduction-polymers/content-section-5.3).

**Download 3MF + print notes (ZIP)** holds the same 3MF and a short `PRINT.md` for the design. The notes cover orientation, the wall loops that fill each flexure, the material values the app used, suggested settings and warnings, such as a flexure under 0.8 mm or a material that is not a print material. They are calculated from the design and no print has been tested. Enter the settings in your slicer yourself.

Export refuses a design whose flexures have different sheet thicknesses or materials. A single extrusion cannot represent both. The export adds no kerf, clearance or print compensation. If a blade or gap is below your [process limits](#set-your-process-limits), you still get the file, with a warning that names the width and the limit. Script the routes with `POST /api/builder/export/3mf?technique=…`, `/api/builder/export/print?technique=…` (the ZIP) or `/api/builder/export/stl?technique=…`, using the composition JSON as the body.

### Bolt an interior mount to the base

A mechanism grounded at an interior point, such as a central post, has no frame tab route. On a slot plate the piece around that mount is cut free and dropped, so **Validate** reports `mount_tab_blocked` and `dropped_piece`. The result card then offers **bolt it as an island?** for each such mount. It opens the mount's row under **Anchors**. Enter the hole diameter, the bolt head or washer diameter and the material to keep round each hole, then choose **Suggest holes**. The proposal changes nothing until you choose **Convert … to a bolted island** for that mount. To start with a bolted mount, use **Bolted mount** in the toolbar or set **Ground** to **bolted island** in the mount's row. You can also type, add or remove holes there. They move with the mount.

The slot plate keeps the island, cut as a separate piece with its holes, only when every hole passes these checks:

- the edge distance you set is solid island material all round the hole, away from slots and moving parts;
- the head or washer stays at least one slot width from every moving part at rest, the clearance the slots give;
- holes keep the edge distance from each other and from the frame holes. This includes the holes of other bolted mounts on the same island, where the larger of the two edge distances counts. Holes that overlap or touch always fail, also with an edge distance of 0.

Otherwise the plate drops the piece as before. The gate keeps `dropped_piece` and adds `bolted_ground` with the failed checks. An accepted island is an advisory `bolted_ground` note. The suggestion needs ground material near the mount. Blade roots that meet at a single point leave none. Script it with `POST /api/builder/bolted_island/suggest` and `{"composition": …, "anchor_id": "mount_1", "process": "laser", "head_diameter_mm": …}`. The defaults are a 3.2 mm hole, as the frame holes, and an edge distance of 2.4 mm, the ligament of those holes in the 8 mm frame band. They are not a fastener rule. Use the values of your bolt, washer and sheet.

## Try a moving stage

[Open the saved 3× slotted stage](http://127.0.0.1:8078/stage?example=marginRail). Its two stacks drive outward at 62°. Choose **Compare plates** to check the selected contour and the standard plate. The ring marks the smallest sampled clearance. Try 10 N under **Try preload per stack** to see a loss-of-contact warning, then run **Test a neck width tolerance** at ±10 µm. The two extra solves rebuild the necks with a common width error. Neither preview changes the saved brief.

For a service load, [start with unequal strokes and 0.1 N at the centre](http://127.0.0.1:8078/stage?example=loadedPair). Set the load under **Search limits** and relative seat tilt under **Piezo stack**. Positive load always acts toward the fixed face. Generate designs, open **Slotted plate & DXF**, then check the plate. The drive-only comparison and three separate 1 N tests remain visible alongside the combined forward and reverse results.

Under **Search scope**, **Explore dimensions across layouts** screens several mechanisms early and varies their dimensions before mesh refinement. Try the 2× example with **Lower drive force**, then type 15 into **Try a spread limit**. The comparison shows which of the same finalists remain eligible. The preview keeps the chosen design and original requirements intact. [Review the three benchmarks and model limitations](experiments/2026-12-14-stage-decisions.md).

Try the [20:1 external drive example](http://127.0.0.1:8078/stage?example=inputSupport). Choose **Generate designs** and look for **Drive point lateral motion**. The default limit is 5% of the input stroke. Set it to zero to skip that measurement as a constraint. The generator always rejects drives that depend on a single flexure for support. **Slotted plate & DXF** marks the external load point in blue. [See the input checks and simulation results](experiments/2026-12-14-input-guide.md).

Choose **New design** in Moving stage or [open the wizard](http://127.0.0.1:8078/stage?new=1). Enter the plate size, choose the fixed edge and pick an external actuator, a piezo stack, a pair, or a search across both stack counts. Enter the available input stroke and the wanted output travel in µm or mm. The wizard computes the ratio, lists eligible mechanisms and checks basic compatibility. Piezo travel is a nominal target based on free stroke. Actual travel depends on stack and mechanism stiffness. **Apply settings** fills in the editable sidebar. **Generate designs** also runs the search. Cancel or press Escape to keep your current work.

To compare different mechanisms, generate designs and open **Slotted plate & DXF**. Choose **Compare layouts** under **Search scope**, pick an objective and run **Compare layouts**. Expand the layout count to see what was screened and why candidates missed limits. [See the folded-guide comparison](experiments/2026-12-14-layout-competition.md).

For a compact plate, open the [2× outward stage](http://127.0.0.1:8078/stage?example=railStiffness) or [3× search](http://127.0.0.1:8078/stage?example=railStiffness3). Choose **Generate designs**, **Slotted plate & DXF**, then **Compare plates**. Toggle the original outline to see where material was added. **Edit slotted links in Freeform** copies the short flexible ends and thick centers. The additional stationary fill and fillets remain in the outline reference.

To search the slotted contours, select higher rotational stiffness, lower drive force or lower loaded travel spread and choose **Optimize plate**. The search compares up to ten shapes within the selected architecture. It can also vary orientation when the stage allows angle exploration. Choose a finalist to inspect its neck detail, compare its measurements against the standard slotted design or export that exact profile. **Save project** preserves the selected shape. Reopen the slotted plate panel and rerun **Compare plates** to check it again. [See the search results](experiments/2026-12-14-stock-search.md).

The kerf field checks planar access. The DXF and SVG contain nominal closed contours in millimetres. Review radii, compensation, threading, workholding, preload, full-stroke clearance and local stresses separately. [See the original comparison](experiments/2026-12-14-slotted-stage.md).

Try [automatic 2×](http://127.0.0.1:8078/stage?example=autoRail) or [automatic 3×](http://127.0.0.1:8078/stage?example=autoRail3) with a 1,500 N·m/rad rotational stiffness minimum. Choose **Generate designs**, then **Run plate cross-check**. The red dots show where the cranks connect to the moving face. **View inward drive** shows the matched reversal. To fix the angle at 67°, use [Compare directions at 2×](http://127.0.0.1:8078/stage?example=railStiffness). The stiffness target is under **Search limits**. See [measurements and limitations](experiments/2026-12-14-stage-drive-search.md).

[Compare piezo transmissions](http://127.0.0.1:8078/stage?example=pairedCrank) keeps both stacks at 67° and lets the search try straight links and pivoted levers. [Guided piezo cranks](http://127.0.0.1:8078/stage?example=crankAmplifier) explores angles for 3× gain. Choose **Generate designs** and **Run plate cross-check**. Green shows the levers and gold shows the moving seats. See [measurements and limitations](experiments/2026-12-14-paired-crank.md).

Open [Design a stage](http://127.0.0.1:8078/stage) for a fixed base and a continuous moving face. Choose the fixed side and press **Generate designs**. The first example asks for a 15:1 reduction and at most 25 µm/N of variation in travel across the face. The generator can add end guides to resist loads near the corners. Choose a candidate in **Compare**, then **Run plate cross-check** and expand **Moving-face load tests**.

[Compare piezo seats](http://127.0.0.1:8078/stage?example=guidedPair) searches paired stacks with a 2 µm transverse motion limit. Choose **Generate designs**, then **View direct seats** to compare the same angle and rail guides. The gold parts are the guided seats. **Run plate cross-check** also shows a beam estimate for unequal stack strokes. See [measurements and limitations](experiments/2026-12-14-guided-pair.md).

Use [Explore arm angles](http://127.0.0.1:8078/stage?example=angledArms) to compare a folded reducer with horizontal and inclined arms. [Explore paired piezos](http://127.0.0.1:8078/stage?example=inclinedPair) searches the angle of two stacks driving a common rail. Under **Mechanism**, choose **Explore angles** with **Automatic** to include the pair in a piezo search. Check transverse motion at each seat before interpreting gain. See the [angle comparison](experiments/2026-12-14-lever-directions.md).

Try the [automatic 3× piezo search](http://127.0.0.1:8078/stage?example=autoAmplifier). Choose **Generate designs**, then **Find first plate match**. The editor checks ranked beam matches in order and selects the first that meets the available plate limits on agreeing meshes. Inspect the other candidates under **Compare**. The [transverse piezo](http://127.0.0.1:8078/stage?example=transverseAmplifier), [nested guide](http://127.0.0.1:8078/stage?example=nestedGuide) and [four-lever cascade](http://127.0.0.1:8078/stage?example=cascadedReducer) examples target specific architectures. See the [comparison and limitations](experiments/2026-12-14-stage-evolution.md).

Try **Internal piezo** to model an expanding and contracting stack between two seats. **Save stage** stores settings and a preferred result. Reopening repeats the search. **Download results** includes the checks you ran. See the [connected-stage experiment](experiments/2026-12-14-connected-stage.md) for modeling limits.

## Try a point design

Open the [3 mm aluminum guide](http://127.0.0.1:8078/studio?example=aluminum) or load its [saved brief](../examples/guide-6061-laser.flexure.json). Under **Stock & process**, choose a material and process and optionally fix the thickness. Metal options include spring steel, 6061-T6 aluminum, annealed 304 stainless and SAE 1008 hot-rolled sheet. Available processes are wire EDM, laser cutting and FDM. The 304 and 1008 entries record the status (measured, published or estimated), source and test conditions of each property. Neither has a supported endurance value, so fatigue life and the audit's fatigue margin are unavailable. This also applies to a design in which only one flexure uses one of them or a user-supplied material, and the result names those flexures. Static checks still run. Results show the fatigue data for reference only: 180 MPa for 304, an estimate (0.35 × minimum tensile strength), and 112 MPa for 1008, the lowest stress among tests that lasted 2 × 10⁵ to 8.2 × 10⁵ cycles. Point design does not check fatigue. Clear the thickness to search available depths. Older briefs default to steel and wire EDM. When changing materials, review the stress limit under **Performance limits**.

For a printed part, choose **PLA** or **PETG** and **FDM** under **Stock & process**. Review **Max. stress** before generating. The registry uses nominal yields of 50 MPa for PLA and 47 MPa for PETG. Changing material leaves your requested limit in place and the form flags values above that yield. Material and process are independent, so check that the combination matches your fabrication plan.

FDM screens for a minimum web and slot of 0.8 mm. The models assume isotropic 100% infill and do not account for print orientation, creep, stress relaxation or cycle life. Verification checks the requested mechanical limits on that model. Use **Edit in Builder** to carry the FDM slot plate into Freeform and review the [print notes](#export-a-freeform-design-for-3d-printing).

Laser cutting uses an assumed 0.6 mm minimum web and slot. The outline has no kerf compensation. See the [steel comparison, width coupon and measurement protocol](experiments/2026-12-17-guide-stock.md).

For a reducer, **Coupler width** under **Stock & process** sets the blade that links the two levers. Leave it on Auto and the search tries 0.4, 0.5, 0.6, 0.8 and 1.0 mm, skipping widths below the process minimum. Enter a width to lock it. The results table shows the coupler width of each design, and the checks compare it with the process minimum. A wider coupler adds stiffness in the plane faster than out of the plane, so it can raise the input force and lower the Z / Y stiffness ratio. A design saved before this option restores with its earlier coupler: 0.4 mm for wire EDM, and the hinge thickness but at least 0.6 mm for laser cutting. For FDM, a missing coupler width defaults to the hinge thickness or 0.8 mm, whichever is larger.

Open [Point design](http://127.0.0.1:8078/studio), or compare the compact [folded 10:1](http://127.0.0.1:8078/studio?example=folded10) and [folded 15:1](http://127.0.0.1:8078/studio?example=folded15) presets with the [straight 10:1](http://127.0.0.1:8078/studio?example=10to1) and [straight 15:1](http://127.0.0.1:8078/studio?example=15to1) references.

1. Choose **Design for me** above the blank plate. Studio uses the envelope, axis, stroke, ratio and performance limits to place both motion ports and supports, compare layouts and size the mechanism. Try the default 15:1 target first.
2. To fix the motion ports yourself, choose **New sketch** and click twice on the plate. Studio starts optimizing when you place the second point. Drag to adjust a point, then choose **Optimize designs**. Dragging a support locks both supports. Use **Fixed A/B** and **Generate designs** to size the mechanism while holding all four points fixed. The **Mounting hole** tool edits the bolt pattern separately.
3. Use **Beam motion** to scrub or play the displacement at true scale. Zoom in for small motions. Set absolute stiffness and rotation requirements under **Stiffness and rotation limits**.
4. Choose **Run verification**. Allow about a minute for the local solver. Inspect the plate ratio, the beam ratio at stroke, stress, drift and any warnings. Download the simulation report for the inputs and numerical evidence.
5. Export the passing geometry as SVG or DXF in millimetres. Editing a constraint requires a fresh check. **Save brief** records the actual four points and selected dimensions. Reopening evaluates that exact size with fixed points. Use **Edit in Builder** to open an independent copy in the manual editor or **Builder JSON** for a downloadable composition. Builder uses its own analysis defaults.

## Placing the interfaces

With **Automatic supports**, the green area shows where the current layouts have room for the point you are placing. Place either motion port first. The area updates for the second port. For 1:1 motion the second point snaps to a line. Hover outside the area for a direction and distance. An invalid drop keeps the previous position. The estimate covers the frame, pivots and basic arm geometry. Run optimization and verification to check the actual mechanism, holes and performance.

On the default 130 × 52 mm plate with Y travel, try input (39, 16) and output (13, 34). With the output above the input, leave at least 15 mm below the input for the frame and first pivot. If the output is below it, leave 15 mm above the input. The first pivot can move closer to the input without moving either port.

Point coordinates are in millimetres from the lower-left corner. Hold Shift to drag along a single axis. With Y travel, try A (109, 13), B (69, 38), input (39, 19) and output (13, 34) on a 130 × 52 mm plate. At 15:1 or 10:1, the second lever comes back over the first. Both motion ports face left. For a straight cascade, put the second pivot between the coupler and an output farther to the right. Mirrored and reversed arrangements also work. Allow 11 mm around the mechanism for the frame. Changing to X travel rotates the entire layout clockwise.

For 1:1 motion choose the guide example. Its supports must align along the travel axis, and both motion ports must lie on the perpendicular bisector of the support pair. The separate Translation guide and Lever reducer tabs still accept dimensions and saved projects from the earlier workflow.

## Script the local server

The workspaces call the local server with JSON. A script can call the same routes while `uv run flexure-designer serve` is running. For Point design:

1. POST a brief to `/api/studio/search`. Each entry in `candidates` has a `thickness` and `depth` in millimetres, and an `arm` for reducers.
2. POST `{"spec": <brief>, "thickness": …, "depth": …}` to `/api/studio/verify`, adding `"arm"` for a reducer. Allow about a minute. The response has `status`, `checks` and `notes`.
3. If `status` is `pass`, POST the same body to `/api/studio/export/svg` or `/api/studio/export/dxf`.

A file written by **Save brief** holds the brief in `spec` and the selected size in `size`. Choose a candidate before saving, or `size` is `null`:

```python
import json, urllib.request

def post(path, body):
    request = urllib.request.Request("http://127.0.0.1:8078" + path, json.dumps(body).encode(),
                                     {"content-type": "application/json"})
    with urllib.request.urlopen(request, timeout=600) as response:
        return response.read()

saved = json.load(open("flexure-auto-project.json"))
body = {"spec": saved["spec"], **{k: v for k, v in saved["size"].items() if v is not None}}
result = json.loads(post("/api/studio/verify", body))
print(result["status"], [(c["label"], c["value"], c["unit"]) for c in result["checks"]])
if result["status"] == "pass":
    open("plate.dxf", "wb").write(post("/api/studio/export/dxf", body))
```

- Export answers 409 unless the exact same body passed verification in the same server process. The server keeps the last 32 passing designs, and a restart clears them, so verify again after a restart.
- Request bodies are strict. An unknown or misspelt key is rejected with 422, and the message names the field.

The indexer uses `{"family": …, "brief": {…}, "geometry": {…}}`, the same fields that **Project** saves for the Force & travel indexer study. POST it to `/api/builder/indexer` for the beam check, then to `/api/builder/indexer/plate`. The plate route streams one JSON object per line: progress lines with `status`, then the result in `plate`. `/api/builder/indexer/pack` returns the workshop ZIP only after the beam check and both plate meshes pass for that request. Otherwise it answers 409. `/api/builder/indexer/unverified` returns a ZIP with `UNVERIFIED.txt`, `unverified-nominal-mm.dxf` and `recipe.json` when the beam check passes and the plate check was not run or did not finish. It answers 409 after a plate pass or a finished plate miss.

## Use with an AI assistant (MCP)

`flexure-designer mcp` is a [Model Context Protocol](https://modelcontextprotocol.io) server on stdio. An assistant such as Claude Code can then run the Point design search, verification and export, the indexer beam check, the Moving stage search and plate cross-check, and build, edit and validate Freeform designs for you. The server calls the routes above inside its own process, so no `serve` process is needed and the results match the workspaces. Install the optional extra, then register the server from the project directory:

```sh
uv sync --locked --extra mcp
claude mcp add flexure -- uv run --directory "$PWD" --extra mcp flexure-designer mcp
```

| Tool | Route |
|---|---|
| `list_families`, `describe_brief` | Kinds, materials, processes and every brief and stage field with its unit and limits |
| `search_point_design(brief)` | `/api/studio/search` |
| `verify_point_design(brief, size)` | `/api/studio/verify`, with progress notifications |
| `export_plate(brief, size, format, path)` | `/api/studio/export/{svg,dxf}`; writes the file |
| `check_indexer(family, brief, geometry)` | `/api/builder/indexer` |
| `moving_stage_plan(spec)` | `/api/stage/plan` |
| `moving_stage_search(spec)` | `/api/stage/search`, with progress notifications |
| `moving_stage_check(spec, id)` | `/api/stage/check`, with progress notifications |
| `freeform_example(example_id)` | `/api/builder/examples` |
| `freeform_new(example_id \| composition \| width_mm, height_mm)` | Starts an editable Freeform design and returns its `design_id` |
| `freeform_get(design_id)` | The composition, port positions, joins and validation state |
| `freeform_force_curve(design_id, revision)` | Force in N and travel in mm from `/api/builder/force_curve`, with optional target scoring |
| `freeform_bistable_states(design_id, revision)` | Toggle equilibria, force trace and local stability from `/api/builder/bistable_states` |
| `freeform_add_module`, `freeform_update_module`, `freeform_remove_module` | Place a catalog module with its defaults; move, rotate or change its parameters; remove it with its connection records |
| `freeform_connect`, `freeform_disconnect` | Move one module so that a port meets another port or an anchor exactly; add or remove a connection record |
| `validate_freeform(composition \| design_id, process)` | `/api/builder/validate`, `/precision` and `/buckling`, as the builder's **Validate** |
| `model_limits()` | The Model limits section below |

The guide and its Model limits are also available as the resources `flexure://docs/guide` and `flexure://docs/model-limits`.

- Each result has a `validation` entry with the tier (**Beam estimate**, **Simulation**, **Beam check**, **Plate cross-check**, **Coupled beam audit**, **Linear precision** or **Reference**), the status and the workspace label, and a `caveat` that results must be confirmed before cutting.
- Export follows the rule above: it succeeds only after the exact same brief and size passed verification in the same MCP server process. Otherwise the tool returns the 409 message. Use an absolute `path`. The tool will not overwrite a file unless `overwrite` is true.
- Invalid briefs return the route's 422 message, which names the field.
- Results omit the drawing data used by the workspaces: the outline path, composition and motion frames. Open the saved brief in Point design to inspect the geometry.
- The indexer tool runs the beam check only. Run the plate check on both meshes in the Force & travel workspace.
- A Moving stage candidate `id` works only with the exact settings of the search that returned it, in the same MCP server process. Otherwise the check returns the 409 "Regenerate the stage" message. The slotted stock plate, its optimisation and the drawings stay in the Moving stage workspace.
- `validate_freeform` reports the builder's Validation card word (**Verified**, **Precision**, **Placement only**, **Invalid** or **Unchecked**). The modal and coupled-drive checks and the plate ratio stay in the builder.
- Every Freeform edit returns the whole composition in the builder's file format. Save it as JSON and open it with **Load JSON** in the builder. An edit is refused, with a message naming the module, port or parameter, if the builder could not load the result. A parameter outside its range is accepted, as in the builder, and reported in `notes`.
- Two ends are joined when they meet within 0.05 mm, as in the builder's audit. `freeform_connect` moves one module (never an anchor) so that they meet exactly. Moving a module can break other joins; each edit lists `joins_added` and `joins_removed`.
- A validation through `design_id` stays with the geometry it checked, as in the builder. A new name or group keeps it current. Any change of position, rotation, parameters, anchors or connections makes it historical: `builder_validation.verified` becomes false until `validate_freeform` runs again. Pass `revision` to refuse an edit when the design changed since you read it.
- Designs live in the MCP server process. Add or change anchors through the composition given to `freeform_new`.

### Compare Freeform revisions through MCP

Call `freeform_compare` with two to eight distinct designs from this session. For example, create two copies of `parallel_guide`, change the left blade on the second, then substitute their actual IDs and current revisions from `freeform_get` below.

```json
{
  "brief": {
    "stroke": 0.1, "ratio": 1, "tolerance": 5, "direction": "same",
    "max_force": 5, "max_stress": 150,
    "input_id": "drive", "output_id": "readout", "mounts": ["baseA", "baseB"],
    "input_axis": "x", "output_axis": "x"
  },
  "designs": [
    {"design_id": "freeform-1", "revision": 1, "process": "wire_edm"},
    {"design_id": "freeform-2", "revision": 2, "process": "wire_edm"}
  ],
  "objective": "force"
}
```

This requests 0.1 mm travel at 1:1 within 5%, up to 5 N and 150 MPa. Specify the intended process for each design (`wire_edm`, `laser` or `fdm`). A stale revision rejects the request. The tool evaluates each geometry afresh against the shared brief. Session designs have no saved brief, so each row lists the brief for rechecking.

The ratio is input travel divided by output travel. For 3× amplification use `ratio: 0.3333333333`. Both `max_drift` and `drift` are percentages of output travel. At 0.1 mm output travel, a transverse limit of 0.002 mm means `max_drift: 2`. Set `max_rotation_deg` in degrees and read `tilt` in µrad. Travel is in mm, input side motion in µm, force in N, stress in MPa and footprint area in mm². The cross and Z stiffness ratios are multiples of travel stiffness. Absolute stiffnesses are in N/mm.

Read `comparison.flags` and `comparison.ranking_note` first. Differences in stock, process, mounts, load or axes and unresolved estimates prevent ranking. Otherwise the fewest missed limits come first, then the lowest `force`, `stress`, `drift` or `footprint`. Even the first design may miss a limit. This beam estimate leaves validation unchanged and cannot authorize export.

### Trace a Freeform design through MCP

Start with `freeform_new` and `{"example_id":"parallel_guide"}`. Pass the returned ID and revision to `freeform_force_curve`. For example, if the first design is still at revision 1, use

```json
{"design_id":"freeform-1","revision":1,"stroke_mm":0.1,"direction":-1,"n_points":40}
```

Omit `stroke_mm` for the declared stroke. The step setting `n_points` ranges from 2 to 400 and defaults to 40. To compare with a saved force target, pass its JSON object as `target`. Omitting `direction` uses the target direction or +1 without a target. Read `trace.target_score` separately from the step check.

Read `trace.points` in order. Force and input travel follow the drive direction. Output travel follows the indicated model axis. Check `trace.ok`, `reached_stroke`, `ended`, `step_check` and `notes` before using the samples. A stopped trace can contain useful points. If tracing fails, read `trace.reason`. A force zero alone does not establish stability.

A stale revision is refused. Read the design again with `freeform_get` before tracing the edited geometry. Tracing leaves validation unchanged and gives no export approval.

### Check a toggle through MCP

Pass the Freeform toggle composition to `freeform_new` as `composition`. Use the returned `design_id` and `revision` with `freeform_bistable_states`. The tool reads that revision without changing its validation or authorizing export.

Read `states.metrics.bistable_result` and `states.note` before using the shapes. The [unguided toggle](#inspect-an-unguided-toggle) can return `states.has_snap=true` with `second_state_stability` equal to `unstable`. The shape shows where force returns to zero. Only `bistable` indicates a locally stable second position in this beam model.

The trace always drives the input toward −Y regardless of its declared axis. Rotate a toggle that snaps another way before tracing. More steps cannot reverse the load. Check `states.metrics.max_path_stress_mpa` against `path_stress_limit_mpa`. A locally stable second position can require more stress than the material limit along the way.

If the direction is correct, the result is `not_found_within_limits` and `states.metrics.trace_end` is `step_budget`, try increasing `max_arc_steps` from 240 to 600 (allowed range 20–2000). A longer trace still follows one path. For `unresolved`, report the diagnostic and leave stability undecided.

### Ask an assistant to propose a guide

Start the loop yourself in a client connected to the local MCP server. In clients with MCP prompt support, choose `explore_parallel_guide`. Retrieving the prompt only prepares text. Review it before asking your assistant to run the tools.

The defaults match the example below. Pass arguments as strings. For example, `widths_mm="0.8,0.6,0.4"`, `budget="2"`, `max_force_n="4"` and `max_stress_mpa="120"` request the first two widths under 4 N and 120 MPa limits. Use distinct positive widths. The budget defaults to all supplied widths and cannot exceed their count. Rejected trials count toward the budget. These instructions guide the assistant. For a programmatically enforced trial count, use the local replay below.

If your client lacks a prompt menu, paste this request and adjust the limits before sending.

> Use the Flexure Designer MCP tools to explore up to three independent copies of parallel_guide. Keep the anchors, material, depth and right_blade fixed. For each freeform_new result, pass its revision to freeform_update_module and change only left_blade thickness_mm. Try 0.70, 0.45 and 0.40 mm in that order. Validate each design_id with wire_edm and read it back with freeform_get. Reject stale or incomplete evidence. At +0.10 mm X input require same-direction X output, 1:1 travel within 5%, at most 5 N input force and 150 MPa peak stress. Rank eligible designs by lowest input force. Report each ID, revision, evidence type and rejection reason. If a target is missing from the tool results, mark it unresolved. If the brief changes, start a new comparison. Stop at the budget. Do not claim a verified export or operate machinery.

#### Replay locally without an AI service

From the repository root, run the example with the MCP extra. It uses an in-process MCP client for edits and validation, then the local Freeform linear beam model to evaluate the brief. The script runs only when invoked.

A tool error during validation or read-back stops the command before it writes a report. For a completed replay, the command exits with status 1 if no trial produced a force estimate. Inspect `comparison.json` for the errors before retrying. If at least one trial was scored, the command exits successfully even when no design met the limits. For a partial run it also prints how many trials were scored. Only scored trials can be selected.

```sh
uv run --extra mcp python -m flexure_designer_gen3.proposal_loop guide-run --budget 3 --max-force 5
uv run --extra mcp python -m flexure_designer_gen3.proposal_loop tighter-run --budget 3 --max-force 3
```

If `freeform_new` returns a tool error, the replay records the error against that width with no design ID, revision or score. It tries the next width only if budget remains. For example, with a budget of two, a rejected start at 0.70 mm leaves one attempt at 0.45 mm.

Each run needs a new directory. Repeat `--width-mm` to replace the default list with distinct, finite, positive left-blade widths in trial order. Requesting the original 0.50 mm width counts as a rejected edit and receives no score. The budget defaults to the full list and must be between one and the number of widths. For example, this run records all three widths in `comparison.json` but tries only 0.45 and 0.42 mm.

```sh
uv run --extra mcp python -m flexure_designer_gen3.proposal_loop custom-run --width-mm 0.45 --width-mm 0.42 --width-mm 0.40 --budget 2
```

For the default widths, inspect `comparison.json` for the brief, locks, estimates and failed limits. At 5 N, the 0.70 mm proposal exceeds both force and stress limits. The 0.45 and 0.40 mm alternatives predict 3.83 and 3.35 N respectively. At 3 N all three fail and only the report is written.

Each trial starts from a fresh design ID at revision 1. The single left-blade edit must return the same ID at revision 2 with exactly the requested geometry. A missing or malformed starting guide or a reused ID stops the trial before editing. A rejected edit, unchanged revision or skipped revision stops it before validation. Each rejection uses one budget slot, receives no force score and leaves the replay free to try the next width.

The guide’s wire EDM minimum is 0.35 mm. A thinner blade or a blade extending outside the envelope gets a specific rejection in `comparison.json` and no score. Change the width before retrying.

A trial marked **stale or incomplete builder validation** uses one budget slot and receives no force score. The replay checks the design ID, edit revision and wire EDM validation against the builder read-back. The audit must be audit-valid and the validation labels must agree with the current geometry. The replay compares the geometry with a copy of the starting design changed only at the requested left blade width. The loop continues to the next width within budget. If the selected geometry or its validation changes on the final read-back, the replay stops before writing the project. Run the comparison again to obtain fresh evidence.

The replay checks the evidence behind the audit badge. The coupled solve must converge at the requested stroke within the guide’s input tolerance and report same-direction travel. The reported stress must stay within the audit ceiling, and the wire EDM geometry and process checks must pass. The separate linear comparison still applies your brief’s force and stress limits. A badge alone cannot qualify a proposal.

In **Project → Open project**, load `guide-run/selected.flexure.json`. Inspect the named ports and open **Tune flexures** to see the right blade locked at its original 0.50 mm. The project carries editable geometry and targets. Opening it triggers fresh builder checks. The stock example can trigger a frame fallback because its envelope is too small for the default frame margin. Inspect the realized outline before using the design. The ranking supplies no plate verification, physical evidence or fabrication approval.

If the local replay prints `Replay stopped`, the next line confirms that no files were written. The command exits with status 1 before creating the output directory, even if it already scored some widths. Retry the full brief after correcting the error.

## Model limits

- A guide has two blade roots and a folded parallelogram. A reducer has two pivots and a vertical coupler in its local Y-travel frame. Each family constrains the port layout. Changing axes rotates the layout and plate together. The search varies blade or hinge thickness, plate depth, the internal lever split and a reducer's coupler width. It samples a finite set of dimensions. A failed shortlist does not establish that the problem is impossible.
- A 15:1 reduction means 15 units of input for one unit of output in the same direction. Drift is lateral displacement divided by output travel. Stiffness is measured at the output with the drive free. Cross-axis and Z limits use multiples of travel-axis stiffness. Optional absolute limits use N/mm. Z stiffness comes from a 3D beam estimate.
- Ground markers identify clamped regions. Bolt holes change the plate geometry. The model does not simulate bolt contact, preload or fixture compliance. A bolted ground island is checked as geometry only. The beam audit still clamps the mount point, and the realized plate solve declines a plate with a bolted island. The solver checks a positive input stroke, with no external payload. Motion playback interpolates the linear beam solution.
- Verification compares nonlinear beam results at stroke with small-displacement, in-plane finite element analysis of the slotted plate. Stress is a corrected beam estimate. The actuator load uses the more demanding of the beam prediction and a plate-stiffness correction. Results are uncalibrated against physical parts. Export supplies cut outlines. Process planning, tolerances, material condition and service-life qualification remain separate.

For the evidence behind the checks and the remaining physical uncertainties, see [Validation](validation.md).

## Scoring a force curve target

The example targets in `examples/constant-force.target.json` and `examples/snap.target.json` specify signed force at input displacements. The interval is the full displacement range that must be covered. Each tolerance is the allowed force error at that point. On a folded trace, set `branch` to the zero-based branch to compare.

```python
import json
from pathlib import Path
from flexure_designer_gen3.builder.force_target import ForceTarget, score_trace
from flexure_designer_gen3.builder.force_curve import force_displacement_curve
from flexure_designer_gen3.builder.examples import get_example

comp = get_example("parallel_guide")
spec = ForceTarget.model_validate_json(Path("examples/constant-force.target.json").read_text())
trace = force_displacement_curve(comp, direction=spec.direction, stroke_mm=1.0)
report = score_trace(spec, trace)
print(json.dumps({key: report[key] for key in (
    "eligible", "rms_error_n", "max_error_n", "covered_mm", "unmet"
)}, indent=2))
```

This guide deliberately misses the 4 N plateau. It covers 0.2–0.8 mm with about 19.74 N RMS error and exceeds the tolerance most at 0.8 mm. Both example targets are synthetic.

Force sign is measured relative to the selected drive direction. The scorer linearly interpolates force and tolerance between points. It checks every knot of both curves and integrates squared error over displacement, so closer sample spacing does not give a region extra weight. Without tolerances the error still ranks candidates.

Use only results with `eligible` set to true for ranking. The trace must reach its declared stroke, pass the half-step check and cover the entire interval on the selected branch. A missing interval gives no RMS score. If the path reverses or jumps vertically, inspect `branches_mm` in trace order, select a branch and save the choice with `Path("target.json").write_text(spec.model_dump_json(indent=2))`. The score describes curve shape. Stability and mechanical verification require separate checks.

The local API accepts the same JSON object as the optional `target` field on `POST /api/builder/force_curve`. It defaults to the target direction and returns `target_score` alongside the original trace. Set `stroke_mm` to reach the interval if the current design permits it.
