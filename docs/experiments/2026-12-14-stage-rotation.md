# Outward drive and rotational stiffness of the top rail

14 December 2026 · Plate study

## Question

Would the [two paired crank examples](2026-12-14-paired-crank.md) resist in-plane rotation better if their output links pushed near the ends of the moving rail? Equal actuator strokes give nearly zero tilt by symmetry, so that operating point tells us little about stiffness against an applied moment.

![The inward and outward 2× stages with their output links marked in red](assets/paired-crank-rotation.svg)

## Method

Freeze the two published patterns. Reflect each 65 mm half across its own midline, retaining the 130 × 60 × 4 mm envelope, material area, lever dimensions, stack angles and bottom clamp. The wall supports move to the center and form a common spine. Stack pockets, guides and output links all move with them. No dimensions were optimized for the comparison.

Apply opposite 1 N vertical tractions at x = 16.25 and 113.75 mm over 1.6 mm wide patches. The net force is zero and the moment is 0.0975 N·m. Compute rotation as the difference in mean vertical displacement of the patches divided by their spacing. Divide moment by this angle for effective rotational stiffness. Separately fit a line through nine equally spaced samples on the whole top edge. The two measures differ slightly because the rail can bend.

The bare case removes axial stack stiffness, as in the Studio rail load cases. The held case keeps both free strokes constant while allowing elastic stack compression at 40,000 N/mm per stack. For unit axial load vectors B (rows), plate responses U (rows) and bare torque displacement u, solve

    (B Uᵀ + I/k) f = −B u
    u_held = u + Uᵀ f

This enforces zero change in free stroke on both sides. The magnitude of the incremental forces under the test couple stays below 2.4 N per stack, within the assumed balanced 20 N preload. The model assumes both stacks stay seated.

## Results

| Pattern | Link spacing (mm) | Bare stiffness (N·m/rad) | Held stiffness (N·m/rad) | Held whole-rail tilt (µrad) | Travel (µm) | Bow (µm) | Absolute tilt with 5% stroke loss on B (µrad) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2× inward | 5.21 | 280 | 321 | 304 | 40.55 | 0.787 | 15.4 |
| 2× outward | 124.79 | 385 | 3,309 | 28 | 41.47 | 0.540 | 16.9 |
| 3× inward | 3.80 | 275 | 300 | 326 | 60.72 | 0.934 | 16.0 |
| 3× outward | 126.20 | 309 | 2,151 | 44 | 62.18 | 0.569 | 24.4 |

Travel and bow use equal 20 µm commands without external torque. The last column changes B to 19 µm without applying torque. Both outward cases passed the existing plate checks, with loaded spread of 16.17 and 20.01 µm/N respectively. The 2× results use seven elements per web following a four-element check. The 3× cases required ten elements per web for the existing seat convergence criteria. All reported rotational stiffnesses changed by less than 1% between the final two levels.

## Interpretation

With the stack commands fixed, the outward stages have 10.3× and 7.2× the effective rotational stiffness. Without the springs the multipliers are 1.38× and 1.12×. Spreading the connections makes rotation work against the axial stiffness of both drives. For two ideal vertical springs of stiffness k at ±a, a small rotation θ causes displacements ±aθ and a resisting moment of magnitude 2ka²θ. The finite plate, pivot supports, guides and rail bending limit this effect. Simply reversing a force arrow on unchanged geometry leaves the linear spring stiffness unchanged.

The improvement depends on the load case. A commanded stroke error drives the two sides differentially and increases tilt in both mirrored examples. External moment stiffness and stroke mismatch sensitivity merit separate checks.

The comparison uses the linear plane stress solver on reflected outlines. To try the subsequent drive-direction comparison in the app, see the [outward stage examples](2026-12-14-stage-drive-search.md). Out-of-plane rotation, contact, preload stress, finite-travel stability and fabrication remain unverified.
