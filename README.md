# Flexure Designer

Flexure Designer helps you design planar compliant mechanisms, which move by bending thin sections of material. Generate a guide or lever reducer from mounting and motion points, size a stage with a full-width moving face, or build and simulate your own mechanism in Freeform.

**Version 0.1.0 · Jule Labs research preview**

![The three-position indexer in the Freeform workspace](docs/images/indexer.png)

## Run locally

Use `uv` with Python 3.12 or 3.13. Run these commands from the project directory.

```sh
uv sync --locked --extra dev
uv run flexure-designer serve
```

Open [Start here](http://127.0.0.1:8078/studio#start) in your browser. The preview runs on your computer. Standard design, simulation and export workflows require no external service.

## Try a design

- [Three-position indexer](http://127.0.0.1:8078/builder#indexer). Play the motion, then compare the open frame and closed S-curve to see how the frame affects the predicted rest positions.
- [Folded 15:1 reducer](http://127.0.0.1:8078/studio?example=folded15). Explore a point design, run verification and inspect the cut outline.
- [Slotted moving stage](http://127.0.0.1:8078/stage?example=marginRail). Compare plate contours and inspect predicted travel, clearance and actuator load.

Save editable projects as `.flexure.json` files. Supported workflows export nominal SVG or DXF outlines for review. Numerical checks screen designs before fabrication. Review the [validation evidence and model limits](docs/validation.md) before relying on the results.

[User guide](docs/guide.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md)

## Installation notes

The preview was tested locally on macOS. The locked Gmsh package also includes Linux x86-64 wheels for glibc systems. On Ubuntu install `libglu1-mesa` if Gmsh cannot load `libGLU.so.1`. Native Windows is unverified and the legacy archive verifier uses Unix file locking.

Try the [editable ±15 µm example](examples/indexer-wide.flexure.json) with **Project** in the running app. Open **Force & travel**, then **Check these dimensions** to refresh the results.

- [Double parallelogram for 3 mm 6061 sheet](examples/double-parallelogram-3mm-6061.flexure.json): a folded two-stage guide (after Roy & Cullinan 2018) with about 7.8 mm straight travel. Open it with **Project**; the Freeform builder re-runs the audit. Predicted only, not yet cut or measured.
- [Watt straight-line linkage for 3 mm 6061 sheet](examples/watt-straight-line-3mm-6061.flexure.json): a four-notch Watt linkage in the proportions of Pavlović & Stojiljković. Open it with **Project**. Predicted only, not yet cut or measured.
- [Roberts straight-line linkage for 3 mm 6061 sheet](examples/roberts-straight-line-3mm-6061.flexure.json): a four-notch Roberts linkage after Stojiljković et al. 2025. Open it with **Project**. Predicted only, not yet cut or measured.
- [Indexer for 2 or 3 mm 6061 sheet](examples/indexer-2-3mm-6061.flexure.json): the wide indexer resized to 0.6 mm leaves for laser cutting. Open it with **Project**, then **Check these dimensions** in **Force & travel** for each sheet. Beam check only: the plate check refuses this outline. Predicted only, not yet cut or measured.
- [Double-slider gripper for 3 mm 6061 sheet](examples/double-slider-gripper-3mm-6061.flexure.json): a monolithic gripper after Hao & Zhu 2019. Open it with **Project**. The audit measures only the right jaw tip, at (66.8, 14.1) mm, along x. Expected result: the 0.416 mm input stroke along +y moves that tip 0.544 mm along −x, toward the centre line, a gain of −1.31. The design is symmetric, so the left jaw should mirror it and the jaws close, but the left jaw is not measured. The audit observes the inversion but does not verify the direction, because no part of the design declares the expected sign, so the card shows **inverting · direction unchecked**. It also warns that the gain is 31 % above the simplified (PRBM) chain. That chain has no lever, so its gain is the 1:1 default, not an independent estimate. Predicted only, not yet cut or measured.

### Experimental PETG examples

Open the [parallel guide](examples/printed-parallel-guide-petg.flexure.json), [serpentine spring](examples/printed-serpentine-spring-petg.flexure.json) or [cross-spring pivot](examples/printed-cross-pivot-petg.flexure.json) with **Project**. The guide and spring use 10 mm deep blades, outside the 1–6 mm range validated for those modules. These simulations do not establish printed strength or fatigue life.

## License

Flexure Designer is distributed under [GNU GPL version 3](LICENSE). Dependencies retain their own licenses. See [third-party notes](THIRD_PARTY.md).
