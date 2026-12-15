"""Mesh-refinement helper for NonlinearModel (Phase 0.1, Track B).

Exposes a single public function:

    refine_nonlinear_model(model, n_seg) -> NonlinearModel

which splits every CorotationalBeamElement into *n_seg* colinear sub-segments
so the downstream stress proxy has more resolution.  The returned model is a
NEW, immutable NonlinearModel; the input is never mutated.

Schema reference: src/flexure_designer_gen3/nonlinear.py:60–235 (2026-05-09).
"""
from __future__ import annotations

from flexure_designer_gen3.nonlinear import (
    CorotationalBeamElement,
    NonlinearModel,
    NonlinearNode,
)


def refine_nonlinear_model(model: NonlinearModel, n_seg: int) -> NonlinearModel:
    """Split each compiled frame element into *n_seg* colinear sub-segments.

    Parameters
    ----------
    model:
        A fully-compiled, immutable NonlinearModel.  The function does NOT
        call the solver; it only reshapes the graph topology.
    n_seg:
        Number of equal-length segments to replace each element with.
        ``n_seg == 1`` is a no-op (returns *model* unchanged).
        Must be >= 1.

    Returns
    -------
    NonlinearModel
        A new model with the same physics but finer element discretisation.
        A ``model_warnings`` entry records the refinement.

    Notes
    -----
    Naming conventions (spec §8.0.1):
    - Interior node i (1 <= i <= n_seg-1): ``<elem.name>__seg_<i>``
    - Segment j (1 <= j <= n_seg):          ``<elem.name>__seg_<j>_of_<n_seg>``

    ``pivot_moment_springs`` and ``pivot_grounded_dofs`` reference the
    ORIGINAL endpoint node names, which are preserved unchanged; they are
    copied into the returned model without modification.
    """
    if n_seg == 1:
        return model

    # ------------------------------------------------------------------
    # Build a fast position lookup for original nodes
    # ------------------------------------------------------------------
    node_pos: dict[str, tuple[float, float]] = {
        n.name: (n.x_mm, n.y_mm) for n in model.nodes
    }

    # ------------------------------------------------------------------
    # Walk original elements; collect new nodes and replacement elements
    # ------------------------------------------------------------------
    new_extra_nodes: list[NonlinearNode] = []
    new_elements: list[CorotationalBeamElement] = []

    for elem in model.elements:
        ax, ay = node_pos[elem.node_a]
        bx, by = node_pos[elem.node_b]
        seg_length = elem.length_mm / n_seg

        # 1. Build the list of n_seg+1 waypoint node names
        #    index 0 = orig node_a, index n_seg = orig node_b,
        #    indices 1..n_seg-1 = new interior nodes
        waypoint_names: list[str] = [elem.node_a]
        for i in range(1, n_seg):
            interior_name = f"{elem.name}__seg_{i}"
            frac = i / n_seg
            ix = ax + frac * (bx - ax)
            iy = ay + frac * (by - ay)
            interior_node = NonlinearNode(
                name=interior_name,
                x_mm=ix,
                y_mm=iy,
                role="refinement_interior",
                fixed=False,
            )
            new_extra_nodes.append(interior_node)
            waypoint_names.append(interior_name)
        waypoint_names.append(elem.node_b)

        # 2. Build n_seg replacement elements
        for j in range(1, n_seg + 1):
            seg_elem = CorotationalBeamElement(
                name=f"{elem.name}__seg_{j}_of_{n_seg}",
                node_a=waypoint_names[j - 1],
                node_b=waypoint_names[j],
                E_mpa=elem.E_mpa,
                area_mm2=elem.area_mm2,
                inertia_mm4=elem.inertia_mm4,
                length_mm=seg_length,
                family=elem.family,
                blade_count=elem.blade_count,
            )
            new_elements.append(seg_elem)

    # ------------------------------------------------------------------
    # Assemble the new model
    # ------------------------------------------------------------------
    refined_nodes: tuple[NonlinearNode, ...] = model.nodes + tuple(new_extra_nodes)
    refined_elements: tuple[CorotationalBeamElement, ...] = tuple(new_elements)

    refinement_warning = (
        f"refined to n_seg={n_seg}: {len(refined_elements)} elements"
    )
    refined_warnings = model.model_warnings + (refinement_warning,)

    return NonlinearModel(
        nodes=refined_nodes,
        elements=refined_elements,
        input_port=model.input_port,
        output_port=model.output_port,
        motion_transforms=model.motion_transforms,
        witness_motion_transforms=model.witness_motion_transforms,
        mode=model.mode,
        model_warnings=refined_warnings,
        pivot_moment_springs=model.pivot_moment_springs,
        pivot_grounded_dofs=model.pivot_grounded_dofs,
    )
