"""Candidate encoding: variable-length list of Slot / Hole cuts."""

from __future__ import annotations

import copy
import json
import math
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, Union

from shapely.affinity import rotate, translate
from shapely.geometry import Point, Polygon
from shapely.ops import unary_union

from flexure_designer.spec import Symmetry

if TYPE_CHECKING:
    from flexure_designer.parametric import TopologyParams


@dataclass
class Slot:
    """Thin rounded-end rectangle ("capsule"). The bread-and-butter flexure cut."""

    center: tuple[float, float]
    length: float  # tip-to-tip along the slot axis (incl. rounded ends)
    width: float  # transverse thickness; clamped >= 2 * min_cut_radius elsewhere
    angle_deg: float = 0.0

    def to_polygon(self, quad_segs: int = 64) -> Polygon:
        # Build a capsule centered at origin, then translate + rotate.
        L, W = self.length, self.width
        if L < W:
            # Degenerate: slot length less than width -> just a circle of radius W/2
            return Point(*self.center).buffer(W / 2, quad_segs=quad_segs)
        # Rectangle body: from (-(L-W)/2, -W/2) to ((L-W)/2, W/2)
        half_body = (L - W) / 2
        body = Polygon(
            [
                (-half_body, -W / 2),
                (half_body, -W / 2),
                (half_body, W / 2),
                (-half_body, W / 2),
            ]
        )
        cap_left = Point(-half_body, 0).buffer(W / 2, quad_segs=quad_segs)
        cap_right = Point(half_body, 0).buffer(W / 2, quad_segs=quad_segs)
        capsule = unary_union([body, cap_left, cap_right])
        capsule = rotate(capsule, self.angle_deg, origin=(0, 0), use_radians=False)
        return translate(capsule, xoff=self.center[0], yoff=self.center[1])


@dataclass
class Hole:
    """Circle. Used for stress relief, slot termination, lightening."""

    center: tuple[float, float]
    radius: float

    def to_polygon(self, quad_segs: int = 64) -> Polygon:
        return Point(*self.center).buffer(self.radius, quad_segs=quad_segs)


@dataclass
class EndStop:
    """A U-shaped cut that *preserves* a rigid bumper protrusion from the plate
    frame.

    The bumper is a rectangle of plate material that the surrounding U-cut
    does not remove (the side facing ``anchor_xy`` stays connected to the
    plate frame — that's the bumper's "neck"). When the moving platform
    deflects past the target stroke it contacts the bumper, providing a
    geometric over-travel limit.

    Phase 3 #15 — geometry primitive only. Contact-aware nonlinear FEA is
    a follow-up task.

    Parameters
    ----------
    anchor_xy:
        Point on (or near) the plate edge from which the bumper protrudes.
        Used to decide which side of the bumper rectangle stays uncut (the
        "neck" facing the anchor).
    bumper_xy:
        Bottom-left corner of the bumper rectangle (preserved material).
    bumper_size:
        ``(width, height)`` of the bumper rectangle.
    cut_width_mm:
        Width of each leg of the U-cut. Should be at least
        ``2 × min_cut_radius`` for fab-feasibility.

    Notes
    -----
    Compound primitive: ``expand()`` returns three ``Slot`` objects forming
    the three closed sides of the U. Mirroring of an ``EndStop`` is achieved
    by mirroring its expanded slots, which means a ``Symmetry`` axis
    automatically produces a *pair* of bumpers when one ``EndStop`` is
    declared on one side.
    """

    anchor_xy: tuple[float, float]
    bumper_xy: tuple[float, float]
    bumper_size: tuple[float, float]
    cut_width_mm: float = 0.5

    def _neck_side(self) -> Literal["left", "right", "bottom", "top"]:
        """Decide which side of the bumper faces the anchor (and thus stays
        uncut). Picks the bumper edge whose midpoint is closest to the
        anchor."""
        bx, by = self.bumper_xy
        bw, bh = self.bumper_size
        ax, ay = self.anchor_xy
        edges = {
            "left": (bx, by + bh / 2),
            "right": (bx + bw, by + bh / 2),
            "bottom": (bx + bw / 2, by),
            "top": (bx + bw / 2, by + bh),
        }
        best = min(edges, key=lambda k: (edges[k][0] - ax) ** 2 + (edges[k][1] - ay) ** 2)
        # Type-narrow for mypy.
        return best  # type: ignore[return-value]

    def expand(self) -> list[Slot]:
        """Return three Slots forming the U-cut around the bumper.

        The side facing ``anchor_xy`` stays uncut (that's the bumper's
        neck attachment to the plate frame). The other three sides each
        become a thin slot offset *outward* from the bumper rectangle by
        ``cut_width_mm / 2`` so the slot inner edge sits flush with the
        bumper outline.
        """
        bx, by = self.bumper_xy
        bw, bh = self.bumper_size
        w = self.cut_width_mm
        neck = self._neck_side()

        # Each slot is centered along the bumper edge offset outward by w/2,
        # with length = bumper edge length + cut_width (so the U's corners
        # close cleanly, not leaving a 90-degree pinch of un-cut material).
        slots: list[Slot] = []

        # Vertical edges: left, right
        if neck != "left":
            slots.append(
                Slot(
                    center=(bx - w / 2, by + bh / 2),
                    length=bh + w,  # extend past corners to close U
                    width=w,
                    angle_deg=90.0,
                )
            )
        if neck != "right":
            slots.append(
                Slot(
                    center=(bx + bw + w / 2, by + bh / 2),
                    length=bh + w,
                    width=w,
                    angle_deg=90.0,
                )
            )
        # Horizontal edges: bottom, top
        if neck != "bottom":
            slots.append(
                Slot(
                    center=(bx + bw / 2, by - w / 2),
                    length=bw + w,
                    width=w,
                    angle_deg=0.0,
                )
            )
        if neck != "top":
            slots.append(
                Slot(
                    center=(bx + bw / 2, by + bh + w / 2),
                    length=bw + w,
                    width=w,
                    angle_deg=0.0,
                )
            )
        return slots


Cut = Union[Slot, Hole, EndStop]


def expand_compound_cuts(cuts: list[Cut]) -> list[Union[Slot, Hole]]:
    """Expand any compound cuts (e.g. EndStop) into their primitive Slot/Hole
    components. Pass-through for already-primitive cuts.

    Used by ``apply_cuts`` and ``realize_candidate`` so downstream code only
    has to handle Slot and Hole.
    """
    out: list[Union[Slot, Hole]] = []
    for c in cuts:
        if isinstance(c, EndStop):
            out.extend(c.expand())
        else:
            out.append(c)
    return out


@dataclass
class Candidate:
    cuts: list[Cut] = field(default_factory=list)
    # Optional parametric tag — set by TopologyParams.to_candidate().
    # None for cut-set-only candidates (backwards-compatible).
    topology: TopologyParams | None = field(default=None, compare=False)

    def to_dict(self) -> dict[str, Any]:
        """Serialize to a plain dict (round-trippable through JSON).

        The optional ``topology`` key is added only when a parametric tag is
        present; old files without the key load cleanly (topology=None).
        """
        import dataclasses as _dc

        out_cuts: list[dict[str, Any]] = []
        for c in self.cuts:
            d = asdict(c)
            if isinstance(c, Slot):
                d["type"] = "slot"
            elif isinstance(c, Hole):
                d["type"] = "hole"
            elif isinstance(c, EndStop):
                d["type"] = "end_stop"
            else:  # pragma: no cover — guard against future cut types
                raise TypeError(f"Unknown cut type for serialization: {type(c).__name__}")
            out_cuts.append(d)
        out: dict[str, Any] = {"cuts": out_cuts}
        if self.topology is not None:
            out["topology"] = {
                "class": type(self.topology).__name__,
                "params": _dc.asdict(self.topology),  # type: ignore[call-overload]
            }
        return out

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Candidate:
        cuts: list[Cut] = []
        for c in data.get("cuts", []):
            t = c.get("type")
            if t == "slot":
                cuts.append(
                    Slot(
                        center=tuple(c["center"]),
                        length=float(c["length"]),
                        width=float(c["width"]),
                        angle_deg=float(c.get("angle_deg", 0.0)),
                    )
                )
            elif t == "hole":
                cuts.append(
                    Hole(center=tuple(c["center"]), radius=float(c["radius"]))
                )
            elif t == "end_stop":
                cuts.append(
                    EndStop(
                        anchor_xy=tuple(c["anchor_xy"]),
                        bumper_xy=tuple(c["bumper_xy"]),
                        bumper_size=tuple(c["bumper_size"]),
                        cut_width_mm=float(c.get("cut_width_mm", 0.5)),
                    )
                )
            else:
                raise ValueError(f"Unknown cut type: {t!r}")
        topo = None
        if "topology" in data:
            from flexure_designer.parametric import _PARAM_REGISTRY

            cls_name = data["topology"]["class"]
            params_cls = _PARAM_REGISTRY.get(cls_name)
            if params_cls is not None:
                params = dict(data["topology"]["params"])
                # Legacy backwards-compat: old BridgeAmplifierParams used
                # beam_width_mm (distributed compliance) instead of the new
                # arm_width_mm + hinge_width_mm (lumped compliance).
                if cls_name == "BridgeAmplifierParams" and "beam_width_mm" in params:
                    bw = float(params.pop("beam_width_mm"))
                    if "arm_width_mm" not in params:
                        params["arm_width_mm"] = bw
                    if "hinge_width_mm" not in params:
                        params["hinge_width_mm"] = max(0.5, bw * 0.8)
                # Legacy backwards-compat: old BridgeAmplifierParams (single-arm
                # geometry) had only output_offset_frac and no arm_separation_mm.
                # The new dual-arm geometry keeps both fields on the dataclass,
                # so old payloads round-trip; if a really-old payload omits both
                # the dataclass defaults will apply.
                if cls_name == "BridgeAmplifierParams":
                    # Drop any unknown fields that don't exist on the current
                    # dataclass to keep round-trip robust as the param schema
                    # evolves.
                    import dataclasses as _dc
                    valid_names = {f.name for f in _dc.fields(params_cls)}
                    params = {k: v for k, v in params.items() if k in valid_names}
                topo = params_cls(**params)
        return cls(cuts=cuts, topology=topo)

    def to_json(self, path: Path | str) -> None:
        Path(path).write_text(json.dumps(self.to_dict(), allow_nan=False, indent=2))

    @classmethod
    def from_json(cls, path: Path | str) -> Candidate:
        return cls.from_dict(json.loads(Path(path).read_text()))


def _mirror_xy(xy: tuple[float, float], axis: Literal["x", "y"], at: float) -> tuple[float, float]:
    x, y = xy
    if axis == "y":
        return (2 * at - x, y)
    return (x, 2 * at - y)


def mirror_cuts(cuts: list[Cut], axis: Literal["x", "y"], at: float) -> list[Cut]:
    """Reflect each cut across the given symmetry axis.

    axis='y' means a vertical mirror line at x=at (so x is reflected, y unchanged).
    axis='x' means a horizontal mirror line at y=at (so y is reflected, x unchanged).
    """
    out: list[Cut] = []
    for c in cuts:
        c2 = copy.deepcopy(c)
        if isinstance(c2, EndStop):
            # Mirror anchor, bumper origin, and adjust bumper rectangle so that
            # the mirrored bumper occupies the reflected region (the reflected
            # bottom-left corner is the mirrored top-right of the original on a
            # y-mirror, etc.). Reflect *both* corners and re-derive (xy, size).
            bw, bh = c2.bumper_size
            bx, by = c2.bumper_xy
            corner_a = _mirror_xy((bx, by), axis, at)
            corner_b = _mirror_xy((bx + bw, by + bh), axis, at)
            new_bx = min(corner_a[0], corner_b[0])
            new_by = min(corner_a[1], corner_b[1])
            new_bw = abs(corner_b[0] - corner_a[0])
            new_bh = abs(corner_b[1] - corner_a[1])
            c2.anchor_xy = _mirror_xy(c2.anchor_xy, axis, at)
            c2.bumper_xy = (new_bx, new_by)
            c2.bumper_size = (new_bw, new_bh)
            out.append(c2)
            continue
        cx, cy = c2.center
        if axis == "y":
            new_x = 2 * at - cx
            c2.center = (new_x, cy)
            if isinstance(c2, Slot):
                c2.angle_deg = -c2.angle_deg
        else:  # axis == 'x'
            new_y = 2 * at - cy
            c2.center = (cx, new_y)
            if isinstance(c2, Slot):
                c2.angle_deg = -c2.angle_deg
        out.append(c2)
    return out


def apply_cuts(plate: Polygon, cuts: list[Cut]) -> Polygon:
    """Subtract the union of all cut polygons from the plate.

    Compound cuts (e.g. ``EndStop``) are expanded to primitive Slot/Hole
    cuts before the polygon difference.
    """
    if not cuts:
        return plate
    expanded = expand_compound_cuts(cuts)
    if not expanded:
        return plate
    cut_geoms = [c.to_polygon() for c in expanded]
    return plate.difference(unary_union(cut_geoms))


def candidate_to_polygon(
    candidate: Candidate, plate: Polygon, symmetry: Symmetry | None
) -> Polygon:
    """Apply the candidate's cuts (mirrored if symmetry is on) to the plate.

    If the cuts disconnect the plate into several pieces (e.g. small corner
    fragments are sliced off when a wide cut reaches the plate edge), keep
    only the *largest* connected piece — that's the actual flexure; the rest
    is fab-process scrap that would just fall out anyway. Downstream stages
    (FE meshing, STL extrusion) need a single Polygon.
    """
    cuts: list[Cut] = list(candidate.cuts)
    if symmetry is not None:
        if symmetry.mirror_axis == "y":
            assert symmetry.at_x is not None
            cuts = cuts + mirror_cuts(cuts, axis="y", at=symmetry.at_x)
        else:
            assert symmetry.at_y is not None
            cuts = cuts + mirror_cuts(cuts, axis="x", at=symmetry.at_y)
    # Expand compound cuts before applying so apply_cuts only ever sees
    # primitives. (apply_cuts also expands defensively, but downstream code
    # that bypasses it stays simple.)
    result = apply_cuts(plate, cuts)
    # Keep only the largest connected piece if the cuts produced islands.
    if hasattr(result, "geoms"):
        polys = [g for g in result.geoms if isinstance(g, Polygon)]
        if not polys:
            return result  # let downstream code handle the empty case
        polys.sort(key=lambda p: p.area, reverse=True)
        return polys[0]
    return result
