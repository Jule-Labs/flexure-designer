"""Interactive flexure builder — implements the spec at
docs/superpowers/specs/2026-05-17-builder-design.md.

Public surface:

- Composition / ModuleInstance / Connection / Anchor / EnvelopeRect — the
  builder's data model (JSON-serializable, no embedded callables).
- ModuleCatalogEntry + MODULE_REGISTRY — the catalog of validated modules.
- audit_composition — top-level audit entry point.

Importing this package registers the V1 catalog modules.
"""
from __future__ import annotations

from .composition import (  # noqa: F401
    Anchor,
    Composition,
    Connection,
    EnvelopeRect,
    Group,
    ModuleInstance,
    composition_from_dict,
    composition_to_dict,
)
from .registry import (  # noqa: F401
    MODEL_REGISTRY,
    MODULE_REGISTRY,
    ModuleCatalogEntry,
    PortSpec,
    register_model,
    register_module,
    resolve_model,
)
from .fragments import NonlinearModelFragment, PortTerminal  # noqa: F401

# Import side-effect: registers V1 catalog into MODULE_REGISTRY.
#
# Per user feedback 2026-05-17 evening, the catalog is PRIMITIVES, not
# finished mechanisms. Finished-mechanism modules become templates that
# expand into editable primitives. The old V1 alpha modules
# (lever_then_lever_v0_100x, parallel_guide_y) are kept in modules/ as
# legacy regression fixtures but are NOT registered in the catalog.

from .modules import fixed_guided_blade  # noqa: F401
from .modules import fixed_fixed_blade  # noqa: F401
from .modules import rigid_link_straight  # noqa: F401
from .modules import rigid_island  # noqa: F401
from .modules import lever  # noqa: F401
from .modules import notch_hinge  # noqa: F401
from .modules import cross_spring_pivot  # noqa: F401
from .nest import nest  # noqa: F401
