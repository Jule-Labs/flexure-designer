"""2D FACT (Freedom & Constraint Topologies) DOF→topology synthesizer.

Productized from the research probe ``scripts/experiments/fact_synthesis.py``
(controller-verified 2026-06-18, see ``docs/experiments/2026-06-18-fact-synthesis.md``
and ``...-fact-productization.md``).

WHAT THIS IS
============
A DETERMINISTIC, CORRECT-BY-CONSTRUCTION synthesizer: given the DESIRED freedom
(DOF) of a flexure stage, it places blade constraints whose reciprocal freedom
space matches the spec — no search, no objective, no gray-loss. The members are
blades by construction. It directly targets the precision guide / pivot / coupled
multi-DOF class that a motion-reward ground-structure search could not reach.

HONEST TIER
===========
* CORRECT-BY-CONSTRUCTION: the placement is exact screw algebra; the reciprocity
  self-check (``FACTResult.reciprocity_residuals``) is ~1e-15 for a well-posed
  spec and is RAISED as a ``ValueError`` for a FACT-impossible spec (e.g. pure XY
  from a single straight blade — a blade is a pure force, it always removes a
  translation, never only a rotation).
* REALIZED-FEA-VERIFIABLE DOF: ``verify_fact`` FEAs the manufacturable geometry and
  confirms the stage is COMPLIANT along the freedom direction(s) and STIFF along
  the constrained direction(s). The freedom/constrained compliance ratio is the
  figure of merit.
* NOVEL-TO-TOOL, NOT NOVEL-TO-FIELD: for STANDARD specs FACT reproduces KNOWN
  families — the y-guide IS the catalog ``parallel_guide``, the remote-rotation IS
  the catalog ``rcc_pivot`` / cartwheel. A precision engineer with FACT would draw
  these by hand. The non-axis-aligned (oblique guide) and coupled-2-DOF placements
  are new to THIS WORKBENCH (no recombination generator emits them) but are
  standard screw-theory results. We do NOT claim a field-novel mechanism.

THE PLANAR SCREW ALGEBRA (implemented from first principles)
============================================================
Planar rigid-body motion lives in a 3D screw space:
    twist  t = (omega_z, v_x, v_y)        # rotation rate + linear velocity
    wrench w = (m_z,    f_x, f_y)          # moment + force
reciprocal pairing  t . w = omega_z*m_z + v_x*f_x + v_y*f_y.  ``~0`` means the
constraint does NOT resist the twist, so the twist survives as a permitted DOF.

A slender BLADE is a pure-force LINE constraint: a unit axial force along a line
through (px, py) with unit direction (dx, dy) is the wrench
    w = (px*dy - py*dx,  dx,  dy).
Each blade contributes ONE constraint wrench. The freedom space = reciprocal
complement of the wrench span = (because the planar pairing is the plain R^3 dot
product) the NULL SPACE of the stacked wrench matrix. Planar Maxwell count:
    #DOF + #independent_constraints = 3.

Geometric placement rules (derived from + confirmed by the algebra):
  * permit ROTATION about P -> all blade lines pass through P (converging blades =
    RCC / cartwheel pivot).
  * permit TRANSLATION along d -> two parallel blades, axes perpendicular to d,
    offset along d so the pair also pins rotation (parallel guide).
"""
from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from flexure_designer_gen3.builder.composition import (
    Anchor,
    Composition,
    EnvelopeRect,
    ModuleInstance,
)

# Sheet-stock + FE defaults (match the other builder recipes / rcc_pivot.py).
_OOP_MM = 4.0
_N_SEG = 8
_BLADE_T_MM = 0.6


# ===========================================================================
# PART 1 — Planar screw algebra + FACT solver
# ===========================================================================

def blade_wrench(px: float, py: float, dx: float, dy: float) -> np.ndarray:
    """Constraint wrench of a unit axial force along the blade line.

    Line passes through (px, py) with unit direction (dx, dy). Returns the planar
    wrench (m_z, f_x, f_y) where m_z = px*dy - py*dx (moment of the force about the
    origin). Direction is normalized defensively.
    """
    n = math.hypot(dx, dy)
    if n < 1e-12:
        raise ValueError("blade direction must be non-zero")
    dx, dy = dx / n, dy / n
    mz = px * dy - py * dx
    return np.array([mz, dx, dy], dtype=float)


def twist_pure_translation(vx: float, vy: float) -> np.ndarray:
    """Planar twist (omega_z, v_x, v_y) of a pure translation."""
    return np.array([0.0, vx, vy], dtype=float)


def twist_rotation_about(px: float, py: float) -> np.ndarray:
    """Planar twist of a unit rotation (omega_z=1) about point (px, py).

    A unit rotation about P gives every point velocity omega x (r - P); at the
    origin that is (py, -px) in (v_x, v_y). So the twist is (1, py, -px).
    """
    return np.array([1.0, py, -px], dtype=float)


def reciprocal(twist: np.ndarray, wrench: np.ndarray) -> float:
    """Planar reciprocal product t . w = omega*m + vx*fx + vy*fy.

    ~0 means the wrench (constraint) does NOT resist the twist (freedom): they are
    reciprocal, so the twist survives as a permitted DOF.
    """
    return float(twist[0] * wrench[0] + twist[1] * wrench[1] + twist[2] * wrench[2])


def freedom_space(wrenches: list[np.ndarray]) -> np.ndarray:
    """Reciprocal complement of the constraint span = the freedom (twist) space.

    Because the planar reciprocal pairing here is the plain R^3 dot product, the
    freedom space is the NULL SPACE of the stacked wrench matrix. Returns an
    orthonormal basis (columns) of permitted twists.
    """
    if not wrenches:
        return np.eye(3)
    W = np.vstack(wrenches)               # (n_constraints, 3)
    _u, s, vh = np.linalg.svd(W)
    tol = max(W.shape) * np.finfo(float).eps * (s[0] if s.size else 1.0)
    rank = int(np.sum(s > max(tol, 1e-9)))
    null = vh[rank:].T                    # columns span the null space (freedoms)
    return null


@dataclass
class BladeLine:
    """A placed blade constraint line: passes through (px,py) along unit (dx,dy)."""
    px: float
    py: float
    dx: float
    dy: float

    @property
    def wrench(self) -> np.ndarray:
        return blade_wrench(self.px, self.py, self.dx, self.dy)


@dataclass
class FACTResult:
    """Outcome of a FACT placement: the placed blades + the achieved freedom space."""
    spec_name: str
    desired_freedoms: list[np.ndarray]          # the twists the user asked to permit
    blades: list[BladeLine]
    n_constraints_required: int
    freedom_basis: np.ndarray                   # achieved freedom space (columns)
    n_dof_achieved: int
    reciprocity_residuals: list[float] = field(default_factory=list)
    notes: str = ""
    kind: str = ""                              # "translation" | "rotation" | "coupled"
    # extra placement context used by the exporter (e.g. the remote rotation point)
    meta: dict = field(default_factory=dict)


def describe_freedom_basis(basis: np.ndarray) -> list[str]:
    """Human-readable label for each achieved-freedom basis twist."""
    labels = []
    for j in range(basis.shape[1]):
        t = basis[:, j]
        om, vx, vy = t
        if abs(om) < 1e-9:
            labels.append(f"translation ({vx:+.3f}, {vy:+.3f})")
        else:
            # from twist_rotation_about (1, py, -px): P = (-vy/om, vx/om).
            px_P = -vy / om
            py_P = vx / om
            labels.append(f"rotation about ({px_P:+.2f}, {py_P:+.2f})")
    return labels


# ---------------------------------------------------------------------------
# FACT synthesis routines (DOF spec -> blade constraint lines)
# ---------------------------------------------------------------------------

_RESIDUAL_TOL = 1e-6   # |t.w| above this for a DESIRED freedom => spec not realized


def _check_residuals(residuals: list[float], spec_name: str, detail: str) -> None:
    """Raise if any desired-freedom reciprocity residual is non-negligible.

    A non-zero residual means the placed constraints RESIST a freedom the user
    asked for — i.e. the spec is NOT realized by this construction (the FACT
    self-check). This is the productized guard that turns the captured negative
    (single-blade pure XY, residual 1.0) into a clear caller-facing error rather
    than a silently-wrong composition.
    """
    bad = max((abs(r) for r in residuals), default=0.0)
    if bad > _RESIDUAL_TOL:
        raise ValueError(
            f"FACT-impossible spec {spec_name!r}: reciprocity residual {bad:.3g} "
            f"(> {_RESIDUAL_TOL:g}) — the placed blade constraint(s) RESIST a "
            f"requested freedom, so this DOF cannot be realized by this "
            f"construction. {detail}")


def _check_exact_dof(res: "FACTResult") -> None:
    """Raise if the construction achieves MORE freedom than requested (Codex P1).

    ``_check_residuals`` only verifies the requested freedoms are PERMITTED; it does
    NOT verify that EXACTLY the requested freedom space is achieved. A degenerate
    placement (e.g. rotation with a single blade, or a guide with coincident blades)
    can pass the residual check while leaving an EXTRA, unrequested DOF. Refuse such
    under-constrained mechanisms — "correct-by-construction" must mean the achieved
    freedom dimension equals the requested DOF count, not merely "requested
    freedoms allowed".
    """
    n_req = len(res.desired_freedoms)
    if res.n_dof_achieved != n_req:
        raise ValueError(
            f"FACT spec {res.spec_name!r}: achieved freedom-space dimension "
            f"{res.n_dof_achieved} != requested DOF {n_req} — the construction is "
            f"under-constrained (degenerate/insufficient constraints leave EXTRA "
            f"unrequested freedom). Refusing to return an under-constrained "
            f"mechanism.")


def synthesize_translation(motion_dir: tuple[float, float],
                           stage_center: tuple[float, float],
                           blade_len: float, spacing: float) -> FACTResult:
    """1-DOF rectilinear guide: PERMIT translation along ``motion_dir``.

    FACT rule: 2 constraints (3 - 1 DOF). Two PARALLEL blades whose axes are
    PERPENDICULAR to the motion (each blade constrains the perpendicular and bends
    to permit motion along the axis), offset along the motion direction so the pair
    also pins rotation. == the catalog PARALLEL GUIDE.
    """
    cx, cy = stage_center
    dx, dy = motion_dir
    n = math.hypot(dx, dy)
    if n < 1e-12:
        raise ValueError("motion_dir must be non-zero")
    dx, dy = dx / n, dy / n
    ax, ay = -dy, dx                  # perpendicular-to-motion unit (blade axis)
    half = 0.5 * spacing
    blades = [
        BladeLine(cx + half * dx, cy + half * dy, ax, ay),
        BladeLine(cx - half * dx, cy - half * dy, ax, ay),
    ]
    wr = [b.wrench for b in blades]
    basis = freedom_space(wr)
    desired = [twist_pure_translation(dx, dy)]
    resid = [abs(reciprocal(desired[0], w)) for w in wr]
    _check_residuals(resid, f"translation_along({dx:+.2f},{dy:+.2f})",
                     "two parallel blades, axes perpendicular to motion.")
    return FACTResult(
        spec_name=f"translation_along({dx:+.2f},{dy:+.2f})",
        desired_freedoms=desired, blades=blades, n_constraints_required=2,
        freedom_basis=basis, n_dof_achieved=basis.shape[1],
        reciprocity_residuals=resid, kind="translation",
        notes="parallel guide: 2 parallel blades, axes perpendicular to motion.",
        meta={"motion_dir": (dx, dy)},
    )


def synthesize_rotation_about(point: tuple[float, float],
                              n_blades: int, blade_len: float,
                              fan_half_angle_deg: float) -> FACTResult:
    """1-DOF rotation about a (possibly remote) point P.

    FACT rule: 2 constraints. Place all blade constraint LINES through P -> each
    blade is reciprocal to "rotation about P". Two converging blades (a fan about
    P) == the RCC / cartwheel pivot. The platform sits a distance ``blade_len``
    above P (the blades aim DOWN toward P from their attach points).
    """
    Px, Py = point
    blades: list[BladeLine] = []
    half = fan_half_angle_deg
    if n_blades == 1:
        angles = [0.0]
    else:
        angles = list(np.linspace(-half, half, n_blades))
    for a_deg in angles:
        th = math.radians(90.0 + a_deg)
        dx, dy = math.cos(th), math.sin(th)
        ax_pt = Px + blade_len * dx
        ay_pt = Py + blade_len * dy
        blades.append(BladeLine(ax_pt, ay_pt, dx, dy))
    wr = [b.wrench for b in blades]
    basis = freedom_space(wr)
    desired = [twist_rotation_about(Px, Py)]
    resid = [abs(reciprocal(desired[0], w)) for w in wr]
    _check_residuals(resid, f"rotation_about({Px:+.1f},{Py:+.1f})",
                     "converging blades through P == RCC / cartwheel pivot.")
    return FACTResult(
        spec_name=f"rotation_about({Px:+.1f},{Py:+.1f})",
        desired_freedoms=desired, blades=blades, n_constraints_required=2,
        freedom_basis=basis, n_dof_achieved=basis.shape[1],
        reciprocity_residuals=resid, kind="rotation",
        notes="converging blades through P == RCC / cartwheel pivot.",
        meta={"remote_point": (Px, Py), "fan_half_angle_deg": fan_half_angle_deg,
              "n_blades": len(blades)},
    )


def synthesize_translation_oblique(angle_deg: float,
                                   stage_center: tuple[float, float],
                                   blade_len: float, spacing: float) -> FACTResult:
    """1-DOF translation along a NON-axis-aligned direction (oblique guide).

    Same construction as :func:`synthesize_translation` with the motion direction
    at ``angle_deg`` off +x. A guide the axis-aligned ``parallel_guide`` catalog
    template does not cover (novel-to-tool).
    """
    th = math.radians(angle_deg)
    res = synthesize_translation((math.cos(th), math.sin(th)),
                                 stage_center, blade_len, spacing)
    res.meta["angle_deg"] = angle_deg
    return res


def synthesize_xy_translation(stage_center: tuple[float, float],
                              blade_len: float, reach: float) -> FACTResult:
    """2-DOF pure XY (free x AND y, constrain rotation) — FACT-IMPOSSIBLE minimal.

    A pure XY stage needs the SINGLE constraint (3 - 2 DOF) to remove ONLY r_z,
    i.e. a pure MOMENT (couple) wrench (m_z, 0, 0). A single straight blade is a
    pure FORCE (f != 0), so it ALWAYS removes a translation, never only a rotation.
    >>> A single straight blade CANNOT give pure XY. <<< This routine RAISES — the
    captured FACT negative, productized into a clear error. Minimal pure-XY needs a
    moment-only element or a nested/serial guide-in-guide.
    """
    cx, cy = stage_center
    blades = [BladeLine(cx, cy, 1.0, 0.0)]   # one horizontal blade through center
    wr = [b.wrench for b in blades]
    desired = [twist_pure_translation(1.0, 0.0), twist_pure_translation(0.0, 1.0)]
    resid = [max(abs(reciprocal(d, w)) for w in wr) for d in desired]
    _check_residuals(
        resid, "xy_translation(single-blade)",
        "a single straight blade is a pure FORCE — it removes a TRANSLATION, not "
        "only the rotation. Minimal pure-XY requires a moment-only element or a "
        "nested/serial guide-in-guide.")
    # Unreachable for the single-blade case (residual 1.0 -> raised above), kept
    # for completeness / future moment-element extension.
    basis = freedom_space(wr)
    return FACTResult(
        spec_name="xy_translation(single-blade)", desired_freedoms=desired,
        blades=blades, n_constraints_required=1, freedom_basis=basis,
        n_dof_achieved=basis.shape[1], reciprocity_residuals=resid,
        kind="translation", notes="(unreached) single-blade XY", meta={})


def synthesize_translate_and_remote_rotation(
        stage_center: tuple[float, float], remote_point: tuple[float, float],
        blade_len: float) -> FACTResult:
    """COUPLED 2-DOF: PERMIT (a) translation along +y AND (b) rotation about a
    remote point P. FACT rule: 1 constraint. A SINGLE horizontal blade at the
    remote-point HEIGHT is reciprocal to BOTH twists (a non-catalog coupled 2-DOF
    placement).
    """
    cx, cy = stage_center
    Px, Py = remote_point
    blades = [BladeLine(cx, Py, 1.0, 0.0)]   # horizontal blade at remote height
    wr = [b.wrench for b in blades]
    basis = freedom_space(wr)
    desired = [twist_pure_translation(0.0, 1.0), twist_rotation_about(Px, Py)]
    resid = [max(abs(reciprocal(d, w)) for w in wr) for d in desired]
    _check_residuals(resid, "translate_y_AND_rotate_about_remote",
                     "single horizontal blade at the remote-point height.")
    return FACTResult(
        spec_name="translate_y_AND_rotate_about_remote",
        desired_freedoms=desired, blades=blades, n_constraints_required=1,
        freedom_basis=basis, n_dof_achieved=basis.shape[1],
        reciprocity_residuals=resid, kind="coupled",
        notes=("single horizontal blade at the remote-point height permits both "
               "+y translation and rotation about the remote point."),
        meta={"remote_point": (Px, Py)},
    )


# ===========================================================================
# PART 2 — DOF spec front-end (unified entry point)
# ===========================================================================

@dataclass
class DOFSpec:
    """Declarative freedom spec for :func:`synthesize_from_dof`.

    ``kind`` selects the freedom(s) to permit:
      * "translation"  : free translation along ``direction`` (dx, dy) — a guide.
      * "rotation"     : free rotation about ``point`` (px, py) — an RCC/cartwheel.
      * "translate_and_remote_rotation" : coupled +y translation AND rotation about
        a remote ``point`` (px, py) — a non-catalog single-blade coupled 2-DOF.
      * "xy_translation" : pure XY (free x AND y) — FACT-IMPOSSIBLE with a single
        straight blade; ``synthesize_from_dof`` RAISES ValueError for it.

    Geometry knobs have sensible defaults; ``stage_center`` is in world mm.
    """
    kind: str
    direction: tuple[float, float] | None = None     # for "translation"
    point: tuple[float, float] | None = None         # for "rotation" / coupled
    stage_center: tuple[float, float] = (60.0, 60.0)
    blade_len_mm: float = 22.0
    spacing_mm: float = 30.0                          # parallel-guide separation
    n_blades: int = 2                                 # for rotation
    fan_half_angle_deg: float = 24.0                  # for rotation


def _coerce_spec(spec: "DOFSpec | dict[str, Any]") -> DOFSpec:
    if isinstance(spec, DOFSpec):
        return spec
    if isinstance(spec, dict):
        return DOFSpec(**spec)
    raise TypeError(f"spec must be DOFSpec or dict, got {type(spec).__name__}")


def synthesize_fact_result(spec: "DOFSpec | dict[str, Any]") -> FACTResult:
    """Dispatch a :class:`DOFSpec` to the right FACT routine -> a :class:`FACTResult`.

    Raises ``ValueError`` for FACT-impossible specs (the reciprocity self-check)
    and for missing required fields.
    """
    s = _coerce_spec(spec)
    if s.kind == "translation":
        if s.direction is None:
            raise ValueError("translation spec needs 'direction' (dx, dy)")
        if s.spacing_mm <= 0.0:
            raise ValueError(
                f"translation spec needs spacing_mm > 0 (got {s.spacing_mm}); "
                f"coincident blades leave an extra rotational DOF")
        res = synthesize_translation(s.direction, s.stage_center,
                                     s.blade_len_mm, s.spacing_mm)
    elif s.kind == "rotation":
        if s.point is None:
            raise ValueError("rotation spec needs 'point' (px, py)")
        if s.n_blades < 2:
            raise ValueError(
                f"rotation spec needs n_blades >= 2 (got {s.n_blades}); a single "
                f"blade provides only one constraint and leaves an extra DOF")
        res = synthesize_rotation_about(s.point, s.n_blades, s.blade_len_mm,
                                        s.fan_half_angle_deg)
    elif s.kind == "translate_and_remote_rotation":
        if s.point is None:
            raise ValueError("translate_and_remote_rotation spec needs 'point'")
        res = synthesize_translate_and_remote_rotation(
            s.stage_center, s.point, s.blade_len_mm)
    elif s.kind == "xy_translation":
        # Always raises (the captured FACT negative), with the honest explanation.
        return synthesize_xy_translation(s.stage_center, s.blade_len_mm,
                                         s.spacing_mm)
    else:
        raise ValueError(f"unknown DOF spec kind {s.kind!r}")

    # Correct-by-construction guard: the achieved freedom dimension must EQUAL the
    # requested DOF count (not just "requested freedoms permitted" — Codex P1).
    _check_exact_dof(res)
    return res


# ===========================================================================
# PART 3 — Composition export (blades -> builder Composition)
# ===========================================================================

def _blade_module(iid, fixed_x, fixed_y, rot_deg, L, t=_BLADE_T_MM,
                  oop=_OOP_MM, n_seg=_N_SEG):
    return ModuleInstance(
        instance_id=iid, module_id="fixed_guided_blade",
        x_mm=fixed_x, y_mm=fixed_y, rotation_deg=rot_deg,
        parameters={"length_mm": L, "thickness_mm": t,
                    "out_of_plane_thickness_mm": oop, "n_seg": n_seg},
        label=iid,
    )


def _build_rotation_composition(res: FACTResult, *, blade_len, force_n, label):
    """RCC / converging-blade export — uses the proven ``rcc_pivot.py`` island idiom.

    The catalog ``builder/rcc_pivot.py`` gate-PASSES the converging-blade physics by
    HAND-SHAPING the moving stage: a TALL ``rigid_island`` that spans from above the
    attach band DOWN past the remote centre, with each blade's guided_end attaching
    INTERIOR to the island (a real weld joint) and the blade exiting the TOP edge.
    The research probe instead clipped each oblique blade's attach to the island
    EDGE corner, leaving a ~3.7 mm² grazing overlap that the gate rejected. We
    reproduce the catalog idiom directly so the RCC spec GATE-PASSES.
    """
    Px, Py = res.meta["remote_point"]
    blades = res.blades
    # Attach band: the blades' through-points (all at the same height above P).
    cyp = blades[0].py
    cxp = Px                       # RCC is centred on the remote-point x.
    attach_x = max(abs(bl.px - cxp) for bl in blades) or 6.0

    # Tall island spanning from a bit above the attach band down past the remote
    # centre (so the blades exit the TOP edge cleanly and the remote centre sits on
    # real material). Mirrors rcc_pivot.py's top_y/bot_y/island span.
    top_y = cyp + 6.0
    bot_y = Py - 6.0
    island_h = top_y - bot_y
    island_cy = 0.5 * (top_y + bot_y)
    island_w = 2.0 * (attach_x + 6.0)

    snaps = []
    blades_mod = []
    mounts = []
    for k, bl in enumerate(blades):
        dx, dy = bl.dx, bl.dy
        # Ground end is blade_len BEYOND the attach point, away from the remote
        # centre (i.e. along +blade_dir, which points up/out from P). beam dir
        # fixed->guided = -(dx,dy); rotation = atan2 of that.
        gx = bl.px + blade_len * dx
        gy = bl.py + blade_len * dy
        rot = math.degrees(math.atan2(-dy, -dx))
        blades_mod.append(_blade_module(f"blade{k}", gx, gy, rot, blade_len))
        mounts.append(Anchor(f"m_blade{k}", "mount", gx, gy))
        snaps.append({"id": f"attach{k}", "local_x_mm": bl.px - cxp,
                      "local_y_mm": bl.py - island_cy})
    # io / readout snap at the attach-band height (on real material). A stage point
    # at the band moves TANGENTIALLY (in x) under rotation about the remote centre
    # below — the right place to read the freedom-direction (x) compliance for the
    # RCC figure of merit (the remote centre itself barely moves, so probing there
    # under-reads). Coincident with the drive/readout anchors.
    snaps.append({"id": "io", "local_x_mm": 0.0, "local_y_mm": cyp - island_cy})
    # A snap at the true remote centre so it sits on real material (RCC test point).
    snaps.append({"id": "remote_center", "local_x_mm": 0.0,
                  "local_y_mm": Py - island_cy})
    # Rim probes (for couple / rotary verification) — snap points ON the island so
    # the rim output anchors are coincident with a module port (the deformation
    # preview needs the output anchor on a port to read motion).
    rim = attach_x + 3.0
    snaps.append({"id": "rim_right", "local_x_mm": rim, "local_y_mm": cyp - island_cy})
    snaps.append({"id": "rim_left", "local_x_mm": -rim, "local_y_mm": cyp - island_cy})

    stage = ModuleInstance(
        instance_id="stage", module_id="rigid_island",
        x_mm=cxp, y_mm=island_cy, rotation_deg=0.0,
        parameters={"width_mm": island_w, "height_mm": island_h},
        label="stage", extra_snap_points=tuple(snaps),
    )

    drive = Anchor("drive", "input", cxp, cyp, force_n=force_n,
                   max_stroke_mm=1.0, force_axis="x")
    readout = Anchor("readout", "output", cxp, cyp, motion_axis="x")
    rim_right = Anchor("rim_right", "output", cxp + rim, cyp, motion_axis="y")
    rim_left = Anchor("rim_left", "output", cxp - rim, cyp, motion_axis="y")

    xs = [cxp - island_w / 2, cxp + island_w / 2] + [m.x_mm for m in mounts]
    ys = [bot_y, top_y] + [m.y_mm for m in mounts]
    margin = 20.0
    env = EnvelopeRect(max(xs) - min(xs) + 2 * margin,
                       max(ys) - min(ys) + 2 * margin)
    comp = Composition(
        envelope=env,
        anchors=tuple(mounts) + (drive, readout, rim_right, rim_left),
        modules=tuple(blades_mod) + (stage,),
        label=label or f"fact_{res.spec_name}",
    )
    return comp, (cxp, island_cy, island_w, island_h)


def _build_guide_composition(res: FACTResult, *, stage_center, blade_len,
                             stage_w, stage_h, input_axis, output_axis, force_n,
                             label, same_side_ground, no_clip):
    """Guide / coupled export — box-clip path (already gate-passes in the probe).

    Each blade -> a fixed_guided_blade whose guided_end lands on the central
    rigid_island stage edge and whose fixed (ground) end is ``blade_len`` away along
    the blade line. The stage is the tight bbox of the attach points (min stage_w x
    stage_h). For a parallelogram guide all blades ground on the SAME side
    (``same_side_ground``) so the box-clip cannot splay them to opposite faces.
    """
    cx, cy = stage_center
    desired = [(bl.px, bl.py) for bl in res.blades]
    axs = [p[0] for p in desired]
    ays = [p[1] for p in desired]
    bx_lo, bx_hi = min(axs), max(axs)
    by_lo, by_hi = min(ays), max(ays)
    box_w = max(bx_hi - bx_lo, stage_w)
    box_h = max(by_hi - by_lo, stage_h)
    s_cx = 0.5 * (bx_lo + bx_hi)
    s_cy = 0.5 * (by_lo + by_hi)
    s_w, s_h = box_w, box_h
    hx, hy = 0.5 * s_w, 0.5 * s_h

    def _clip_to_box(px, py, dx, dy):
        hits = []
        for edge_coord, is_x in ((s_cx - hx, True), (s_cx + hx, True),
                                 (s_cy - hy, False), (s_cy + hy, False)):
            if is_x:
                if abs(dx) < 1e-12:
                    continue
                t = (edge_coord - px) / dx
                qy = py + t * dy
                if s_cy - hy - 1e-6 <= qy <= s_cy + hy + 1e-6:
                    hits.append((edge_coord, qy, t))
            else:
                if abs(dy) < 1e-12:
                    continue
                t = (edge_coord - py) / dy
                qx = px + t * dx
                if s_cx - hx - 1e-6 <= qx <= s_cx + hx + 1e-6:
                    hits.append((qx, edge_coord, t))
        if not hits:
            return (min(max(px, s_cx - hx), s_cx + hx),
                    min(max(py, s_cy - hy), s_cy + hy))
        hits.sort(key=lambda h: math.hypot(h[0] - s_cx, h[1] - s_cy))
        return hits[0][0], hits[0][1]

    g_ref = (s_cx, s_cy)
    common_s = None
    if same_side_ground and res.blades:
        b0 = res.blades[0]
        to_ref0 = (g_ref[0] - b0.px, g_ref[1] - b0.py)
        common_s = math.copysign(1.0, to_ref0[0] * b0.dx + to_ref0[1] * b0.dy) or 1.0

    blades_mod = []
    mounts = []
    attach_pts: list[tuple[float, float]] = []
    for k, bl in enumerate(res.blades):
        dx, dy = bl.dx, bl.dy
        if no_clip:
            ax_pt, ay_pt = bl.px, bl.py
        else:
            ax_pt, ay_pt = _clip_to_box(bl.px, bl.py, dx, dy)
        if common_s is not None:
            s = common_s
        else:
            to_ref = (g_ref[0] - ax_pt, g_ref[1] - ay_pt)
            s = math.copysign(1.0, to_ref[0] * dx + to_ref[1] * dy) or 1.0
        gx = ax_pt - s * blade_len * dx
        gy = ay_pt - s * blade_len * dy
        rot = math.degrees(math.atan2(s * dy, s * dx))
        blades_mod.append(_blade_module(f"blade{k}", gx, gy, rot, blade_len))
        mounts.append(Anchor(f"m_blade{k}", "mount", gx, gy))
        attach_pts.append((ax_pt, ay_pt))

    snaps = [{"id": f"attach{k}", "local_x_mm": p[0] - s_cx,
              "local_y_mm": p[1] - s_cy} for k, p in enumerate(attach_pts)]
    snaps.append({"id": "io", "local_x_mm": 0.0, "local_y_mm": 0.0})

    stage = ModuleInstance(
        instance_id="stage", module_id="rigid_island",
        x_mm=s_cx, y_mm=s_cy, rotation_deg=0.0,
        parameters={"width_mm": s_w, "height_mm": s_h},
        label="stage", extra_snap_points=tuple(snaps),
    )
    drive = Anchor("drive", "input", s_cx, s_cy, force_n=force_n,
                   max_stroke_mm=1.0, force_axis=input_axis)
    readout = Anchor("readout", "output", s_cx, s_cy, motion_axis=output_axis)

    xs = [s_cx - s_w / 2, s_cx + s_w / 2] + [m.x_mm for m in mounts]
    ys = [s_cy - s_h / 2, s_cy + s_h / 2] + [m.y_mm for m in mounts]
    margin = 20.0
    env = EnvelopeRect(max(xs) - min(xs) + 2 * margin,
                       max(ys) - min(ys) + 2 * margin)
    comp = Composition(
        envelope=env, anchors=tuple(mounts) + (drive, readout),
        modules=tuple(blades_mod) + (stage,),
        label=label or f"fact_{res.spec_name}",
    )
    return comp, (s_cx, s_cy, s_w, s_h)


def build_fact_composition(res: FACTResult, *, stage_center, blade_len,
                           stage_w=24.0, stage_h=16.0,
                           input_axis="y", output_axis="y", force_n=1.0,
                           label=None, same_side_ground=False, no_clip=False):
    """Turn placed FACT blade lines into a builder Composition.

    Dispatches on ``res.kind``: a "rotation" spec uses the proven ``rcc_pivot.py``
    tall-interior-attach island idiom (so it GATE-PASSES — the productization fix);
    "translation" / "coupled" specs use the box-clip guide path. Returns
    ``(Composition, (stage_cx, stage_cy, stage_w, stage_h))``.
    """
    if res.kind == "rotation":
        return _build_rotation_composition(
            res, blade_len=blade_len, force_n=force_n, label=label)
    return _build_guide_composition(
        res, stage_center=stage_center, blade_len=blade_len, stage_w=stage_w,
        stage_h=stage_h, input_axis=input_axis, output_axis=output_axis,
        force_n=force_n, label=label, same_side_ground=same_side_ground,
        no_clip=no_clip)


# ===========================================================================
# PART 4 — Unified spec -> Composition
# ===========================================================================

def synthesize_from_dof(spec: "DOFSpec | dict[str, Any]") -> Composition:
    """UNIFIED ENTRY POINT: a declarative DOF spec -> a builder Composition.

    ``spec`` is a :class:`DOFSpec` (or an equivalent dict). RAISES ``ValueError``
    for FACT-impossible specs (e.g. ``{"kind": "xy_translation"}`` — a single
    straight blade cannot leave pure XY free) via the reciprocity self-check.

    Standard specs reproduce KNOWN families (y-guide -> parallel_guide,
    rotation -> rcc_pivot); oblique guides and coupled 2-DOF are novel-to-tool.
    Verify the realized DOF with :func:`verify_fact`.
    """
    s = _coerce_spec(spec)
    res = synthesize_fact_result(s)
    # input/output axis hints from the spec kind.
    if s.kind == "translation":
        dx, dy = res.meta["motion_dir"]
        axis = "y" if abs(dy) >= abs(dx) else "x"
        comp, _ = build_fact_composition(
            res, stage_center=s.stage_center, blade_len=s.blade_len_mm,
            input_axis=axis, output_axis=axis, same_side_ground=True,
            label=f"fact_{s.kind}")
        return comp
    if s.kind == "rotation":
        comp, _ = build_fact_composition(
            res, stage_center=s.stage_center, blade_len=s.blade_len_mm,
            label="fact_rcc")
        return comp
    if s.kind == "translate_and_remote_rotation":
        comp, _ = build_fact_composition(
            res, stage_center=s.stage_center, blade_len=s.blade_len_mm,
            input_axis="y", output_axis="y", label="fact_translate_remote_rot")
        return comp
    raise ValueError(f"unsupported DOF spec kind {s.kind!r} for composition export")


def synthesize_from_dof_detailed(spec: "DOFSpec | dict[str, Any]"):
    """Like :func:`synthesize_from_dof` but also returns the :class:`FACTResult`
    and the stage geometry tuple. ``(Composition, FACTResult, stage_geom)``."""
    s = _coerce_spec(spec)
    res = synthesize_fact_result(s)
    if s.kind == "translation":
        dx, dy = res.meta["motion_dir"]
        axis = "y" if abs(dy) >= abs(dx) else "x"
        comp, sg = build_fact_composition(
            res, stage_center=s.stage_center, blade_len=s.blade_len_mm,
            input_axis=axis, output_axis=axis, same_side_ground=True,
            label=f"fact_{s.kind}")
    elif s.kind == "rotation":
        comp, sg = build_fact_composition(
            res, stage_center=s.stage_center, blade_len=s.blade_len_mm,
            label="fact_rcc")
    elif s.kind == "translate_and_remote_rotation":
        comp, sg = build_fact_composition(
            res, stage_center=s.stage_center, blade_len=s.blade_len_mm,
            input_axis="y", output_axis="y", label="fact_translate_remote_rot")
    else:
        raise ValueError(f"unsupported DOF spec kind {s.kind!r}")
    return comp, res, sg


# ===========================================================================
# PART 5 — Realized-FEA directional-compliance verification
# ===========================================================================

def _directional_compliances(comp, freedom_vec=None):
    """Realized-FEA directional compliance probe.

    Clamp all mounts; apply a unit total force on the stage output patch in +x then
    +y; read the stage displacement along x and y. Optionally probe along an
    arbitrary ``freedom_vec`` (for an oblique guide). Returns per-direction stage
    response. Compliance along a direction = stage displacement per unit force.
    """
    import flexure_designer_gen3.builder  # noqa: F401 — registers modules
    from flexure_designer_gen3.builder import realized_fea as rf

    poly, reason = rf._acquire_manufacturable_geometry(comp, "wire_edm")
    if reason:
        return {"error": f"acquire_fail:{reason}"}
    pts, tris = rf._mesh_solid(poly, rf._DEFAULT_MESH_SIZE)
    mounts = [a for a in comp.anchors if a.role == "mount"]
    if not mounts:
        return {"error": "no_mount_anchors"}
    mount_idx = np.unique(np.concatenate(
        [rf._resolve_patch(pts, a.x_mm, a.y_mm) for a in mounts]))
    if len(mount_idx) < 3:
        return {"error": f"mount_patch_unresolved ({len(mount_idx)} nodes)"}

    out_a = [a for a in comp.anchors if a.role == "output"][0]
    s_idx = rf._resolve_patch(pts, out_a.x_mm, out_a.y_mm)
    if len(s_idx) < 3:
        return {"error": f"stage_patch_unresolved ({len(s_idx)} nodes)"}

    def solve_dir(load_dir):
        res = rf._solve_plane_stress_full(
            poly, rf._DEFAULT_MATERIAL, fixed_indices=mount_idx,
            loaded_indices=s_idx, load_direction=load_dir, load_total_n=1.0,
            points=pts, triangles=tris)
        u = res["u"]
        ux = float(np.mean(u[2 * s_idx]))
        uy = float(np.mean(u[2 * s_idx + 1]))
        return ux, uy

    out: dict = {"n_nodes": int(len(pts))}
    x_ux, x_uy = solve_dir((1.0, 0.0))
    y_ux, y_uy = solve_dir((0.0, 1.0))
    out["push_x"] = {"stage_ux": x_ux, "stage_uy": x_uy, "mag": math.hypot(x_ux, x_uy)}
    out["push_y"] = {"stage_ux": y_ux, "stage_uy": y_uy, "mag": math.hypot(y_ux, y_uy)}

    if freedom_vec is not None:
        fx, fy = freedom_vec
        nrm = math.hypot(fx, fy)
        fx, fy = fx / nrm, fy / nrm
        px_perp, py_perp = -fy, fx
        f_ux, f_uy = solve_dir((fx, fy))
        c_free_obl = abs(f_ux * fx + f_uy * fy)
        cross_obl = abs(f_ux * px_perp + f_uy * py_perp)
        p_ux, p_uy = solve_dir((px_perp, py_perp))
        c_con_obl = abs(p_ux * px_perp + p_uy * py_perp)
        out["push_freedom_vec"] = {
            "freedom_dir": [fx, fy], "perp_dir": [px_perp, py_perp],
            "C_freedom": c_free_obl, "C_constrained_perp": c_con_obl,
            "cross_when_pushed_free": cross_obl,
            "ratio_freedom_over_perp": (c_free_obl / c_con_obl
                                        if c_con_obl > 1e-30 else float("inf")),
            "cross_fraction": (cross_obl / c_free_obl
                               if c_free_obl > 1e-30 else None),
        }
    return out


def verify_fact(comp, spec: "DOFSpec | dict[str, Any]") -> dict:
    """Realized-FEA verdict for a synthesized FACT composition.

    Confirms the stage is COMPLIANT along the freedom direction(s) and STIFF along
    the constrained direction(s) on the MANUFACTURABLE geometry (not the beam
    skeleton). Returns the gate result, the measured freedom/constrained compliance
    RATIO (the figure of merit), cross-coupling, and a ``gate_pass`` boolean. For an
    oblique guide it probes along the TRUE freedom axis (axis-aligned x/y under-reads
    a 45-ish-degree guide).

    Verdict dict keys: ``gate`` (manufacturability), ``compliance`` (raw FEA),
    ``figure_of_merit`` (ratio along axis), ``oblique`` (when applicable),
    ``ratio`` (the headline freedom/constrained ratio), ``gate_pass`` (bool).
    """
    s = _coerce_spec(spec)
    import flexure_designer_gen3.builder  # noqa: F401
    from flexure_designer_gen3.builder.manufacturability_gate import (
        gate_manufacturability,
    )

    out: dict = {"spec_kind": s.kind}
    try:
        g = gate_manufacturability(comp, "wire_edm", make_overlay=False)
        out["gate"] = {
            "passed": bool(g.passed),
            "n_failures": len(g.failures),
            "failures_by_check": dict(Counter(f.check_id for f in g.failures)),
            "failures": [{"check": f.check_id, "severity": f.severity,
                          "msg": f.message[:160]} for f in g.failures][:8],
        }
        out["gate_pass"] = bool(g.passed)
    except Exception as exc:
        out["gate"] = {"error": f"{type(exc).__name__}: {exc}"}
        out["gate_pass"] = False

    # Determine freedom / constrained axes + an oblique freedom vector.
    freedom_vec = None
    freedom_axis, constrained_axis = "y", "x"
    if s.kind == "translation":
        dx, dy = s.direction
        n = math.hypot(dx, dy)
        ux, uy = dx / n, dy / n
        if abs(abs(ux) - abs(uy)) < 0.2 or (abs(ux) > 1e-6 and abs(uy) > 1e-6
                                            and abs(ux) < 0.95):
            freedom_vec = (ux, uy)               # oblique: probe true axis
        freedom_axis = "y" if abs(uy) >= abs(ux) else "x"
        constrained_axis = "x" if freedom_axis == "y" else "y"
    elif s.kind == "translate_and_remote_rotation":
        freedom_axis, constrained_axis = "y", "x"
    elif s.kind == "rotation":
        # An RCC's translation freedom at the rim is along x (tangent at the band);
        # the constrained direction at the remote centre is y.
        freedom_axis, constrained_axis = "x", "y"

    dc = _directional_compliances(comp, freedom_vec=freedom_vec)
    out["compliance"] = dc
    if "error" not in dc:
        push_free = dc[f"push_{freedom_axis}"]
        push_con = dc[f"push_{constrained_axis}"]
        c_free = abs(push_free[f"stage_u{freedom_axis}"])
        c_con = abs(push_con[f"stage_u{constrained_axis}"])
        ratio = c_free / c_con if c_con > 1e-30 else float("inf")
        cross = abs(push_free[f"stage_u{constrained_axis}"])
        out["figure_of_merit"] = {
            "freedom_axis": freedom_axis, "constrained_axis": constrained_axis,
            "C_freedom_mm_per_N": c_free, "C_constrained_mm_per_N": c_con,
            "compliance_ratio_freedom_over_constrained": ratio,
            "cross_coupling_off_axis_when_pushed_free": cross,
            "cross_coupling_fraction": (cross / c_free) if c_free > 1e-30 else None,
        }
        # The headline ratio: oblique probe if present (true freedom axis), else
        # the axis-aligned figure of merit.
        if "push_freedom_vec" in dc:
            out["oblique"] = dc["push_freedom_vec"]
            out["ratio"] = dc["push_freedom_vec"]["ratio_freedom_over_perp"]
        else:
            out["ratio"] = ratio
    return out


__all__ = [
    "DOFSpec", "FACTResult", "BladeLine",
    "blade_wrench", "twist_pure_translation", "twist_rotation_about",
    "reciprocal", "freedom_space", "describe_freedom_basis",
    "synthesize_translation", "synthesize_rotation_about",
    "synthesize_translation_oblique", "synthesize_xy_translation",
    "synthesize_translate_and_remote_rotation",
    "synthesize_fact_result", "synthesize_from_dof", "synthesize_from_dof_detailed",
    "build_fact_composition", "verify_fact",
]
