# Mechanism families

## Fixed-interface guide comparison

In **Library**, open **Parallel guide** in Freeform. Under **Project**, lock any critical blade widths, open **Compare guide families** and choose the objective. The comparison also works on compatible 1:1 guides transferred from Point design. Use **Open copy** to keep a proposal alongside its parent. Closing the panel discards the shortlist.

To resume from an earlier guide, open it in **Project** and expand **Compare guide families**. Under **Branch with additional locks**, check one or more blade widths and select **Create branch**. Checked, disabled blades are inherited locks. The copy keeps the guide’s geometry and brief. Its parent retains its original locks. Save the project to keep both designs. On the branch, reopen **Compare guide families** and run **Compare guides** to search with the combined locks.

Both generators preserve the two mounts and the drive and readout coordinates. They support X or Y travel, mirrored layouts, spring steel or 6061-T6 and one fixed sheet depth from the selected design. The mounts must align along the travel axis and the moving ports must lie on their perpendicular bisector. Custom frame holes are currently excluded.

| Family | Layout | Adjustable dimensions |
|---|---|---|
| Folded parallelogram | Two outer blades drive an intermediate stage. A second pair returns to the moving platform. Mount spacing must exceed 8 mm. | Outer and inner blade widths |
| Direct two-blade guide | Two blades connect the mounts to a 4 mm crossbar on the platform’s input edge. The distance from mounts to crossbar centre must be at least 8 mm. | Outer blade widths |

The search tests the current widths and the minimum width, then samples blade pairs up to 2 mm with the selected seed. The minimum is the larger of the tuning floor and the process floor (0.6 mm laser or 0.35 mm wire EDM). Each family gets a budget of 2–24 trials. Repeated widths count once in the displayed evaluation total. A locked inner blade excludes the direct design. **Match blade pairs** propagates a lock to its partner and rejects conflicting locks. The accepted copy records the objective, seed, budget, pairing and locks. Replay from the original parent for identical starting widths.

Every candidate undergoes the same linear beam comparison and manufacturing checks including sampled motion clearance. Results prioritize fewer missed limits, then lower drive force, peak stress, drift or absolute travel error. Only candidates with no misses count as matches. When no sampled candidate meets all limits the closest misses remain available for inspection. This bounded search cannot establish infeasibility or authorize export. For detached geometry use **Tune flexures** to adjust the existing blades in place.

### Aluminum reference

With the library guide, a 1 mm imposed stroke, 3 mm sheet, laser cutting, default force objective and 0.6 mm blades, the folded layout predicts 1.028 N and 62.91 MPa. The direct layout predicts 4.070 N and 159.22 MPa, above the 138 MPa limit. At 0.5 mm both layouts meet the screened limits. These are linear predictions. Plate results and physical measurements require separate checks.

Regression coverage lives in `test_guide_search.py` and `scripts/ui_smoke/guide_search_smoke.py`.

### Recheck Evolve finalists

Run the [parallel-guide verification example](experiments/guide-finalists.md) to compare the screening order with Studio checks on the actual blade widths and layout of each survivor.
