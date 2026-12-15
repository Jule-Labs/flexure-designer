import math

from flexure_designer_gen3.builder.composition import (
    Anchor, Composition, EnvelopeRect, ModuleInstance)

# Stiffness-divider reducer: input frame drives the output stage through two
# soft symmetric coupling blades; the output stage is held to ground by stiff
# guide blades. ratio = (k_guide + k_couple) / k_couple, same sense.

H = 3.0           # out-of-plane thickness
S = 26.2          # output stage size
LC = 15.0         # coupling blade length
TC = 0.4          # coupling blade thickness
LG = 9.0          # guide blade length
TG = 0.968        # guide blade thickness
LINK_W = 2.0
TAB = 8.0         # tab below stage side midpoint carrying the guide blade
TAB_ANG = -60.0   # tab angle below +x (deg)
BAR_H = 5.0
Y_BAR = S / 2 + 1.8 + BAR_H / 2      # crossbar centre below stage centre
MARGIN = 3.0


def build():
    h = S / 2
    xe = h + LC                 # coupling blade outer end x
    tx = h + TAB * math.cos(math.radians(TAB_ANG))
    ty = TAB * math.sin(math.radians(TAB_ANG))
    xmin = -xe - LINK_W / 2 - MARGIN
    ymin = -Y_BAR - BAR_H / 2 - MARGIN
    xmax = -xmin
    ymax = h + MARGIN
    ox, oy = -xmin, -ymin

    def M(iid, mid, x, y, rot=0.0, **p):
        return ModuleInstance(iid, mid, x + ox, y + oy, rotation_deg=rot,
                              parameters=p)

    def A(aid, role, x, y, **kw):
        return Anchor(id=aid, role=role, x_mm=x + ox, y_mm=y + oy, **kw)

    blade_c = dict(length_mm=LC, thickness_mm=TC, out_of_plane_thickness_mm=H, n_seg=16)
    blade_g = dict(length_mm=LG, thickness_mm=TG, out_of_plane_thickness_mm=H, n_seg=16)
    mods = [
        M("stage", "rigid_island", 0.0, 0.0, width_mm=S, height_mm=S),
        M("cpl_e", "fixed_guided_blade", h, 0.0, 0.0, **blade_c),
        M("cpl_w", "fixed_guided_blade", -h, 0.0, 180.0, **blade_c),
        M("post_e", "rigid_link_straight", xe, 0.0, -90.0, length_mm=Y_BAR, link_width_mm=LINK_W),
        M("post_w", "rigid_link_straight", -xe, 0.0, -90.0, length_mm=Y_BAR, link_width_mm=LINK_W),
        M("ret_e", "fixed_guided_blade", xe, -Y_BAR, 180.0, **blade_c),
        M("ret_w", "fixed_guided_blade", -xe, -Y_BAR, 0.0, **blade_c),
        M("bar", "rigid_island", 0.0, -Y_BAR, width_mm=S, height_mm=BAR_H),
        M("tab_e", "rigid_link_straight", h, 0.0, -TAB_ANG, length_mm=TAB, link_width_mm=LINK_W),
        M("tab_w", "rigid_link_straight", -h, 0.0, 180.0 + TAB_ANG, length_mm=TAB, link_width_mm=LINK_W),
        M("gd_e", "fixed_guided_blade", tx + LG, -ty, 180.0, **blade_g),
        M("gd_w", "fixed_guided_blade", -tx - LG, -ty, 0.0, **blade_g),
    ]
    anchors = (
        A("gnd_e", "mount", tx + LG, -ty),
        A("gnd_w", "mount", -tx - LG, -ty),
        A("drive", "input", 0.0, -Y_BAR - BAR_H / 2,
          force_n=1.0, force_axis="y", max_stroke_mm=1.0),
        A("readout", "output", 0.0, h, motion_axis="y"),
    )
    return Composition(
        envelope=EnvelopeRect(width_mm=xmax - xmin, height_mm=ymax - ymin),
        anchors=anchors,
        modules=tuple(mods),
    )
