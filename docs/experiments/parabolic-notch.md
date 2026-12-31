# Compare parabolic and elliptical notch bending

For [#23](https://github.com/Jule-Labs/flexure-designer/issues/23), hold the
span, blank width and waist constant and change only the cut profile.
In the Python beam model, two opposed parabolic cuts leave a thickness
`t + 2b ((s − a) / a)²` at station s. The span is 2a, each cut is b deep
at the centre, and the waist is t. All dimensions are in millimetres.

Run this example with `uv run python` from the repository root.

```python
from flexure_designer_gen3.builder.variable_section import (
    EllipticalNotchProfile, ParabolicNotchProfile, stepped_compliance, stepped_segments,
)

for profile in (ParabolicNotchProfile(10, 2, 0.8), EllipticalNotchProfile(10, 2, 0.8)):
    segments = stepped_segments(profile, 128)
    matrix = stepped_compliance(segments, E_mpa=200_000, depth_mm=3)
    print(type(profile).__name__, matrix[2, 2])
```

With a pure end moment and the opposite end clamped, the simulated rotation
per N·mm was 0.000204961 rad for the parabola and 0.000276100 rad for the
ellipse. The parabola leaves more material between the waist and the ends.
The test in `test_parabolic_notch.py` independently integrates 1/(EI)
along the parabolic beam and gives 0.000204960 rad per N·mm.

This checks the stepped approximation against the same beam theory.
It does not establish plate accuracy, stress concentration or physical
performance. The profile is available in Python compositions. Browser controls
and the elliptical specimen DXF do not support it.

## Try a parabolic hinge in a composition

Set `profile="parabolic"` on a `notch_hinge`. Supply `parabolic_depth_mm` for
the depth of **each** cut. Keep `notch_thickness_mm` as the minimum material
left at the waist. For example, two 1 mm cuts and a 0.5 mm waist give a
2.5 mm width at the ends. The hinge outline samples the parabola with
64 intervals. The beam uses the width at each segment midpoint, so changing
`n_seg` changes the analysis discretization independently of the outline.

This example deliberately keeps the original pivot dimensions and drive
settings to show how to read an unsuccessful audit.

```python
from dataclasses import replace

from flexure_designer_gen3.builder.audit import audit_composition
from flexure_designer_gen3.builder.examples import get_example

design = get_example("flexure_pivot")
(hinge,) = design.modules
params = dict(hinge.parameters, profile="parabolic", parabolic_depth_mm=1.0, n_seg=32)
pivot = replace(design, modules=(replace(hinge, parameters=params),))
report = audit_composition(pivot)
evidence = report.per_module[0].evidence
print(report.coupled_converged, report.badge)
print(evidence["max_sum_stress_mpa"], evidence["stress_ceiling_mpa"])
print(evidence["profile_note"])
```

The example converges but returns `audit-failed`. Its estimated combined
stress is about 1,642 MPa against the model’s 1,500 MPa ceiling. The
stress estimate omits local stress concentration. The parabolic profile
has no validated range and does not inherit the circular profile’s plate
comparison.
