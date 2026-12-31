# Evolve a parallel guide

Open **Freeform builder → Evolve** or [launch the experiment locally](http://127.0.0.1:8078/builder#evolve).
The first run uses a bundled parallel guide with 1 mm travel, a 1:1 motion ratio
and 3 mm laser-cut 6061-T6 aluminum. It leaves the current drawing alone.
This experiment varies blade widths and switches between two known guide
layouts. It cannot evolve an arbitrary Freeform drawing.

![A direct guide compared with a pinned compound guide](../images/evolve.png)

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
   least one blade unlocked. **Previous run** switches to the immediately
   preceding run only; it is a one-step toggle, not full run history.
4. Choose **Verify in simulation** and expand the result to see the individual
   checks. This can take several minutes. A promising screen can still fail
   verification. Both are model predictions and require physical validation.
5. Choose **Open copy in Freeform** to edit the selected guide alongside your
   original. **Save generation** downloads all survivors as an editable project.
   Reopen it with **Project → Open project**. The run history, pins and simulation
   results only live in the current editor session.

## Replay a completed search

After the last generation finishes, choose **Save run**. The `.evolve.json`
file records the strategy, seed, generation budget, starting guide and locks
used for that search. It also records the final survivors in rank order, even
if you are viewing an earlier generation, plus the software version that
screened them. Changing the controls or checking more locks after the search
does not change those inputs.

Choose **Replay run** and select that file. Evolve screens the guides again
with the installed solver and bundled brief. Use the same software version
for repeatable results. The message above the generations tells you whether
the final trial IDs, families, widths, screening statuses and order match.
It does not compare individual numerical scores or restore simulation results.
Older files without a software version remain replayable. When the file records
a version and either the version or the finalist comparison differs, the
replay message shows both software versions.
A changed ranking stays available for inspection. **Previous run** returns
to the search you were viewing before replay, and can only step back once.

Use **Save generation** for an editable Freeform project, including any
new locks. Stopped searches can still export a completed generation.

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
