# Blade depth from 1 to 20 mm

17 December 2026 · Simulated · Physical measurements pending

`fixed_guided_blade` and `fixed_fixed_blade` warned above 6 mm depth. Printed flexures are often 10 mm deep or more. This note checks what depth does to the beam model, as asked in [issue 41](https://github.com/Jule-Labs/flexure-designer/issues/41).

## What depth changes

Depth scales the area and the inertia of the beam section by the same factor. Force and stiffness are proportional to depth and stress does not depend on it. The beam model leaves out one effect. A bent narrow strip also curves across its depth. Clamped ends and a large depth prevent that, and the blade becomes stiffer. The limit for a very deep blade is the factor 1 / (1 - ν²), which is 1.099 at ν = 0.30 and 1.190 at ν = 0.40.

## Comparison with a plate

One blade is solved as a thin plate with one end clamped, the other end translated without rotation, and two free long edges. The plate uses rectangular 12-degree-of-freedom bending elements and shares no code with the beam solver. The table gives the plate stiffness divided by the beam stiffness 12EI/L³. Blade thickness cancels.

| Length | ν | 1 mm deep | 6 mm | 10 mm | 20 mm |
|---:|---:|---:|---:|---:|---:|
| 5 mm | 0.30 | 1.038 | 1.087 | 1.092 | 1.095 |
| 30 mm | 0.30 | 1.009 | 1.038 | 1.055 | 1.076 |
| 100 mm | 0.30 | 1.007 | 1.014 | 1.021 | 1.038 |
| 5 mm | 0.40 | 1.068 | 1.165 | 1.175 | 1.183 |
| 30 mm | 0.40 | 1.017 | 1.068 | 1.101 | 1.144 |
| 100 mm | 0.40 | 1.012 | 1.024 | 1.037 | 1.068 |

The ratio depends on depth divided by length, not on depth alone. The old band already contained a 5 mm long, 6 mm deep blade, where the plate is 16.5% stiffer at ν = 0.40. At 20 mm depth the same blade reaches 18.3%. The old 6 mm limit therefore did not mark a change in the accuracy of the beam model, and the band now ends at 20 mm, the deepest case checked.

## Limits

- For a given stroke the beam model gives too little force. The stress averaged across the root is low by the same ratio. The small stress peaks at the corners of the root are not resolved.
- The ratio is for small deflection of a uniform isotropic blade. Layer direction in a print is not modelled.
- For a `fixed_fixed_blade` use half of the span as the length.
- The band says nothing about whether a process can cut or print a deep, thin blade.

Reproduce the table with `uv run pytest tests/flexure_designer_gen3/builder/test_blade_depth_band.py`.
