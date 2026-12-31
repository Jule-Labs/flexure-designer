# Evolve a parallel guide

Open **Freeform builder → Evolve** or [launch the experiment locally](http://127.0.0.1:8078/builder#evolve).
The first run uses a bundled parallel guide with 1 mm travel, a 1:1 motion ratio
and 3 mm laser-cut 6061-T6 aluminum. It leaves the current drawing alone.
This experiment varies blade widths and switches between two known guide
layouts. It cannot evolve an arbitrary Freeform drawing.

![A direct guide compared with a pinned compound guide](../images/evolve.png)

## Compare screening and simulation ranks

Select a survivor and choose **Verify in simulation**. Repeat for another
survivor in the same generation. Expand the simulation summary below the
cards to compare both ranks. Evolve only runs simulations you request.

Screen rank is the card position. Simulation rank includes only guides that
passed every simulation check and have an input force result. Lower force
comes first, with trial ID breaking ties. Ranking uses the unrounded force
value. The table displays force rounded to 0.001 N. The summary counts passed,
failed, inconclusive, unchecked, checking and request error results separately.
It names a leader after at least two guides pass. For example, a guide ranked
third on screen can lead the simulation passes while other guides remain
unchecked. The summary updates as results arrive. A failed retry keeps the last
completed result and marks the request error in the table and summary.

The comparison follows the selected generation. An older survivor keeps
its simulation if it survives again in the same run. A new search starts
with fresh results. Physical validation is still required.

## Try a branch

1. Leave the seed at 17 and the generation count at 3. The starting generation
   G0 screens four guides. G1 and G2 each add four children. Older guides can
   keep their place. Select a generation to see its survivors or use the trial
   menu to inspect candidates that dropped out.
2. Pin **Compound #0**, then select **Direct #6** in G2. Compare the force,
   stress and missed checks. The moving outline interpolates between the rest
   and driven beam shapes with displacement exaggerated four times. **Pause**
   holds the driven shape.
3. Select **Compound #0** again. Lock **in_cB** and choose **Evolve from
   selection**. The parent becomes the only member of G0. Its inner blade
   must remain, so this branch cannot switch to the direct layout. Leave at
   least one blade unlocked. **Previous run** switches between the last two runs.
4. Choose **Verify in simulation** and expand the result to see the individual
   checks. This can take several minutes. A promising screen can still fail
   verification. Both are model predictions and require physical validation.
5. Choose **Open copy in Freeform** to edit the selected guide alongside your
   original. **Save generation** downloads all survivors as an editable project.
   Reopen it with **Project → Open project**. The run history, pins and simulation
   results only live in the current editor session.

## How selection works

Survivors rank by fewest missed checks, then lowest input force, then smallest
travel error. The history shows the leading force and the number of each family
retained. A failed trial can survive, particularly when protecting both families.

- **Protect both families** allows layout changes and reserves up to two places
  per available family in a four-guide population.
- **Allow family changes** permits the same switches with no reserved places.
- **Widths only** keeps each child in its parent's family.

**Run from baseline** starts again with both families and optionally locks bA.
The checkboxes beside individual widths apply to branches and editable copies.
Shared widths carry over when switching families. Added blades start at nominal
width before mutation. The experiment samples widths from 0.6 to 2 mm and
accepts 1–12 generations per run, including G0. A branch needs at least two
generations to produce children.
