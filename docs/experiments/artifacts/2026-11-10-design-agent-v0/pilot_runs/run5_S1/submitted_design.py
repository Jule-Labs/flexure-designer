from flexure_designer_gen3.builder.composition import (
    Anchor, Composition, EnvelopeRect, ModuleInstance)

L = 16.0
T = 0.36
W = 6.0
S = 26.0
H = 40.0
BW = 5.0


def build():
    cy = H / 2 + 2.0
    yt, yb = H + 2.0, 2.0
    bx = 2 * L            # bar centre x
    cx = bx + BW / 2 + S / 2
    p = {"length_mm": L, "thickness_mm": T, "out_of_plane_thickness_mm": W, "n_seg": 8}
    mods = [
        ModuleInstance(instance_id="stage", module_id="rigid_island", x_mm=cx, y_mm=cy,
                       parameters={"width_mm": S, "height_mm": S}),
        ModuleInstance(instance_id="bar", module_id="rigid_island", x_mm=bx, y_mm=cy,
                       parameters={"width_mm": BW, "height_mm": H}),
        ModuleInstance(instance_id="mid", module_id="rigid_link_straight", x_mm=L, y_mm=yb,
                       rotation_deg=90.0, parameters={"length_mm": H, "link_width_mm": 4.0}),
    ]
    for tag, y in (("t", yt), ("b", yb)):
        mods.append(ModuleInstance(instance_id="g" + tag, module_id="fixed_guided_blade",
                                   x_mm=0.0, y_mm=y, parameters=p))
        mods.append(ModuleInstance(instance_id="s" + tag, module_id="fixed_guided_blade",
                                   x_mm=L, y_mm=y, parameters=p))
    return Composition(
        envelope=EnvelopeRect(width_mm=cx + S / 2 + 1, height_mm=H + 4.0),
        anchors=(
            Anchor(id="mt", role="mount", x_mm=0.0, y_mm=yt),
            Anchor(id="mb", role="mount", x_mm=0.0, y_mm=yb),
            Anchor(id="drive", role="input", x_mm=bx + BW / 2, y_mm=cy,
                   force_n=1.0, force_axis="y", max_stroke_mm=1.0),
            Anchor(id="out", role="output", x_mm=bx + BW / 2, y_mm=cy, motion_axis="y"),
        ),
        modules=tuple(mods),
    )
