# Output-arm study for the S6 reducer

This dimension study for [Evolve](https://github.com/Jule-Labs/flexure-designer/issues/88)
rebuilds both lever stages with a shared output-arm length. The two input
arms stay at 40 mm. The compound platform, couplers, plate depth and frozen
S6 brief stay fixed across the comparison.

From the repository root, choose a new JSON filename in an existing directory.
Supply one depth from 3 to 20 mm and distinct positive arm lengths in mm.

```sh
uv run python -m flexure_designer_gen3.builder.reducer_arms arms.json --depth-mm 8 --arm-mm 3.6 4.2 6
```

If the terminal says `readout flagged`, inspect `realized_readout_flags`
in the scorecard diagnostics before relying on the ratio. The warning can
appear even when the ratio is inside the band or unavailable. It adds no
negative margin by itself.

The example produced these simulated results with a 0.32 kg payload.

| Output arm on both stages | Signed input/output ratio | Inside 70–130 | Out-of-plane mode |
|---|---:|---|---:|
| 3.6 mm | 136.81 | No | 161.9 Hz |
| 4.2 mm (reference) | 99.45 | Yes | 161.6 Hz |
| 6.0 mm | 47.83 | No | 159.3 Hz |

The ratio comes from one plate mesh. The payload frequencies are beam estimates.
Inspect each trial’s scorecard, including diagnostics and notes. A missing ratio
leaves both the ratio and band comparison null. An in-band estimate alone
cannot establish mesh convergence, acceptable stress or a verified design.
The reference layout assumes grounding at the interior mount. Its physical
attachment remains unresolved. No physical validation is implied.

At 8 mm depth, additional samples at 3.7 and 4.9 mm fell inside the ratio
band (129.21 and 72.40). At 5.0 mm the ratio fell just below it (69.45).
These samples bracket the transitions without establishing a usable range.

When filtering JSON, require `ratio_in_band` to be true and inspect the
scorecard. The `missed` list contains only diagnostics with negative margins.
For example, the 3.6 mm arm has an empty list even though its 136.81 ratio
is outside the band. A null ratio means the model could not report it.

Read the negative margins alongside the ratio. At 3 mm depth with 4.2 mm
arms the ratio is still in band, but `oop_f1_hz` misses the 150 Hz floor
at 47.9 Hz. The terminal and each trial’s `missed` list show this separately.

Geometry construction for the reference also reported a fallback frame
boundary and three removed trapped islands. These warnings can be absent
from the worker report. Review the outline and mount attachment separately.
