"""Geometric crossing audit for Gen 3 flexure candidates (v1).

Checks whether flexure edges in a candidate produce line segments that
cross each other. For parallel_blade edges, N blades are laid out
perpendicular to the chord by ±(blade_spacing_mm / 2) offset. For lever
edges, a single segment spanning the chord is used.

Two flexure edges are considered a crossing pair if they share no common
body endpoint AND at least one segment from one edge crosses a segment
from the other.

Segment intersection uses the standard parametric formula; endpoints
touching (t==0 or t==1 exactly) are NOT counted as crossings.

Usage:
    PYTHONPATH=src python scripts/audit_geometric_crossings.py

Stop condition: if any canonical production seed reports crossings, the
script prints a FAIL banner and exits with code 1. The crossing details
are printed so the user can decide how to proceed.
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path
from typing import NamedTuple

# Ensure the package under src/ is importable when running this script
# directly (PYTHONPATH=src python scripts/audit_geometric_crossings.py).
_REPO_ROOT = Path(__file__).resolve().parents[1]
_SRC = _REPO_ROOT / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from flexure_designer_gen3.blade_layout import compute_blade_offsets  # noqa: E402,F401

# ---------------------------------------------------------------------------
# Segment-intersection helper
# ---------------------------------------------------------------------------

_EPS = 1e-9


def _segments_cross(
    ax: float, ay: float, bx: float, by: float,
    cx: float, cy: float, dx: float, dy: float,
) -> bool:
    """Return True if segment AB strictly crosses segment CD.

    "Strictly" means the intersection point is interior to both segments
    (0 < t < 1, 0 < u < 1). Touching at endpoints is not counted.
    """
    ex, ey = bx - ax, by - ay
    fx, fy = dx - cx, dy - cy
    denom = ex * fy - ey * fx
    if abs(denom) < _EPS:
        return False  # parallel or coincident
    gx, gy = cx - ax, cy - ay
    t = (gx * fy - gy * fx) / denom
    u = (gx * ey - gy * ex) / denom
    return _EPS < t < 1.0 - _EPS and _EPS < u < 1.0 - _EPS


# ---------------------------------------------------------------------------
# Geometry extraction from a compiled candidate
# ---------------------------------------------------------------------------

class _Segment(NamedTuple):
    ax: float
    ay: float
    bx: float
    by: float


# NOTE (M1 P2 → M4 prerequisite, 2026-05-13): ``compute_blade_offsets`` is now
# imported from ``flexure_designer_gen3.blade_layout`` (see top of file). The
# local duplicate was removed. The JS renderer in ``static/index.html`` is
# still a documented cross-language MIRROR — see its inline comment.


def _blade_segments(
    sx: float, sy: float,  # source centroid
    tx: float, ty: float,  # target centroid
    n_blade_pairs: int,
    blade_spacing_mm: float,
) -> list[_Segment]:
    """Return N = 2 * n_blade_pairs blade segments.

    Each blade is a chord from source centroid to target centroid,
    offset perpendicular to the chord by ((2*i - (N-1)) / max(N-1, 1))
    * (blade_spacing_mm / 2) for i in 0..N-1.

    If N == 1, the single segment is the midline.
    """
    n_total = max(1, 2 * n_blade_pairs)
    chord_dx = tx - sx
    chord_dy = ty - sy
    chord_len = math.hypot(chord_dx, chord_dy)
    if chord_len < _EPS:
        # Degenerate edge — treat as point, no crossing possible.
        return []
    # Unit perpendicular (rotate chord 90°)
    perp_x = -chord_dy / chord_len
    perp_y = chord_dx / chord_len

    segs: list[_Segment] = []
    half_span = blade_spacing_mm / 2.0
    for i in range(n_total):
        if n_total == 1:
            offset = 0.0
        else:
            offset = ((2 * i - (n_total - 1)) / (n_total - 1)) * half_span
        osx = sx + perp_x * offset
        osy = sy + perp_y * offset
        otx = tx + perp_x * offset
        oty = ty + perp_y * offset
        segs.append(_Segment(osx, osy, otx, oty))
    return segs


def _lever_segment(sx: float, sy: float, tx: float, ty: float) -> list[_Segment]:
    """Single midline segment for a lever flexure."""
    return [_Segment(sx, sy, tx, ty)]


def _edge_segments_from_arch(
    edge_name: str,
    edge_family: str,
    edge_params: dict,
    body_centroids: dict[str, tuple[float, float]],
    source_name: str,
    target_name: str,
) -> list[_Segment]:
    """Return the rendered segments for one flexure edge."""
    sx, sy = body_centroids.get(source_name, (0.0, 0.0))
    tx, ty = body_centroids.get(target_name, (0.0, 0.0))

    if edge_family == "parallel_blade":
        n_pairs = int(round(float(edge_params.get("n_blade_pairs", 3))))
        spacing = float(edge_params.get("blade_spacing_mm", 40.0))
        return _blade_segments(sx, sy, tx, ty, n_pairs, spacing)
    elif edge_family == "lever":
        return _lever_segment(sx, sy, tx, ty)
    else:
        # compound_parallelogram, folded_beam, bridge, etc. — single midline
        return [_Segment(sx, sy, tx, ty)]


# ---------------------------------------------------------------------------
# Per-candidate audit
# ---------------------------------------------------------------------------

class _EdgeInfo(NamedTuple):
    name: str
    family: str
    source: str
    target: str
    params: dict
    segments: list[_Segment]


def _audit_candidate_crossings(
    arch: dict,
    body_centroids: dict[str, tuple[float, float]],
) -> list[tuple[str, str]]:
    """Return list of (edge_a_name, edge_b_name) crossing pairs for this candidate."""
    edge_infos: list[_EdgeInfo] = []
    for f in arch.get("flexures", []):
        segs = _edge_segments_from_arch(
            edge_name=f["name"],
            edge_family=f["family"],
            edge_params=dict(f.get("params", {})),
            body_centroids=body_centroids,
            source_name=f["source"],
            target_name=f["target"],
        )
        edge_infos.append(_EdgeInfo(
            name=f["name"],
            family=f["family"],
            source=f["source"],
            target=f["target"],
            params=dict(f.get("params", {})),
            segments=segs,
        ))

    crossing_pairs: list[tuple[str, str]] = []
    for i, ea in enumerate(edge_infos):
        for j, eb in enumerate(edge_infos):
            if j <= i:
                continue
            # Skip pairs that share a body endpoint — those are allowed to meet
            if (ea.source == eb.source or ea.source == eb.target
                    or ea.target == eb.source or ea.target == eb.target):
                continue
            # Check all segment pairs
            found = False
            for sa in ea.segments:
                if found:
                    break
                for sb in eb.segments:
                    if _segments_cross(sa.ax, sa.ay, sa.bx, sa.by,
                                       sb.ax, sb.ay, sb.bx, sb.by):
                        found = True
                        break
            if found:
                crossing_pairs.append((ea.name, eb.name))

    return crossing_pairs


# ---------------------------------------------------------------------------
# Architecture loading (no compiled model needed)
# ---------------------------------------------------------------------------

def _load_arch_with_centroids(
    arch_json_path: Path,
    spec_json_path: Path,
) -> tuple[dict, dict[str, tuple[float, float]]]:
    """Load architecture.json and compute body centroids.

    Centroids are derived from the same logic as compiler._allocate_body_region:
    - If region_hint is present, use it.
    - Otherwise, look up the body's role in problem_spec.json passive_bodies/mounts.
    - Carrier/input fallback: centre of the middle-third strip.
    """
    arch = json.loads(arch_json_path.read_text(encoding="utf-8"))
    spec_raw = json.loads(spec_json_path.read_text(encoding="utf-8"))

    domain_w = float(spec_raw.get("domain_width_mm", 80.0))
    domain_h = float(spec_raw.get("domain_height_mm", 80.0))

    # Build lookup: role -> region centroid from spec passive_bodies + mounts
    role_to_centroid: dict[str, tuple[float, float]] = {}
    for pb in spec_raw.get("passive_bodies", []):
        r = pb.get("region", {})
        if r:
            cx = 0.5 * (r["x0"] + r["x1"])
            cy = 0.5 * (r["y0"] + r["y1"])
            role_to_centroid[pb["role"]] = (cx, cy)
    for m in spec_raw.get("mounts", []):
        cx = 0.5 * (m["x0"] + m["x1"])
        cy = 0.5 * (m["y0"] + m["y1"])
        role_to_centroid["mount"] = (cx, cy)

    fallback_cx = domain_w * 0.5
    fallback_cy = domain_h * 0.5

    body_centroids: dict[str, tuple[float, float]] = {}
    for b in arch.get("bodies", []):
        rh = b.get("region_hint")
        if rh:
            cx = 0.5 * (rh["x0"] + rh["x1"])
            cy = 0.5 * (rh["y0"] + rh["y1"])
            body_centroids[b["name"]] = (cx, cy)
        elif b["role"] in role_to_centroid:
            body_centroids[b["name"]] = role_to_centroid[b["role"]]
        else:
            body_centroids[b["name"]] = (fallback_cx, fallback_cy)

    return arch, body_centroids


# ---------------------------------------------------------------------------
# Target: canonical production seeds
# ---------------------------------------------------------------------------

def _audit_canonical_pool() -> tuple[int, list[str]]:
    """Audit all production seeds. Return (n_crossings, [description_lines])."""
    sys.path.insert(0, str(Path(__file__).parent.parent / "src"))
    from flexure_designer_gen3.canonical_seed_pool import load_canonical_seed_pool

    all_refs = (
        list(load_canonical_seed_pool("lever_then_lever"))
        + list(load_canonical_seed_pool("parallel_guide"))
    )

    total_crossings = 0
    lines: list[str] = []
    for ref in all_refs:
        cand_dir = ref.candidate_dir
        arch_path = cand_dir / "architecture.json"
        spec_path = ref.archive_path / "problem_spec.json"

        if not arch_path.exists():
            lines.append(f"  MISSING architecture.json: {cand_dir}")
            continue
        if not spec_path.exists():
            lines.append(f"  MISSING problem_spec.json: {ref.archive_path}")
            continue

        arch, centroids = _load_arch_with_centroids(arch_path, spec_path)
        crossing_pairs = _audit_candidate_crossings(arch, centroids)
        n = len(crossing_pairs)
        total_crossings += n
        status = "OK" if n == 0 else f"CROSSINGS={n}"
        lines.append(f"  {ref.candidate_id:40s} [{status}]")
        for ea, eb in crossing_pairs[:3]:
            lines.append(f"    crossing: '{ea}' x '{eb}'")

    return total_crossings, lines


# ---------------------------------------------------------------------------
# Target: latest WLI v0 run
# ---------------------------------------------------------------------------

def _audit_archive_dir(archive_dir: Path) -> tuple[int, int, list[str]]:
    """Audit every candidate in an archive dir.

    Returns (n_candidates, n_with_crossings, first_3_descriptions).
    """
    spec_path = archive_dir / "problem_spec.json"
    candidates_dir = archive_dir / "candidates"
    if not spec_path.exists():
        return 0, 0, [f"  MISSING problem_spec.json in {archive_dir}"]
    if not candidates_dir.is_dir():
        return 0, 0, [f"  MISSING candidates/ dir in {archive_dir}"]

    n_candidates = 0
    n_with_crossings = 0
    first_crossings: list[str] = []
    family_crossings: dict[str, int] = {}

    for cand_dir in sorted(candidates_dir.iterdir()):
        arch_path = cand_dir / "architecture.json"
        if not arch_path.exists():
            continue
        n_candidates += 1
        try:
            arch, centroids = _load_arch_with_centroids(arch_path, spec_path)
            crossing_pairs = _audit_candidate_crossings(arch, centroids)
        except Exception as exc:  # noqa: BLE001
            # Malformed candidate — count as unknown, skip crossing check.
            continue

        if crossing_pairs:
            n_with_crossings += 1
            family = arch.get("family_id", "unknown")
            family_crossings[family] = family_crossings.get(family, 0) + 1
            if len(first_crossings) < 3:
                first_crossings.append(
                    f"  {cand_dir.name} ({family}): "
                    + ", ".join(f"'{a}' x '{b}'" for a, b in crossing_pairs[:2])
                )

    desc: list[str] = []
    desc.append(f"  candidates={n_candidates}, with_crossings={n_with_crossings} "
                f"({100.0 * n_with_crossings / max(n_candidates, 1):.1f}%)")
    for fam, cnt in sorted(family_crossings.items()):
        desc.append(f"  family {fam}: {cnt} crossing candidates")
    desc.extend(first_crossings)

    return n_candidates, n_with_crossings, desc


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

LATEST_WLI_V0_RUN = (
    Path(__file__).parent.parent
    / "runs_gen3/wli_v0/20260511T215051Z"
)


def main() -> int:
    print("=" * 70)
    print("Geometric Crossing Audit — v1 (blade-stack extent)")
    print("=" * 70)

    # 1. Canonical pool
    print("\n--- Canonical production seeds ---")
    n_pool_crossings, pool_lines = _audit_canonical_pool()
    for line in pool_lines:
        print(line)
    print(f"\nCanonical pool total crossings: {n_pool_crossings}")

    # 2. Latest WLI v0 archive
    print(f"\n--- Latest WLI v0 run: {LATEST_WLI_V0_RUN.name} ---")
    if LATEST_WLI_V0_RUN.is_dir():
        n_cands, n_cross, arc_lines = _audit_archive_dir(LATEST_WLI_V0_RUN)
        for line in arc_lines:
            print(line)
    else:
        print(f"  Run directory not found: {LATEST_WLI_V0_RUN}")
        n_cross = -1

    print("\n" + "=" * 70)
    if n_pool_crossings > 0:
        print("FAIL — canonical pool has crossing edges. Stop and surface.")
        print("       Do NOT auto-fix; user must decide.")
        return 1
    else:
        print("PASS — canonical pool: 0 crossings.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
