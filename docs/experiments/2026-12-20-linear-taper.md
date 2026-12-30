# Linear taper under a transverse tip load

[Issue #51](https://github.com/Jule-Labs/flexure-designer/issues/51) asks for a straight
blade with a linear change in in-plane thickness. Reversing the taper matters for
a cantilever. Moving the 0.4 mm end of a 2:1 taper to the clamp makes the tip
about 2.83 times as compliant. With rotation restrained at both ends, reversing
that same taper leaves the transverse compliance unchanged.

## Reproduce the comparison

Run `uv run python scripts/taper_study.py` from the repository root.
The script exits unsuccessfully if any 64-segment result differs from the
continuous solution by more than 0.2%. Run
`uv run pytest -q tests/flexure_designer_gen3/builder/test_linear_taper.py`
to check the assembled frame solver against the same reference values.

Each case uses a 20 mm span, 3 mm out-of-plane depth and E = 200,000 N/mm².
The start is clamped. A unit transverse force acts at the other end, with
rotation free or held at zero. The numbers describe small-displacement,
in-plane Euler–Bernoulli bending with no shear deformation.

Let t(x) vary linearly between the stated widths and I(x) = depth × t(x)³ / 12.
Integrate Aₖ = ∫₀ᴸ (L − x)ᵏ / (E I(x)) dx directly from the endpoint dimensions.
The free tip compliance is A₂. The guided tip requires a reaction moment
of −A₁/A₀ per unit force to cancel rotation, giving A₂ − A₁²/A₀.
This last expression is unchanged by reflecting x about midspan.

The last four columns give signed relative error for the indicated number of
segments, computed as stepped compliance divided by continuous compliance minus one.

| Start → end (mm) | Tip | Continuous (mm/N) | 8 | 16 | 32 | 64 |
|---|---|---:|---:|---:|---:|---:|
| 0.4 → 0.4 | Free | 0.8333333 | 0.000% | 0.000% | 0.000% | 0.000% |
| 0.4 → 0.4 | Guided | 0.2083333 | 0.000% | 0.000% | 0.000% | 0.000% |
| 0.8 → 0.4 | Free | 0.1703680 | +0.673% | +0.168% | +0.042% | +0.010% |
| 0.8 → 0.4 | Guided | 0.0662013 | -0.140% | -0.035% | -0.009% | -0.002% |
| 0.4 → 0.8 | Free | 0.4828680 | -1.030% | -0.258% | -0.065% | -0.016% |
| 0.4 → 0.8 | Guided | 0.0662013 | -0.140% | -0.035% | -0.009% | -0.002% |
| 1.6 → 0.4 | Free | 0.0328745 | +1.185% | +0.296% | +0.074% | +0.019% |
| 1.6 → 0.4 | Guided | 0.0172495 | -0.461% | -0.115% | -0.029% | -0.007% |
| 0.4 → 1.6 | Free | 0.2672495 | -2.667% | -0.674% | -0.169% | -0.042% |
| 0.4 → 1.6 | Guided | 0.0172495 | -0.461% | -0.115% | -0.029% | -0.007% |

The largest absolute error fell from 2.667% at eight segments to 0.042% at
64 segments. The uniform case recovers the rectangular blade. These checks
cover the listed dimensions and linear compliance only. Peak stress, travel,
plate effects and physical performance remain unverified.

## Using the profile

`LinearTaperProfile(20, 0.8, 0.4)` in `builder.variable_section` works with
`stepped_segments` and `stepped_chain`. Its `outline_mm` gives the four corners
in local coordinates.

## Inspect a tapered web in a two-slot plate

Run this from the repository root to write a nominal laser DXF in millimetres.

```sh
uv run python scripts/export_taper_plate.py taper.dxf --process laser \
  --length-mm 20 --start-mm 1.2 --end-mm 0.6 \
  --reference fixed_guided_blade --stock-mm 3
```

Choose a new file name each time. The command preserves existing files.
The start and end widths are measured in the plane of the sheet. The
optional straight-blade comparison uses the sheet depth supplied with
`--stock-mm`. Omit both `--reference` and `--stock-mm` to skip it.

Set `--slot-mm` at the wider end and `--margin-mm` for the surrounding frame.
Use `--min-feature-mm` and `--min-slot-mm` to override the chosen process
limits independently. The command refuses undersized cuts or material before
creating the file. Catalog warnings alone still allow export.

The three closed CUT contours describe a 30 × 15.2 mm rectangle and two
20 mm through slots. Each slot widens from 2 to 2.3 mm as the blade narrows.
Reverse the endpoints to reverse the taper. The surrounding 5 mm frame
also carries load, so the isolated beam compliance above does not predict
the response of this plate.

Choose `process="laser"` or `process="wire_edm"`. The exact thinner endpoint
and `margin_mm` must meet the material floor. Midpoint sampling would miss
the thinnest section. Both `slot_mm` and the blade length must meet the slot
floor. For example, the 0.4 mm end in the earlier example falls below the
default laser floor of 0.6 mm. Set `min_feature_mm` and `min_slot_mm` to
match your own process limits.

This standalone drawing leaves kerf compensation, corner radii, wire entry
and process qualification to the user. Freeform integration and taper-specific validation
remain open. No physical tests were performed.

### Compare with a straight blade

Choose `fixed_guided_blade` or `fixed_fixed_blade` to match the intended
end conditions. The helper checks length and both exact endpoints against
the straight blade catalog. A 20 mm taper from 1.2 to 0.199 mm flags
`thickness_end_mm` even when every sampled midpoint exceeds 0.2 mm.
Reversing the taper moves the warning to the start.

These warnings do not block export. Lowering a machine floor cannot clear a
catalog warning. Conversely, a 0.4 mm end lies inside both catalog ranges
but still fails the default laser floor. An empty warning list means
the dimensions supplied fit the selected straight blade ranges.

When you know the sheet thickness, supply it separately from the two
in-plane widths. For example, a 0.8 mm sheet falls below the current
1–20 mm stock range for both straight blade references.

```python
from flexure_designer_gen3.builder.taper_plate import taper_band_warnings
from flexure_designer_gen3.builder.variable_section import LinearTaperProfile

profile = LinearTaperProfile(20, 1.2, 0.6)
warnings = taper_band_warnings(
    profile, "fixed_guided_blade", out_of_plane_thickness_mm=0.8
)
```

Omit the keyword to leave stock depth unchecked. A supplied thickness must
be finite and positive. The stock warning is advisory and leaves the 2D
cut contours unchanged. It does not validate the taper for that stock.
