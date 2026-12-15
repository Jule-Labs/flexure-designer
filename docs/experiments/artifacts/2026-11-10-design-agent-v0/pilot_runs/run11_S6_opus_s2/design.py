import math

from flexure_designer_gen3.builder.composition import (
    Anchor, Composition, EnvelopeRect, ModuleInstance)

# Spring-divider reducer: input island -> soft symmetric folded coupler -> platform
# held by a stiff 4-blade guide.  ratio = (k_guide + k_coupler) / k_coupler, same sense (+).

D = 10.0          # plate depth
PW = 26.1         # platform size
LG = 7.3          # guide blade length
TG = 0.36     # guide blade thickness
EW = 5.0          # side ear width
LC = 22.0        # coupler blade length
TC = 0.40         # coupler blade thickness
GAP = 5.0        # vertical spacing
WI = 8.0          # input island width
HI = 5.0          # input island height
MARGIN = 3.0


def build():
    h = PW / 2
    yq = h + GAP           # coupler B level
    ya = yq + GAP          # coupler A level
    yi = ya + HI / 2       # input island centre
    xmax = max(h + EW / 2 + LG, LC) + MARGIN
    ox = xmax
    oy = h + MARGIN
    W = 2 * xmax
    H = yi + HI / 2 + h + 2 * MARGIN

    def blade(iid, x, y, rot, L, t):
        return ModuleInstance(instance_id=iid, module_id="fixed_guided_blade",
                              x_mm=x + ox, y_mm=y + oy, rotation_deg=rot,
                              parameters={"length_mm": L, "thickness_mm": t,
                                          "out_of_plane_thickness_mm": D, "n_seg": 16})

    def link(iid, x0, y0, x1, y1, w=4.0):
        L = math.hypot(x1 - x0, y1 - y0)
        ang = math.degrees(math.atan2(y1 - y0, x1 - x0))
        return ModuleInstance(instance_id=iid, module_id="rigid_link_straight",
                              x_mm=x0 + ox, y_mm=y0 + oy, rotation_deg=ang,
                              parameters={"length_mm": L, "link_width_mm": w})

    def isl(iid, x, y, w, hh):
        return ModuleInstance(instance_id=iid, module_id="rigid_island",
                              x_mm=x + ox, y_mm=y + oy,
                              parameters={"width_mm": w, "height_mm": hh})

    def mount(aid, x, y):
        return Anchor(id=aid, role="mount", x_mm=x + ox, y_mm=y + oy)

    xg = h + EW / 2 + LG
    mods = [
        isl("plat", 0.0, 0.0, PW, PW),
        isl("earL", -h - EW / 2, 0.0, EW, PW),
        isl("earR", h + EW / 2, 0.0, EW, PW),
        blade("gLt", -xg, h, 0.0, LG, TG),
        blade("gLb", -xg, -h, 0.0, LG, TG),
        blade("gRt", xg, h, 180.0, LG, TG),
        blade("gRb", xg, -h, 180.0, LG, TG),
        # symmetric folded coupler
        isl("lq", 0.0, (h + yq) / 2, 6.0, GAP),
        blade("cBL", -LC, yq, 0.0, LC, TC),
        blade("cBR", LC, yq, 180.0, LC, TC),
        link("mL", -LC, yq, -LC, ya),
        link("mR", LC, yq, LC, ya),
        blade("cAL", -LC, ya, 0.0, LC, TC),
        blade("cAR", LC, ya, 180.0, LC, TC),
        isl("inp", 0.0, yi, WI, HI),
    ]
    anchors = [
        mount("m1", -xg, h),
        mount("m2", xg, h),
        mount("m3", -xg, -h),
        mount("m4", xg, -h),
        Anchor(id="drive", role="input", x_mm=ox, y_mm=yi + HI / 2 + oy,
               force_n=1.0, force_axis="y", max_stroke_mm=1.0),
        Anchor(id="out", role="output", x_mm=ox - h, y_mm=oy, motion_axis="y"),
    ]
    return Composition(envelope=EnvelopeRect(width_mm=W, height_mm=H),
                       anchors=tuple(anchors), modules=tuple(mods))
