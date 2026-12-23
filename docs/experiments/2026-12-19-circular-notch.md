# Circular notch as a stepped beam

19 December 2026 · Simulated · Physical measurements pending

[Issue 23](https://github.com/Jule-Labs/flexure-designer/issues/23) asks for more notch profiles. The [decision on the issue](https://github.com/Jule-Labs/flexure-designer/issues/23#issuecomment-7840175808) was to model a variable neck as stepped beam segments, to share that model with the tapered blade of [issue 51](https://github.com/Jule-Labs/flexure-designer/issues/51), and to report against plate FEA which profiles and ranges pass. This note covers the shared model and the right-circular notch.

## Model

`builder/variable_section.py` describes a profile by its length and its thickness along the axis. It cuts the profile into `n` uniform Euler-Bernoulli segments, each with the thickness at its midpoint. The segment boundaries follow a density of 0.4 |d ln t/ds| + 0.4 (1/t) + 0.2 (uniform), each term normalised over the length. Segments are short where the thickness changes fast relative to itself and where the section is thin. The same segments become co-rotational beam elements in a module's analysis model.

A circular notch of radius r and minimum thickness t is 2r long. Its thickness is t at mid-length and t + 2r at both ends. `notch_hinge` takes `profile="circular"` with r = `notch_length_mm` / 2. The default rectangular neck is unchanged. The new parameter is accepted from the Python API only. It is not in the catalog or the UI.

## Convergence

Lobontiu gives the rotation per moment of the continuous profile in closed form (*Compliant Mechanisms: Design of Flexure Hinges*, 2nd ed., Eq. (A3.1), p. 135, entry `circular_notch_rotation_compliance` in the [formula reference](../formulas/README.md)). The table gives the error of the stepped beam. The error falls by a factor of four for each doubling of `n` from 16 segments on. `notch_hinge` uses 16 segments, which is within 0.5 % up to r/t = 20.

| r/t | n = 4 | n = 8 | n = 16 | n = 32 | n = 64 |
|---:|---:|---:|---:|---:|---:|
| 0.25 | +2.22 % | +0.63 % | +0.17 % | +0.04 % | +0.01 % |
| 0.5 | +2.67 % | +0.75 % | +0.20 % | +0.05 % | +0.01 % |
| 1 | +2.06 % | +0.66 % | +0.17 % | +0.04 % | +0.01 % |
| 2 | -0.50 % | +0.33 % | +0.10 % | +0.03 % | +0.01 % |
| 3 | -3.35 % | +0.04 % | +0.03 % | +0.01 % | +0.00 % |
| 5 | -8.82 % | -0.44 % | -0.06 % | -0.01 % | -0.00 % |
| 7 | -13.67 % | -0.83 % | -0.14 % | -0.03 % | -0.01 % |
| 10 | -19.85 % | -1.32 % | -0.23 % | -0.06 % | -0.01 % |
| 15 | -27.92 % | -1.97 % | -0.35 % | -0.08 % | -0.02 % |
| 20 | -34.11 % | -2.49 % | -0.45 % | -0.11 % | -0.03 % |

Equal segment lengths converge faster once a segment is shorter than the neck, but they step over the neck of a long notch at low counts. At r/t = 50 with 16 segments, equal segments are 4.1 % low and the refined segments 0.8 % low.

## Comparison with plate FEA

The plate specimen is the cut blank between two blocks of length T = t + 2r. One block face is clamped. The other face carries a pure moment or a transverse force as consistent edge loads. The plate uses the builder's thickness-graded quadratic (T6) plane-stress mesh (`realized_mesh`) with E = 200 GPa, ν = 0.30 and 3 mm depth. The compliance is the work-conjugate value f·u / P². The beam model is the same block, notch and block profile with 16 segments. On a plain 10 mm by 1 mm bar this plate setup differs from beam theory by 0.06 %.

The table gives beam / plate − 1 at 8 elements across the neck. Between 4 and 16 elements across the plate value changes by at most 0.23 %. The tolerance is 5 % on both compliances.

| r/t | moment | force | plate mesh spread | within 5 % |
|---:|---:|---:|---:|:---:|
| 0.25 | -12.7 % | -18.9 % | 0.21 % | no |
| 0.5 | -18.8 % | -21.6 % | 0.23 % | no |
| 1 | -18.8 % | -20.2 % | 0.16 % | no |
| 2 | -13.8 % | -14.6 % | 0.12 % | no |
| 3 | -10.5 % | -11.0 % | 0.11 % | no |
| 5 | -7.0 % | -7.2 % | 0.06 % | no |
| 7 | -5.3 % | -5.5 % | 0.07 % | no |
| 10 | -4.0 % | -4.1 % | 0.04 % | yes |
| 15 | -3.0 % | -3.0 % | 0.02 % | yes |
| 20 | -2.5 % | -2.5 % | 0.01 % | yes |

The beam model is always too stiff. A short, deep neck also deforms in shear and through the material on either side of the neck, and a beam has neither. The stepped model passes for 10 ≤ r/t ≤ 20 and fails for r/t ≤ 7. That range is `CIRCULAR_VALIDATED_R_OVER_T` in `notch_hinge`, and the audit reports whether a hinge lies inside it. The result does not depend on scale: t = 0.4 mm gives the same errors within 0.2 %. At small r/t the error also depends on how long the blocks are. With blocks of length T/2 the moment error is 18 % at r/t = 0.25 instead of 13 %. From r/t = 3 upward the block length changes it by less than 0.3 percentage points.

The existing formula checks (`scripts/flexure_formulas.py`) solve a different specimen with the same plate elements: blocks of length 3r, a load on the whole block and a fitted rotation. There the closed form is 3.8 % stiffer than the plate at r/t = 10, 9.3 % at r/t = 4 and 17.1 % at r/t = 2. The stepped beam matches the closed form within 0.5 %, so both specimens give the same picture.

## Limits

- Only the rotational and transverse compliance of a straight neck under small deflection were compared. Axial compliance, large rotation and the drift of the centre of rotation were not.
- The stress proxy uses the neck thickness without a stress-concentration factor. The peak stress of the plate was not compared.
- Most cut hinges have r/t between 1 and 5. In that range the beam model is 7 to 19 % too stiff. A correction would be a fitted model. Whether to add one, accept a wider tolerance, or use plate FEA for such hinges is open on the issue.
- `profile="circular"` draws the true notch outline in the module geometry. Lugs, ports and regions are unchanged. The flexure-pivot example still passes the composition audit with it. The slot-plate gates, the realized-geometry FEA and the fabrication root features have not been checked with a circular notch beyond that example.
- The elliptical notch and the tapered blade are not included. Both need only a new profile class.

Reproduce the tables with `uv run python scripts/circular_notch_study.py` (about 15 s). The tests are `test_variable_section.py`, `test_notch_hinge_profiles.py` and `test_circular_notch_plate.py`. The full sweep in the last file is marked `slow`.

See the [elliptical notch comparison](2026-12-21-elliptical-notch.md) for two cut aspect ratios tested against the same 5% compliance tolerance.
