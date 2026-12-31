# Circular blade under a transverse tip load

[Issue #24](https://github.com/Jule-Labs/flexure-designer/issues/24) asks for an
initially curved blade. This study checks a circular centreline represented by
a single chain of straight chords. The half circle is the most sensitive case
tested. With 32 chords its compliance error just exceeds 0.2%. With 64 chords
the error drops to 0.050%.

## Reproduce the study

Run `uv run python scripts/arc_blade_study.py` from the repository root.
It exits unsuccessfully if the absolute relative compliance error exceeds
0.2% for any of the five 64-chord cases. Run
`uv run pytest -q tests/flexure_designer_gen3/builder/test_arc_blade.py` for
geometry, reflection and closed-form quarter and half circle checks.

The blade has a 20 mm centreline radius R, 0.4 mm in-plane thickness,
3 mm depth and E = 200,000 N/mm². Clamp the start at the origin with its
tangent along +X. Apply a unit +Y force at the free end. The linear frame
solution gives the Y displacement per newton. This unit load normalizes
the compliance and does not establish a safe operating load.

For a positive sweep α in radians, the bending moment per unit force at
angle θ is R(sin α − sin θ). The axial force per unit load is sin θ.
The independent reference integrates the strain energy contributions
along the continuous centreline with area A and second moment I.

```text
Cyy = ∫₀ᵅ [(R(sin α − sin θ))² / (EI) + sin² θ / (EA)] R dθ
```

The last four columns show signed relative error for each chord count.

| Sweep | Continuous mm/N | 8 | 16 | 32 | 64 |
|---:|---:|---:|---:|---:|---:|
| 30° | 0.1055491 | +0.019% | +0.005% | +0.001% | +0.000% |
| 60° | 0.5661886 | +0.089% | +0.022% | +0.005% | +0.001% |
| 90° | 0.8905517 | +0.232% | +0.057% | +0.014% | +0.004% |
| 120° | 0.5911654 | -0.083% | -0.027% | -0.007% | -0.002% |
| 180° | 3.9271217 | -3.162% | -0.800% | -0.201% | -0.050% |

## Building the chain

```python
from flexure_designer_gen3.builder.arc_blade import ArcBlade

blade = ArcBlade(radius_mm=20, sweep_deg=-90, thickness_mm=0.4)
chain = blade.chain(64, E_mpa=200_000, depth_mm=3, instance_id="arc")
```

Positive sweeps bend toward +Y. Negative sweeps reflect the blade across X.
The magnitude must be greater than zero and at most 180°, and the inner
radius must be positive. Each element uses its chord length at rest.
`blade.length_mm` measures the continuous arc, while the segment stations
accumulate the shorter chord lengths. Use the nodes and elements in a frame
solve. The straight-axis compliance formula assumes collinear segments.

This comparison covers linear in-plane bending and axial extension at the
listed dimensions. It excludes shear deformation, plate effects, nonlinear
snap-through and physical measurements. Freeform editing and assembly-level
process checks remain open. The isolated outline command below checks radial
blade width. It excludes web and slot clearance, tool
access, mounts or the assembled plate.

### Choose the chord count by centreline error

For the 20 mm radius quarter circle above, a 0.01 mm limit needs 25 chords.

```python
count = blade.segments_for_error(max_error_mm=0.01)
chain = blade.chain(count, E_mpa=200_000, depth_mm=3, instance_id="arc")
```

The greatest gap between a straight chord and the circular centreline occurs
at the chord midpoint. For radius R, absolute sweep θ in radians and n equal
chords, the gap is 2R sin²(θ / (4n)). The helper returns the smallest count
of at least two that meets the limit, without building the chain. Check the
count before allocating a very fine mesh. The limit controls nominal geometry
only. Check compliance convergence separately. DXF arcs remain circular.

## Export the blade outline

Run this example in the project Python environment to inspect the isolated
blade in CAD.

```python
from pathlib import Path
from flexure_designer_gen3.builder.arc_blade import ArcBlade

blade = ArcBlade(radius_mm=20, sweep_deg=-90, thickness_mm=0.4)
Path("arc-blade.dxf").write_bytes(blade.outline_dxf_bytes())
```

The DXF contains one closed polyline on the CUT layer in millimetres. Its
two circular edges have radii 19.8 and 20.2 mm around (0, −20) mm. Straight
radial faces cross the centreline at (0, 0) and (20, −20) mm. Change the
sweep to +90° to mirror the outline above the X axis.

The polyline stores each arc using its DXF bulge, so solver chord count
does not affect the drawing. This is nominal geometry for an isolated blade.
It includes no mounts, slot plate, kerf compensation or process checks.

### Check the blade width before writing

From the repository root, choose the intended process and a new filename.

```sh
uv run python scripts/export_arc_blade.py arc-laser.dxf --process laser \
  --radius-mm 20 --sweep-deg -90 --thickness-mm 0.6
```

For negative values written in scientific notation, attach the value to the
option with `=` so the command-line parser treats it as an option value, for
example `--sweep-deg=-1e1` for −10°.

The radial width is constant along the arc. The command accepts a width
equal to the selected minimum feature. For example, the 0.4 mm blade above
falls below the default laser floor of 0.6 mm, so the command stops before
writing. Use `--min-feature-mm` to supply your own process limit. The
other available processes are `wire_edm` and `fdm`. Existing files are
never overwritten. If the arc length is shorter than the selected floor, the
command prints a warning and still writes the DXF when the radial width passes.

This screen compares nominal material width only. It leaves the two radii
unchanged and makes no claim about tool access, slot clearance, kerf,
mounting geometry or physical performance. The Python method above still
exports nominal geometry without a process check.

## Cut a circular web between two slots

The standalone plate keeps the blade ends attached to a rectangular frame.
Run this example from the repository root with a new output file name.

```sh
uv run python - <<'PYTHON'
from flexure_designer_gen3.builder.arc_blade import ArcBlade
from flexure_designer_gen3.builder.arc_plate import arc_plate_dxf

blade = ArcBlade(radius_mm=20, sweep_deg=-120, thickness_mm=0.8)
drawing = arc_plate_dxf(blade, process="laser", slot_mm=2, margin_mm=5)
with open("arc-plate.dxf", "xb") as output:
    output.write(drawing)
PYTHON
```

All three closed contours use the CUT layer in millimetres. The slot radii
are 17.6 and 19.6 mm on one side and 20.4 and 22.4 mm on the other. The
0.8 mm web follows the original centreline. Changing the sign of the sweep
mirrors the plate across the X axis. The circular edges are independent of
the beam discretization.

Choose `laser` or `wire_edm`. The blade width and frame margin must meet the
material floor. The radial slot width and shortest inner arc must meet the
slot floor. Override these limits with `min_feature_mm` and `min_slot_mm`.
The inner slot must leave a positive inner radius.

These are nominal dimensions. Check tool access, corner radii, kerf and
entry points before cutting. The surrounding frame also carries load, so
the isolated blade calculation above cannot predict the plate response.
