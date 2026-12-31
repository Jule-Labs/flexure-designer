# Flexure Designer

Flexure Designer helps you design planar compliant mechanisms, which move by bending thin sections of material. Generate a guide or lever reducer from mounting and motion points, size a stage with a full-width moving face, or build and simulate your own mechanism in Freeform.

**Version 0.1.0 · Jule Labs research preview**

[Development roadmap](docs/roadmap.md) · [Open milestones](https://github.com/Jule-Labs/flexure-designer/milestones) · [How to contribute](CONTRIBUTING.md)

![The three-position indexer in the Freeform workspace](docs/images/indexer.png)

## Run locally

Use `uv` with Python 3.12 or 3.13. Run these commands from the project directory.

```sh
uv sync --locked --extra dev
uv run flexure-designer serve
```

Open [Start here](http://127.0.0.1:8078/studio#start) in your browser. The preview runs on your computer. Standard design, simulation and export workflows require no external service.

New to flexures? The [quick starts](docs/quickstart/README.md) explain [what a flexure is](docs/quickstart/what-is-a-flexure.md), walk through [your first part](docs/quickstart/first-part.md) in Point design and show how to [read the checks](docs/quickstart/reading-the-checks.md). Others cover the [Force & travel indexer](docs/quickstart/indexer.md), [a small X stage](docs/quickstart/x-stage.md) and the way [from file to part](docs/quickstart/from-file-to-part.md). The [glossary](docs/glossary.md) defines the terms the app uses.

### Installation options

The development setup above includes all solvers and tests. The base package supports beam calculations. Install `flexure-designer[plate]` for Gmsh meshing and plate verification or `flexure-designer[surrogate]` for the first-generation optimizer’s scikit-learn screening. The `mcp` extra includes plate support. On Ubuntu, install `libglu1-mesa libxrender1 libxft2 libxcursor1` for Gmsh.

The console command starts `flexure_designer_gen3.server:app`. The wheel retains the first-generation `flexure_designer` package for shared mechanics and historical imports, including the archive router in `flexure_designer.server_gen3`. The historical name `flexure_designer_next` refers to the second-generation density optimizer.

On macOS and Linux, `./server.sh start`, `status`, `logs` and `stop` manage the same local app on port 8078. The script uses the checkout’s `.venv` and checks the UTC process start time and command before stopping it. If the command matches but the recorded start time differs, the launcher preserves both identity files and refuses to signal or replace the process. Inspect the PID before restarting. If upgrading from a version that wrote only a PID, stop the old server with its original launcher first. On restart the last 4 MiB of the previous log are saved as `logs/server.log.prev`.

## Try a design

Open the [mechanism library](http://127.0.0.1:8078/studio#library) to preview nine designs. Choose **Edit in Freeform**, then open **Project** to lock a blade, revise the brief or compare an edit with its source. See the [guide walkthrough and model limits](docs/experiments/2026-12-17-library-revisions.md).

Try [Evolve](http://127.0.0.1:8078/builder#evolve) in Freeform to watch parallel guides move, pin a candidate and breed a new generation with selected blade widths locked. See the [experiment walkthrough and limits](docs/quickstart/evolve.md).

To compare two guide layouts, choose **Parallel guide → Edit in Freeform → Project → Compare guide families**. Select a goal and click **Compare guides**. Open a proposal as a new copy to keep your current design intact. See [guide search limits and examples](docs/family-library.md#fixed-interface-guide-comparison).

Try the [3 mm aluminum guide](examples/guide-6061-laser.flexure.json) with **Open brief** in Point design. See the [simulation results and width coupon](docs/experiments/2026-12-17-guide-stock.md) and [original guide study plan](docs/roadmap-2026-12-17.md). Run a [width study](docs/width-study.md) on a saved guide or reducer to see how fabrication variation affects the predictions.

- [Paired actuator](docs/paired-actuator.md). Load the opposed cantilevers in Freeform and calculate how the tips move under equal and opposite forces.
- [Three-position indexer](http://127.0.0.1:8078/builder#indexer). Play the motion, then compare the open frame and closed S-curve to see how the frame affects the predicted rest positions.
- [Folded 15:1 reducer](http://127.0.0.1:8078/studio?example=folded15). Explore a point design, run verification and inspect the cut outline.
- [Slotted moving stage](http://127.0.0.1:8078/stage?example=marginRail). Compare plate contours and inspect predicted travel, clearance and actuator load.

Save editable projects as `.flexure.json` files. Supported workflows export nominal SVG or DXF outlines for review. Numerical checks screen designs before fabrication. Review the [validation evidence and model limits](docs/validation.md) before relying on the results.

[User guide](docs/guide.md) · [Quick starts](docs/quickstart/README.md) · [Glossary](docs/glossary.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md)

## Use with an AI assistant (MCP)

`flexure-designer mcp` lets an MCP client such as Claude Code search, verify and export point designs, run the indexer beam check, search and plate-check moving stages, and build, edit and validate Freeform compositions with the local solver. Run these commands from the project directory:

```sh
uv sync --locked --extra mcp
claude mcp add flexure -- uv run --directory "$PWD" --extra mcp flexure-designer mcp
```

Every result has its validation tier and a reminder to confirm the part before cutting. Export works only after the same design passed verification. See [Use with an AI assistant](docs/guide.md#use-with-an-ai-assistant-mcp) for the tools and limits.

## Installation notes

The preview was tested locally on macOS. The locked Gmsh package also includes Linux x86-64 wheels for glibc systems. On Ubuntu install `libglu1-mesa` if Gmsh cannot load `libGLU.so.1`. CI also targets native Windows with Python 3.12. The interactive preview has not been tested there.

## Reference projects

Try the [editable ±15 µm example](examples/indexer-wide.flexure.json) with **Project** in the running app. Open **Force & travel**, then **Check these dimensions** to refresh the results.

- [Double parallelogram for 3 mm 6061 sheet](examples/double-parallelogram-3mm-6061.flexure.json): a folded two-stage guide (after Roy & Cullinan 2018) with about 7.8 mm straight travel. Open it with **Project**; the Freeform builder re-runs the audit. Predicted only, not yet cut or measured.
- [Watt straight-line linkage for 3 mm 6061 sheet](examples/watt-straight-line-3mm-6061.flexure.json): a four-notch Watt linkage in the proportions of Pavlović & Stojiljković. Open it with **Project**. Predicted only, not yet cut or measured.
- [Roberts straight-line linkage for 3 mm 6061 sheet](examples/roberts-straight-line-3mm-6061.flexure.json): a four-notch Roberts linkage after Stojiljković et al. 2025. Open it with **Project**. Predicted only, not yet cut or measured.
- [Indexer for 2 or 3 mm 6061 sheet](examples/indexer-2-3mm-6061.flexure.json): the wide indexer resized to 0.6 mm leaves for laser cutting. Open it with **Project**, then **Check these dimensions** in **Force & travel** for each sheet. Both sheets pass the beam check. In the plate check the 3 mm sheet passes, and the 2 mm sheet misses the requested 0.5 N return force in the up direction (0.36 N). Predicted only, not yet cut or measured.
- [Parallel guide for 3 mm 6061 sheet](examples/parallel-guide-3mm-6061.flexure.json): a 1 mm compound guide with 0.6 mm blades for laser cutting. Open it with **Open brief** in Point design, then **Run verification**. This is a spring-steel model approximation. The 3.32 N input force at 1 mm and the 400 MPa stress limit it passes belong to the steel calculation, not to 6061. Hand-scaled 6061 estimate: about 1.15 N and 68 MPa peak stress. See the [material note](examples/point-design-6061-note.md). Predicted only, not yet cut or measured.
- [Folded 15:1 reducer for 3 mm 6061 sheet](examples/lever-reducer-15to1-3mm-6061.flexure.json): the folded 15:1 layout with 0.6 mm hinges for laser cutting. Open it with **Open brief** in Point design, then **Run verification**. This is a spring-steel model approximation. The 15.04:1 ratio at stroke and the 4.57 % lateral drift carry over to 6061. The saved 750 MPa stress ceiling is the spring-steel preset, so the pass is not a 6061 check. The 1.31 N input force and 354 MPa peak stress are steel values. Hand-scaled 6061 estimate: about 0.45 N and 122 MPa. See the [material note](examples/point-design-6061-note.md). Predicted only, not yet cut or measured.
- [Spring work stop for 3 mm 6061 sheet](examples/spring-work-stop-3mm-6061.flexure.json): a small 1 mm compound guide with 0.8 mm blades, used as a compliant stop. Open it with **Open brief** in Point design, then **Run verification**. The force it shows is a spring-steel model result: about 11.19 N at 1 mm, checked against a 400 MPa steel stress limit. That is not a 6061 force. Hand-scaled 6061 estimate: about 3.9 N at 1 mm and 114 MPa peak stress. See the [material note](examples/point-design-6061-note.md). Predicted only, not yet cut or measured.
- [Scott-Russell amplifier for 3 mm 6061 sheet](examples/scott-russell-amplifier-3mm-6061.flexure.json): a notch-hinge Scott-Russell stage after Liu & Xu 2016. Open it with **Project**. Expected result: the 0.296 mm input stroke along +x moves the output 0.805 mm along −y, a gain of −2.72. The output moves opposite to the input. The audit observes this inversion but does not verify the direction, because no part of the design declares the expected sign, so the card shows **inverting · direction unchecked**. Compare the sign as well as the magnitude. Predicted only, not yet cut or measured.
- [Double-slider gripper for 3 mm 6061 sheet](examples/double-slider-gripper-3mm-6061.flexure.json): a monolithic gripper after Hao & Zhu 2019. Open it with **Project**. The audit measures only the right jaw tip, at (66.8, 14.1) mm, along x. Expected result: the 0.416 mm input stroke along +y moves that tip 0.544 mm along −x, toward the centre line, a gain of −1.31. The design is symmetric, so the left jaw should mirror it and the jaws close, but the left jaw is not measured. The audit observes the inversion but does not verify the direction, because no part of the design declares the expected sign, so the card shows **inverting · direction unchecked**. It also warns that the gain is 31 % above the simplified (PRBM) chain. That chain has no lever, so its gain is the 1:1 default, not an independent estimate. Predicted only, not yet cut or measured.

### Experimental PETG examples

Open the [parallel guide](examples/printed-parallel-guide-petg.flexure.json), [serpentine spring](examples/printed-serpentine-spring-petg.flexure.json) or [cross-spring pivot](examples/printed-cross-pivot-petg.flexure.json) with **Project**. The guide and spring use 10 mm deep blades, outside the 1–6 mm range validated for those modules. These simulations do not establish printed strength or fatigue life.

### Experimental plywood examples

Open the [4 mm three-ply birch guide](examples/plywood-parallel-guide-4mm.flexure.json) with **Project** in Freeform. It carries the experimental birch material and uses the handbook mean thickness of 3.6 mm for nominal 4 mm stock. The two 90 mm blades run along the face grain, 90° from +X. At 1 mm input travel, the isotropic model predicts about 0.844 N drive force and 8.03 MPa peak sum of axial and bending stress. These are preview calculations. Check your sheet thickness, ply count and grain direction before using them. The model omits shear deflection and provides no fatigue prediction.

The following examples are for 3 mm birch plywood cut on a diode laser. The designer's [experimental plywood material](docs/guide.md#plywood-experimental) belongs to 4 mm three-ply sheet and has no 3 mm values, so the audit uses aluminium (`Al6061T6`) as a stand-in with aluminium strength limits. The model estimates travel and strain under isotropic assumptions. Predicted forces scale with the assumed modulus. Scaling force by modulus does not check plywood strength, grain direction or moisture effects. See the [plywood note](examples/plywood-stand-in-note.md). Not yet cut or measured.

- [Parallel guide](examples/plywood-parallel-guide-3mm.flexure.json): two 90 mm blades with ±3 mm travel along X. Open it with **Project**. Run the blades along the face grain.
- [Push-to-open gripper](examples/plywood-gripper-3mm.flexure.json): a slider works two levers. Pushing it 1.3 mm moves the measured right jaw tip 4.76 mm outward. If the left jaw mirrors it, the gap opens by about 9.5 mm. Open it with **Project**. The 112 × 120 mm envelope is also the cut frame. Plate analysis reports a `not_articulating` warning and removes two enclosed offcuts. The [plywood note](examples/plywood-stand-in-note.md) lists what the aluminium audit can and cannot establish. Run the pivot leaves and links along the face grain.
- [Shuttle bistable switch](examples/plywood-bistable-switch-3mm.flexure.json): a bistability benchmark, with a shuttle on four inclined blades. Run `uv run python examples/plywood-bistable-switch-3mm.check.py`. The bistable verifier drives the shuttle down (−y) with 600 arc steps. It finds the snap and a second unloaded state about 7.15 mm down, which is stable in the in-plane beam model. The peak stress on the way is slightly above the yield of the aluminium stand-in, and the model has no yielding, friction or creep, so test a cut part before you rely on the second position. The ordinary Freeform audit drives the other way (+y) and reports `audit-failed`, as expected. Open it with **Project** to see the geometry.

## License

Flexure Designer is distributed under [GNU GPL version 3](LICENSE). Dependencies retain their own licenses. See [third-party notes](THIRD_PARTY.md).
