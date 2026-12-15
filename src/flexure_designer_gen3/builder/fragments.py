"""NonlinearModelFragment — a per-module FE subgraph with named port terminals.

Per reviewer P1-Rev3: the lowering adapter cannot materialize an auditable
model from render polylines alone. Each module's analysis_model returns a
fragment carrying solver-ready nodes, beam elements, and port_terminal
records mapping each module port to a specific node in the fragment.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class PortTerminal:
    """Maps a module port id to a specific node in this fragment.

    world_x_mm / world_y_mm are the snapped (exact) coordinates in the
    composition's world frame; the lowering adapter uses these to merge
    coincident port terminals across fragments into shared nodes.
    """

    port_id: str          # the module port's id (matches PortSpec.id)
    node_name: str        # the node name in this fragment
    world_x_mm: float
    world_y_mm: float


@dataclass(frozen=True)
class NonlinearModelFragment:
    """A single module's FE contribution to a composition.

    Fields mirror NonlinearModel's solver-relevant slice. The fragment is
    namespaced: all node names + element names are prefixed with the
    module's instance_id so they don't collide across modules.
    """

    instance_id: str
    nodes: tuple[Any, ...] = ()              # NonlinearNode tuple, namespaced
    elements: tuple[Any, ...] = ()           # CorotationalBeamElement tuple, namespaced
    port_terminals: tuple[PortTerminal, ...] = ()
    motion_transforms: tuple[dict, ...] = ()  # carried through to NonlinearModel
    notes: tuple[str, ...] = field(default_factory=tuple)


def namespace(instance_id: str, name: str) -> str:
    """Prefix a node/element name with the module instance id."""
    return f"{instance_id}::{name}"
