# Evolving the drive train and guidance of a full-face stage

14 December 2026 · Implemented and tested in simulation. Physical qualification remains open.

## Hypothesis

Allowing the search to add, remove and rearrange complete branches, guide rows and transmission stages should expand the reachable motion ratios. A transverse piezo between moving seats could free up usable height. A return path through an intermediate guide could provide more travel in limited width. Compare the earlier 15:1 end-guided benchmark and new amplification examples at matched stack and envelope settings. Check the actual connected polygon separately from the beam graph. Report failures and limits as well as successes.

## Architecture choices

The stage layouts vary the transmission, rail guidance and actuator support. The prototypes use parallel blade pairs with floating returns and grounded bell cranks.

[PI's technical note on piezo guidance and preload](https://www.pi-usa.us/fileadmin/user_upload/physik_instrumente/files/TEC/PI-TEC72-Piezo-Actuators-with-Guiding-and-Preload.pdf) discusses guiding the stack and decoupling shear in lever drives. That motivated an explicit check for relative seat rotation and a second topology with a guided pad at each end of the stack. A scalar axial force calculation alone cannot establish contact across the width of a flat stack.

## Reproduce the automatic search

[Automatic 3× example](http://127.0.0.1:8078/stage?example=autoAmplifier) · [Earlier benchmark](2026-12-14-connected-stage.md)

1. Choose **Automatic piezo search · 3×** at `/stage` and **Generate designs**. The app starts with the top-ranked beam candidate.
2. Keep the 130 × 72 × 4 mm spring-steel plate, 10 × 6 mm stack, 20 µm free stroke, 40,000 N/mm stiffness and assumed 20 N balanced preload. The exploratory limits include 1 µm seat gap variation, 50 µm/N rail spread and 10% gain tolerance. The 3× target refers to travel relative to loaded stack motion. Output divided by free stroke can be smaller.
3. Choose **Find first plate match**. Each checked layout must meet the configured beam limits and the available linear plate limits. A disagreement between meshes disqualifies it from automatic selection.

Seed 87 produced 215 distinct candidate patterns across 11 viable topologies. The two sizing rounds and two structural rounds produced 25 viable structural edits. Six designs reached nonlinear evaluation. The top beam choice used a pair of folded levers on each side. Its plate meshes disagreed by 0.0112 µm/N on the center-loaded rail spread, beyond the 0.001 µm/N criterion. The next candidate used two transverse bell cranks with separately guided seats. Its plate check converged. The face traveled 55.10 µm for 19.725 µm stack expansion, a 2.79× gain. Incremental force was 11.02 N and predicted gap variation was 0.543 µm. This is the first passing candidate in beam order. Later candidates were left unchecked.

## Controlled comparison of the stack seats

![Two guided seats, a transverse stack and opposed cranks](artifacts/2026-12-14-stage-evolution/transverse.png)

The **Transverse piezo amplifier · 2×** preset uses 130 × 60 × 4 mm stock and a 30 × 6 mm stack. The winning pattern is `Pattern("transverse", 33.269, 0.61, 2, 8.396, 43.775, 0.49, 0.42, 0.36)`. To remove the seat guides, repeat `stage_check.isolated_check` with `replace(pattern, coupler=0.0)`. All other pattern and spec fields are identical. In the guided version, each pad is supported by two vertical blades and connected to its crank by a horizontal web.

| Plate estimate | Integral crank seats | Guided seats |
|---|---:|---:|
| Gap variation over 6 mm | 11.149 µm | 0.122 µm |
| Mean rail travel | 39.30 µm | 38.00 µm |
| Incremental force | 2.48 N | 3.17 N |
| Worst free-drive rail spread | 25.72 µm/N | 25.65 µm/N |

The change reduces the gap variation by about 99% at the cost of greater force and 1.3 µm less travel. The plate measures change in separation at the two ends of the contact faces by interpolating the four corner displacements. The beam estimates this from relative pad angle and stack width. The 1 µm example limit is an adjustable design assumption. It has no standing as a stack manufacturer's permissible tilt or a contact pressure criterion.

## Cascades and nested guides

![Four serial levers per side with a central transfer shuttle](artifacts/2026-12-14-stage-evolution/cascade.png)

| Preset | Stock in mm | Drive | Plate result |
|---|---|---|---|
| End-guided reducer | 130 × 52 × 4 | 1 mm external | 14.77:1, 21.88 µm/N worst spread |
| Axial piezo amplifier | 130 × 52 × 4 | 20 µm free | 61.3 µm travel, 5.62 N |
| Nested direct guide | 130 × 60 × 4 | 0.5 mm external | 0.500 mm travel, 14.19 N |
| Cascaded reducer | 180 × 76 × 6 | 0.2 mm external | 27.81:1, 1.15 N |

The end-guided winner arose by adding end blades and retuning the lever split. The earlier 15:1 plate had 22.25 µm/N spread. The improvement is small. A nested return applied to the earlier mirrored reducer instead missed the required cross stiffness ratio, with a plate estimate of 1.66 versus 5 required. A 130 × 95 × 4 mm four-lever design at 0.3 mm input had poor lateral stiffness and incomplete mesh agreement. The wider, thicker cascade example changes both stock and drive. It shows a feasible simulation for that architecture and provides no evidence of superiority on the original plate.

## Remaining limits

The search still operates within a bounded set of connected mechanisms. Stress and out-of-plane stiffness are beam estimates. The plate uses linear plane stress, sharp corners, ideal edge clamping and distributed pad loads. Stack preload is an assumed equilibrium. Neither solver establishes pressure distribution, side load, compression through a full cycle, contact stability or fatigue life. Independent rail loads have a free input. A useful next test would apply the payload and actuation together with the stack stiffness engaged. Fabrication export remains disabled for this experimental workflow.
