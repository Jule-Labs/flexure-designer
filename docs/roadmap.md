# Flexure Designer roadmap

19 December 2026 · [GitHub milestones](https://github.com/Jule-Labs/flexure-designer/milestones) · [Contributing](../CONTRIBUTING.md) · [Previous roadmap](roadmap-2026-12-17.md)

**Start with [#70](https://github.com/Jule-Labs/flexure-designer/issues/70).** Open the parallel guide, change one dimension in a copy and compare the two designs against the same saved requirements. A user should be able to explain why one design is preferable, how sensitive it is to manufacturing variation and what evidence supports the choice.

The four milestones build on each other. Workshop studies and longer-term research can proceed in parallel. GitHub tracks current work and decisions. The exit checks below define what we want to demonstrate.

## [M1 · Mechanism comparison and force curves](https://github.com/Jule-Labs/flexure-designer/milestone/1)

Build on [guide comparison](family-library.md#fixed-interface-guide-comparison) and the [Freeform force curve](https://github.com/Jule-Labs/flexure-designer/pull/53). Keep the original brief, revision, load direction and verification status attached to every result.

- [#70 · Compare mechanisms against one saved brief](https://github.com/Jule-Labs/flexure-designer/issues/70)
- [#71 · Overlay force curves and inspect synchronized motion](https://github.com/Jule-Labs/flexure-designer/issues/71)

**Exit check** — Reopen two designs, compare force, drift, stress and footprint at the same input stroke, and reproduce the same ranking. Show incompatible loads and incomplete traces explicitly. Preserve both branches of a snap response.

## [M2 · Manufacturing tolerances and robust optimization](https://github.com/Jule-Labs/flexure-designer/milestone/2)

Start with the guide and a folded reducer. Carry user-defined process limits through the comparison. Keep mechanical performance, manufacturing suitability and evidence for each material property visible separately.

- [#72 · Propagate process bias and dimensional tolerances](https://github.com/Jule-Labs/flexure-designer/issues/72)
- [#73 · Rank designs by robustness](https://github.com/Jule-Labs/flexure-designer/issues/73) · [Replay the ranking reversal](width-ranking.md)

**Exit check** — Recover the nominal result at zero variation. Compare two designs using identical scenarios, show a ranking reversal and repeat the study with a saved seed. Preserve locks. Distinguish a simulated pass fraction from measured production yield.

## [M3 · Inverse force-curve design](https://github.com/Jule-Labs/flexure-designer/milestone/3)

Let a designer specify the response they want. Start with a constant-force interval, then add a snap target with an explicit loading direction and path.

- [#74 · Define targets and score traces](https://github.com/Jule-Labs/flexure-designer/issues/74)
- [#75 · Synthesize and independently check a candidate](https://github.com/Jule-Labs/flexure-designer/issues/75) · [Parallel guide experiment](guide-synthesis.md)

**Exit check** — Recover a known response, reject a trace that ends before the target interval and explain an unsuccessful search. Recheck the winning design at finer resolution and report any change in branch, peak or constraint status.

## [M4 · AI-assisted design and CAD/CAM integration](https://github.com/Jule-Labs/flexure-designer/milestone/4)

Extend [MCP support](https://github.com/Jule-Labs/flexure-designer/issues/63) so users can ask their own assistant to propose and compare designs. Keep interactive review and engineering checks in the same workflow.

- [#76 · Run a user-initiated proposal loop](https://github.com/Jule-Labs/flexure-designer/issues/76)
- [#77 · Hand off a selected revision to CAD and CAM](https://github.com/Jule-Labs/flexure-designer/issues/77)

**Exit check** — Replay a scripted search, inspect the selected design in the builder and round-trip the plate geometry with units, stock and revision intact. Changing the brief must invalidate any previous authorization for verified export.

## Parallel work

**[Evolve · #88](https://github.com/Jule-Labs/flexure-designer/issues/88)** — [Replay the parallel-guide control](experiments/evolve-guide.md), compare three selection strategies and open earlier survivors in Freeform.

**[Workshop · Physical validation](https://github.com/Jule-Labs/flexure-designer/milestone/5)** — Pair the [width coupon](https://github.com/Jule-Labs/flexure-designer/issues/10) with the [aluminum guide study](experiments/2026-12-17-guide-stock.md). [#78](https://github.com/Jule-Labs/flexure-designer/issues/78) compares original predictions, as-built simulations and measured traces. We can test data handling now. Physical validation requires documented measurements for the stated specimen and range.

**[Research · Mechanics and model extensions](https://github.com/Jule-Labs/flexure-designer/milestone/6)** — Investigate variable-section beams, curved elements, contact and out-of-plane motion. Start with a reproducible reference and an explicit tolerance. Bring a capability into a release milestone once its supported range and limitations are understood.

See the [linear taper study](experiments/2026-12-20-linear-taper.md) for cantilever and fixed-guided reference cases.
