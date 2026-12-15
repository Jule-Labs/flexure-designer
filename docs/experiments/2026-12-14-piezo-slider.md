# 2026-12-14 — Freeform piezo stroke slider

**Status** · Landed

**Tags** · Stage, piezo, Freeform, linear beam

**Related** · [Project transfers](2026-12-14-unified-projects.md), [linked tuning](2026-12-14-freeform-tuning.md)

## Hypothesis

Freeform skipped the slider solve because diagonal stacks were represented by attachment points without a conventional input anchor. An independent X or Y input also drops the reaction seat and axial compliance of a single stack. Retaining the stage model allows a physically meaningful small-motion preview for both.

## Setup and method

Transfer the [3× slotted example](http://127.0.0.1:8078/stage?example=marginRail) or the [single-stack guide](http://127.0.0.1:8078/stage?example=piezo) using **Edit in Freeform**. The linked route rebuilds the selected recipe and checks the edited primitives before solving. It applies the original stack stiffness and mismatch to the stage beam model, including the neck profiles on a slotted stage. It caches the response in the editor at positive rated stroke. The slider scales that linear solution in either direction.

The display uses fitted rigid motions for each body and beam chord displacements for web outlines. Each actuator footprint follows its two pad translations. The numerical travel is the mean normal displacement of the nine rail stations. Gain uses free stroke in the denominator. The lateral readout uses the rail station with the largest absolute sideways displacement.

## Results

At 20 µm commanded free extension, the two identical stacks in the slotted example each extended 19.65 µm and mean rail travel was 50.737 µm. In the single-stack guide, the corresponding values were 19.93 µm and 19.928 µm. These values are simulated beam estimates.

For 5% mismatch, each computed extension plus incremental force divided by stack stiffness recovered its command of 20 or 19 µm. Automated tests cover open and profiled stages in all four orientations, coupled thickness edits, and rejection of changed anchors. Chrome tests exercise positive and negative travel, exact reset, a fractional slider step, project restore and switching drives.

## Analysis and limitations

The beam preview assumes maintained contact and no payload. A nonpositive estimated compression triggers a warning. A linear reversal cannot predict contact separation, hysteresis or snap-through. Visual magnification affects the drawing alone. Use the plate comparison for the cut geometry and service-load checks. A moved mount or altered link length needs a new model.

## Reproduction

Run `python -m pytest tests/flexure_designer_gen3/builder/test_stage_preview.py` and, with the local app running, `python scripts/ui_smoke/piezo_slider_smoke.py`. Set `STUDIO_BASE` if the server is on another port.
