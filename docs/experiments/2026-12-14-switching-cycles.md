# Switching and hysteresis

14 December 2026 · Experimental model and CSV import

## Hypothesis

A finite-stiffness actuator can change the point at which a guided toggle loses stability. A sufficiently stiff drive may retrace a single elastic branch. The work around a closed command and force loop and the displacement gap at equal voltage answer different questions.

## Setup

[Open Switching & hysteresis](http://127.0.0.1:8078/builder#cycles) in Freeform. Run **Switching example** and **Stiff drive**. Both use the [clamp study's toggle](2026-12-14-force-design.md) with its parallel spring removed. The mount span is 60.4247951 mm, rise 2.1126761 mm and blade width 0.7545272 mm. The sheet is 3 mm thick with elastic modulus 200 GPa. The apex is constrained against rotation and lateral travel. A saved clamp retains its parallel spring when selected separately.

The command moves the far end of an ideal push-pull spring from 0 to 4.5 mm and back to 0. Positive load opposes downward motion. A loaded cycle starts in equilibrium at zero command, which can mean negative apex travel.

## Method

Let x be apex travel, y commanded drive travel, k drive stiffness, p parallel spring rate, L constant opposing load and F(x) the guided toggle reaction. Force balance gives

    k (y − x) = F(x) + p x + L

A held apex must have a positive definite internal tangent. On a traveled branch the combined stiffness F′(x) + p + k must also be positive until the turning point. The solver follows the first branch from rest. It brackets turning points, refines the stiffness zeros and solves for a landing at the same command on the opposite stable branch. Unloading follows the upper branch to its own turning point before returning. A sweep that reverses early retraces its path.

The jump rule assumes immediate settling at fixed command with no overshoot. Its contribution to drive work is zero during the jump itself. Signed loop work integrates drive force against y in traversal order using trapezoids. This estimates energy supplied by the drive under the assumed settling rule. A single equilibrium curve gives no evidence of cyclic loss.

The model covers one pair of simple turning points. It checks up to 2.4 rises of positive apex travel and one rise of negative preload travel. The initial grid uses 60 intervals per rise and 16 elements per blade. The reported grid doubles both. Positive local stiffness minima are probed for hidden instabilities. Missing equilibria, unstable traveled branches, incomplete returns, inconsistent switch counts, overlapping threshold ranges across meshes or mesh changes as large as the smaller work estimate withhold thresholds and work. These are numerical screens. Sampling can still miss a narrow instability.

## Results

| Drive | Opposing load | Switch command | Release command | Work per cycle |
|---|---:|---:|---:|---:|
| 20 N/mm, coarse | 0 N | 3.9278 mm | 2.7668 mm | 50.15 mJ |
| 20 N/mm, refined | 0 N | 3.9166 mm | 2.7623 mm | 49.74 mJ |
| 20 N/mm, refined | 5 N | 4.1666 mm | 3.0123 mm | 49.74 mJ |
| 80 N/mm, refined | 0 N | No switch | No release | 0 mJ |

The 5 N load shifts each threshold by L/k = 0.25 mm, as expected from the command equation. The stiff drive stabilizes the declining part of the reaction curve. A 3.92 mm reversal lies between the two predicted switch commands and is reported as unresolved. The 4 mm rise reference toggle with 60 mm span, 0.5 mm blades, 20 N/mm drive and 12 mm command loses an internal mode on the traveled path and also returns no thresholds.

The default saved latch with 8 N/mm drive and 16 mm command illustrates a separate caveat. The scalar model predicts jumps near 13.95 and 4.15 mm. An internal mode is unstable in the region skipped by the jumps. The UI flags the landing assumption. Stability of the endpoints alone cannot verify capture. The actual trajectory would require transient analysis or a measured test.

## Independent checks

For a synthetic actuator of 1 N/mm, define z = x − 2.5 and y = z³ − 3z + 8.125. The two folding points are at z = −1 and +1. The landing roots are +2 and −2. The test recovers commanded thresholds 10.125 and 6.125 mm and the analytic loop area 2 ∫₁² z(3z² − 3) dz = 13.5 mJ within 0.002 mJ. A reversal just below the first fold has zero area.

Exporting the simulated drive cycle in Chrome and importing it through the CSV reader recovered 49.73723 mJ and both event positions. The browser test also checks an incomplete import, removal, dark mobile layout, saved latch geometry and reopening in a new browser session.

## CSV examples

Use UTF-8 comma-separated text with at most 2,000 data rows and 256 KiB. Provide one loading block and one unloading block with at least three samples each. The command can increase or decrease first. Repeat the reversal sample on both branches. The final command must match the initial command. Responses must match too unless an explicit response tolerance is provided in **CSV format and project storage**. That setting applies to the next file only. It never changes recorded samples or bridges missing command travel. The report retains the endpoint mismatches. Use the measured sensor uncertainty and review any drift.

Mechanical displacement uses `displacement_mm` or `displacement_um`, force uses `force_n` or `force_mn` (millinewtons). Repeated displacements are allowed at jumps. The optional event column marks measured transitions explicitly. The importer leaves unmarked thresholds unknown. This synthetic example gives 6 mJ, switch at 2 mm and release at 1 mm.

```csv
direction,displacement_mm,force_n,event
loading,0,0,
loading,1,3,
loading,2,4,switch
loading,3,3,
unloading,3,3,
unloading,2,1,
unloading,1,0,release
unloading,0,0,
```

For piezo motion, voltage must be strictly monotone within each branch. The largest absolute displacement difference at equal voltage is evaluated on the union of both voltage grids with linear interpolation. This synthetic example gives 1 µm at 20 V. A separate uneven-grid test gives 2.5 µm at 1 V. No mechanical energy is inferred from voltage versus displacement.

```csv
direction,voltage_v,displacement_um
loading,0,0
loading,20,2
loading,40,5
loading,60,8
unloading,60,8
unloading,40,6
unloading,20,3
unloading,0,0
```

## Reproduction and limits

```sh
uv run pytest -q -o addopts="" tests/flexure_designer_gen3/builder/test_force_cycle.py tests/flexure_designer_gen3/builder/test_cycle_import.py
STUDIO_BASE=http://127.0.0.1:8078 uv run python scripts/ui_smoke/force_cycles_smoke.py
```

The project contains scalar measurement records but no suitable measured loading and unloading cycle was found. All curves above are synthetic or modeled. No calibration or physical validation is claimed. The model omits rate effects, inertia, friction, guide compliance, material and actuator hysteresis, yield, out-of-plane modes and contact. A measured system loop combines drive and mechanism behavior. Separating them needs independent measurements.
