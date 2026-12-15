# Application studies

14 December 2026 · Milestone 6 · Experimental

## Hypothesis

A pair of opposed toggles can provide three locally stable output positions. An actuator sized for one direction might still fail to control the return. The [constant-force study](2026-12-14-force-design.md) can also screen preload and gravity compensation if the user specifies the installed position. For a pivot, correcting the centre at rest should reduce drift over small angles, with diminishing benefit over larger rotations.

## Setup and method

All four studies live under **Force & travel** in Freeform. Save the project to preserve inputs. Recheck saved dimensions after reopening. The examples below are deterministic in-plane beam calculations.

### Three-position detent

Open [Three-position detent](http://127.0.0.1:8078/builder#detent), choose **Size pair** and switch to **Stored energy**. The requested pitch is 1.25 ± 0.05 mm, peak effort 20 ± 2 N, drive capacity ±25 N and travel ±1.5 mm.

Two identical clamped V toggles face each other. A compression spring pushes their guided apexes apart. An ideal equal-arm linkage takes the midpoint as output. Let y be downward output travel, m half the change in separation and q₁ = m + y, q₂ = m − y the outward apex travels. For single-toggle reaction f and spring thrust P = B − 2km, solve

    f(q₁) + f(q₂) = 2P
    F = f(q₁) − f(q₂)
    dF/dy = a + c − (a − c)² / (a + c + 4k)

Here F is the drive force by virtual work and a and c are the toggle tangents at q₁ and q₂. A zero of F with positive released stiffness is a local minimum if the internal mode stays stable. We also check held-position stability along the sampled stroke and require f′ + 2k > 0 across the interpolated table for a unique separation. The model uses the existing nonlinear beam trace at 200 GPa. At fixed in-plane geometry, forces and tangents scale with depth.

**Size pair** scales one reference family. In-plane scale s is pitch divided by 1.28 mm and force scale r is peak effort divided by 18.5 N. The reference span, rise and blade width are 60.4247951, 2.1126761 and 0.84507044 mm. Depth is 3r/s mm, k is 28r/s N/mm and B is 102r N. The study limits depth to 0.5–30 mm. The default yields a 59.008589 mm span, 2.06316 mm rise, 0.825264 mm blade width, 3.321081 mm depth, 30.996757 N/mm spring and 110.27027 N initial thrust. **Check these dimensions** holds the geometry fixed.

Trace each blade with 16 and 32 elements up to 1.7 rises. Follow the connected balanced branch up to 0.84 rises of positive y and use symmetry for negative y. Locate equilibria and turning points on the Hermite interpolation and recheck critical points with beam solves. Evaluate drive and braking over Up → Centre → Down → Centre → Up. Integrate each toggle reaction over its travel and add P²/(2k), referencing total energy to the centre. Independent integration of F over y agrees within 0.005 mJ. The barriers describe stored elastic energy. A hysteresis loss would require a cycle.

## Results and controls

| Elements per blade | Outer position magnitude (mm) | Saddle magnitude (mm) | Peak out / return (N) | Barrier from centre / outer (mJ) |
| --- | ---: | ---: | ---: | ---: |
| 16 | 1.250119 | 0.627981 | 20.355 / 19.445 | 8.095 / 7.938 |
| 32 | 1.248588 | 0.621010 | 19.940 / 19.713 | 7.847 / 8.115 |
| 64, independent refinement run | 1.248202 | 0.619264 | 19.837 / 19.780 | 7.785 / 8.159 |

At 32 elements the centre and outer stiffnesses are +98.06 and +132.76 N/mm. The intervening saddles have −99.58 N/mm stiffness. Spring thrust stays above 24.7 N. The two routine meshes disagree on which stable state has lower energy, so the interface flags the ranking as unresolved. Both meshes support the requested pitch and effort.

With the same geometry, a 15 N push and brake limit fails all four moves despite retaining three minima. At 20 N the refined mesh alone would pass. A 1.2 mm travel limit misses the outer positions. A spring rate of 1 N/mm fails the separation check, and removing preload loses the detent. Resizing for 2 mm pitch and 15 N peak effort works with 2.2 mm available travel.

### Preload and gravity compensation

Both modes reuse the guided clamp search and replay. The position is imposed externally. The gravity study assumes direct 1:1 motion and reports upward support minus 9.80665 times mass in kg.

- [Preload spring](http://127.0.0.1:8078/builder#preload) with 0.9 mm installed compression, 1.1 mm further travel and a 100 ± 5 N target gave 97.872–102.128 N on the initial mesh. The largest error was 2.128 N at 1.829 mm. Changing only the target to 125 N increased that error to 27.128 N.
- [Gravity compensation](http://127.0.0.1:8078/builder#gravity) with 10.2 kg, 1.25 mm installed travel, 0.25 mm lift and 0.75 mm lowering gave 98.658–101.398 N support against 100.028 N weight. Net force ranged from −1.369 to +1.370 N. The ±5 N band passed refinement. Tightening to ±0.0001 N failed. Released load stability remains unknown.

### Remote-centre pivot

Open [Remote-centre pivot](http://127.0.0.1:8078/builder#pivot) and choose **Check pivot**. Two 20 × 0.5 mm clamped leaves, 3 mm deep at 210 GPa, meet a rigid platform at ±9 mm. The nominal half-angle is 16.699244° for a target 30 mm below the platform. Prescribe rotation, solve translations and internal degrees of freedom under zero resultant force and check the reduced tangent for stability. Compensation changes the fixed mounts while preserving platform attachments. Aiming at about 30.30546 mm reduces the 0.29752 mm instantaneous centre error at rest to numerical zero.

The allowance applies to radial displacement of a virtual point fixed to the platform. The instantaneous centre inferred from the equilibrium derivative migrates by about 1.775 and 1.799 mm respectively over ±1°. These are distinct metrics. This geometry is independent of the earlier linear plate comparison in `rcc_pivot.py`.

| Rotation | Allowance (µm) | Nominal / compensated excursion (µm) | Outcome |
| --- | ---: | ---: | --- |
| ±0.5° | 4.4 | 4.762 / 3.964 screened | Only compensated passes |
| ±1° | 20 | 16.608 / 15.694 raw, 16.766 / 15.854 screened | Both pass |
| ±5° | 20 | 393.586 / 390.956 raw | Both fail |

Screen the peak with the maximum vector discrepancy between 8 and 16 elements per leaf plus the Hermite midpoint interpolation mismatch. Require mesh discrepancy at most the larger of 0.000001 mm and 2% of peak. A 32-element spot check at ±1° gave 16.647 / 15.734 µm. At 100 mm offset, 5° convergence half-angle, 80 × 0.1 mm leaves and ±20°, the mesh check withheld a pass even with 100 mm allowance. These sampled checks cannot guarantee a continuous bound.

## Analysis and limitations

Local stability, available drive and relative energy each need their own verdict. Likewise the pivot's corrected centre at rest tells little about its largest usable rotation. The next physical comparison should replace the ideal guides and averaging linkage with compliant geometry, package the spring and check finite motion against the plate. The studies do not establish yield margin, fatigue life, contact clearance, out-of-plane stability or dynamic capture. Detent and pivot studies have no plate export. Independent finite-angle validation and measured cycles remain open.

## Reproduction

Run from the repository root with Studio running on the indicated port. The 64-element check uses the same solver with a finer discretisation.

```sh
uv run pytest -q -o addopts="" tests/flexure_designer_gen3/builder/test_{detent,pivot_study,force_design,force_cycle,cycle_import,bistable_toggle}.py tests/flexure_designer_gen3/test_builder_synthesize_endpoint.py
uv run python - <<'PY'
from flexure_designer_gen3.builder.detent import DetentGoal, _size, _solve
goal = DetentGoal(pitch_mm=1.25, pitch_tol_mm=.05, peak_n=20, force_tol_n=2, capacity_n=25, travel_mm=1.5)
print(_solve(_size(goal), 64)[0])
PY
for view in force_detent force_preload force_pivot force_design force_cycles workspaces
do
  STUDIO_BASE=http://127.0.0.1:8078 uv run python "scripts/ui_smoke/${view}_smoke.py"
done
```

104 focused tests passed. All six browser workflows passed on port 8789.
