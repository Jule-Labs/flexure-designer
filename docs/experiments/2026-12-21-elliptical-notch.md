# Elliptical notch compliance

[Issue #23](https://github.com/Jule-Labs/flexure-designer/issues/23) asks which
notches the stepped beam can represent. Four of ten elliptical specimens
met the [circular study](2026-12-19-circular-notch.md) tolerance of 5% for
both rotational and transverse compliance.

- With the axial semiaxis twice the transverse semiaxis, the tested b/t
  values 3, 5, 10 and 20 passed. The specimen at 1 failed.
- With the axial semiaxis half the transverse semiaxis, all five failed.
  Even at b/t = 20 the beam predicted 6.83% less transverse compliance
  than the plate.

These are individual simulated cases. The results do not establish an
interval of validity, peak stress, rotation-centre drift or physical performance.
The profile is available in Python. Freeform editing and assembly export remain open.

## Geometry and load cases

The two opposed half-ellipses have axial semiaxis a, transverse semiaxis b
and minimum neck thickness t. Over 0 ≤ x ≤ 2a the thickness is

```text
h(x) = t + 2b [1 − √(1 − ((x − a)/a)²)]
```

For example, construct the passing a/b = 2, b/t = 3 case in millimetres.

```python
from flexure_designer_gen3.builder.variable_section import (
    EllipticalNotchProfile, ProfileChain, UniformProfile, stepped_segments,
)

notch = EllipticalNotchProfile(axial_radius=6, radial_radius=3, min_thickness=1)
block = UniformProfile(7, 7)
segments = stepped_segments(ProfileChain((block, notch, block)), 64)
```

Both models include a block of length and height t + 2b at each end.
The plate geometry comes from stretching circular cuts along X with the
block lengths compensated before scaling. It uses no beam segments.
The left face is clamped. The right face carries either a pure moment or
a transverse force. The plate uses quadratic plane-stress triangles,
E = 200 GPa, Poisson’s ratio 0.30, depth 3 mm and t = 1 mm.

## Reproduce the comparison

Run `uv run python scripts/elliptical_notch_study.py` from the repository root.
Run `uv run pytest -q tests/flexure_designer_gen3/builder/test_elliptical*.py`
for geometry checks and a regression on each side of the acceptance threshold.

The first four error columns show the larger absolute error of the two beam
compliances at each segment count against direct integration of 1/(EI)
and (L − x)²/(EI) over the complete specimen of length L. Mesh spread is
the largest absolute change from either 4 or 8 elements across the neck
to 16. The next column isolates the 8-to-16 change. The script stops if
the 64-segment error exceeds 0.2% or the 8-to-16 change exceeds 0.5%.

Moment and force columns give signed compliance error, beam / plate − 1,
using 64 beam segments and 8 elements across the neck. A pass requires
less than 5% absolute error for both loads at both 8 and 16 elements.

| a/b | b/t | 8 | 16 | 32 | 64 | Mesh spread | 8 vs 16 | Moment | Force | Within 5% |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|:---:|
| 0.5 | 1 | 1.860% | 1.124% | 0.369% | 0.106% | 0.499% | 0.163% | -36.18% | -36.52% | no |
| 0.5 | 3 | 1.735% | 0.744% | 0.253% | 0.073% | 0.664% | 0.181% | -26.81% | -27.21% | no |
| 0.5 | 5 | 3.733% | 0.354% | 0.159% | 0.044% | 0.413% | 0.147% | -19.86% | -20.12% | no |
| 0.5 | 10 | 5.985% | 0.193% | 0.010% | 0.005% | 0.274% | 0.059% | -12.06% | -12.16% | no |
| 0.5 | 20 | 7.739% | 0.654% | 0.122% | 0.029% | 0.118% | 0.022% | -6.80% | -6.83% | no |
| 2 | 1 | 0.657% | 0.300% | 0.126% | 0.035% | 0.058% | 0.009% | -7.86% | -9.18% | no |
| 2 | 3 | 0.283% | 0.206% | 0.044% | 0.015% | 0.032% | 0.004% | -3.42% | -3.75% | yes |
| 2 | 5 | 0.859% | 0.028% | 0.015% | 0.004% | 0.012% | 0.002% | -2.09% | -2.24% | yes |
| 2 | 10 | 2.266% | 0.292% | 0.062% | 0.015% | 0.007% | 0.001% | -1.04% | -1.09% | yes |
| 2 | 20 | 3.825% | 0.567% | 0.133% | 0.033% | 0.003% | 0.000% | -0.52% | -0.53% | yes |

At a/b = 0.5 and b/t = 3 the coarsest mesh differed by 0.664%, so it
would miss the 0.5% mesh criterion. The two finer meshes differed by only
0.181%. The roughly 27% beam discrepancy persists after refinement.

## Python hinge module

Use the same parameters for the outline and the stepped beam. The longitudinal
semiaxis is half the notch length. Set the transverse semiaxis explicitly in
millimetres with `ellipse_depth_mm`. The two cuts leave `notch_thickness_mm`
at the waist. Equal semiaxes reproduce the circular profile.

```python
from flexure_designer_gen3.builder.registry import resolve_model

params = dict(profile="elliptical", notch_length_mm=8.0,
              ellipse_depth_mm=2.0, notch_thickness_mm=0.4)
outline = resolve_model("notch_hinge.geometry")(params, 0, 0)["outline"]
audit = resolve_model("notch_hinge.audit")(params)
print(audit["profile_note"])
```

The hinge uses rigid lugs and 16 neck segments by default. The plate study
above includes compliant blocks. Even at a matching ratio, the hinge audit
returns `None` for `profile_in_validated_range`. Convergence alone cannot
establish peak stress or compliance accuracy. This option is experimental
and Python-only. Browser editing and assembly export remain open.

## Inspect the study specimen in CAD

The standalone drawing uses the full-height end blocks from the plate
comparison. It does not use the narrower rigid lugs of the hinge module.
For the 6 × 3 mm semiaxes and 1 mm waist above, run this from the
repository root.

```sh
uv run python - <<'PYTHON'
from pathlib import Path
from flexure_designer_gen3.builder.notch_specimen_dxf import notch_specimen_dxf
from flexure_designer_gen3.builder.variable_section import EllipticalNotchProfile

profile = EllipticalNotchProfile(axial_radius=6, radial_radius=3, min_thickness=1)
with Path("notch-specimen.dxf").open("xb") as drawing:
    drawing.write(notch_specimen_dxf(profile, block_mm=7))
PYTHON
```

The nominal outline measures 26 × 7 mm. The waist lies at x = 6 mm.
The CUT layer contains six straight lines and two native half-ellipses
in clockwise order. Set both radii to 3 mm for the circular case.
Check that your importer joins the eight entities and supports DXF
ELLIPSE arcs. The drawing omits kerf compensation, tool access checks
and mounting features.

For a matched beam comparison, see [Parabolic and elliptical notch bending](parabolic-notch.md).
