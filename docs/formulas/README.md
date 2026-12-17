# Flexure formula reference

`flexure_formulas.json` lists 30 published closed-form results for flexure elements. Each entry has a Python expression, a citation and a worked example. The data gives independent checks for the solvers, as [Contributing](../../CONTRIBUTING.md) asks for mechanics changes. It can also be read by other tools.

The formulas are restated in our own notation. Each one cites the author, the work, the equation and the printed page. No text, tables, figures or worked examples are copied from the sources. The examples use our own numbers.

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

The test compares 53 cases. Each case is allowed the error the source states, or a stated discretisation allowance for exact beam results. A positive difference means Flexure Designer is more compliant (or stiffer, for stiffness and load quantities) than the formula. The plate cases use the builder's thickness-graded quadratic (T6) plane-stress mesh with 8 elements across. They change by less than 1 % between 4 and 16 elements across.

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
| Fixed-guided stiffness | legacy PRB-3R `prbm_fixed_guided_compliance` | −10 % | 5 %, expected failure, #2 |
| PRBM cantilever spring | legacy `PrbModel.prb_1r` | +17.4 % (= 1/γ) | same constants, expected failure, #2 |
| Leaf axial compliance | legacy `BcmBeam` axial entry | ×3600 to ×4444 | 1 %, expected failure, #3 |

The circular-notch rows show what the literature reports. The closed forms under-predict compliance as t/r grows, and the plate mesh stays inside each band.

Eleven entries have no matching Flexure Designer case and are checked by their worked example only. They are the circular-notch deflection, axial compliance and stress, the small-length pivot, yield and fatigue deflection, the two double-parallelogram results, parallelogram axial stiffness, and the bridge and Scott-Russell ratios. The test integrates the circular-notch deflection and axial compliances numerically. The PRBM cantilever spring is compared only with the legacy helper. The builder families `bridge_amplifier` and `scott_russell` are experimental, and their geometry does not map one-to-one onto the rigid-link formulas, so they are not compared.
