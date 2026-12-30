"""Nominal outline of the opposed elliptical cuts used in the plate study."""

import io
import math

from ezdxf import units
from ezdxf.entities.ellipse import MIN_RATIO
from ezdxf.filemanagement import new

from .variable_section import EllipticalNotchProfile


def notch_specimen_dxf(profile: EllipticalNotchProfile, *, block_mm: float) -> bytes:
    """Return one clockwise CUT contour in mm, with a full-height block at each end."""
    if isinstance(block_mm, bool) or not math.isfinite(block_mm) or block_mm <= 0:
        raise ValueError("block_mm must be finite and positive.")
    a, b = profile.axial_radius, profile.radial_radius
    half = profile.blank_thickness_mm / 2
    length = profile.length_mm
    left, right = -block_mm, length + block_mm
    ratio = min(a, b) / max(a, b)
    # Reject collapsed edges and ratios that the writer would silently clamp.
    if (
        not math.isfinite(right)
        or not math.isfinite(half)
        or right == length
        or half <= b
        or half <= profile.min_thickness / 2
        or ratio < MIN_RATIO
    ):
        raise ValueError("Specimen dimensions cannot be represented in DXF.")

    doc = new("R2000", units=units.MM)
    doc.layers.add("CUT", color=1)
    model = doc.modelspace()
    cut = {"layer": "CUT"}

    def neck(side: int) -> None:
        # Travel left to right on the top cut, right to left on the bottom.
        # DXF measures parameters from the major axis, even for tall cuts.
        if a >= b:
            major = (a, 0.0)
            start = math.pi if side > 0 else 0.0
        else:
            major = (0.0, side * b)
            start = math.pi / 2
        model.add_ellipse(
            (a, side * half), major, ratio, start, start + math.pi, dxfattribs=cut
        )

    model.add_line((left, half), (0, half), dxfattribs=cut)
    neck(1)
    model.add_line((length, half), (right, half), dxfattribs=cut)
    model.add_line((right, half), (right, -half), dxfattribs=cut)
    model.add_line((right, -half), (length, -half), dxfattribs=cut)
    neck(-1)
    model.add_line((0, -half), (left, -half), dxfattribs=cut)
    model.add_line((left, -half), (left, half), dxfattribs=cut)
    stream = io.StringIO()
    doc.write(stream)
    return stream.getvalue().encode("utf-8")
