"""Tests for the pure-geometry reference-likeness scorecard.

API discovered (verify-API-first):
    - `composition_outline(comp)` from `flexure_designer_gen3.builder.export`
      returns a shapely BaseGeometry (Polygon / MultiPolygon / empty
      GeometryCollection) for the union of all module outlines minus holes. It
      exposes `.bounds` (minx, miny, maxx, maxy), `.area`, and `.is_empty`.
    - `render_members(comp)` from
      `flexure_designer_gen3.builder.render_members` returns a
      `RenderedAssembly` with `.members` — a tuple of `RenderedMember`, each
      carrying `.instance_id`, `.module_id`, `.polygon` (shapely), and
      `.centerline` (a shapely `LineString` of the member's long axis, or
      `None`). The centerline's endpoints come from
      `list(centerline.coords)` and `.length` gives its length.
    - `Composition` (from `flexure_designer_gen3.builder.composition`) exposes
      `.anchors` — a tuple of `Anchor` with `.role` ("mount"/"input"/"output"),
      `.x_mm`, `.y_mm`. The output anchor's position drives `wraps_output`.
    - `get_example("lever_amplifier")` is a single long inverting lever bar;
      `get_example("compound_parallelogram")` is a compact 6-member nested
      guide. These are the two fixtures.

Observed scorecard values (printed during bring-up):
    lever_amplifier:        aspect 5.33, fill 0.67, span 32.0,
                            n_orientation_buckets 1, wraps_output False
    compound_parallelogram: aspect 1.82, fill 0.32, span 28.4,
                            n_orientation_buckets 2, wraps_output True
"""
from __future__ import annotations

from flexure_designer_gen3.builder.examples import get_example
from flexure_designer_gen3.builder import reference_likeness as rl
from flexure_designer_gen3.builder.reference_likeness import reference_likeness


def test_lever_is_a_long_stretched_bar():
    """The lever amplifier reads as a long, stretched, non-wrapping bar."""
    sc = reference_likeness(get_example("lever_amplifier"))
    assert sc["bbox_aspect"] > 2.5
    assert sc["longest_straight_span_mm"] > 20.0
    assert sc["wraps_output"] is False


def test_compound_is_compact_and_wraps():
    """The compound parallelogram reads as compact, multi-fold, output-wrapping."""
    sc = reference_likeness(get_example("compound_parallelogram"))
    assert sc["bbox_aspect"] < 2.0
    assert sc["wraps_output"] is True


def test_scorecard_separates_lever_from_compound():
    """The KEY contract: the scorecard distinguishes stretched lever from compact compound."""
    lever = reference_likeness(get_example("lever_amplifier"))
    compound = reference_likeness(get_example("compound_parallelogram"))

    # Compound is markedly less stretched.
    assert compound["bbox_aspect"] < lever["bbox_aspect"]
    # Compound has more direction changes / folds.
    assert compound["n_orientation_buckets"] > lever["n_orientation_buckets"]
    # Compound wraps the output; the lever does not.
    assert compound["wraps_output"] and not lever["wraps_output"]


class _FakeMember:
    def __init__(self, centerline):
        self.centerline = centerline


class _FakeAssembly:
    def __init__(self, members):
        self.members = tuple(members)


class _FakeAnchor:
    def __init__(self, role, x_mm, y_mm):
        self.role = role
        self.x_mm = x_mm
        self.y_mm = y_mm


class _FakeComp:
    def __init__(self, anchors):
        self.anchors = tuple(anchors)


def test_distant_enclosing_frame_does_not_count_as_wrapping(monkeypatch):
    """Finding 3: a distant/unrelated frame around the output must NOT wrap it.

    A small functional output island sits at the origin; four far-away mount
    members form a big loop fully enclosing it angularly (>180° coverage) but
    well outside the locality radius. The locality filter must exclude them so
    ``wraps_output`` reads False.
    """
    from shapely.geometry import LineString

    # Output anchor at the origin; bbox scale ~ small island near it.
    out = _FakeAnchor("output", 0.0, 0.0)
    comp = _FakeComp([out])

    # A small output island: two short members on ONE side of the anchor. These
    # alone do NOT wrap (>180°) — they're a local stub/lever, not a cradle.
    island = [
        _FakeMember(LineString([(1.0, 0.0), (3.0, 0.0)])),
        _FakeMember(LineString([(1.0, 0.5), (3.0, 0.5)])),
    ]
    # A big distant loop FAR from the output (a ~100 mm box centred on origin),
    # which on its own provides full angular coverage around the output.
    f = 100.0
    frame = [
        _FakeMember(LineString([(-f, -f), (f, -f)])),
        _FakeMember(LineString([(f, -f), (f, f)])),
        _FakeMember(LineString([(f, f), (-f, f)])),
        _FakeMember(LineString([(-f, f), (-f, -f)])),
    ]
    asm = _FakeAssembly(island + frame)
    monkeypatch.setattr(rl, "render_members", lambda _comp: asm)

    sc = reference_likeness(comp)
    assert sc["wraps_output"] is False


def test_n_direction_changes_alias_present_and_equal():
    """Finding 5: ``n_direction_changes`` is an alias of ``n_orientation_buckets``."""
    sc = reference_likeness(get_example("compound_parallelogram"))
    assert "n_direction_changes" in sc
    assert "n_orientation_buckets" in sc
    assert sc["n_direction_changes"] == sc["n_orientation_buckets"]


def test_smoke_all_keys_present_and_typed():
    """Every documented key is present and of the right (numeric / bool) type."""
    for example_id in ("lever_amplifier", "compound_parallelogram"):
        sc = reference_likeness(get_example(example_id))
        for key in (
            "bbox_w_mm",
            "bbox_h_mm",
            "bbox_aspect",
            "material_fill",
            "longest_straight_span_mm",
        ):
            assert key in sc, f"{key} missing for {example_id}"
            assert isinstance(sc[key], (int, float)), f"{key} not numeric for {example_id}"
        assert isinstance(sc["n_orientation_buckets"], int)
        assert isinstance(sc["wraps_output"], bool)
