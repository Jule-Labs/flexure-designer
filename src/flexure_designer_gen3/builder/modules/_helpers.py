"""Shared helpers for builder module entries.

V1 alpha scope: each module's analysis_model produces a Fragment in
MODULE-LOCAL coordinates with namespaced node/element names. The lowering
adapter (audit.py) merges fragments by exact-coincident world-port match
when multiple modules are present (V1 beta — gated). Single-module audit
runs verify_finite_stroke on the fragment directly.
"""
from __future__ import annotations

from dataclasses import replace
from typing import Any

from flexure_designer_gen3.builder.fragments import (
    NonlinearModelFragment,
    PortTerminal,
    namespace,
)


def namespaced_node(node: Any, instance_id: str) -> Any:
    return replace(node, name=namespace(instance_id, node.name))


def namespaced_element(element: Any, instance_id: str) -> Any:
    return replace(
        element,
        name=namespace(instance_id, element.name),
        node_a=namespace(instance_id, element.node_a),
        node_b=namespace(instance_id, element.node_b),
    )


def find_named_node(nodes: tuple[Any, ...], local_name: str) -> Any | None:
    """Find the node whose original (un-namespaced) name matches local_name."""
    for n in nodes:
        unq = n.name.split("::", 1)[-1]
        if unq == local_name:
            return n
    return None


def build_fragment_from_compiled_model(
    compiled: Any,                  # NonlinearModel
    instance_id: str,
    world_x_mm: float,
    world_y_mm: float,
    port_local_name_map: dict[str, str],
) -> NonlinearModelFragment:
    """Wrap a compiled NonlinearModel as a Fragment.

    Args:
      compiled: the NonlinearModel produced by the existing Gen 3 compiler.
      instance_id: unique per-instance id used to namespace node/element names.
      world_x_mm, world_y_mm: module origin in composition world frame; recorded
        in each PortTerminal.world_{x,y}_mm for coincidence-matching during
        multi-module merge.
      port_local_name_map: {user_visible_port_id: compiled_model_node_local_name}.
        The compiled model exposes input_port and output_port string names;
        callers typically pass {"input": compiled.input_port, "output": compiled.output_port}.

    Returns: NonlinearModelFragment with namespaced nodes/elements + terminals.
    """
    new_nodes = tuple(namespaced_node(n, instance_id) for n in compiled.nodes)
    new_elements = tuple(namespaced_element(e, instance_id) for e in compiled.elements)

    terminals: list[PortTerminal] = []
    for port_id, local_name in port_local_name_map.items():
        node = find_named_node(new_nodes, local_name)
        if node is None:
            continue
        terminals.append(
            PortTerminal(
                port_id=port_id,
                node_name=node.name,
                world_x_mm=world_x_mm + node.x_mm,
                world_y_mm=world_y_mm + node.y_mm,
            )
        )

    return NonlinearModelFragment(
        instance_id=instance_id,
        nodes=new_nodes,
        elements=new_elements,
        port_terminals=tuple(terminals),
        motion_transforms=tuple(compiled.motion_transforms),
        notes=tuple(compiled.model_warnings),
    )
