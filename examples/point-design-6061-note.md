# Point design examples for 6061 sheet: spring-steel model results

The parallel guide, folded 15:1 reducer and spring work stop in this group predate material selection. Their saved briefs omit material and process, so Point design restores them with spring steel (E = 200 GPa) and wire EDM. The reported steel results use these defaults.

For a separate simulation, open the [6061-T6 laser guide](guide-6061-laser.flexure.json) or choose 6061-T6, laser cutting and 3 mm stock in **Stock & process**. Review the stress limit and rerun verification for the new settings. A change of process can change the finished geometry.

## What carries over to 6061

For small bending at a fixed stroke, displacement results depend on geometry, not on the modulus. The ratio, the output travel, the lateral drift and the X/Y and Z/Y stiffness ratios therefore apply to the 6061 part as shown.

## What belongs to the steel calculation

- **Force and stiffness.** The input force and the output stiffness that **Run verification** shows are for spring steel.
- **Stress limit.** The stress limit saved in the brief is a steel number (400 MPa, or 750 MPa for the folded 15:1 preset). A pass against it is not a 6061 strength check.

## Aluminium values are hand estimates

The hand estimates for these three legacy briefs use a modulus correction. They scale the steel force, stiffness and stress by 68.9/200 = 0.345, the ratio of the moduli. This holds only for small, travel-controlled bending in the linear range. Compare the scaled stress with the yield strength of the sheet you use yourself. The designer's material table lists 276 MPa for Al6061T6. The scaling does not cover fatigue, the condition of the cut edge, kerf or the actual blade width.
