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
