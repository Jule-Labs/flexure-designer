# How far will a symmetric LET joint fold?

A lamina emergent torsional (LET) joint lets a flat sheet fold out of plane.
This [#30](https://github.com/Jule-Labs/flexure-designer/issues/30) study
estimates the small rotation between rigid ends when one end is fixed and
a pure moment acts on the other. It covers the symmetric joint only.

From the checkout, run the [example](../../examples/let-joint.json) with

```sh
uv run python -m flexure_designer_gen3.builder.let_joint examples/let-joint.json
```

The Python entry point is `flexure_designer_gen3.builder.let_joint.let_joint`.
Pass the JSON fields as keyword arguments. Lengths are the free spans of
individual members in mm. Widths lie in the sheet and the thickness runs
through it. Supply the Young and shear moduli in MPa for the same material.
Positive moment defines positive rotation. Reversing the moment reverses
all three angle readouts and the fixed-end reaction.

## Where the rotation comes from

Two identical branches share the applied moment equally. Each branch has
two torsion bars and one bending strip. The following diagram shows their
spring connections. It is not a cutting pattern.

```text
        +-- twist -- bend -- twist --+
fixed --+                            +-- applied moment M
        +-- twist -- bend -- twist --+
```

For each bar, kt = GJ/Lt. The existing rectangular section approximation
uses J = a³b [1/3 − 0.21(a/b)(1 − (a/b)⁴/12)], where a is the shorter side.
For each bending strip, kb = Ew t³/(12 Lb), where t is the sheet thickness.
The branch rotation is M/(2 kt) at each bar plus M/(2 kb) at the strip.
Both branches rotate together, giving joint stiffness 1/(1/kt + 1/(2 kb)).
The reported torsion fraction is the share of total compliance due to the
two twists. It stays defined at zero load.

## Published comparison

The example uses the polypropylene assumptions and symmetric LET dimensions
from [Samuel E. Wilding, 2011](https://scholarsarchive.byu.edu/etd/2903/),
section 3.1.2, figure 3.2, equations 3.1–3.3 and tables 3.2–3.3.
The sheet and both member widths are 1 mm. Each torsion bar spans 25.858 mm
and each bending strip spans 4 mm. E is 1400 MPa and G is 493 MPa.

| Quantity | Result |
|---|---:|
| Single torsion bar | 2.685 N·mm/rad |
| Single bending strip | 29.167 N·mm/rad |
| Joint, linear spring model | 2.567 N·mm/rad |
| Joint, published shell FEA | 2.593 N·mm/rad |

The spring result is 1.01% lower for this geometry. The published simulation
imposed a 30° rotation. Our example applies a small 0.01 N·mm moment and
predicts 0.003896 rad, with 95.6% of the compliance from twist. Agreement
in stiffness at this one geometry does not establish accuracy at large angles.

The tests also assemble six rotational springs by nodal equilibrium and
check moment balance, rotation and energy. This checks the spring reduction
using the same member stiffnesses. No physical joint was tested.

## Limits

Use the estimate for an initial stiffness comparison. It assumes linear
elastic members, ideal connections and free warping. It does not resolve
root stresses, parasitic translation, compression, contact or fatigue.
The command neither checks a Freeform composition nor changes its verdict.
