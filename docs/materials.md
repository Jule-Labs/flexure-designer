# Sheet material data with sources

Published values for common flexure sheet stock, for choosing a material and for checking new entries in `builder/materials.py`. The builder registry supplies shared properties for legacy YAML presets too.

Units are GPa, MPa and kg/m³. Pages are the printed pages of the source. "Calculated, not published" marks our own arithmetic. "Not stated" means that the source does not say, so do not assume R = −1.

| Material | E | Yield | Ultimate | Fatigue strength (cycles, R) | Density | Source |
|---|---|---|---|---|---|---|
| 301 stainless, ½ hard | 185 along rolling, 194 across | 758 min | 1034 min | 379 (cycles and R not stated) | 8030 | [1] pp. 2, 4, 5, 9 |
| 301 stainless, full hard | 174 along rolling, 196 across | 965 min | 1276 min | 552 (cycles and R not stated) | 8030 | [1] pp. 2, 4, 5, 9 |
| 17-7 PH, TH 1050 | 200 | 1034 min | 1241 min | 438, heat-treated surface (15 × 10⁶, R not stated) | 7650 | [2] pp. 4, 6 |
| 17-7 PH, RH 950 | 200 | 1310 min | 1448 min | 534, heat-treated surface (15 × 10⁶, R not stated) | 7650 | [2] pp. 4, 6 |
| 304 stainless, annealed | 200 | 205 min | 515 min | **calculated, not published:** 180 = 0.35 × 515 (10⁷, R not stated) | 7900 | [3] pp. 3, 4, 7 |
| 316 stainless, annealed | 200 | 205 min | 515 min | **calculated, not published:** 180 = 0.35 × 515 (10⁷, R not stated) | 8027 | [4] pp. 5, 6, 11 |
| SAE 1008 hot-rolled sheet, 1.7–4.6 mm | 207 (assumed in source) | 250 mean | 359 mean | 112–144, range of the 24 tests that lasted 2.05 × 10⁵ to 8.2 × 10⁵ cycles (zero mean stress, strain control); not an endurance limit | — | [5] |
| SAE 1010 hot-rolled sheet, 6.4 mm | 207 | 227 | 326 | 105 (7.5 × 10⁶, zero mean stress, fitted) | — | [6] |
| ASTM A36 | 203.6 | 265 | 475 | 218 (5 × 10⁵, zero mean stress, fitted) | — | [7] |
| 5052-H32 | 70.3 | 193 typical | 228 typical | 117 (5 × 10⁸, R = −1) | 2680 | [8] p. 1 |
| 6061-T6 | 68.3 | 276 typical | 310 typical | 97 (5 × 10⁸, R = −1) | 2700 | [9] p. 1, density [10] p. 1 |
| 7075-T651 | 71.0 | 503 typical | 572 typical | 158 (5 × 10⁸, R = −1) | 2810 | [11] p. 1, density [12] p. 1 |
| 1095 strip, hardened and tempered, 0.4 mm | 210 | 1650 | 1850 | 680 at 0.381 mm (cycles not stated, R = −1, 5 % failure probability) | 7850 | [13] pp. 4, 5; [14] pp. 4, 5 |
| 1095 strip, hardened and tempered, 2.5–3.5 mm | 210 | 1450 | 1600 | none published at this thickness | 7850 | [13] p. 5; [14] p. 5 |
| Birch plywood, 4 mm nominal, 3 plies ([experimental model](guide.md#plywood-experimental)) | 10.69 along face grain, 6.81 across (tension and compression) | — | 45.8 tension, 31.8 compression, along face grain (characteristic) | none found | 680 | [15] pp. 18, 19 |

## Reading the table

- **6061-T6.** The registry's 96 MPa is marked as a placeholder. The cited value is 97 MPa at 5 × 10⁸ reversed cycles. It is a fatigue strength at a stated life, not an endurance limit.
- **`spring_steel`.** The registry uses 1500 MPa yield and an estimated 600 MPa fatigue anchor for screening. The 1095 sheet gives 680 MPa in reversed bending at 0.381 mm, and its chart falls to about 600 MPa at 1.0 mm. No value is published at 2.5–3.5 mm, so how the fatigue strength of hardened 1095 depends on thickness is still open.
- **304 and 316.** The 180 MPa is not a value read from the data sheets. It is our calculation: the data sheets' rule of about 35 % of tensile strength, applied to the 515 MPa minimum. Treat it as an estimate.
- **Mild steel.** No mill datasheet with a fatigue value was found, so these rows use published test data. Cycles are the source's reversals divided by two.
- **SAE 1008.** The range covers every test in the archive file that lasted at least 2 × 10⁵ cycles: 24 of 67, six at a strain amplitude of 0.0008 (one listed as 0.00079) and 18 at 0.001. The stresses are the source's whole-MPa values, without further rounding. The 112 MPa test lasted 3.4 × 10⁵ cycles. The longest test lasted 8.2 × 10⁵ cycles, so the data supports no value at 10⁶ cycles and no endurance limit.
- **301.** Cold rolling lowers E along the rolling direction. Blades cut along and across the sheet differ in stiffness by about 13 % at full hard.
- **Plywood.** The source publishes two moduli for this panel: 10.69 GPa along the face grain and 6.81 GPa across it. The [experimental plywood model](guide.md#plywood-experimental) in Freeform uses only the along-grain value, as one isotropic modulus, and assumes that every flexure runs along the face grain. The across-grain value is not used. The panel shear modulus is 620 MPa ([15] p. 20), far below E / 2(1 + ν), so an isotropic model overstates torsional and out-of-plane stiffness. The model leaves those checks out. The source has no 3 mm row.
- **Cut edges.** None of these sources tests a laser-cut edge. Recast, heat-affected zone and dross lower fatigue strength, and the heat softens cold-worked or hardened stock. Test a coupon.

The sources call their data typical or informational, not design limits. Get a mill certificate for a real part.

## Reading screening results

The fatigue model pairs the highest linear bending stress with the lowest yield and fatigue anchors across participating materials. This can be conservative for mixed stock. After the Soderberg mean-stress correction, Basquin interpolation is linear in log stress and log cycles between yield at 10³ cycles and the fatigue anchor at 10⁶ cycles. The `infinite` flag represents the model’s assumed plateau. Check `fatigue_basis` or the mixed-stock `fatigue_bases` for the underlying estimates. Aluminum, Ti-6Al-4V, PEEK and printed polymer anchors are placeholders. If data or a solve is missing, a requested check returns `pass: null` with a reason. The report’s `ok` field indicates successful report generation.

Thermal drift uses a single expansion coefficient for the entire part. The screening estimates in µm/(m·K) are 12 for spring steel, 23.6 for 6061-T6 and 65 for PETG. Use `alpha_per_k` in 1/K to supply stock-specific data. Mixed stock and materials without a coefficient require an override. Missing readouts and ill-conditioned stiffness matrices give null drift with an explanation.

Builder buckling uses the linear force needed to reach the declared translational stroke, or the declared input magnitude when no stroke is set. For a rotational input the anchor magnitude is interpreted in N·mm and the translational stroke field is ignored. Force and moment are reported separately in N and N·mm. The critical factor scales that reference load. Only a verified tension-dominated spectrum qualifies as stable without a positive root. Check `status` for missing loads, failed solves or unavailable analyses.

## Sources

1. ATI, *ATI 301 Technical Data Sheet*, version 1, 2014. [PDF](https://www.atimaterials.com/Products/Documents/datasheets/stainless-specialty-steel/austenitic/ati_301_tds_en_v1.pdf)
2. Cleveland-Cliffs, *17-7 PH Stainless Steel* product data, 2024. [PDF](https://www.clevelandcliffs.com/_assets/_eb15314af477616a40b17eafbaeabe27/clevelandcliffs/db/1190/10504/file/CLF_ProductData_17-7-PH+Stainless+Steel_72024.pdf)
3. ATI, *ATI 302/304/304L/305 Technical Data Sheet*, version 1, 2014. [PDF](https://www.atimaterials.com/Products/Documents/datasheets/stainless-specialty-steel/austenitic/ati_302_304_304l_305_tds_en1_v1.pdf)
4. Allegheny Ludlum, *Types 316, 316L, 317, 317L* Blue Sheet. [PDF](https://ncsx.pppl.gov/NCSX_Engineering/Materials/StainlessSteel/316_317data.pdf)
5. FD+E archive, SAE 1008 sheet, test data of T. Parker, SAE paper 790463, 1979. [Data](https://fde.uwaterloo.ca/Fde/Materials/Steel/Lowcarbon/parkerSAE1008.html)
6. FD+E archive, SAE 1010 hot rolled, test data of M. Yu, 1989. [Data](https://fde.uwaterloo.ca/Fde/Materials/Steel/Lowcarbon/yuSAE1010_hotRolled_fitted.html)
7. FD+E archive, A36 merged fit. [Data](https://fde.uwaterloo.ca/Fde/Materials/Steel/Lowcarbon/mergedA36_fitted.html)
8. Protolabs, *Aluminum 5052-H32* datasheet. [PDF](https://Protolabs.com/media/iw0mfa0k/datasheet-sm-aluminum5052-h32.pdf)
9. Kaiser Aluminum, *Sheet Coil & Plate Alloy 6061*, rev. 05/06. [PDF](https://Protolabs.com/media/1021492/6061-t651-cnc.pdf)
10. Smiths Metal Centres, *6061 Aluminium*, 2023. [PDF](https://www.smithmetal.com/pdf/aluminium/6xxx/6061.pdf)
11. Kaiser Aluminum, *Sheet Coil & Plate Alloy 7075*, rev. 05/06. [PDF](https://Protolabs.com/media/uyxfxevh/7075_t6-cnc.pdf)
12. Smiths Metal Centres, *7075 Aluminium*, 2023. [PDF](https://www.smithmetal.com/pdf/aluminium/7xxx/7075.pdf)
13. Alleima, *Alleima 20C* (ASTM 1095), 2025. [PDF](https://www.alleima.com/en/technical-center/material-datasheets/strip-steel/alleima-20c/?show=pdf)
14. Alleima, *Alleima 20C compressor valve steel* (ASTM 1095), 2025. [PDF](https://www.alleima.com/en/technical-center/material-datasheets/strip-steel/alleima-20c-compressor-valve-steel/?show=pdf)
15. *Handbook of Finnish Plywood*. [PDF](https://koskisen.fi/wp-content/uploads/materials/Handbook-of-Finnish-Plywood.pdf)
