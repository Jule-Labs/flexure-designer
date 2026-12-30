"""Variable-section (stepped) beam: one in-plane flexure whose thickness varies along its axis.

Shared representation for notch profiles (issue #23) and tapered blades (issue #51), as decided in
https://github.com/Jule-Labs/flexure-designer/issues/23#issuecomment-7840175808: the flexure is cut
into short beam segments, each a uniform Euler-Bernoulli section with the local thickness. Nothing is
fitted; refining the segments converges to the beam-theory solution of the continuous profile.

The pieces, from the bottom up:

* A **profile** is anything with ``length_mm`` and ``thickness_at(s_mm)`` (``s`` measured along the
  axis from the start, ``0 <= s <= length_mm``). ``UniformProfile``, ``CircularNotchProfile`` and
  ``ProfileChain`` (profiles laid end to end) are provided alongside the linear taper (#51).
* ``LinearTaperProfile`` is a straight, linearly tapered blade, defined by its length and endpoint
  thicknesses. Its outline is available as four corners centered on the local x axis.
* ``stepped_segments(profile, n_segments)`` places the segment boundaries. Segments are packed where the
  thickness changes fast relative to itself and where the section is thin: the boundaries equidistribute
  the density ``0.4 |d ln t/ds| / V + 0.4 (1/t) / T + 0.2 / L`` (``V`` = total variation of ``ln t``,
  ``T`` = integral of ``1/t``, ``L`` = length; the first term is dropped for a uniform section). A uniform
  section gets uniform segments; a notch gets short segments on its flanks and at its neck. Each segment
  carries the thickness at its midpoint. The weights come from the convergence study in
  ``docs/experiments/2026-12-19-circular-notch.md``: from 16 segments on, the error falls as 1/n^2
  at every radius/thickness ratio tested (0.25 to 20). Uniform segments converge faster once they
  resolve the neck but step over it at low counts on a long notch (r/t = 50, 16 segments: -4.1 %
  uniform, -0.8 % refined); a slope-only density left long segments at the neck.
* ``stepped_chain(...)`` turns the segments into solver nodes and ``CorotationalBeamElement`` s along a
  straight axis, for a module's analysis fragment.
* ``stepped_compliance(...)`` is the closed-form small-displacement compliance of the stepped beam clamped
  at ``s = 0`` and loaded at ``s = L`` (exact for piecewise-uniform Euler-Bernoulli segments; the linear
  frame solver reproduces it). It is what the convergence and plate-FEA studies compare.

Assumptions: Euler-Bernoulli segments (no shear deformation, plane sections), in-plane bending about the
out-of-plane axis, constant out-of-plane depth, straight axis. Where the profile is short and deep (small
notch radius relative to the neck thickness) the plate solution departs from beam theory; see
``docs/experiments/2026-12-19-circular-notch.md`` for the measured range.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

import numpy as np

from flexure_designer_gen3.builder.fragments import namespace
from flexure_designer_gen3.nonlinear import CorotationalBeamElement, NonlinearNode

#: Segment density weights: |d ln t/ds| (thickness changing fast), 1/t (thin section), uniform.
DENSITY_WEIGHTS = (0.4, 0.4, 0.2)
#: Samples of the profile used to place the boundaries (the monitor is integrated on this grid).
_SAMPLES = 4001


@runtime_checkable
class SectionProfile(Protocol):
    """In-plane thickness along a straight flexure axis."""

    @property
    def length_mm(self) -> float: ...

    def thickness_at(self, s_mm: float) -> float: ...


@dataclass(frozen=True)
class UniformProfile:
    """Constant thickness (a plain blade or the rectangular neck of today's notch hinge)."""

    length: float
    thickness: float

    def __post_init__(self) -> None:
        if not (self.length > 0 and self.thickness > 0):
            raise ValueError("UniformProfile needs length > 0 and thickness > 0")

    @property
    def length_mm(self) -> float:
        return float(self.length)

    def thickness_at(self, s_mm: float) -> float:
        return float(self.thickness)


@dataclass(frozen=True)
class LinearTaperProfile:
    """Straight blade with thickness changing linearly between its two ends."""

    length_mm: float
    thickness_start_mm: float
    thickness_end_mm: float

    def __post_init__(self) -> None:
        values = (self.length_mm, self.thickness_start_mm, self.thickness_end_mm)
        if not all(math.isfinite(value) and value > 0 for value in values):
            raise ValueError("Taper length and endpoint thicknesses must be finite and positive")

    @property
    def min_thickness_mm(self) -> float:
        """Exact minimum at an endpoint, which midpoint sampling would miss."""
        return min(self.thickness_start_mm, self.thickness_end_mm)

    def thickness_at(self, s_mm: float) -> float:
        if self.thickness_start_mm == self.thickness_end_mm:
            return self.thickness_start_mm
        fraction = s_mm / self.length_mm
        return (1 - fraction) * self.thickness_start_mm + fraction * self.thickness_end_mm

    @property
    def outline_mm(self) -> tuple[tuple[float, float], ...]:
        """Counterclockwise corners in the local frame with the start at x = 0."""
        start = self.thickness_start_mm / 2
        end = self.thickness_end_mm / 2
        return ((0.0, -start), (self.length_mm, -end), (self.length_mm, end), (0.0, start))


@dataclass(frozen=True)
class CircularNotchProfile:
    """Right-circular notch: two semicircular cuts of radius ``radius`` leave a neck of minimum thickness
    ``min_thickness`` at mid-length. Length ``2 r``; thickness ``t + 2 (r - sqrt(r^2 - (s - r)^2))``, i.e.
    ``t + 2 r`` at both ends (the blank height) and ``t`` at ``s = r``."""

    radius: float
    min_thickness: float

    def __post_init__(self) -> None:
        if not (self.radius > 0 and self.min_thickness > 0):
            raise ValueError("CircularNotchProfile needs radius > 0 and min_thickness > 0")

    @property
    def length_mm(self) -> float:
        return 2.0 * float(self.radius)

    @property
    def blank_thickness_mm(self) -> float:
        return float(self.min_thickness) + 2.0 * float(self.radius)

    def thickness_at(self, s_mm: float) -> float:
        r = float(self.radius)
        x = min(max(float(s_mm), 0.0), 2.0 * r) - r
        return float(self.min_thickness) + 2.0 * (r - math.sqrt(max(r * r - x * x, 0.0)))

    def outline_half_widths(self, n: int = 64) -> list[tuple[float, float]]:
        """``(s, t(s)/2)`` samples, uniform in the arc angle (dense near the ends where the arc is steep),
        for drawing the true cut profile."""
        r = float(self.radius)
        pts = []
        for k in range(n + 1):
            phi = math.pi * k / n  # 0..pi around the lower half of the cut circle
            s = r - r * math.cos(phi)
            pts.append((s, 0.5 * self.thickness_at(s)))
        return pts


@dataclass(frozen=True)
class EllipticalNotchProfile:
    """Opposed half-ellipses with axial and transverse (radial) semiaxes in mm."""

    axial_radius: float
    radial_radius: float
    min_thickness: float

    def __post_init__(self) -> None:
        dimensions = self.axial_radius, self.radial_radius, self.min_thickness
        if not all(math.isfinite(v) and v > 0 for v in dimensions):
            raise ValueError("EllipticalNotchProfile needs finite positive dimensions")

    @property
    def length_mm(self) -> float:
        return 2.0 * float(self.axial_radius)

    @property
    def blank_thickness_mm(self) -> float:
        return float(self.min_thickness) + 2.0 * float(self.radial_radius)

    def thickness_at(self, s_mm: float) -> float:
        a = float(self.axial_radius)
        b = float(self.radial_radius)
        x = min(max(float(s_mm), 0.0), 2.0 * a) - a
        return float(self.min_thickness) + 2.0 * b * (1.0 - math.sqrt(max(1.0 - (x / a) ** 2, 0.0)))

    def outline_half_widths(self, n: int = 64) -> list[tuple[float, float]]:
        if n < 1:
            raise ValueError("Use at least one outline segment")
        a = float(self.axial_radius)
        pts = []
        for k in range(n + 1):
            phi = math.pi * k / n
            s = a - a * math.cos(phi)
            pts.append((s, 0.5 * self.thickness_at(s)))
        return pts


@dataclass(frozen=True)
class ParabolicNotchProfile:
    """Two symmetric parabolic cuts, each deepest at the centre of the neck (mm)."""

    half_length_mm: float
    cut_depth_mm: float
    min_thickness: float

    def __post_init__(self) -> None:
        dims = self.half_length_mm, self.cut_depth_mm, self.min_thickness
        if not all(math.isfinite(v) and v > 0 for v in dims):
            raise ValueError("ParabolicNotchProfile needs finite positive dimensions")
        if not math.isfinite(self.length_mm) or not math.isfinite(self.blank_thickness_mm):
            raise ValueError("Parabolic notch length and blank thickness must be finite")

    @property
    def length_mm(self) -> float:
        return 2.0 * self.half_length_mm

    @property
    def blank_thickness_mm(self) -> float:
        return self.min_thickness + 2.0 * self.cut_depth_mm

    def thickness_at(self, s_mm: float) -> float:
        station = min(max(float(s_mm), 0.0), self.length_mm)
        x = (station - self.half_length_mm) / self.half_length_mm
        return self.min_thickness + 2.0 * self.cut_depth_mm * x**2

    def outline_half_widths(self, n: int = 64) -> list[tuple[float, float]]:
        """Sample both ends and the waist, even for an odd segment count."""
        if n < 1:
            raise ValueError("Use at least one outline segment")
        stations = [self.length_mm * (i / n) for i in range(n + 1)]
        if n % 2:
            stations.insert(n // 2 + 1, self.half_length_mm)
        return [(s, self.thickness_at(s) / 2) for s in stations]


@dataclass(frozen=True)
class ProfileChain:
    """Profiles laid end to end along one axis (e.g. a stiff block, a notch, a stiff block)."""

    parts: tuple

    def __post_init__(self) -> None:
        if not self.parts:
            raise ValueError("ProfileChain needs at least one part")

    @property
    def length_mm(self) -> float:
        return float(sum(p.length_mm for p in self.parts))

    def thickness_at(self, s_mm: float) -> float:
        s = float(s_mm)
        for p in self.parts[:-1]:
            if s <= p.length_mm:
                return p.thickness_at(s)
            s -= p.length_mm
        return self.parts[-1].thickness_at(min(s, self.parts[-1].length_mm))


@dataclass(frozen=True)
class BeamSegment:
    """One stepped segment: ``[s0, s1]`` along the axis, uniform in-plane ``thickness``."""

    s0: float
    s1: float
    thickness: float

    @property
    def length(self) -> float:
        return self.s1 - self.s0


def _breakpoints(profile) -> list[float]:
    """Joints of a ProfileChain (the thickness slope may jump there); always includes 0 and L."""
    if isinstance(profile, ProfileChain):
        out, s = [0.0], 0.0
        for p in profile.parts:
            s += p.length_mm
            out.append(s)
        return out
    return [0.0, profile.length_mm]


def stepped_segments(
    profile: SectionProfile,
    n_segments: int,
    *,
    weights: tuple[float, float, float] = DENSITY_WEIGHTS,
) -> list[BeamSegment]:
    """Cut ``profile`` into ``n_segments`` uniform sections, refined where the thickness changes fast and
    where the section is thin (density weights ``(slope, thin, uniform)``, see the module docstring).
    Each segment takes the thickness at its midpoint. ``n_segments >= 1``.
    """
    n = int(n_segments)
    if n < 1:
        raise ValueError(f"n_segments must be >= 1, got {n_segments!r}")
    a_slope, a_thin, a_unif = (float(x) for x in weights)
    if min(a_slope, a_thin, a_unif) < 0 or a_unif + a_thin <= 0:
        raise ValueError(f"weights must be >= 0 with thin + uniform > 0, got {weights!r}")
    L = float(profile.length_mm)
    if not L > 0:
        raise ValueError("profile length must be > 0")

    # Sample on a grid that includes the chain joints, so a slope jump is not smeared across a joint.
    joints = _breakpoints(profile)
    grid = np.unique(np.concatenate([np.linspace(0.0, L, _SAMPLES), np.asarray(joints)]))
    t = np.array([profile.thickness_at(s) for s in grid])
    if np.any(~np.isfinite(t)) or np.any(t <= 0):
        raise ValueError("profile thickness must be finite and > 0 along its length")
    ds = np.diff(grid)
    dlnt = np.abs(np.diff(np.log(t)))  # |d ln t| per grid interval
    V = float(dlnt.sum())
    inv_t = ds / (0.5 * (t[1:] + t[:-1]))  # integral of 1/t per grid interval
    dens = a_thin * inv_t / inv_t.sum() + a_unif * ds / L
    if V > 1e-12:
        dens = dens + a_slope * dlnt / V
    cum = np.concatenate([[0.0], np.cumsum(dens)])
    cum /= cum[-1]
    bounds = np.interp(np.linspace(0.0, 1.0, n + 1), cum, grid)
    bounds[0], bounds[-1] = 0.0, L
    segs = []
    for a, b in zip(bounds[:-1], bounds[1:]):
        if b - a <= 0:
            raise ValueError("degenerate segment; reduce n_segments")
        segs.append(BeamSegment(float(a), float(b), float(profile.thickness_at(0.5 * (a + b)))))
    return segs


def stepped_compliance(
    segments: Sequence[BeamSegment], *, E_mpa: float, depth_mm: float
) -> np.ndarray:
    """3x3 small-displacement compliance of the stepped beam clamped at ``s = 0``, at the free end ``s = L``,
    in the beam's local frame: rows/cols ``(u_axial, u_transverse, theta)`` vs ``(F_axial, F_transverse, M)``.
    Units: mm/N, rad/N (= mm/(N mm)), rad/(N mm). Exact Euler-Bernoulli result for uniform segments."""
    L = segments[-1].s1
    C = np.zeros((3, 3))
    for g in segments:
        EA = E_mpa * depth_mm * g.thickness
        EI = E_mpa * depth_mm * g.thickness**3 / 12.0
        a, b = L - g.s1, L - g.s0  # distances from the free end
        C[0, 0] += g.length / EA
        C[1, 1] += (b**3 - a**3) / 3.0 / EI
        C[1, 2] += (b**2 - a**2) / 2.0 / EI
        C[2, 2] += g.length / EI
    C[2, 1] = C[1, 2]
    return C


@dataclass(frozen=True)
class SteppedChain:
    """Solver pieces for one stepped flexure: ``nodes[0]`` is the start, ``nodes[-1]`` the end."""

    nodes: tuple
    elements: tuple
    segments: tuple


def stepped_chain(
    segments: Sequence[BeamSegment],
    start_xy: tuple[float, float],
    end_xy: tuple[float, float],
    *,
    E_mpa: float,
    depth_mm: float,
    instance_id: str,
    node_prefix: str = "k",
    element_prefix: str = "ke",
    family: str = "blade",
    roles: tuple[str, str, str] = ("notch_start", "notch_interior", "notch_end"),
) -> SteppedChain:
    """Nodes and co-rotational beam elements for ``segments`` laid on the straight line ``start_xy -> end_xy``
    (world coordinates; the segment ``s`` values are scaled to the line length). Node names are
    ``namespace(instance_id, f"{node_prefix}{i}")`` and element names ``... f"{element_prefix}{i}"``, the
    convention of today's uniform notch neck, so a uniform profile reproduces the old fragment."""
    (x0, y0), (x1, y1) = start_xy, end_xy
    Lw = math.hypot(x1 - x0, y1 - y0)
    L = segments[-1].s1
    if Lw <= 0 or L <= 0:
        raise ValueError("stepped_chain needs a non-zero axis")
    k = Lw / L
    bounds = [segments[0].s0] + [g.s1 for g in segments]
    nodes = []
    for i, s in enumerate(bounds):
        f = s / L
        role = roles[0] if i == 0 else roles[2] if i == len(bounds) - 1 else roles[1]
        nodes.append(
            NonlinearNode(
                name=namespace(instance_id, f"{node_prefix}{i}"),
                x_mm=x0 + f * (x1 - x0),
                y_mm=y0 + f * (y1 - y0),
                role=role,
                fixed=False,
            )
        )
    elems = []
    for i, g in enumerate(segments):
        t = g.thickness
        elems.append(
            CorotationalBeamElement(
                name=namespace(instance_id, f"{element_prefix}{i}"),
                node_a=nodes[i].name,
                node_b=nodes[i + 1].name,
                E_mpa=E_mpa,
                area_mm2=t * depth_mm,
                inertia_mm4=depth_mm * t**3 / 12.0,
                length_mm=g.length * k,
                family=family,
                blade_count=1,
            )
        )
    return SteppedChain(tuple(nodes), tuple(elems), tuple(segments))
