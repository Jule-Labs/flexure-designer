"""Screen the neck widths of a slotted stage with a beam model."""

from bisect import bisect_right
from dataclasses import replace
from itertools import batched
from math import dist, isfinite

from flexure_designer_gen3.builder.stage_layout import Layout, WebPath
from flexure_designer_gen3.nonlinear import CorotationalBeamElement, NonlinearNode


def _sections(
    length: float, waist: float, middle: float, neck: float
) -> tuple[tuple[float, float], ...]:
    """Return each constant section's end station and equivalent width."""
    # Match the ramp geometry in stage_stock._link. Two constant sections
    # per ramp preserve its in-plane flexibility under a constant moment.
    ramp = min((middle - waist) * 0.42, (length - 2 * neck) * 0.25)
    halfway = (waist + middle) / 2

    def equivalent(narrow: float, wide: float) -> float:
        return (2 * narrow**2 * wide**2 / (narrow + wide)) ** (1 / 3)

    low, high = equivalent(waist, halfway), equivalent(halfway, middle)
    return (
        (neck, waist),
        (neck + ramp / 2, low),
        (neck + ramp, high),
        (length - neck - ramp, middle),
        (length - neck - ramp / 2, high),
        (length - neck, low),
        (length, waist),
    )


def _profile_web(
    chain: tuple[CorotationalBeamElement, ...],
    path: WebPath,
    nodes: dict[str, NonlinearNode],
    depth: float,
) -> tuple[CorotationalBeamElement, ...]:
    a, b, waist, middle, neck = path
    first, last = chain[0], chain[-1]
    start, end = nodes[first.node_a], nodes[last.node_b]
    if (a, b) != ((start.x_mm, start.y_mm), (end.x_mm, end.y_mm)):
        raise ValueError("The stock profile does not match the original web endpoints.")

    if not neck:
        return tuple(
            replace(element, area_mm2=depth * waist, inertia_mm4=depth * waist**3 / 12)
            for element in chain
        )

    length = dist(a, b)
    ends, widths = zip(*_sections(length, waist, middle, neck), strict=True)
    stations = {0.0: start}
    for element in chain:
        node = nodes[element.node_b]
        stations[dist(a, (node.x_mm, node.y_mm))] = node
    # Retain original nodes, including any body or actuator connection, and
    # add stations only where the profile changes.
    fixed = start.fixed and end.fixed
    for index, station in enumerate(ends[:-1]):
        if any(abs(existing - station) < 1e-7 for existing in stations):
            continue
        fraction = station / length
        node = NonlinearNode(
            f"{first.name}.profile.{index}",
            a[0] + fraction * (b[0] - a[0]),
            a[1] + fraction * (b[1] - a[1]),
            "base" if fixed else "stage",
            fixed,
        )
        stations[station] = node
        nodes[node.name] = node

    ordered = sorted(stations.items())
    elements = []
    for index, ((lo, left), (hi, right)) in enumerate(zip(ordered[:-1], ordered[1:], strict=True)):
        width = widths[bisect_right(ends, (lo + hi) / 2)]
        elements.append(
            replace(
                first,
                name=f"{first.name}.profile.{index}",
                node_a=left.name,
                node_b=right.name,
                area_mm2=depth * width,
                inertia_mm4=depth * width**3 / 12,
                length_mm=dist((left.x_mm, left.y_mm), (right.x_mm, right.y_mm)),
            )
        )
    return tuple(elements)


def profiled_beam(layout: Layout, depth: float) -> Layout:
    """Return a temporary model for stage beam screening after slotted().

    Sections follow the nominal waists, tapers and centers of the stock
    profiles. The original model still supplies the body stiffness and seat
    locations. Root fillets and retained stock require the plate solver.
    Use the original slotted layout for geometry operations.
    """
    if not isfinite(depth) or depth <= 0:
        raise ValueError("Plate depth must be finite and positive.")
    if not layout.web_profiles:
        raise ValueError("Beam screening requires a slotted layout.")
    model = layout.model
    nodes = {node.name: node for node in model.nodes}
    chains = batched((element for element in model.elements if element.family == "web"), 4)
    replacements = {
        chain[0].name: _profile_web(chain, path, nodes, depth)
        for chain, path in zip(chains, layout.web_profiles, strict=True)
    }
    elements = tuple(
        beam
        for element in model.elements
        for beam in (replacements.get(element.name, ()) if element.family == "web" else (element,))
    )
    return replace(layout, model=replace(model, nodes=tuple(nodes.values()), elements=elements))
