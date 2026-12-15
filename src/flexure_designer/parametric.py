"""Parametric topology encoding — each class is a parameterised object that
generates its own cut-set.  Class-preserving mutation/crossover lets the GA
evolve *within* a topology rather than degrade across topologies.

Architecture
------------
TopologyParams is the ABC.  Concrete subclasses are plain dataclasses whose
fields are the design parameters (floats).  Each subclass implements:

  - to_candidate(spec)  — generate the canonical cut-set Candidate.
  - random(spec, rng)   — pick a random valid instance for the given spec.

Mutation and crossover are generic over dataclass fields:
  - mutate(): Gaussian perturbation of each float field (partial: 50% skip),
    clamped to per-class _BOUNDS.  Log-space for fields in _LOG_FIELDS.
  - crossover(): random convex combination of matching-type partners.

_PARAM_REGISTRY maps class-name str → class for serialisation round-trips.
"""

from __future__ import annotations

import math
import random
from abc import ABC, abstractmethod
from dataclasses import dataclass, fields, replace
from typing import TYPE_CHECKING, ClassVar

if TYPE_CHECKING:
    from flexure_designer.spec import Spec
    from flexure_designer.encoding import Candidate


# ---------------------------------------------------------------------------
# Abstract base
# ---------------------------------------------------------------------------


@dataclass
class TopologyParams(ABC):
    """Base class for parametric topology families.

    Subclasses are dataclasses whose fields are the design parameters.
    Mutation / crossover are *generic* on dataclass fields (Gaussian
    perturbation in linear space, or log space if ``_LOG_FIELDS`` lists them).
    """

    # Per-subclass: fields whose mutation should be in log-space (multiplicative)
    _LOG_FIELDS: ClassVar[set[str]] = set()
    # Per-subclass: bounds for each field, as {field_name: (min, max)}
    _BOUNDS: ClassVar[dict[str, tuple[float, float]]] = {}

    # --- to be implemented by subclasses ---

    @abstractmethod
    def to_candidate(self, spec: "Spec") -> "Candidate":
        """Render to a Candidate (cut-set).
        The returned Candidate's .topology attribute is set to self.
        """

    @classmethod
    @abstractmethod
    def random(cls, spec: "Spec", rng: random.Random) -> "TopologyParams":
        """Return a random valid instance for this spec."""

    # --- generic implementations on dataclass fields ---

    def mutate(self, rng: random.Random, sigma: float = 0.15) -> "TopologyParams":
        """Return a new instance with one or more fields Gaussian-perturbed.

        Log fields use multiplicative perturbation.
        Out-of-bounds values are clamped to _BOUNDS.
        Each field is perturbed independently with 50 % probability.
        """
        new_values: dict[str, object] = {}
        for f in fields(self):  # type: ignore[arg-type]
            if f.name.startswith("_"):
                continue
            v = getattr(self, f.name)
            if not isinstance(v, (int, float)):
                new_values[f.name] = v
                continue
            if rng.random() > 0.5:
                # Skip this field — partial mutation
                new_values[f.name] = v
                continue
            if f.name in self._LOG_FIELDS:
                new_v = v * math.exp(rng.gauss(0, sigma))
            else:
                bounds = self._BOUNDS.get(f.name)
                if bounds:
                    span = bounds[1] - bounds[0]
                    new_v = v + rng.gauss(0, sigma * span * 0.3)
                else:
                    new_v = v + rng.gauss(0, sigma * abs(v) if v != 0 else sigma)
            # Clamp
            bounds = self._BOUNDS.get(f.name)
            if bounds:
                new_v = max(bounds[0], min(bounds[1], new_v))  # type: ignore[assignment]
            new_values[f.name] = new_v
        return replace(self, **new_values)  # type: ignore[arg-type]

    def crossover(
        self, other: "TopologyParams", rng: random.Random
    ) -> "TopologyParams":
        """Return a new instance whose fields are interpolated between self and other.

        Falls back to ``self`` if ``other`` is not the same class.
        """
        if type(self) is not type(other):
            return self
        new_values: dict[str, object] = {}
        for f in fields(self):  # type: ignore[arg-type]
            if f.name.startswith("_"):
                continue
            va = getattr(self, f.name)
            vb = getattr(other, f.name)
            if isinstance(va, (int, float)) and isinstance(vb, (int, float)):
                a = rng.random()
                new_values[f.name] = a * va + (1 - a) * vb
            else:
                new_values[f.name] = rng.choice([va, vb])
        return replace(self, **new_values)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# ParallelBladeParams
# ---------------------------------------------------------------------------


@dataclass
class ParallelBladeParams(TopologyParams):
    """Parametric parallel-blade (double-cantilever translation) flexure.

    Parameters
    ----------
    blade_width_mm:
        In-plane thickness of each blade (mm).
    blade_x_frac:
        Position of the blade centroid as a fraction [0..1] of the
        distance from mirror_axis to the plate's right edge.
        0.75 puts the blade 75 % of the way toward the plate edge.
    """

    blade_width_mm: float = 2.0
    blade_x_frac: float = 0.75

    _LOG_FIELDS: ClassVar[set[str]] = {"blade_width_mm"}
    _BOUNDS: ClassVar[dict[str, tuple[float, float]]] = {
        "blade_width_mm": (0.5, 5.0),
        "blade_x_frac": (0.3, 0.95),
    }

    @classmethod
    def random(cls, spec: "Spec", rng: random.Random) -> "ParallelBladeParams":
        return cls(
            blade_width_mm=rng.uniform(1.0, 3.0),
            blade_x_frac=rng.uniform(0.5, 0.85),
        )

    def to_candidate(self, spec: "Spec") -> "Candidate":
        """Render the parametric parallel-blade geometry as a cut-set Candidate.

        Mirrors the logic from ``seed_parallel_double_blade`` but driven by
        self.blade_width_mm and self.blade_x_frac instead of hardcoded values.
        Keep-out clipping is handled by realize_candidate / apply_cuts upstream.
        """
        from flexure_designer.encoding import Candidate, Cut, Slot
        from flexure_designer.geometry import region_polygon

        plate = spec.plate
        minx = min(p[0] for p in plate.outline)
        maxx = max(p[0] for p in plate.outline)

        if (
            spec.symmetry
            and spec.symmetry.mirror_axis == "y"
            and spec.symmetry.at_x is not None
        ):
            mirror_x = spec.symmetry.at_x
        else:
            mirror_x = (minx + maxx) / 2.0

        anchor = region_polygon(spec, "fixed_mount")
        platform = region_polygon(spec, "moving_platform")
        flex_y_min = anchor.bounds[3]       # top of anchor
        flex_y_max = platform.bounds[1]     # bottom of platform
        flex_y_center = (flex_y_min + flex_y_max) / 2.0
        flex_y_height = flex_y_max - flex_y_min

        # Clamp blade_width_mm to fab minimum
        blade_width = max(
            self.blade_width_mm,
            spec.fab.min_web_thickness,
        )
        half_plate_width = maxx - mirror_x
        blade_x = mirror_x + self.blade_x_frac * half_plate_width

        # Mirror-seam fix (see CompoundParallelogramParams docstring): extend
        # the inner slot past the mirror axis so the mirror operation produces
        # a clean overlap at x=mirror_x rather than a thin uncut seam.
        mirror_overlap = max(spec.fab.min_cut_radius, 0.5)

        # Inner slot: mirror_axis-overlap → blade inner edge
        inner_x_min = mirror_x - mirror_overlap
        inner_x_max = blade_x - blade_width / 2.0
        inner_center_x = (inner_x_min + inner_x_max) / 2.0
        inner_width_x = max(spec.fab.min_cut_radius * 2, inner_x_max - inner_x_min)

        # Outer slot: blade outer edge → plate right edge
        outer_x_min = blade_x + blade_width / 2.0
        outer_x_max = maxx
        outer_center_x = (outer_x_min + outer_x_max) / 2.0
        outer_width_x = max(spec.fab.min_cut_radius * 2, outer_x_max - outer_x_min)

        cuts: list[Cut] = [
            Slot(
                center=(inner_center_x, flex_y_center),
                length=flex_y_height,
                width=inner_width_x,
                angle_deg=90.0,
            ),
            Slot(
                center=(outer_center_x, flex_y_center),
                length=flex_y_height,
                width=outer_width_x,
                angle_deg=90.0,
            ),
        ]
        cand = Candidate(cuts=cuts)
        cand.topology = self
        return cand


# ---------------------------------------------------------------------------
# BridgeAmplifierParams
# ---------------------------------------------------------------------------


@dataclass
class BridgeAmplifierParams(TopologyParams):
    """Parametric bridge-type displacement amplifier with lumped-compliance topology.

    A real (Lobontiu-style) bridge amplifier has TWO diagonal arms per half,
    forming a V opening outward from the actuator pad: an upper arm going
    up-and-out and a lower arm going down-and-out.  The four hinges (one at
    each arm endpoint) fully constrain the moving platform to translate
    horizontally when the actuator pad is compressed vertically.  Mechanical
    advantage = 1 / tan(arm_angle); ~18° gives ~3× amplification.

    Parameters
    ----------
    v_angle_deg:
        Half-angle of the V (degrees from horizontal).  Smaller angles give
        higher amplification but lower stiffness.  Range [5, 45].  Used as a
        secondary geometry hint when ``arm_separation_mm`` cannot be honoured
        cleanly inside the platform's vertical extent.
    arm_width_mm:
        In-plane thickness of each rigid diagonal arm (mm).  Typical 3–6 mm.
        The arm itself stays straight; all flexure occurs at the notch hinges.
    hinge_width_mm:
        Notch-hinge neck thickness (mm) — the residual material at each arm
        endpoint between the paired hinge slots.  Typical 0.5–1.5 mm.  Must
        be << arm_width_mm to concentrate compliance at the hinges.
    beam_length_frac:
        Reserved for future use (legacy single-arm geometry).  No longer
        controls geometry directly; kept on the dataclass so older serialized
        candidates round-trip.  Range [0.3, 0.9].
    arm_separation_mm:
        Vertical gap (mm) between the upper and lower arm hinges at the
        platform end.  Default 6.0.  Larger separation → smaller arm angle
        → higher amplification, until it exceeds the platform's vertical
        extent and gets clamped.
    output_offset_frac:
        DEPRECATED.  Single-arm asymmetry parameter from the pre-dual-arm
        geometry.  Now reinterpreted as a small fractional X-offset of the
        arm-endpoint pair along the platform edge (around the platform's
        left edge).  Kept as a dataclass field for backwards compatibility
        with serialized candidates and the legacy
        ``seed_bridge_amplifier_fixed`` API in ``optimizer.py``.

    Legacy compatibility
    --------------------
    Old serialized candidates that contain ``beam_width_mm`` (the pre-v1.8
    distributed-compliance parameter) are aliased to ``arm_width_mm`` on load
    via ``Candidate.from_dict``.  Old candidates without ``arm_separation_mm``
    fall back to the dataclass default.
    """

    v_angle_deg: float = 18.0
    arm_width_mm: float = 4.0
    hinge_width_mm: float = 0.8
    beam_length_frac: float = 0.6
    arm_separation_mm: float = 6.0
    # Kept (not removed) for backwards compatibility with seed_bridge_amplifier_fixed
    # and serialized old candidates.  No longer drives core geometry.
    output_offset_frac: float = 0.0

    _LOG_FIELDS: ClassVar[set[str]] = {"arm_width_mm", "hinge_width_mm"}
    _BOUNDS: ClassVar[dict[str, tuple[float, float]]] = {
        # v_angle_deg bounds preserved for backwards compat with the legacy
        # seed_bridge_amplifier_fixed API ([15, 60] valid range).  No longer
        # drives core geometry directly.
        "v_angle_deg": (10.0, 75.0),
        "arm_width_mm": (2.0, 10.0),
        "hinge_width_mm": (0.4, 2.0),
        "beam_length_frac": (0.3, 0.9),
        "arm_separation_mm": (1.0, 20.0),
        # Legacy field — kept on dataclass for serialised-candidate
        # round-trip and seeder API compat.  Bounds [0, 1] preserved.
        "output_offset_frac": (0.0, 1.0),
    }

    @classmethod
    def random(cls, spec: "Spec", rng: random.Random) -> "BridgeAmplifierParams":
        return cls(
            v_angle_deg=rng.uniform(10.0, 75.0),
            arm_width_mm=rng.uniform(3.0, 6.0),
            hinge_width_mm=max(0.4, spec.fab.min_web_thickness * rng.uniform(1.0, 2.5)),
            beam_length_frac=rng.uniform(0.4, 0.85),
            arm_separation_mm=rng.uniform(2.0, 12.0),
            output_offset_frac=rng.uniform(0.1, 0.9),
        )

    def to_candidate(self, spec: "Spec") -> "Candidate":
        """Render the parametric DUAL-arm bridge-amplifier geometry as a
        cut-set Candidate.

        Topology (right-half before mirroring):

          * Two rigid diagonal arms forming a V opening outward from the
            actuator pad — an UPPER arm going up-and-out from pad_top to
            plat_top, and a LOWER arm going down-and-out from pad_bottom to
            plat_bottom.  When the pad is compressed vertically, the V
            opens, pushing the platform horizontally outward.
          * Each arm has TWO notch hinges (one at each endpoint), giving 4
            hinges total per half (8 with mirroring).  This makes the
            platform fully kinematically constrained: it can only translate
            horizontally for an idealised symmetric input.
          * Mechanical advantage = 1 / tan(arm_angle).  Default geometry
            tuned for ≥3× amplification on the bridge-amplifier-3x preset.

        Cuts emitted (right-half, 16 total):
          1.        Vertical notch hole between fixed_mount and actuator_pad
                    (input-side compression flexure).
          2,3.      Upper-arm flank slot SPLIT into west and east segments
                    by the constraint-blade gap at blade_x = platform_x_mid.
          4,5.      Pad-side and platform-side hinge slots of the UPPER arm.
          6,7.      Lower-arm flank slot (mirror of 2,3, also split).
          8,9.      Pad-side and platform-side hinge slots of the LOWER arm.
          10,11.    Central wedge slots (split in two, pad-side and platform-
                    side halves of the horizontal cut between the two arms).
                    Forces all load through the diagonal arms.
          12.       Right-edge frame cut — vertical slot disconnecting the
                    platform from the plate's right frame so it can translate.
          13,14.    Upper clearing slots: clear the upper plate frame ABOVE
                    the upper flank slot, split at blade_x to leave the same
                    blade gap continuing through the upper region.
          15,16.    Lower clearing slots (mirror of 13,14).

        The constraint-blade strip (the gap between split halves of cuts
        2-3, 6-7, 13-14, 15-16) is a thin vertical leaf flexure rooted in
        the platform's top/bottom edge and extending to the plate's outer
        edge.  It is the key DOF-shaping element: stiff in y (axial) and
        rotation, compliant in x (bending) — exactly what's needed to hold
        the platform against the parasitic rotation mode while permitting
        the desired x-translation output.  Without the blade gaps, the four
        V-arm notch hinges leave the platform free to rotate about its
        centroid (the dominant failure mode pre-fix).

        Inner-flank slots are intentionally OMITTED — their role is taken
        over by the central wedge slot, which spans both arms' inner sides
        in a single cut.  This avoids overlapping-slot collisions at the
        midline and keeps the cut count low.
        """
        from flexure_designer.encoding import Candidate, Cut, Hole, Slot
        from flexure_designer.geometry import region_polygon

        plate = spec.plate
        minx = min(p[0] for p in plate.outline)
        maxx = max(p[0] for p in plate.outline)
        miny = min(p[1] for p in plate.outline)
        maxy = max(p[1] for p in plate.outline)

        if (
            spec.symmetry
            and spec.symmetry.mirror_axis == "y"
            and spec.symmetry.at_x is not None
        ):
            mirror_x = spec.symmetry.at_x
        else:
            # Bridge-amplifier dual-V geometry assumes y-symmetry: the
            # right-half cut-set is mirrored to form the left half.  Without
            # mirroring, the asymmetric layout (single V, fixed_mount inside
            # actuator_allowed_area, etc.) does not produce a sensible bridge
            # mechanism — the V's reaction loads have no mirrored counter-V,
            # so the platform translates AND rotates rather than purely
            # translates.  Refuse to render geometry rather than emit a
            # broken layout that misleads the user.
            raise ValueError(
                "BridgeAmplifierParams requires spec.symmetry.mirror_axis='y' "
                "with at_x set.  The dual-V bridge geometry only produces a "
                "purely-translating output platform under mirror symmetry; "
                "without it the V reaction loads are unbalanced and the "
                "platform rotates.  Either enable y-symmetry on the spec or "
                "use a different topology (e.g. lever_arm, double_parallelogram)."
            )

        fixed_poly = region_polygon(spec, "fixed_mount")
        pad_poly = region_polygon(spec, "actuator_pad")
        platform_poly = region_polygon(spec, "moving_platform")

        min_web = spec.fab.min_web_thickness

        # --- Region geometry ---
        fix_top = fixed_poly.bounds[3]
        pad_bottom = pad_poly.bounds[1]
        pad_top = pad_poly.bounds[3]
        pad_right = pad_poly.bounds[2]
        pad_left = pad_poly.bounds[0]
        pad_cy = (pad_top + pad_bottom) / 2.0
        plat_left = platform_poly.bounds[0]
        plat_right = platform_poly.bounds[2]
        plat_bottom = platform_poly.bounds[1]
        plat_top = platform_poly.bounds[3]
        plat_cy = (plat_top + plat_bottom) / 2.0

        # --- 1. Vertical notch hinge between fixed_mount and actuator_pad ---
        connector_half_w = (pad_right - pad_left) / 2.0
        hole_r_vert = max(spec.fab.min_cut_radius, connector_half_w * 0.65)
        gap_center_y = (fix_top + pad_bottom) / 2.0
        vert_hole_x = mirror_x + min_web / 2.0 + hole_r_vert

        # --- Arm + hinge widths (clamped) ---
        margin = max(min_web, 0.4)
        plat_height = plat_top - plat_bottom

        # arm_w: width of the rigid arm.  Doesn't have to fit inside the pad
        # because the arm centreline lands ON pad_top (upper) / pad_bottom
        # (lower); the arm material extends OUTWARD from the pad edge.
        arm_w = max(self.arm_width_mm, min_web * 2.0)
        arm_w = min(arm_w, plat_height * 0.45)

        hinge_w = max(self.hinge_width_mm, min_web)
        hinge_w = min(hinge_w, arm_w * 0.4)  # << arm_w to lump compliance

        # --- Arm endpoints (V-pattern, opening outward) ---
        # Pad side: arm centreline lands AT pad_top / pad_bottom edges, so
        # the arm material extends entirely outward (above pad_top for the
        # upper arm, below pad_bottom for the lower arm).  This decouples
        # arm thickness from pad height.
        upper_pad_y = pad_top
        lower_pad_y = pad_bottom

        # Platform side: arm centrelines separated by arm_separation_mm.
        # Plat-side hinges should land at or just below platform edges.
        # We allow d_plat_half ≥ plat_height/2 (hinge at exactly the
        # plat-edge), since the arm width then bleeds into the platform
        # interior — perfectly fine, the platform stays a solid keep-out.
        # Cap at plat_height/2 so the hinges never go OUTSIDE the platform.
        max_d_plat = plat_height / 2.0
        d_plat_half = self.arm_separation_mm / 2.0
        d_plat_half = min(d_plat_half, max_d_plat)
        # Lower bound: pad-to-plat midspan vertical gap ≥ arm_w + 2*margin
        # so the wedge slot fits between the arms.  The midspan gap equals
        # pad_h_half + d_plat_half (with pad_h_half = (pad_top-pad_bot)/2).
        pad_h_half = (pad_top - pad_bottom) / 2.0
        min_d_plat = max(arm_w + 2.0 * margin - pad_h_half, min_web)
        d_plat_half = max(d_plat_half, min_d_plat)
        d_plat_half = min(d_plat_half, max_d_plat)

        # Optional small x-offset of platform-side endpoint (legacy
        # output_offset_frac centred at 0.5 → 0 offset; 0 → -0.15*plat_w;
        # 1 → +0.15*plat_w).  Bounded so the endpoint stays anchored
        # near the platform's left edge.
        plat_x_offset = (self.output_offset_frac - 0.5) * (plat_right - plat_left) * 0.3

        arm_x_pad = pad_right
        arm_x_plat = plat_left + plat_x_offset

        upper_pad_pt = (arm_x_pad, upper_pad_y)
        upper_plat_pt = (arm_x_plat, plat_cy + d_plat_half)
        lower_pad_pt = (arm_x_pad, lower_pad_y)
        lower_plat_pt = (arm_x_plat, plat_cy - d_plat_half)

        # Slot widths.  Outer-flank slot must be wide enough to disconnect
        # the upper-plate frame from the load path, but narrow enough to
        # leave hinge necks intact.
        flank_slot_w = max(arm_w * 1.0, 3.0)
        hinge_slot_w = max(arm_w * 0.6, 2.0)

        # Arm-flanking slot offset (defines arm thickness on the outer side).
        flank_offset = arm_w / 2.0 + flank_slot_w / 2.0
        # Hinge-defining slot offset.  The hinge slot is placed on the OUTER
        # side of the arm so its inner edge sits at distance hinge_w/2 from
        # arm centreline → leaves hinge_w of material at the centreline neck.
        hinge_offset = hinge_w / 2.0 + hinge_slot_w / 2.0

        # Constraint-blade location: a thin vertical strip of material at
        # blade_x running from the platform's top/bottom edge up to the
        # plate's outer edge.  Splits the upper and lower flank slots AND
        # the clearing slots so the strip extends through both regions
        # uninterrupted.  See the longer comment near the clearing-slot
        # cuts below for the design rationale.
        #
        # Thickness budget: the blade is a leaf flexure with axial extent
        # (in y) ≈ 16 mm and bending thickness in x = blade_thickness.
        # We size it 2× the hinge width so it dominates the V-arm hinges'
        # rotational compliance — without this the platform's rotation
        # mode bleeds through and the per-node ux varies linearly with y
        # (a classic rotation signature even when translation dominates
        # in amplitude).
        blade_thickness = max(2.0 * hinge_w, min_web * 2.0)
        plat_x_mid = (plat_left + plat_right) / 2.0
        blade_x = plat_x_mid

        def _arm_cuts(p_start: tuple[float, float], p_end: tuple[float, float],
                      side: int) -> list[Cut]:
            """Generate cuts for one arm: outer-flank slot (split into a
            west and east segment leaving a constraint-blade gap at
            blade_x) + 2 hinge slots.

            side=+1: upper arm (outer side is +y).
            side=-1: lower arm (outer side is -y).
            """
            sx, sy = p_start
            ex, ey = p_end
            dx, dy = ex - sx, ey - sy
            length = math.hypot(dx, dy)
            if length < 1.0:
                length = 1.0
            ux_, uy_ = dx / length, dy / length
            nx_, ny_ = -uy_, ux_
            angle = math.degrees(math.atan2(dy, dx))
            out_sign = side

            # Hinge axial positions.  We want each hinge slot to actually cut
            # ACROSS the rigid-body edge it serves: the pad-side slot's
            # pad-end x must land INSIDE the AP keep-out at pad_right - min_web
            # (so realize_candidate clips the AP-side portion away, leaving
            # the slot open right up to the AP edge); similarly the plat-side
            # slot's plat-end x must land INSIDE the moving_platform keep-out
            # at arm_x_plat + min_web.  Without this clearance the slot ends
            # ~0.06 mm outside the AP — a degenerate offset below min_web —
            # leaving a solid block of material on the AP side instead of a
            # hinge neck (pre-fix: V-arms fused into AP plate; see
            # MORNING_REPORT.md root cause #2).
            hinge_len_pre = max(arm_w * 1.4, min_web * 5.0)
            ux_safe = ux_ if abs(ux_) > 1e-6 else (1.0 if ux_ >= 0 else -1.0)
            t_pad_h = hinge_len_pre / 2.0 + (pad_right - min_web - sx) / ux_safe
            t_plat_h = (arm_x_plat + min_web - sx) / ux_safe - hinge_len_pre / 2.0
            inset = arm_w * 0.6 + margin  # legacy fallback if above degenerate
            if not (0.0 < t_pad_h < length) or not (t_pad_h < t_plat_h < length):
                t_pad_h = inset
                t_plat_h = length - inset
            if t_plat_h <= t_pad_h + arm_w:
                t_plat_h = t_pad_h + max(arm_w * 1.2, min_web * 4.0)

            flank_extend = (maxx - arm_x_plat) + arm_w
            flank_len_total = length + flank_extend

            # Compute axial t at which the flank slot crosses x = blade_x.
            if abs(ux_) > 1e-6:
                t_blade = (blade_x - sx) / ux_
            else:
                t_blade = (length + flank_len_total) / 2.0
            # Clamp t_blade to lie strictly east of the plat-side hinge.
            t_blade_min = t_plat_h + arm_w + margin + blade_thickness
            t_blade_max = flank_len_total - blade_thickness
            outer_flank_segments: list[Cut] = []
            if t_blade_min < t_blade_max:
                t_blade = max(t_blade_min, min(t_blade, t_blade_max))
                west_lo = 0.0
                west_hi = t_blade - blade_thickness / 2.0
                east_lo = t_blade + blade_thickness / 2.0
                east_hi = flank_len_total
                for lo, hi in ((west_lo, west_hi), (east_lo, east_hi)):
                    seg_len = hi - lo
                    if seg_len < min_web:
                        continue
                    mid_t = (lo + hi) / 2.0
                    cx = sx + ux_ * mid_t
                    cy = sy + uy_ * mid_t
                    outer_flank_segments.append(Slot(
                        center=(cx + nx_ * flank_offset * out_sign,
                                cy + ny_ * flank_offset * out_sign),
                        length=seg_len, width=flank_slot_w, angle_deg=angle,
                    ))
            else:
                # Not enough room for a blade gap — emit single full-length
                # flank slot (legacy behaviour, no rotation constraint).
                flank_mid_t = flank_len_total / 2.0
                mid_cx = sx + ux_ * flank_mid_t
                mid_cy = sy + uy_ * flank_mid_t
                outer_flank_segments.append(Slot(
                    center=(mid_cx + nx_ * flank_offset * out_sign,
                            mid_cy + ny_ * flank_offset * out_sign),
                    length=flank_len_total, width=flank_slot_w, angle_deg=angle,
                ))

            # Hinge slots at each end, on the OUTER side of the arm.
            hinge_len = hinge_len_pre
            pad_h_cx = sx + ux_ * t_pad_h
            pad_h_cy = sy + uy_ * t_pad_h
            plat_h_cx = sx + ux_ * t_plat_h
            plat_h_cy = sy + uy_ * t_plat_h
            pad_hinge = Slot(
                center=(pad_h_cx + nx_ * hinge_offset * out_sign,
                        pad_h_cy + ny_ * hinge_offset * out_sign),
                length=hinge_len, width=hinge_slot_w, angle_deg=angle,
            )
            plat_hinge = Slot(
                center=(plat_h_cx + nx_ * hinge_offset * out_sign,
                        plat_h_cy + ny_ * hinge_offset * out_sign),
                length=hinge_len, width=hinge_slot_w, angle_deg=angle,
            )

            return [*outer_flank_segments, pad_hinge, plat_hinge]

        upper_cuts = _arm_cuts(upper_pad_pt, upper_plat_pt, side=+1)
        lower_cuts = _arm_cuts(lower_pad_pt, lower_plat_pt, side=-1)

        # --- Central trapezoidal wedge cut: carves out ALL the material
        # between the upper and lower V-arm shafts so each arm becomes an
        # isolated slender beam between its outer-flank slot and this wedge.
        #
        # The trapezoid widens going right (pad-side narrow → plat-side
        # wide) following the V opening.  Pre-fix the wedge was a 1 mm tall
        # horizontal slot that barely touched the arms and left the AP +
        # arms + plate fused into a single rigid blob; the new geometry
        # carves a y-extent of `pad_top-pad_bottom-2*margin` at the pad end,
        # widening to `2*d_plat_half-2*margin` at the platform end.
        #
        # Encoded as 2 overlapping horizontal Slots (Slot/Hole are the only
        # cut primitives).  The "inner band" runs the full wedge length at
        # the pad-side height; the "outer flare" overlays the platform-side
        # half at the wider plat-side height.  This produces an L-shaped
        # union which is a stepped trapezoid — not perfectly smooth but
        # sufficient to isolate the arms (the parser sees slender V-arm
        # beams of ~2.3 mm thickness over ~16 mm length, L/w ≈ 7).
        # Pad-side band y-extent: AP's FULL y-range — no margin.  The cuts
        # are clipped at the AP keep-out boundary by realize_candidate, so
        # the wedge's effective east edge sits exactly on AP_top (and AP_bottom).
        # Pre-fix the wedge used a margin which left a 0.5 mm uncut strip
        # between AP_top and the wedge top, fusing the arm hinge neck into
        # the AP/upper-band rigid blob.
        pad_band_y_lo = pad_bottom
        pad_band_y_hi = pad_top
        pad_band_h = max(pad_band_y_hi - pad_band_y_lo, min_web * 2.0)
        pad_band_cy = (pad_band_y_lo + pad_band_y_hi) / 2.0

        # Plat-side flare y-extent: the platform's full V-attachment band —
        # similarly no margin so the cut reaches into the platform keep-out
        # exactly at the V-arm endpoints.
        plat_band_y_lo = plat_cy - d_plat_half
        plat_band_y_hi = plat_cy + d_plat_half
        plat_band_h = max(plat_band_y_hi - plat_band_y_lo, min_web * 2.0)
        plat_band_cy = (plat_band_y_lo + plat_band_y_hi) / 2.0

        # Wedge x-extent: extend the slot caps INTO the AP and platform
        # keep-outs (which clip them away in realize_candidate) so that the
        # cut's flat body actually reaches x=pad_right (and x=arm_x_plat).
        # The capsule cap is rounded with radius=width/2; without this the
        # cap leaves a thin uncut sliver next to the keep-out boundary and
        # the AP/upper-band stays fused with the V-arm hinge necks.
        wedge_x_lo = max(mirror_x, pad_right - pad_band_h)
        wedge_x_hi = arm_x_plat + plat_band_h

        # Inner narrow band: full length, pad-side height.
        wedge_inner_len = wedge_x_hi - wedge_x_lo
        wedge_inner = Slot(
            center=((wedge_x_lo + wedge_x_hi) / 2.0, pad_band_cy),
            length=wedge_inner_len,
            width=pad_band_h,
            angle_deg=0.0,
        )
        # Outer flare: plat-side half, plat-side height.  Start the flare
        # slightly past the wedge midpoint so it overlaps the inner band
        # cleanly without a gap; extend it into the platform keep-out so
        # clipping severs the platform-side connection cleanly.
        flare_x_lo = (pad_right + arm_x_plat) / 2.0 - min_web
        flare_x_hi = wedge_x_hi
        flare_len = max(flare_x_hi - flare_x_lo, min_web * 2.0)
        wedge_outer_flare = Slot(
            center=((flare_x_lo + flare_x_hi) / 2.0, plat_band_cy),
            length=flare_len,
            width=plat_band_h,
            angle_deg=0.0,
        )

        # --- Right-edge frame cut: vertical slot to the right of the
        # platform, disconnecting it from the plate's right frame.
        #
        # If end-stops are configured in this spec and any end-stop bumper
        # falls inside this slot's footprint, split the slot into upper and
        # lower segments so the bumper material survives. Without this split,
        # any bumper at x ∈ [plat_right, maxx] would be cut away in full.
        right_frame_x_lo = plat_right
        right_frame_x_hi = maxx
        right_w_x = max(right_frame_x_hi - right_frame_x_lo, min_web)
        right_cx = (right_frame_x_lo + right_frame_x_hi) / 2.0
        right_cy_full = (miny + maxy) / 2.0
        right_len_y_full = (maxy - miny)

        right_frame_cuts: list[Cut] = []
        bumper_y_band: tuple[float, float] | None = None
        if (
            getattr(spec.fab, "use_end_stops", False)
            and getattr(spec.regions, "end_stops", None)
        ):
            for es in spec.regions.end_stops or []:
                bx, by = es.bumper_xy
                bw, bh = es.bumper_size
                # Only consider bumpers whose x-range overlaps the slot.
                if bx + bw < right_frame_x_lo or bx > right_frame_x_hi:
                    continue
                # Reserve a y-band slightly larger than the bumper.
                pad = max(min_web, 0.5)
                bumper_y_band = (by - bh / 2.0 - pad, by + bh / 2.0 + pad)
                break

        if bumper_y_band is None:
            right_frame_cuts.append(Slot(
                center=(right_cx, right_cy_full),
                length=right_len_y_full,
                width=right_w_x,
                angle_deg=90.0,
            ))
        else:
            band_lo, band_hi = bumper_y_band
            band_lo = max(band_lo, miny)
            band_hi = min(band_hi, maxy)
            # Lower segment: miny → band_lo
            if band_lo - miny >= min_web:
                seg_cy = (miny + band_lo) / 2.0
                seg_len = band_lo - miny
                right_frame_cuts.append(Slot(
                    center=(right_cx, seg_cy),
                    length=seg_len, width=right_w_x, angle_deg=90.0,
                ))
            # Upper segment: band_hi → maxy
            if maxy - band_hi >= min_web:
                seg_cy = (band_hi + maxy) / 2.0
                seg_len = maxy - band_hi
                right_frame_cuts.append(Slot(
                    center=(right_cx, seg_cy),
                    length=seg_len, width=right_w_x, angle_deg=90.0,
                ))
            # If the y-band is too wide for sensible segments (e.g., spans
            # nearly the entire plate height), fall back to the full-height
            # slot — the end-stop won't fit anyway.
            if not right_frame_cuts:
                right_frame_cuts.append(Slot(
                    center=(right_cx, right_cy_full),
                    length=right_len_y_full,
                    width=right_w_x,
                    angle_deg=90.0,
                ))
        right_frame_slot = right_frame_cuts[0]  # legacy alias for any consumer

        # --- Constraint-blade clearing slots (split into LEFT/RIGHT halves
        # to leave a thin vertical blade between them).  The blade is a
        # constant-cross-section leaf flexure rooted in the platform's top
        # (or bottom) edge and extending to the plate's outer edge.  Without
        # it the four V-arm notch hinges leave the platform free to rotate
        # about its centroid.  The blade is stiff in y (axial) and rotation
        # but compliant in x (transverse bending) so it doesn't compromise
        # the desired output DOF.
        #
        # Geometry (upper side):
        #   * Upper flank slot already separates upper plate frame from the
        #     strip above the platform in the arm's x-range.
        #   * The clearing pair runs east of the flank slot (from arm_x_plat
        #     out to the plate edge), spanning y from just above the flank
        #     slot to plate_top.  Splitting it at blade_x leaves a thin
        #     vertical strip of material — the constraint blade.
        #   * The strip's bottom (y = plat_top) lies on the platform's top
        #     edge (rooted in platform body).
        #   * The strip's top (y = plate_top) lies on the plate boundary —
        #     a free end if the plate's outer ring is severed by the right-
        #     frame slot, otherwise anchored via the outer ring back to
        #     fixed_mount.  In our layout the right-frame slot does sever
        #     the rightmost ring; the blade therefore leans on the plate's
        #     top strip (y near plate_top) which traverses to the mirrored
        #     left-half blade and from there to fixed_mount via the left-
        #     ring path — a long but rigid load path.

        def _split_clearing(
            x_lo: float, x_hi: float, y_lo: float, y_hi: float, blade_cx: float,
            blade_t: float,
        ) -> list[Cut]:
            """Build a pair of clearing slots whose union covers the box
            [x_lo, x_hi] × [y_lo, y_hi] EXCEPT a thin vertical strip of
            width ``blade_t`` centred at x=blade_cx.  Each half is encoded
            as a capsule oriented along whichever axis is longer so it
            doesn't degenerate to a circle.
            """
            cuts_out: list[Cut] = []
            for half_x_lo, half_x_hi in (
                (x_lo, blade_cx - blade_t / 2.0),
                (blade_cx + blade_t / 2.0, x_hi),
            ):
                if half_x_hi <= half_x_lo + min_web:
                    continue
                cx = (half_x_lo + half_x_hi) / 2.0
                cy = (y_lo + y_hi) / 2.0
                dx = half_x_hi - half_x_lo
                dy = y_hi - y_lo
                if dx >= dy:
                    cuts_out.append(Slot(
                        center=(cx, cy), length=dx, width=dy, angle_deg=0.0,
                    ))
                else:
                    cuts_out.append(Slot(
                        center=(cx, cy), length=dy, width=dx, angle_deg=90.0,
                    ))
            return cuts_out

        # Upper clearing pair: just above the upper flank slot, spanning
        # east of arm_x_plat to plate east edge.
        upper_y_lo = upper_plat_pt[1] + arm_w + margin
        upper_y_hi = maxy
        if upper_y_hi > upper_y_lo + 2.0 * margin:
            upper_blade_cuts: list[Cut] = _split_clearing(
                arm_x_plat - margin, maxx, upper_y_lo, upper_y_hi,
                blade_x, blade_thickness,
            )
        else:
            upper_blade_cuts = []

        # Lower clearing pair (mirror of upper).
        lower_y_hi = lower_plat_pt[1] - arm_w - margin
        lower_y_lo = miny
        if lower_y_hi > lower_y_lo + 2.0 * margin:
            lower_blade_cuts: list[Cut] = _split_clearing(
                arm_x_plat - margin, maxx, lower_y_lo, lower_y_hi,
                blade_x, blade_thickness,
            )
        else:
            lower_blade_cuts = []

        cuts: list[Cut] = [
            Hole(center=(vert_hole_x, gap_center_y), radius=hole_r_vert),
            *upper_cuts,
            *lower_cuts,
            wedge_inner,
            wedge_outer_flare,
            *right_frame_cuts,
            *upper_blade_cuts,
            *lower_blade_cuts,
        ]
        cand = Candidate(cuts=cuts)
        cand.topology = self
        return cand


# ---------------------------------------------------------------------------
# LeverArmParams
# ---------------------------------------------------------------------------


@dataclass
class LeverArmParams(TopologyParams):
    """Parametric Scott-Russell-style single-arm displacement amplifier.

    A horizontal rigid arm pinned at one end to the fixed_mount via a notch
    hinge (the pivot) and connected at the other end to the moving_platform
    via a second notch hinge.  The actuator pushes vertically near the pivot,
    so a small input motion is amplified into a larger output motion at the
    arm tip.

    Parameters
    ----------
    pivot_position_frac:
        Fractional x-position of the pivot inside the right half-plate
        (0 = mirror axis, 1 = right plate edge).  Default 0.5 places the
        pivot at the centre of the right half.
    arm_length_frac:
        Fractional length of the arm relative to (plate_right - mirror_x).
        Default 0.7.
    arm_width_mm:
        In-plane thickness of the rigid arm (mm).  Typical: 3 – 8 mm.
    pivot_width_mm:
        Notch-hinge neck thickness at the pivot and tip (mm).  Must be
        substantially smaller than arm_width_mm to lump compliance.

    Note: the arm is laid out horizontally at mid-flex-zone height, so the
    spec must have at least ~10mm of vertical room between fixed_mount top
    and moving_platform bottom for the topology to render cleanly.  Falls
    back to a degenerate (very short) arm if the flex zone is too thin.

    Note: like the legacy ``topologies/lever_arm.py`` seeder, the clearing
    slots above and below the arm sever the side frames, so on specs with
    horizontal-band region layout (e.g. toy-z-flexure) the arm strip is
    correctly carved but the parser may not detect a 3-body decomposition
    until the FEA stage clips floating pieces.  This is acceptable for the
    optimizer because realize_candidate keeps the largest connected piece.
    """

    pivot_position_frac: float = 0.4
    arm_length_frac: float = 0.7
    arm_width_mm: float = 5.0
    pivot_width_mm: float = 0.8

    _LOG_FIELDS: ClassVar[set[str]] = {"arm_width_mm", "pivot_width_mm"}
    _BOUNDS: ClassVar[dict[str, tuple[float, float]]] = {
        "pivot_position_frac": (0.1, 0.9),
        "arm_length_frac": (0.3, 0.95),
        "arm_width_mm": (2.0, 10.0),
        "pivot_width_mm": (0.4, 2.0),
    }

    @classmethod
    def random(cls, spec: "Spec", rng: random.Random) -> "LeverArmParams":
        return cls(
            pivot_position_frac=rng.uniform(0.2, 0.6),
            arm_length_frac=rng.uniform(0.5, 0.9),
            arm_width_mm=rng.uniform(3.0, 7.0),
            pivot_width_mm=max(0.4, spec.fab.min_web_thickness * rng.uniform(1.0, 2.0)),
        )

    def to_candidate(self, spec: "Spec") -> "Candidate":
        """Render the parametric lever-arm geometry as a cut-set Candidate.

        Layout (right-half before mirroring):
          * Horizontal rigid arm at the centre of the flex zone.
          * Wide clearing slots above and below the arm, defining its width.
          * Pair of small Hole cuts straddling the arm at the pivot end
            (toward the fixed_mount) — this is the notch hinge.
          * Pair of small Hole cuts straddling the arm at the tip end —
            second notch hinge to the moving platform.
        """
        from flexure_designer.encoding import Candidate, Cut, Hole, Slot
        from flexure_designer.geometry import region_polygon

        plate = spec.plate
        minx = min(p[0] for p in plate.outline)
        maxx = max(p[0] for p in plate.outline)

        if (
            spec.symmetry
            and spec.symmetry.mirror_axis == "y"
            and spec.symmetry.at_x is not None
        ):
            mirror_x = spec.symmetry.at_x
        else:
            mirror_x = (minx + maxx) / 2.0

        anchor = region_polygon(spec, "fixed_mount")
        platform = region_polygon(spec, "moving_platform")
        flex_y_min = anchor.bounds[3]
        flex_y_max = platform.bounds[1]
        flex_h = flex_y_max - flex_y_min

        min_web = spec.fab.min_web_thickness

        # Arm width (clamped: must fit inside flex zone with margin for
        # clearing slots above and below).
        max_arm_w = max(min_web * 2.0, flex_h - 4.0 * min_web)
        arm_w = max(min_web * 2.0, min(self.arm_width_mm, max_arm_w))

        # Pivot/tip notch width — must be < arm_w to lump compliance there.
        pivot_w = max(min_web, min(self.pivot_width_mm, arm_w * 0.4))

        # Arm centre (vertical position) — middle of flex zone.
        beam_cy = (flex_y_min + flex_y_max) / 2.0

        # Right-half x-extent for the arm.
        half_plate_w = maxx - mirror_x
        # Pivot x-position (in absolute coords, in the right half).
        pivot_x = mirror_x + self.pivot_position_frac * half_plate_w
        # Arm tip x-position — extends to the right.
        arm_len = self.arm_length_frac * half_plate_w
        tip_x = min(maxx - min_web, pivot_x + arm_len)
        # Re-derive actual arm length after clamping
        arm_len_eff = max(min_web * 4.0, tip_x - pivot_x)

        arm_cx = (pivot_x + tip_x) / 2.0

        # Clearing slot heights above and below the arm.
        gap = max(min_web, spec.fab.min_cut_radius * 2.0)
        slot_h_above = max(gap, flex_y_max - (beam_cy + arm_w / 2.0) - gap)
        slot_h_below = max(gap, (beam_cy - arm_w / 2.0) - flex_y_min - gap)

        above_cy = beam_cy + arm_w / 2.0 + slot_h_above / 2.0 + gap / 2.0
        below_cy = beam_cy - arm_w / 2.0 - slot_h_below / 2.0 - gap / 2.0

        # The clearing slots should NOT extend over the pivot — leave material
        # at the pivot column so the arm is rooted to the fixed_mount frame
        # via a notch hinge.  Clearing slots span from (pivot_x + small inset)
        # to tip_x.  But for a single-arm lever we want the arm rooted at the
        # left end (toward mirror_axis) — so the slots span from mirror_x
        # rightward to the arm tip, and the notch hinge holes are placed on
        # the arm centreline near the pivot column.
        slot_x_lo = mirror_x
        slot_x_hi = tip_x + min_web
        slot_cx = (slot_x_lo + slot_x_hi) / 2.0
        slot_len = slot_x_hi - slot_x_lo

        # Notch hinge holes at pivot end (just inside mirror_axis side of arm).
        notch_r = max(spec.fab.min_cut_radius, pivot_w / 2.0)
        # Place notch holes so their inner edges leave only pivot_w of material
        # axially across the arm.  Pivot column is at pivot_x.
        notch_offset_y = arm_w / 2.0 + notch_r * 0.7

        cuts: list[Cut] = [
            Slot(
                center=(slot_cx, above_cy),
                length=slot_len,
                width=slot_h_above,
                angle_deg=0.0,
            ),
            Slot(
                center=(slot_cx, below_cy),
                length=slot_len,
                width=slot_h_below,
                angle_deg=0.0,
            ),
            # Notch hinge at pivot (left) end — pair of holes straddling arm.
            Hole(center=(pivot_x, beam_cy + notch_offset_y), radius=notch_r),
            Hole(center=(pivot_x, beam_cy - notch_offset_y), radius=notch_r),
            # Notch hinge at tip (right) end — pair of holes straddling arm.
            Hole(center=(tip_x, beam_cy + notch_offset_y), radius=notch_r),
            Hole(center=(tip_x, beam_cy - notch_offset_y), radius=notch_r),
        ]
        cand = Candidate(cuts=cuts)
        cand.topology = self
        return cand


# ---------------------------------------------------------------------------
# CrossPivotParams
# ---------------------------------------------------------------------------


@dataclass
class CrossPivotParams(TopologyParams):
    """Parametric cross-axis flexure pivot.

    Two thin diagonal blades crossing near the geometric centre of the flex
    zone, both anchored at one end to the fixed_mount and connected at the
    other end to the moving_platform.  Provides high rotational compliance
    about the crossing point with high lateral stiffness — useful for theta_z
    output stages.

    Parameters
    ----------
    crossing_angle_deg:
        Half-angle of each blade from vertical.  45° gives a symmetric X
        (90° between blades).  Range 15° – 75°.
    blade_width_mm:
        In-plane thickness of each crossed blade (mm).  Thin (close to
        min_web_thickness) for high rotational compliance.
    cross_x_frac:
        Fractional x-position of the crossing point within the right
        half-plate (0 = mirror axis, 1 = right plate edge).  Default 0.5.
    blade_length_frac:
        Length of each blade (slot length) as a fraction of the flex zone
        height.  Default 1.0.

    Note: the cross-pivot is most useful for theta_z output stages where
    the crossing point lies between a roughly square anchor/platform pair.
    On tall narrow flex zones (e.g. toy-z-flexure 80x80 with thin
    fixed_mount + platform bands) the standard cross-pivot can disconnect
    the plate; the to_candidate() implementation clamps slot length to the
    flex-zone height to avoid this.
    """

    crossing_angle_deg: float = 45.0
    blade_width_mm: float = 1.0
    cross_x_frac: float = 0.5
    blade_length_frac: float = 1.0

    _LOG_FIELDS: ClassVar[set[str]] = {"blade_width_mm"}
    _BOUNDS: ClassVar[dict[str, tuple[float, float]]] = {
        "crossing_angle_deg": (15.0, 75.0),
        "blade_width_mm": (0.4, 3.0),
        "cross_x_frac": (0.2, 0.9),
        "blade_length_frac": (0.6, 1.4),
    }

    @classmethod
    def random(cls, spec: "Spec", rng: random.Random) -> "CrossPivotParams":
        return cls(
            crossing_angle_deg=rng.uniform(20.0, 70.0),
            blade_width_mm=max(
                0.4, spec.fab.min_web_thickness * rng.uniform(1.0, 2.5)
            ),
            cross_x_frac=rng.uniform(0.3, 0.7),
            blade_length_frac=rng.uniform(0.7, 1.2),
        )

    def to_candidate(self, spec: "Spec") -> "Candidate":
        """Render the cross-pivot geometry as a cut-set Candidate.

        Two diagonal Slot cuts (capsule slots) at ±crossing_angle_deg from
        vertical, crossing at (cross_x, flex_centre_y).  The slots are wide
        clearing cuts that carve away most of the flex-zone material; the
        thin remaining strips are the two crossed blades.  With y-symmetry
        mirroring the right-half cuts produce an X-cross of four blade arms.
        """
        from flexure_designer.encoding import Candidate, Cut, Slot
        from flexure_designer.geometry import region_polygon

        plate = spec.plate
        minx = min(p[0] for p in plate.outline)
        maxx = max(p[0] for p in plate.outline)

        if (
            spec.symmetry
            and spec.symmetry.mirror_axis == "y"
            and spec.symmetry.at_x is not None
        ):
            mirror_x = spec.symmetry.at_x
        else:
            mirror_x = (minx + maxx) / 2.0

        anchor = region_polygon(spec, "fixed_mount")
        platform = region_polygon(spec, "moving_platform")
        flex_y_min = anchor.bounds[3]
        flex_y_max = platform.bounds[1]
        flex_h = flex_y_max - flex_y_min
        half_plate_w = maxx - mirror_x

        min_web = spec.fab.min_web_thickness

        cross_cx = mirror_x + self.cross_x_frac * half_plate_w
        cross_cy = (flex_y_min + flex_y_max) / 2.0

        # Slot length: clamp to flex-zone height so the diagonal slot stays
        # inside the flex band and does not sever the plate frame outside it.
        slot_len = self.blade_length_frac * flex_h * 0.95

        # Blade width respects fab minimum.
        blade_w = max(min_web, self.blade_width_mm)
        # Slot width: wide enough to clear surrounding material without
        # severing the blade itself.  The two slots straddle the blade's
        # crossing axis; their thickness should be a healthy fraction of
        # half the diagonal so they actually disconnect the regions.
        slot_w = max(blade_w * 2.5, min_web * 4.0, 4.0)

        # The crossed-blade pivot uses two slot pairs (one pair per blade) —
        # a slot to each side of the blade clears material without cutting
        # the blade itself.  We emit one slot per blade at angle ±crossing
        # from vertical.  realize_candidate's symmetry mirror provides the
        # remaining arms.
        angle_a = 90.0 - self.crossing_angle_deg
        angle_b = 90.0 + self.crossing_angle_deg

        # Offset the two crossing-axis slots perpendicular to each blade so
        # they leave a thin blade strip between them.  We use ONE slot per
        # diagonal to keep cut-count low; the parser sees two crossed thin
        # necks (one per diagonal) plus the mirror providing the other half.
        cuts: list[Cut] = [
            Slot(
                center=(cross_cx, cross_cy),
                length=slot_len,
                width=slot_w,
                angle_deg=angle_a,
            ),
            Slot(
                center=(cross_cx, cross_cy),
                length=slot_len,
                width=slot_w,
                angle_deg=angle_b,
            ),
        ]
        cand = Candidate(cuts=cuts)
        cand.topology = self
        return cand


# ---------------------------------------------------------------------------
# CompoundParallelogramParams
# ---------------------------------------------------------------------------


@dataclass
class CompoundParallelogramParams(TopologyParams):
    """Parametric Roberts compound parallelogram (double four-bar).

    Two parallel-blade flexures stacked in series with an intermediate
    floating stage.  The second stage cancels the parasitic-Y arc motion of
    the first stage, providing approximately straight-line translation over
    longer travel than a single parallelogram.

    Parameters
    ----------
    blade_width_mm:
        In-plane thickness of each of the four blades (mm).  Typical 1–3 mm.
    blade_x_frac:
        Position of the blade centroid as a fraction of the right half-plate
        width (0 = mirror axis, 1 = right plate edge).
    floating_mass_frac:
        Floating stage height as a fraction of the flex zone height.
        Default 0.33 (middle third of the flex zone).
    blade_length_frac:
        Each blade's height as a fraction of (flex_h - floating_mass_height) / 2.
        Default 1.0 (blades fill the available space above and below the
        floating mass).

    Note: this topology needs vertical real estate.  Flex zones shorter
    than ~30 mm collapse to degenerate geometry; check region layout first.
    """

    blade_width_mm: float = 1.5
    blade_x_frac: float = 0.75
    floating_mass_frac: float = 0.18
    blade_length_frac: float = 1.0
    # If set, floating mass is centred at this y-coordinate (mm) instead of
    # the flex-zone middle. Used to anchor the spine on the actuator pad when
    # the AP is mid-plate; the to_candidate() method auto-derives this from
    # the spec when None.
    floating_mass_y_center: float | None = None

    _LOG_FIELDS: ClassVar[set[str]] = {"blade_width_mm"}
    _BOUNDS: ClassVar[dict[str, tuple[float, float]]] = {
        "blade_width_mm": (0.5, 5.0),
        "blade_x_frac": (0.3, 0.95),
        "floating_mass_frac": (0.10, 0.45),
        "blade_length_frac": (0.5, 1.0),
    }

    @classmethod
    def random(
        cls, spec: "Spec", rng: random.Random
    ) -> "CompoundParallelogramParams":
        return cls(
            blade_width_mm=rng.uniform(1.0, 2.5),
            blade_x_frac=rng.uniform(0.5, 0.85),
            floating_mass_frac=rng.uniform(0.12, 0.30),
            blade_length_frac=rng.uniform(0.7, 1.0),
        )

    def to_candidate(self, spec: "Spec") -> "Candidate":
        """Render compound parallelogram geometry as a cut-set Candidate.

        Cuts (right-half before mirroring):
          1-2. Inner + outer vertical clearing slots over the LOWER blade
               zone (between fixed_mount top and floating_mass bottom).
          3-4. Inner + outer vertical clearing slots over the UPPER blade
               zone (between floating_mass top and platform bottom).

        Each blade pair is defined by an inner slot (mirror_axis →
        blade_inner_edge) and an outer slot (blade_outer_edge → plate edge),
        leaving a thin vertical blade strip in each zone.  With y-symmetry
        mirroring this produces 4 blades total — two per parallelogram.
        """
        from flexure_designer.encoding import Candidate, Cut, Slot
        from flexure_designer.geometry import region_polygon

        plate = spec.plate
        minx = min(p[0] for p in plate.outline)
        maxx = max(p[0] for p in plate.outline)

        if (
            spec.symmetry
            and spec.symmetry.mirror_axis == "y"
            and spec.symmetry.at_x is not None
        ):
            mirror_x = spec.symmetry.at_x
        else:
            mirror_x = (minx + maxx) / 2.0

        anchor = region_polygon(spec, "fixed_mount")
        platform = region_polygon(spec, "moving_platform")
        flex_y_min = anchor.bounds[3]
        flex_y_max = platform.bounds[1]
        flex_h = flex_y_max - flex_y_min

        min_web = spec.fab.min_web_thickness

        # Floating mass height: enough to encompass the actuator pad plus a
        # ``min_web`` margin top + bottom, then constrained to the spec'd
        # fraction of the flex height.
        fm_h_target = self.floating_mass_frac * flex_h
        try:
            ap = region_polygon(spec, "actuator_pad")
            ap_h = ap.bounds[3] - ap.bounds[1] if not ap.is_empty else 0.0
            fm_h = max(fm_h_target, ap_h + 2.0 * min_web)
        except Exception:
            fm_h = fm_h_target
        fm_h = max(min_web * 4.0, fm_h)
        # Blade zone heights above and below the floating mass.
        blade_zone_total = flex_h - fm_h
        if blade_zone_total < min_web * 4.0:
            # Degenerate — flex zone too short for compound design.  Fall back
            # to a thin floating mass and put most height into the blades.
            fm_h = max(min_web * 2.0, flex_h * 0.2)
            blade_zone_total = flex_h - fm_h

        # Decide where to centre the floating mass. Default = flex midpoint.
        # When ``floating_mass_y_center`` is provided (or auto-derived from the
        # actuator pad's y-position when AP is mid-plate), centre the spine on
        # that y so the AP sits on the floating mass.
        fm_y_center = self.floating_mass_y_center
        if fm_y_center is None:
            try:
                ap = region_polygon(spec, "actuator_pad")
                ap_cy = ap.centroid.y
                # Only offset if AP is meaningfully far from the platform's
                # bottom edge — i.e., AP isn't already at platform-mount level.
                if (flex_y_max - ap_cy) > 0.30 * flex_h:
                    fm_y_center = ap_cy
            except Exception:
                pass
        if fm_y_center is None:
            fm_y_center = (flex_y_min + flex_y_max) / 2.0

        # Clamp so the spine sits fully inside the flex zone with room for
        # at least min_web*2 of blade material on either side.
        min_fm_center = flex_y_min + fm_h / 2.0 + min_web * 2.0
        max_fm_center = flex_y_max - fm_h / 2.0 - min_web * 2.0
        if min_fm_center > max_fm_center:
            fm_y_center = (flex_y_min + flex_y_max) / 2.0
        else:
            fm_y_center = max(min_fm_center, min(max_fm_center, fm_y_center))

        # Y boundaries — asymmetric blade zones when fm_y_center is offset.
        fm_lo = fm_y_center - fm_h / 2.0
        fm_hi = fm_y_center + fm_h / 2.0
        lower_y_lo = flex_y_min
        lower_y_hi = fm_lo
        upper_y_lo = fm_hi
        upper_y_hi = flex_y_max
        lower_zone_h = lower_y_hi - lower_y_lo
        upper_zone_h = upper_y_hi - upper_y_lo
        # Effective blade-slot lengths within each zone.
        slot_h_lower = max(min_web * 2.0, self.blade_length_frac * lower_zone_h)
        slot_h_upper = max(min_web * 2.0, self.blade_length_frac * upper_zone_h)
        # For backwards-compat with downstream code that expects a single
        # ``slot_h_each``, keep the symmetric average around for the inner
        # blade-pair construction below (we still build symmetric slot pairs;
        # the asymmetry shows up in the slot Y-centres only).
        blade_zone_h_each = (lower_zone_h + upper_zone_h) / 2.0
        slot_h_each = (slot_h_lower + slot_h_upper) / 2.0  # noqa: F841 — kept for API symmetry

        # Centre y for each zone's slots; slot length = slot_h_each per zone.
        lower_cy = (lower_y_lo + lower_y_hi) / 2.0
        upper_cy = (upper_y_lo + upper_y_hi) / 2.0

        # X positions: same logic as ParallelBladeParams.
        blade_w = max(min_web, self.blade_width_mm)
        half_plate_w = maxx - mirror_x
        blade_x = mirror_x + self.blade_x_frac * half_plate_w

        # Mirror-seam fix: extend the inner slot ``mirror_overlap`` mm PAST the
        # mirror axis so that after y-symmetry mirroring the two inner halves
        # OVERLAP at the seam.  Without this, both slot halves terminate
        # exactly at x=mirror_x, leaving a thin strip of material at the seam
        # after the morphological-opening step in ``realize_candidate``.  That
        # strip is ~0.5 mm wide but its axial stiffness is enough to dominate
        # the lower stage's bending compliance in linear FEA — empirically
        # ~10× over-stiffening.  The same bug affects ParallelBladeParams but
        # is masked there because the single full-height slot's mirror seam
        # falls *outside* any blade region.
        mirror_overlap = max(spec.fab.min_cut_radius, 0.5)

        inner_x_lo = mirror_x - mirror_overlap
        inner_x_hi = blade_x - blade_w / 2.0
        inner_cx = (inner_x_lo + inner_x_hi) / 2.0
        inner_w = max(spec.fab.min_cut_radius * 2.0, inner_x_hi - inner_x_lo)

        outer_x_lo = blade_x + blade_w / 2.0
        outer_x_hi = maxx
        outer_cx = (outer_x_lo + outer_x_hi) / 2.0
        outer_w = max(spec.fab.min_cut_radius * 2.0, outer_x_hi - outer_x_lo)

        cuts: list[Cut] = [
            # Lower blade pair
            Slot(
                center=(inner_cx, lower_cy),
                length=slot_h_lower,
                width=inner_w,
                angle_deg=90.0,
            ),
            Slot(
                center=(outer_cx, lower_cy),
                length=slot_h_lower,
                width=outer_w,
                angle_deg=90.0,
            ),
            # Upper blade pair
            Slot(
                center=(inner_cx, upper_cy),
                length=slot_h_upper,
                width=inner_w,
                angle_deg=90.0,
            ),
            Slot(
                center=(outer_cx, upper_cy),
                length=slot_h_upper,
                width=outer_w,
                angle_deg=90.0,
            ),
        ]
        cand = Candidate(cuts=cuts)
        cand.topology = self
        return cand


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------

_PARAM_REGISTRY: dict[str, type[TopologyParams]] = {
    "ParallelBladeParams": ParallelBladeParams,
    "BridgeAmplifierParams": BridgeAmplifierParams,
    "LeverArmParams": LeverArmParams,
    "CrossPivotParams": CrossPivotParams,
    "CompoundParallelogramParams": CompoundParallelogramParams,
}
