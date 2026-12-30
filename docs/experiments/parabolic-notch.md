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
performance. The parabolic profile is available in Python only. Freeform
and the elliptical specimen DXF do not support it.
