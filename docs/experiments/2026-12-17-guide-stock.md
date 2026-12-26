# A 3 mm guide in Point design

17 December 2026 · Simulated on macOS, Python 3.12 · Physical measurements pending

Open the [6061 guide](http://127.0.0.1:8078/studio?example=aluminum) on the local preview or load the [saved brief](../../examples/guide-6061-laser.flexure.json) with **Open brief**. Select **Run verification**. The design has a 150 × 90 mm envelope and a 1 mm positive Y input. The limit of 138 MPa is an example design choice, half the registry's nominal yield. The fixture and stock have not been characterized.

## Reproducing the comparison

The first row reproduces the [original contributed brief](https://github.com/Jule-Labs/flexure-designer/pull/13), which predates the material selector. To recreate it, use spring steel, wire EDM, a 400 MPa limit and the same 3 mm stock and 0.6 mm blades. The second row changes both the material and the generated platform geometry.

| Model | Input force | Corrected beam stress | Input / output, plate | Lateral drift | Minimum web between cut loops |
|---|---:|---:|---:|---:|---:|
| Legacy spring steel, EDM | 3.320 N | 195.9 MPa | 0.99913 | 1.320% | 0.60 mm (0.55 mm before #11) |
| 6061-T6, laser | 1.145 N | 67.6 MPa | 0.99913 | 1.320% | 0.60 mm |

The registry provides Young's modulus and Poisson's ratio for the plate. The plane stress solve uses a reference thickness of 3 mm and scales linear stiffness to the design depth. The beam model uses the selected stock depth directly. Force takes the larger of the beam prediction and the plate stiffness correction. These are positive-stroke simulations. No reverse travel, fatigue life or physical accuracy is established.

The [reported root step](https://github.com/Jule-Labs/flexure-designer/issues/11) came from the motion slot around the platform reaching into the outer mount pad. In the laser variant the platform recedes by half a blade thickness on each side. The supports and motion points stay fixed. Since the root-strip correction for that issue, the pad keeps a strip as wide as the blade behind each root, so the legacy EDM outline also has a 0.60 mm minimum web and meets the 0.6 mm laser floor. A rerun on 18 December 2026 (macOS, Python 3.13) gave the same force, stress, ratio and drift for that row as before the correction. The minimum-web check compares distinct loops, including holes and the outer boundary. It cannot detect every neck formed by two edges of the same loop. The process floor is a screening assumption and drawings have nominal dimensions.

## Collecting evidence

1. Save the brief, simulation report and exported drawing together. Record the brief's SHA-256, stock lot, measured thickness, material condition, process settings, cutter compensation and grain direction. Keep the nominal drawing separate from the compensated toolpath.
2. The [width coupon](../../examples/guide-6061-width-coupon.svg) is a 60 × 30 mm nominal outline. Check imported scale. From the top edge with a 6 mm margin the four slots leave 0.5, 0.6 and 0.8 mm webs. The 0.5 mm web is deliberately below the assumed floor. Record missing webs as failures. Measure each surviving web at three positions and record instrument resolution. The coupon screens dimensional bias and cannot qualify fatigue life.
3. For an independently reviewed specimen, record the clamp arrangement, input and output locations, datum, gauge resolution and force sign. Measure as-cut blade widths at the roots and midspan. Record the unmodified model prediction before collecting data.
4. Use the [CSV header](../../examples/guide-6061-measurements.csv) for successive samples from the same fixture. Use separate cycle numbers and loading or unloading labels. Preserve signed forces and displacements. Leave unavailable lateral readings blank. This is a recording template for comparison, with no automatic import in Point design yet.
5. Compare the measured force at the common stroke with the prediction, then review the return offset and spread across repeated cycles. Keep any as-built rerun separate. A local root defect cannot be represented by changing every blade to the same width.

## Compare a pair of saved predictions with repeated cycles

Run the following from the repository root with a new output directory.

```sh
uv run python -m flexure_designer_gen3.builder.guide_comparison \
  examples/guide-comparison-synthetic.json \
  examples/guide-comparison-synthetic.csv \
  artifacts/guide-comparison-demo
```

Open `curves.svg` for the overlay and `report.json` for the predictions, interpolated cycles, signed errors and repeatability. The command refuses to overwrite an existing directory. The supplied data are **synthetic**. They exercise the comparison and do not predict the response of the aluminum guide.

For the example, let x be the input displacement in mm. The original force is x N and the as-built force is 1.1x N. The synthetic cycles differ from that second line by ±0.01 N during loading and an additional −0.02 N during unloading. The two prediction lines are prescribed test inputs. No solver or fit generated them.

| Branch | Common stroke | Peak absolute error of original | Peak absolute error of as-built | Largest cycle spread |
|---|---|---:|---:|---:|
| Loading | 0–1 mm | 0.10 N | 0.00 N | 0.02 N |
| Unloading | 0–1 mm | 0.08 N | 0.02 N | 0.02 N |

### Prepare a specimen record

1. Copy the [study JSON](../../examples/guide-comparison-synthetic.json). Record the specimen, stock, process, fixture, force and displacement resolutions. Keep the SHA-256 of the original brief in all records. Use `synthetic: false` only for documented measurements.
2. Archive the original input displacement and force arrays before measuring. For the as-built prediction rerun the model with the observed dimensions and the same fixture. Store the result separately, preserving the original brief reference. Both predictions must use increasing displacement in mm and signed force in N. The comparison uses one reversible prediction per configuration and does not model hysteresis.
3. Use the existing [CSV header](../../examples/guide-6061-measurements.csv). Give every cycle its own ID. Record at least two strictly increasing input displacements for `loading`, then at least two strictly decreasing ones for `unloading`. For a negative drive, set `loading_direction` to `decreasing` in the study and reverse those directions. Keep the force sign, including at zero displacement. Output and lateral readings are retained in the source CSV and are outside this force comparison.
4. Run the command with the new files. Review the shared interval first. The comparison clips to the intersection of **all** traces and linearly interpolates at every knot inside it. A shorter cycle reduces coverage for everyone. Signed error is the cycle mean minus the prediction. Spread is the largest difference between cycles at the same displacement on the same branch. With one cycle it is unavailable.

Keep the raw CSV, brief, fixture description and model revisions together. A close match applies only to the tested specimen and range. Check any future calibration on a second specimen before applying it elsewhere.
