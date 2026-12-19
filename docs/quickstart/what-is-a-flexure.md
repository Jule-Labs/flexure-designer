# What a flexure is

*Checked on Flexure Designer 0.1.0 (main at 8ea41e6), 18 December 2026, macOS.*

A flexure is a part that moves because a thin section of it bends. A hinge or a slide moves because two parts rub or roll against each other. A flexure is usually one piece of material, cut from a plate.

Open the [Freeform builder](http://127.0.0.1:8078/builder) and choose the **Parallel guide (1:1 stage)** example.

![The parallel guide example in the Freeform builder at rest](../images/quickstart/what-parallel-guide.png)

The two dark vertical lines are the blades. The grey block is the stage. Push the input and the stage moves sideways while it stays level. Drag **Input stroke (mm)** in the bottom bar to move it. **Deform** makes the motion larger in the drawing only. The readouts keep the true values.

![The same guide with a 1 mm input stroke, drawn 5 times larger](../images/quickstart/what-parallel-guide-moved.png)

## Three terms

- **Blade.** A thin section that bends. The app also says leaf, hinge, notch or neck for short or shaped blades. Its thickness sets most of the stiffness and the stress.
- **Rigid island.** A thick part that hardly bends, such as the stage above or a lever arm. The blades join the islands.
- **Mount, input and output.** The mount (grey, also called ground) is bolted to your machine. You push or pull at the input (green). The output (red) is the point whose motion you care about. Sometimes the input and the output are the same island.

The [glossary](../glossary.md) has one line for each term the app uses.

## When to use a flexure

A flexure is a good choice when

- the motion is small, from micrometres up to a few millimetres,
- the motion must repeat without play, friction or wear,
- you want one part with no lubrication and no assembly,
- the part must stay clean, with no grease and no wear particles.

Use a hinge or a slide instead when

- the part must travel far compared with its size,
- the part must stay in place without a holding force. A blade pushes back like a spring, unless it is designed to snap into a second position,
- the load is large compared with what a thin blade can carry,
- the part is cycled many times at high stress. Fatigue life is not checked by this preview.

A flexure also moves a little in directions you did not ask for. The app calls this drift or parasitic motion. It reports it with each design.

## Next

- [Your first part](first-part.md): design, check and export a lever reducer in Point design.
- [Reading the checks](reading-the-checks.md): what each result means and how far to trust it.
