# Point design examples for 6061 sheet: spring-steel model results

Point design models every plate as spring steel, with E = 200 GPa. It has no material choice yet (#5). The 3 mm 6061 examples in the README were sized and verified with that steel model. Each one is a steel-model approximation of a 6061 part.

## What carries over to 6061

For small bending at a fixed stroke, displacement results depend on geometry, not on the modulus. The ratio, the output travel, the lateral drift and the X/Y and Z/Y stiffness ratios therefore apply to the 6061 part as shown.

## What belongs to the steel calculation

- **Force and stiffness.** The input force and the output stiffness that **Run verification** shows are for spring steel.
- **Stress limit.** The stress limit saved in the brief is a steel number (400 MPa, or 750 MPa for the folded 15:1 preset). A pass against it is not a 6061 strength check.

## Aluminium values are hand estimates

The 6061 numbers in each README entry are not designer output. They scale the steel force, stiffness and stress by 68.9/200 = 0.345, the ratio of the moduli. This holds only for small, travel-controlled bending in the linear range. Compare the scaled stress with the yield strength of the sheet you use yourself. The designer's material table lists 276 MPa for Al6061T6. The scaling does not cover fatigue, the condition of the cut edge, kerf or the actual blade width.
