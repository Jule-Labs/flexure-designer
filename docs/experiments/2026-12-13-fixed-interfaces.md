# Fixed interfaces and model agreement

## Question

Can a user size a guide or a positive reducer without moving the mounts or drive and output points? Can the application reject a design when a requested stiffness or transmission ratio is missed?

## Hypothesis

A bounded sweep of two existing families will produce useful alternatives while keeping the mechanical interfaces fixed. The calibrated compliant-body beam model should narrow the reducer discrepancy. Its default remains unchanged outside Studio.

## Controls

Use the S1 compound guide at 1 mm and the S3 two-lever reducer, each translated inside a fixed envelope. Compare anchors exactly, including the X-travel rotation. Require the actual slot plate to honor a custom bolt pattern. Check the out-of-plane stiffness floor separately from the benchmark, which reports that estimate without enforcing it. Require a stroke-matched beam result and a plate result in the requested signed ratio band. A missed limit or unavailable check must block export.

## Results

Local wire-EDM simulations with the compliant-body model, 1 mm positive Y input and spring steel, using the default frames and mounting pattern. Ratios are signed input divided by output. Values below are model predictions.

| Target | Thickness / depth (mm) | First output arm (mm) | Beam ratio at stroke | Plate ratio | Input force (N) | Z / travel stiffness |
|---|---|---|---|---|---|---|
| Guide | 0.35 / 6 | — | 0.9990 | 0.9981 | 27.96 | 3.22 |
| 10:1 | 0.60 / 3 | 8 | 9.9776 | 10.0553 | 3.35 | 0.914 |
| 15:1 | 0.60 / 3 | 6.02 | 14.8096 | 14.9233 | 3.38 | 0.930 |

All three passed their configured model limits and exported SVG and millimetre DXF. The reducer presets permit Z / travel stiffness down to 0.5. Both predict a softer Z direction and trigger the guide articulation advisory. These are poor choices where the output needs high out-of-plane rigidity. The 15:1 case uses the two-lever layout and does not reproduce the six mounts in the historical freehand design.

At 3 mm guide depth the unmodified benchmark can pass even though the Z stiffness multiple is below one. Studio blocks that result when the requested floor is three. The first reviewer found a ranking division by zero for process defects and premature stopping after repeated geometric failures. Both were corrected. The sizing search is discrete and can still miss a useful intermediate size. No calibration data was added.
