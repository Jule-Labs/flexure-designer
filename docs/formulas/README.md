# Flexure formula reference

`flexure_formulas.json` lists 30 published closed-form results for flexure elements. Each entry has a Python expression, a citation and a worked example. The data gives independent checks for the solvers, as [Contributing](../../CONTRIBUTING.md) asks for mechanics changes. It can also be read by other tools.

The formulas are restated in our own notation. Each one cites the author, the work, the equation and the printed page. No text, tables, figures or worked examples are copied from the sources. The examples use our own numbers.

The formula library uses SI units (m, N, Pa). Solver inputs use mm, N and MPa. When passing solver values to a formula, divide lengths by 1,000 and multiply moduli and stresses by 1,000,000. Forces in N stay unchanged. Check each entry’s output units before comparing results.

## Use it

```sh
uv run python scripts/flexure_formulas.py             # agreement with Flexure Designer, one line per case
uv run python scripts/flexure_formulas.py --markdown  # the same as a Markdown table
uv run pytest -q tests/flexure_designer_gen3/builder/test_formula_reference.py
```

```python
from flexure_formulas import formulas, evaluate      # scripts/ on sys.path
f = formulas()["circular_notch_rotation_compliance"]
evaluate(f, {"E": 200e9, "w": 0.01, "t": 0.5e-3, "r": 5e-3})   # rad/(N*m)
```

## Entry fields

| Field | Content |
|---|---|
| `id` | Stable snake-case key |
| `name`, `element` | What the formula is for |
| `quantity` | `symbol`, `meaning` and SI `unit` of the result |
| `expression` | Python expression that uses only names from `math` and the entry's variables. The loader parses it and allows only arithmetic and `math` calls |
| `variables` | For each name: `meaning`, SI `unit` and `range` `[min, max]`, where `null` means open. The ranges are plausibility limits for typical parts, not source statements |
| `validity` | Optional Python condition over the variables, for example `0.05 <= t/r <= 0.65`. It gives the range that the source's accuracy statement covers |
| `assumptions` | Model assumptions and conventions |
| `accuracy` | `text` reports what the source states. `max_rel_error` is the worst stated relative error inside `validity`, or `null` when the source gives none |
| `source` | `citation`, `equation` and printed `page`. Some entries add `original`, for a formula reproduced by a review that cites it, or `accuracy_from` |
| `example` | `inputs` (SI), `expected` value and `unit`, computed by us |

All quantities are SI: m, N, Pa and rad. Flexure Designer works in mm, N and MPa. The check script converts between the two.

## Coverage

- **Hinges.** Leaf: rotation, deflection and axial compliance. Right circular notch: the exact integral, full and thin Paros–Weisbord, two Tseytlin forms, deflection, axial compliance and peak stress. Elliptical notch. Corner-filleted leaf.
- **Pseudo-rigid-body models.** Small-length pivot, cantilever spring constant, cantilever tip path.
- **Fixed-guided leaf.** Stiffness, stress from deflection, deflection at yield and fatigue-limited deflection.
- **Guides.** Parallelogram: stiffness, parasitic axial motion and axial stiffness. Double parallelogram: stiffness and axial stiffness.
- **Buckling.** Euler buckling of a fixed-guided leaf and of a leaf clamped at both ends.
- **Amplifiers.** Lever, bridge and Scott-Russell displacement ratios.

## Sources

- N. Lobontiu, *Compliant Mechanisms: Design of Flexure Hinges*, 2nd ed., CRC Press, 2020.
- L. L. Howell, *Compliant Mechanisms*, Wiley, 2001.
- Y. K. Yong, T.-F. Lu, D. C. Handley, Precision Engineering 32:63–70, 2008, [doi:10.1016/j.precisioneng.2007.05.002](https://doi.org/10.1016/j.precisioneng.2007.05.002). This paper is the read source for the Paros–Weisbord (1965) and Tseytlin (2002) equations and their accuracy against FEA.
- S. Awtar, A. H. Slocum, E. Sevincer, J. Mech. Des. 129:625–639, 2007, [doi:10.1115/1.2717231](https://doi.org/10.1115/1.2717231).
- J. Zhu, G. Hao, T. Liu, H. Li, Mech. Mach. Theory 186:105347, 2023, [doi:10.1016/j.mechmachtheory.2023.105347](https://doi.org/10.1016/j.mechmachtheory.2023.105347).
- Y. Liu, Q. Xu, Mech. Sci. 7:119–126, 2016, [doi:10.5194/ms-7-119-2016](https://doi.org/10.5194/ms-7-119-2016).
- Purdue ME 323 course notes on Euler buckling (URL in the entry).

### Notes on two printed equations

Lobontiu's Appendix A3 has two equations that do not match the book's own integral definition (Eq. 2.6). The entries use the corrected forms, and the test integrates the definition numerically to confirm them.

- In (A3.1), the prefactor of the circular-notch C_uy-Fy is printed as 3/(2Ewt(4r+t)). The consistent prefactor is 3/(2Ewt²(4r+t)²).
- In (A3.3), the last term of the elliptical-notch C_uy-Fy lacks a factor of 4. Only the rotation compliance of the elliptical hinge is in this file.

## Agreement with Flexure Designer

The test compares 55 cases. Each case is allowed the error the source states, or a stated discretisation allowance for exact beam results. A positive difference means Flexure Designer is more compliant (or stiffer, for stiffness and load quantities) than the formula. The plate cases use the builder's thickness-graded quadratic (T6) plane-stress mesh with 8 elements across. They change by less than 1 % between 4 and 16 elements across.

| Formula | Flexure Designer model | Difference | Allowed |
|---|---|---|---|
| Leaf hinge rotation | `notch_hinge` module, linear frame | +0.1 to +0.6 % | 1 % |
| Leaf hinge rotation | plate mesh, l/t = 10, 20, 40 | +3.7, +1.8, +0.8 % | 5 % (no stated bound) |
| Leaf deflection and axial compliance | `fixed_guided_blade`, linear frame | 0.0 % | 1 % |
| Circular notch, exact integral = full Paros–Weisbord | plate mesh, t/r = 0.05, 0.10, 0.25, 0.50 | +1.8, +3.8, +9.3, +17.1 % | 5, 5, 10, 19.2 % |
| Circular notch, thin Paros–Weisbord | same | +1.1, +2.5, +5.8, +9.6 % | 5, 5, 10, 10 % |
| Circular notch, Tseytlin | plate mesh, t/r = 0.10 and 0.50 | +3.8, −4.3 % | 6 % |
| Elliptical notch | plate mesh, two geometries | +1.3, +1.4 % | 2.61 % |
| Corner-filleted leaf | plate mesh, two geometries | +1.0, +1.5 % | 5.72 % |
| Fixed-guided stiffness | `fixed_guided_blade`, linear frame | 0.0 % | 1 % |
| Fixed-guided stress from deflection | `fixed_guided_blade` audit | 0.0 % | 2 % |
| PRBM cantilever tip path | co-rotational cantilever, tip deflection up to 0.5 L | 0.0 to −0.4 % | 0.7 % |
| Parallelogram parasitic axial motion | co-rotational guided leaf | −0.3 to −0.4 % | 5 % |
| Parallelogram stiffness | plate mesh, l/t = 40 and 30 | −3.3, −4.9 % | 5 % |
| Euler buckling, fixed-guided and fixed-fixed | linearised buckling, 16 segments | +0.3, +1.3 % | 2 % |
| Lever ratio | `lever` module, linear frame | 0.0 % | 2 % |
| Leaf axial compliance | legacy `BcmBeam` axial entry, given `EA_n` (fixed in #3) | 0.0 % | 1 % |
| Fixed-guided stiffness | legacy PRB-3R `legacy_prbm_fixed_guided_compliance` | −10 % | 5 %, expected failure, kept for reproducibility, #2 |
| Fixed-guided stiffness | fixed-guided PRB-2R `prbm_2r_fixed_guided` | 0.0 % | 0.01 % |
| PRBM cantilever spring | `PrbModel.prb_1r` | 0.0 % | 0.01 %, same constants |

The circular-notch rows show what the literature reports. The closed forms under-predict compliance as t/r grows, and the plate mesh stays inside each band.

### Pseudo-rigid-body models of the fixed-guided leaf

The multi-body pipeline uses `PrbModel.prb_3r` because both attachments can rotate with their bodies. Three pivots divide the full length at the Gauss–Legendre stations (1 − √(3/5))/2, 1/2 and (1 + √(3/5))/2. A spring with stiffness EI/(Lw) represents a quadrature weight w. The weights are 5/18, 4/9 and 5/18. This integrates the linear bending energy density [M + F(L − x)]²/(2EI) exactly for a uniform beam.

The model omits shear and axial stretch. Large rotations change the moment arms. The linear result gives no accuracy guarantee for large motion, axial preload or buckling. In the rotating-tip cantilever tests against the elastica at FL²/EI of 0.01, 0.5 and 1, deflection errors stay below 2% and shortening errors below 10%.

- `PrbModel.legacy_prb_3r` and `legacy_prbm_fixed_guided_compliance` retain the historical coefficients, including the 1.01 L rest length, for reproducing prior results.
- `prbm_fixed_guided_compliance` uses the two-pivot model for a guided end with zero rotation. It returns displacement divided by the specified load. Use small loads when comparing with the linear limit.
- `PrbModel.prb_2r_fixed_guided` has two pivots 5L/6 apart, each with a spring of 25/6 · EI/L. These are the zero-load values of Eqs. 12, 15 and 23 in P. Liu, P. Yan, Mech. Sci. 8:359–368, 2017, [doi:10.5194/ms-8-359-2017](https://doi.org/10.5194/ms-8-359-2017). `prbm_2r_fixed_guided` solves it with exact link kinematics and an optional axial force.

Error of the guided-end deflection and shortening against the elastica (inextensible beam, numerical solution), with no axial force:

| Deflection / L | 0.001 | 0.05 | 0.10 | 0.19 | 0.28 | 0.36 | 0.46 | 0.56 | 0.66 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| PRB-2R, deflection | 0.0 % | 0.0 % | +0.1 % | +0.2 % | +0.5 % | +0.7 % | +0.9 % | +1.0 % | +0.7 % |
| PRB-2R, shortening | 0.0 % | 0.0 % | +0.2 % | +0.6 % | +1.1 % | +1.8 % | +2.7 % | +3.6 % | +4.2 % |
| Legacy PRB-3R, deflection | +11.1 % | +11.0 % | +10.6 % | +9.4 % | +7.7 % | +5.6 % | +2.9 % | −0.3 % | −3.8 % |
| Linear theory, deflection | 0.0 % | +0.3 % | +1.0 % | +4.0 % | +8.6 % | +15.7 % | +28.2 % | +50.0 % | +90.6 % |

PRB-2R with an axial force P on the guided end (tension positive), at four deflections from 0.02 L to about 0.28 L:

| P·L²/EI | −8 | −5 | −2.5 | +2.5 | +5 | +10 | +20 | +40 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Largest deflection error | 4.2 % | 0.6 % | 0.6 % | 0.3 % | 0.2 % | 0.5 % | 1.4 % | 2.8 % |
| Largest shortening error | 10.1 % | 2.5 % | 0.8 % | 1.3 % | 1.4 % | 1.5 % | 1.3 % | 0.5 % |

Limits of PRB-2R: the guided end must not rotate, because an end moment turns the model by only 0.48 of a beam's rotation. The multi-body solver therefore rejects it. Axial stretch and shear are left out. The model buckles at 10 EI/L², a beam at π² EI/L².

`PrbModel.prb_1r` is for a cantilever with a transverse end force. Its constants are fitted over a large deflection range. The force for a given deflection is 4.7 % above the elastica at small deflection and 1.5 % above it at 0.49 L.

Eleven entries have no matching Flexure Designer case and are checked by their worked example only. They are the circular-notch deflection, axial compliance and stress, the small-length pivot, yield and fatigue deflection, the two double-parallelogram results, parallelogram axial stiffness, and the bridge and Scott-Russell ratios. The test integrates the circular-notch deflection and axial compliances numerically. The PRBM cantilever spring is compared only with `PrbModel.prb_1r`. The builder families `bridge_amplifier` and `scott_russell` are experimental, and their geometry does not map one-to-one onto the rigid-link formulas, so they are not compared.


### Width effects in builder beam audits

The builder uses Young’s modulus E for beam bending. Each compliant primitive reports its stock depth divided by the in-plane bending thickness in `beam_width_band`, with E and the fully constrained isotropic limit E/(1 − ν²). Without a Poisson ratio the constrained value is unavailable. At a ratio of 10 or higher the audit warns about the possible change in local bending stress and stiffness at fixed deflection. The threshold is a screening heuristic. Edge restraint and geometry determine the actual effect. The reported band leaves the solver and verdict unchanged and does not bound the error of a complete mechanism.
