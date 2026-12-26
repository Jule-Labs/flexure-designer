# A two-bar torsion hinge

This [#30](https://github.com/Jule-Labs/flexure-designer/issues/30) example
models a rigid central stage between two identical collinear torsion bars.
Clamp both outer ends and apply a pure couple about the common axis.
Each bar resists the same rotation, so their rotational stiffnesses add.

```python
from flexure_designer_gen3.builder.out_of_plane import torsion_bar_hinge

report = torsion_bar_hinge(
    length_mm=30, width_mm=0.6, depth_mm=3,
    shear_modulus_mpa=26_000, torque_nmm=1,
)
print(report["stage_rotation_rad"])
```

Length is the free span of **one** bar. With these illustrative inputs the
hinge stiffness is 327.207 N·mm/rad. A 1 N·mm couple gives 0.003056 rad of
rotation and a reaction of −0.5 N·mm at each mount. Reversing the couple
reverses the rotation. The shear modulus G is an explicit input.

## Section calculation

For short side a and long side b, the rectangular Saint-Venant solution gives

```text
J = ba³/3 × [1 − (192 a)/(π⁵ b) Σ tanh(nπb/(2a))/n⁵]    n = 1, 3, 5, …
hinge stiffness = 2 GJ/L
```

See the [rectangular section derivation, section 4.3](https://ris.utwente.nl/ws/portalfiles/portal/6062044/thesis_S_Haanappel.pdf#page=90)
and [MathWorld's square coefficient](https://mathworld.wolfram.com/TorsionalRigidity.html).
The implementation stops at n = 127. Bounding tanh by one and the omitted
sum by the integral of x⁻⁵ from 127 to infinity gives an absolute error
below 7 × 10⁻¹⁰ in the bracket, apart from floating-point rounding.

## Independent numerical check

Run `uv run python scripts/torsion_bar_study.py`. The script solves the
Prandtl stress-function equation −∇²φ = 2 with zero boundary values on the
rectangle and integrates J = 2∫φ dA. A sine transform solves the five-point
finite-difference system. Each column gives the signed relative difference
from the series at the indicated number of cells across the short side.
The script fails if the absolute difference exceeds 0.01% at 256 cells.

| Section (mm) | Series J (mm⁴) | 64 | 128 | 256 |
|---|---:|---:|---:|---:|
| 1 × 1 | 0.140577015 | -0.07931% | -0.01984% | -0.00496% |
| 2 × 1 | 0.457363354 | -0.04497% | -0.01125% | -0.00281% |
| 3 × 1 | 0.789950793 | -0.03648% | -0.00912% | -0.00228% |
| 3 × 0.6 | 0.188773257 | -0.03096% | -0.00774% | -0.00194% |
| 10 × 1 | 3.123250375 | -0.02747% | -0.00687% | -0.00172% |

Run `uv run pytest -q tests/flexure_designer_gen3/builder/test_torsion_bar.py`
to compare the hinge with two assembled frame members. That test checks
the load, supports and rotation using the same section law. The numerical
section check above is independent.

## Effects on earlier results

The blade report and linear 3D frame previously used the thin-strip limit
ba³/3. For a 1 mm square it gave 0.333333 mm⁴, about 2.37 times the series
value. Recompute saved torsion-sensitive results. The spring-steel precision
reducer prediction changes from 146.595081 to 145.752297 N/mm in Z with
Poisson’s ratio held at 0.30. The separate design-bench payload benchmark
retains its own section approximation.

The Python hinge check assumes small rotations and uniform isotropic bars
with free warping away from the attachments. It excludes attachment effects,
off-axis forces, fatigue, stress limits and physical validation. It does
not model a complete lamina-emergent joint or an ortho-planar spring.

The PLA three-fold serpentine also changes. With Poisson’s ratio fixed at
0.36, Z stiffness falls from about 0.1577 to 0.1356 N/mm. The stiffness-map
regression restores only the old section law to reproduce the earlier result
and checks that both in-plane stiffnesses stay unchanged.
