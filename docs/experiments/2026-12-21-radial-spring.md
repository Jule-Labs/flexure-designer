# Out-of-plane travel and tilt of a radial spring

A rigid hub sits at the centre of a flat sheet. Three or more identical
straight legs extend radially from the hub at equal angles. The outer ends
are clamped. A force perpendicular to the sheet moves the hub along Z.
Applying the same force off centre also tilts the hub.

## Try the four-leg example

From the repository root, run

```sh
uv run python -m flexure_designer_gen3.builder.radial_spring examples/radial-spring.json
```

The example uses a 10 mm attachment radius and 30 mm free spans. Each leg
is 1 mm wide in the plane and 3 mm deep through the sheet. The illustrative
isotropic material has E = 70,000 MPa and Poisson’s ratio 0.33.

| Location of 1 N load | Centre travel | Travel at load | X rotation | Y rotation |
|---|---:|---:|---:|---:|
| Centre | 3.685 µm | 3.685 µm | 0 | 0 |
| (3, −2) mm | 3.685 µm | 3.820 µm | −20.69 µrad | −31.03 µrad |

Set both offsets to zero or omit them for the centred case. The JSON
report uses mm and radians. Reversing the force reverses all four motions.
Doubling the leg count halves them if the leg dimensions stay fixed.

From Python, call `radial_response(**spec)` in
`flexure_designer_gen3.builder.radial_spring` with the example JSON object.
The load must lie within the attachment circle. The calculation rejects
leg roots that meet or overlap at that radius.

## Calculation

For N legs of length L, attachment radius r, width w and depth h, let
G = E / [2(1 + ν)], I = wh³/12 and shear area Aₛ = 5wh/6.
The fixed-guided stiffness k of one leg includes bending and shear in series.

```text
1/k = L³/(12EI) + L/(GAₛ)
Kz = N k
Ktilt = (N/2) [GJ/L + EI/L + k(r + L/2)²]
```

For a rotation about a leg’s tangent, its inner end moves vertically and
rotates. Combining the two bending terms gives the effective arm r + L/2.
Rotation about the leg’s own axis adds torsion. For at least three equally
spaced legs the squared direction cosines sum to N/2 in either direction.
J uses the rectangular torsion approximation from the design-bench payload model.

A signed force F at (x, y) gives centre travel F/Kz and rotations
rx = Fy/Ktilt and ry = −Fx/Ktilt. Load-point travel is centre travel
plus rx y − ry x. The shear fraction reports the share of centre travel
due to shear, about 3.09% here.

## Outer clamp reactions

Add `"clamp_index": 0` to the example JSON object to inspect one support.
Index zero lies on +X. Indices increase counterclockwise as viewed from +Z.
Omit the index to keep the original response.

The example returns a `clamp_reaction` at (40, 0) mm with a Z force of
−0.30262 N, an X moment of +0.01434 N·mm and a Y moment of −4.37644 N·mm.
These are the loads the clamp applies to the spring, measured about the
clamp itself in global axes. Reverse their signs for loads on the fixture.

For a leg with radial and tangential hub rotations α and β, its reaction
is Fz = −k [centre travel − (r + L/2) β]. The radial moment is −GJα/L
and the tangential moment is Fz L/2 − EIβ/L. To check balance about the
hub centre, add y Fz to each X moment and subtract x Fz from each Y moment
using the returned clamp coordinates. Tests sum these reactions with the
external load and compare each support with the assembled frame.

## Checks and limits

Run `uv run pytest -q tests/flexure_designer_gen3/builder/test_radial_*.py`.
The frame test assembles individual 3D members, constrains their inner
ends to a common rigid hub and solves for its three motions. It checks
three, four and seven legs at each of two geometries, using a relative
tolerance of 10⁻⁸ for translation and rotation.

| Free length | Radius | Width | Depth |
|---:|---:|---:|---:|
| 30 mm | 10 mm | 1 mm | 3 mm |
| 40 mm | 6 mm | 3 mm | 0.6 mm |

The frame and formula share the same section assumptions. Agreement checks
the assembly and load transfer only. This small-displacement estimate
excludes hub and clamp flexibility, root fillets, stress limits, buckling
and large-stroke membrane effects. No plate simulation or physical
measurements are included. This is a fixed topology for [#30](https://github.com/Jule-Labs/flexure-designer/issues/30).
