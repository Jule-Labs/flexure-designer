# Grounded pins and sliders in Freeform

Use the Python function `joint_response` to compare support conditions on the same
small-displacement frame. For example, guide the end of the built-in cantilever
along Y and read the torque that keeps its tip level.

```python
from dataclasses import replace
from flexure_designer_gen3.builder.composition import Anchor
from flexure_designer_gen3.builder.examples import get_example
from flexure_designer_gen3.builder.grounded_joints import joint_response

blade = get_example("single_blade_cantilever")
tip = next(a for a in blade.anchors if a.role == "output")
guide = Anchor("rail", "mount", tip.x_mm, tip.y_mm)
study = replace(blade, anchors=(*blade.anchors, guide))
result = joint_response(
    study, supports={"base": "clamp", "rail": "slider_y"}, force_n=0.1
)
print(result["output_mm"], result["supports"]["rail"]["moment_n_mm"])
```

Name every mount once. The study overrides its fixed axes on a copy. Use one
input and one output on free translation axes. They can share a port.

| Support | Free motion | Reactions on the frame |
| --- | --- | --- |
| `pin` | Rotation | X and Y forces |
| `slider_x` | X translation | Y force and moment |
| `slider_y` | Y translation | X force and moment |
| `pin_slot_x` | X translation and rotation | Y force |
| `pin_slot_y` | Y translation and rotation | X force |
| `clamp` | None | Both forces and moment |

The load acts along the input axis. All axes are global. Each support reports
displacements `x_mm`, `y_mm`, and `rotation_rad` and reactions `fx_n`, `fy_n`,
and `moment_n_mm`. Positive rotation and moment are counterclockwise.
A single pin leaves the frame free to rotate. Add a second support to restrain it.
Separate mounts need distinct ports. Additional grounded pivots are unsupported.

## When the guide can rotate

Use a pin in a slot when the tip can turn as it travels. Keep the same
cantilever and load from the example above and change the rail support.

```python
slotted = joint_response(
    study, supports={"base": "clamp", "rail": "pin_slot_y"}, force_n=0.1
)
print(slotted["output_mm"], slotted["supports"]["rail"]["rotation_rad"])
```

The linear model predicts 0.144 mm of travel and 0.0072 rad of tip rotation.
The slider holds the tip level with a −1.5 N·mm moment and travels 0.036 mm.
Releasing the moment changes the tip displacement from FL³/(12EI) to FL³/(3EI).

The slot constrains motion across the rail in either direction. It has no
friction, clearance or end stops. Each slot constrains one translation. Two slots
alone cannot restrain all three rigid-body motions of a planar frame.
Parallel slots allow translation along them. Perpendicular slots allow
rotation about the intersection of their reaction lines. For a simply
supported horizontal beam, use a pin at one end and `pin_slot_x` at the other.

For this linear solve, consecutive straight blade elements with identical
material and section properties are combined across unloaded interior nodes.
This preserves the end stiffness while reducing roundoff on fine meshes.
Supports, loads, readouts, branches and changes in section remain separate.

The joint study factors the beam strain energy with QR to reduce numerical
cancellation where rigid links meet thin blades. One refinement step checks
force equilibrium and displacement compatibility separately so rounding
errors are less likely to split simultaneous contacts. The underlying linear
beam stiffness is unchanged. Contact ties use the original load fractions
before the reported load is limited to the requested endpoint.

## Find the first rail end reached

Use the same `study` from above to ramp the input from zero toward a signed
load. Specify the available travel from rest in millimetres as two nonnegative
distances, first toward the negative world axis and then toward the positive.

```python
from flexure_designer_gen3.builder.grounded_joints import rail_travel

for kind in ("pin_slot_y", "slider_y"):
    result = rail_travel(
        study,
        supports={"base": "clamp", "rail": kind},
        force_n=0.1,
        limits_mm={"rail": (0.03, 0.072)},
    )
    response = result["response"]
    print(kind, result["contacts"], response["force_n"], response["output_mm"])
```

The pin reaches +0.072 mm at 0.05 N. The slider reaches only +0.036 mm
at the requested 0.1 N, so its contact list is empty. A negative displacement
uses the 0.03 mm allowance. A zero allowance stops motion immediately in
that direction. A stationary rail does not trigger a stop. To suppress
roundoff, travel at or below 1e-6 times the largest absolute input, output
or support translation is treated as zero. This also suppresses genuine
motion of up to 1 nm per mm of that translation.

Give limits for one or more sliders or slotted pins. Omitted rails remain
unlimited. The calculation uses linear displacement scaling to find the
earliest contact. It uses a relative tolerance of 1e-12 for ties and
contact at the requested load. The returned response gives displacements
and reactions at that load, before any end-stop reaction develops. It does
not predict the response after contact or check material strength.

## Checks and limits

For a uniform beam with span L, modulus E and second moment I, the tests compare
a centered force F between two pins with deflection FL³/(48EI) and reactions
−F/2. With one end clamped and the other guided transversely, the end travels
FL³/(12EI) and each end moment has magnitude |F|L/2. Tests cover both slider
directions and reversal of the pin-supported load.

These are analytical comparisons. The study assumes ideal frictionless supports
fixed to ground. It does not model joints between moving links, clearance,
large rotation or physical hardware. The study leaves the editor, plate solver
and exports unchanged. A slot plate will not manufacture these joints.
