"""Attachment repair for hand-built compositions (Q-BLD-1/2).

Closes sub-millimetre attachment gaps left by freehand placement:
two-point-fits connectors (blades/notches) between their rigid targets
(position + rotation + LENGTH), translates single-ended near-misses, and
snaps anchors to their nearest module port. Geometry change is bounded by
``capture`` mm per element. Pure dict-in/dict-out; the caller re-audits.

Extended for Q-BLD-2: ``build_attachment_map`` captures the FROZEN set of
(connector-end → rigid-target) pairs from the current geometry.  When
``repair`` is called with a pre-built ``attachments`` map, it fits each
connector end to its FROZEN target's CURRENT world position rather than
finding the nearest neighbour — this lets the optimizer translate islands
several mm without connectors accidentally re-snapping to the wrong body.
"""
from __future__ import annotations

import math


def _ports_of(d):
    from flexure_designer_gen3.server import _builder_comp_from_dict
    from flexure_designer_gen3.builder.connectivity import resolve_all_port_worlds
    comp = _builder_comp_from_dict(d)
    return {r: xy for r, xy in resolve_all_port_worlds(comp).items() if "." in r}


def _rigid_ports_of(d):
    """Return all ports whose owning instance is a rigid_island (or has
    'rigid_island' in its module_id).  Includes user-defined snap points.
    """
    ports = _ports_of(d)
    return {
        r: xy for r, xy in ports.items()
        if r.split(".")[0].startswith("rigid_island")
    }


def _all_port_worlds(d):
    """Return ALL port world coords (module ports + anchors) using resolve_all_port_worlds."""
    from flexure_designer_gen3.server import _builder_comp_from_dict
    from flexure_designer_gen3.builder.connectivity import resolve_all_port_worlds
    comp = _builder_comp_from_dict(d)
    return resolve_all_port_worlds(comp)


# ---------------------------------------------------------------------------
# Q-BLD-2: attachment-map builder (freezes connector→island target refs)
# ---------------------------------------------------------------------------

def build_attachment_map(d: dict, capture: float = 2.5) -> dict:
    """Capture the current connector-end → rigid-island-port binding.

    For every connector module (``fixed_guided_blade``, ``notch_hinge``),
    for each of its two ends (``fixed_end``/``guided_end`` or
    ``port_a``/``port_b``), records the *nearest* rigid-island port ref
    within ``capture`` mm.

    Also records every anchor: ``("anchor", anchor_id) → nearest_rigid_ref``.

    Returns a dict mapping:
      ``(instance_id, end_port_name) → target_ref_string``
    where ``target_ref_string`` is a ref like ``"rigid_island_1.user_3"``
    resolved by :func:`~flexure_designer_gen3.builder.connectivity.resolve_all_port_worlds`.

    Only entries whose gap is strictly within *capture* are included (i.e.,
    ends that already lack a rigid target are omitted).
    """
    ports = _ports_of(d)
    rigid = _rigid_ports_of(d)

    attachments: dict[tuple, str] = {}

    for m in d["modules"]:
        mid, kind = m["instance_id"], m["module_id"]
        if kind not in ("fixed_guided_blade", "notch_hinge"):
            continue
        ends = {
            r: xy for r, xy in ports.items()
            if r.startswith(mid + ".")
            and any(e in r for e in ("fixed_end", "guided_end", "port_a", "port_b"))
        }
        for ref, (ex, ey) in ends.items():
            port_name = ref.split(".", 1)[1]
            best_ref, best_dist = None, 1e9
            for rr, (rx, ry) in rigid.items():
                dd = math.hypot(rx - ex, ry - ey)
                if dd < best_dist:
                    best_ref, best_dist = rr, dd
            if best_ref is not None and best_dist <= capture:
                attachments[(mid, port_name)] = best_ref

    # Anchors → nearest MODULE port of ANY kind. Anchors commonly sit on
    # CONNECTOR ends (a mount grounding a blade's fixed_end), not on islands;
    # freezing them to the nearest rigid-island port grounded the mechanism
    # somewhere else entirely once the optimizer moved things (user-reported:
    # "refine says 196:1, anchors all over the place, repair says 16:1" —
    # the 196:1 was solved on the mis-grounded phantom).
    all_coords = _all_port_worlds(d)
    module_ports = {r: xy for r, xy in all_coords.items() if "." in r}
    for a in d.get("anchors", []):
        ax, ay = a["x_mm"], a["y_mm"]
        best_ref, best_dist = None, 1e9
        for rr, (rx, ry) in module_ports.items():
            dd = math.hypot(rx - ax, ry - ay)
            if dd < best_dist:
                best_ref, best_dist = rr, dd
        if best_ref is not None and best_dist <= capture:
            attachments[("anchor", a["id"])] = best_ref

    return attachments


# ---------------------------------------------------------------------------
# Core repair function
# ---------------------------------------------------------------------------

def repair(d: dict, capture: float = 2.5, log=print,
           attachments: dict | None = None) -> dict:
    """Repair sub-mm attachment gaps in a hand-built composition.

    Parameters
    ----------
    d:
        Serialised Composition dict (mutated in place, also returned).
    capture:
        Proximity radius (mm) used when building dynamic target lists.
        Ignored for frozen endpoints when ``attachments`` is provided.
    log:
        Logging callable; receives human-readable strings.
    attachments:
        When provided (built by :func:`build_attachment_map`), each
        connector end is fitted to the FROZEN target ref's CURRENT world
        position, regardless of distance.  This preserves topology while
        the optimizer moves islands across mm-scale gaps.  Without it,
        behaviour is byte-identical to the original nearest-within-capture
        logic.
    """
    if attachments is not None:
        # Frozen-attachment path: resolve current world positions for all
        # rigid-island ports, then fit each connector to its frozen targets.
        _fit_with_frozen_attachments(d, attachments, log)
    else:
        # --- Original path: proximity-based nearest-within-capture ---------
        for m in d["modules"]:
            mid, kind = m["instance_id"], m["module_id"]
            if kind not in ("fixed_guided_blade", "notch_hinge"):
                continue
            ports = _ports_of(d)
            ends = {r: xy for r, xy in ports.items()
                    if r.startswith(mid + ".")
                    and any(e in r for e in ("fixed_end", "guided_end", "port_a", "port_b"))}
            if len(ends) != 2:
                continue
            (ra, (ax, ay)), (rb, (bx, by)) = sorted(ends.items())
            rigid = {r: xy for r, xy in ports.items()
                     if not r.startswith(mid + ".") and r.split(".")[0].startswith("rigid_island")}

            def nearest(x, y, _rigid=rigid):
                best, bd = None, 1e9
                for r, (px, py) in _rigid.items():
                    dd = math.hypot(px - x, py - y)
                    if dd < bd:
                        best, bd = (r, px, py), dd
                return best, bd

            (ta, tax, tay), da = nearest(ax, ay)
            (tb, tbx, tby), db = nearest(bx, by)
            if da > capture and db > capture:
                continue
            if max(da, db) < 0.05:
                continue  # already exact
            if da <= capture and db <= capture:
                L = math.hypot(tbx - tax, tby - tay)
                ang = math.degrees(math.atan2(tby - tay, tbx - tax))
                origin_first = ("fixed_end" in ra) or ("port_a" in ra)
                ox, oy = (tax, tay) if origin_first else (tbx, tby)
                if not origin_first:
                    ang += 180.0
                m["x_mm"], m["y_mm"], m["rotation_deg"] = ox, oy, ang
                if kind == "fixed_guided_blade":
                    m["parameters"]["length_mm"] = L
                else:
                    nl = m["parameters"].get("notch_length_mm", 3.0)
                    m["parameters"]["lug_length_mm"] = max(1.0, (L - nl) / 2.0)
                log(f"  two-point fit {mid}: L={L:.3f} ang={ang:.1f} (gaps {da:.2f}/{db:.2f})")
            else:
                (t, tx, ty), dist, (ex, ey) = (
                    ((ta, tax, tay), da, (ax, ay)) if da <= capture
                    else ((tb, tbx, tby), db, (bx, by)))
                m["x_mm"] += tx - ex
                m["y_mm"] += ty - ey
                log(f"  translated {mid} ({tx-ex:+.3f},{ty-ey:+.3f}) -> {t} (gap {dist:.2f})")

    # --- Anchor snapping (same for both paths) --------------------------------
    ports = _ports_of(d)
    if attachments is not None:
        # Frozen path: snap each anchor to its FROZEN target's current world pos.
        all_worlds = _all_port_worlds(d)
        for a in d["anchors"]:
            key = ("anchor", a["id"])
            if key not in attachments:
                continue
            target_ref = attachments[key]
            if target_ref in all_worlds:
                tx, ty = all_worlds[target_ref]
                old_x, old_y = a["x_mm"], a["y_mm"]
                a["x_mm"], a["y_mm"] = tx, ty
                log(f"  anchor {a['id']} frozen -> {target_ref} "
                    f"(moved {math.hypot(tx-old_x,ty-old_y):.3f}mm)")
    else:
        for a in d["anchors"]:
            best, bd = None, 1e9
            for r, (px, py) in ports.items():
                dd = math.hypot(px - a["x_mm"], py - a["y_mm"])
                if dd < bd:
                    best, bd = (r, px, py), dd
            if best and 0.0 < bd <= capture:
                a["x_mm"], a["y_mm"] = best[1], best[2]
                log(f"  anchor {a['id']} -> {best[0]} (was {bd:.3f}mm off)")
    return d


def _fit_with_frozen_attachments(d: dict, attachments: dict, log) -> None:
    """Fit each connector to its FROZEN attachment targets.

    Resolves current world positions for all rigid-island ports, then
    two-point-fits each connector whose both ends have frozen targets,
    or translates single-ended connectors to follow their single target.
    """
    # Resolve current world positions for all ports (including rigid islands).
    all_worlds = _all_port_worlds(d)

    for m in d["modules"]:
        mid, kind = m["instance_id"], m["module_id"]
        if kind not in ("fixed_guided_blade", "notch_hinge"):
            continue

        # Determine the port names for this connector kind.
        if kind == "fixed_guided_blade":
            end_names = ("fixed_end", "guided_end")
        else:  # notch_hinge
            end_names = ("port_a", "port_b")

        # Get current world positions for this connector's own ends.
        own_ends: dict[str, tuple[float, float]] = {}
        for en in end_names:
            ref = f"{mid}.{en}"
            if ref in all_worlds:
                own_ends[en] = all_worlds[ref]

        # Get frozen target refs for each end.
        frozen_a = attachments.get((mid, end_names[0]))
        frozen_b = attachments.get((mid, end_names[1]))

        if frozen_a is None and frozen_b is None:
            continue  # no frozen targets → skip (should not happen on well-built map)

        # Resolve CURRENT world positions of the frozen target refs.
        ta_pos = all_worlds.get(frozen_a) if frozen_a else None
        tb_pos = all_worlds.get(frozen_b) if frozen_b else None

        if ta_pos is not None and tb_pos is not None:
            # Two-point fit: fit connector so end_names[0] → ta_pos, end_names[1] → tb_pos
            tax, tay = ta_pos
            tbx, tby = tb_pos
            L = math.hypot(tbx - tax, tby - tay)
            if L < 1e-6:
                continue  # degenerate; skip
            ang = math.degrees(math.atan2(tby - tay, tbx - tax))
            # origin is the FIRST end (fixed_end / port_a)
            m["x_mm"], m["y_mm"], m["rotation_deg"] = tax, tay, ang
            if kind == "fixed_guided_blade":
                m["parameters"]["length_mm"] = L
            else:
                nl = m["parameters"].get("notch_length_mm", 3.0)
                m["parameters"]["lug_length_mm"] = max(1.0, (L - nl) / 2.0)
            log(f"  frozen two-point fit {mid}: L={L:.3f} ang={ang:.1f} "
                f"-> {frozen_a} / {frozen_b}")
        elif ta_pos is not None:
            # Single-ended (A has frozen target): translate
            if end_names[0] in own_ends:
                ex, ey = own_ends[end_names[0]]
                dx, dy = ta_pos[0] - ex, ta_pos[1] - ey
                m["x_mm"] += dx
                m["y_mm"] += dy
                log(f"  frozen translate {mid} ({dx:+.3f},{dy:+.3f}) -> {frozen_a}")
        elif tb_pos is not None:
            # Single-ended (B has frozen target): translate
            if end_names[1] in own_ends:
                ex, ey = own_ends[end_names[1]]
                dx, dy = tb_pos[0] - ex, tb_pos[1] - ey
                m["x_mm"] += dx
                m["y_mm"] += dy
                log(f"  frozen translate {mid} ({dx:+.3f},{dy:+.3f}) -> {frozen_b}")


__all__ = ["repair", "build_attachment_map"]
