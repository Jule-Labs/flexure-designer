"""Module + model registries.

Per spec §4.2: each module's geometry/analysis/kinematic/audit functions are
referenced from the persisted composition by string IDs only. The runtime
registry resolves IDs to callables; the composition JSON itself never embeds
a callable.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Literal


ValidationTier = Literal["refined", "surrogate", "research", "geometric"]
ManufacturingTier = Literal["clear", "caveated", "blocked"]
CaveatClass = Literal["informational", "blocking_until_process_audit_clears", "hard_block", "none"]
PortRole = Literal["input", "output", "mount"]
DofAxis = Literal["tx", "ty", "rz", "tx_ty", "fixed"]


@dataclass(frozen=True)
class PortSpec:
    """A module's port declaration in the catalog schema.

    local_position_model is a registry key (str). It resolves to a function
    (params) -> (x_mm, y_mm) in module-local coordinates. Port positions can
    move as parameters change.
    """

    id: str
    role: PortRole
    dof_axis_local: DofAxis
    allowed_connection_roles: tuple[PortRole, ...]
    local_position_model: str
    sign_convention: Literal["+", "-"] = "+"
    groundable: bool = False
    display_name: str = ""  # plain-language label surfaced in UI; empty = use id


@dataclass(frozen=True)
class AttachableRegionSpec:
    """A primitive-declared rigid pad/region on which users may add attachment points.

    One physical pad, referenced consistently by three layers:
      - region_geometry_model: MODEL_REGISTRY key -> (params) -> local-coord polygon (ring).
            UI highlight + hit-testing read this. A DEDICATED model, not a geometry layer.
      - connects_to_ports: catalog port ids on the SAME rigid body. Connectivity links a
            region's snap points to these (a region clique, NOT a module clique).
      - rigid_body_ref: identifier the primitive's analysis_model interprets to attach the
            FE node to this body's reference node(s). Primitive-owned, not a free-form name.
    Compliant regions are NEVER declared here (this phase).
    """

    id: str
    display_name: str
    region_geometry_model: str
    rigid_body_ref: str
    connects_to_ports: tuple[str, ...] = ()
    role_hint: PortRole | Literal["generic"] = "generic"
    allowed_attachment_roles: tuple[PortRole, ...] = ("mount", "input", "output")


@dataclass(frozen=True)
class ParameterSpec:
    name: str
    units: str
    default: float
    min: float
    max: float
    validated_band: tuple[float, float]
    seed_ticks: tuple[float, ...] = ()
    label: str = ""


@dataclass(frozen=True)
class ProcessLimits:
    """Per-process manufacturability hints for a module.

    Values are limits the polish plug-in will read; missing keys mean
    "use plug-in default."
    """

    wire_edm: dict[str, float] = field(default_factory=dict)
    fdm: dict[str, float] = field(default_factory=dict)
    spring_steel: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ModuleCatalogEntry:
    """A catalog entry for a validated module."""

    id: str
    display_name: str
    family: str
    validation_tier: ValidationTier
    manufacturing_tier: ManufacturingTier
    caveat_class: CaveatClass
    caveat_message: str
    evidence_summary: str
    schematic_svg_path: str | None
    parameters: tuple[ParameterSpec, ...]
    ports: tuple[PortSpec, ...]
    # Model references (resolved at runtime via MODEL_REGISTRY)
    geometry_model: str    # (params, world_xform) -> polylines: dict[layer, list[ring]]
    analysis_model: str    # (params, world_xform, port_bindings) -> NonlinearModelFragment
    kinematic_model: str   # (input_value, params) -> dict with output, parasitic, etc.
    audit_model: str       # legacy per-family cached-evidence hook
    process_limits: ProcessLimits
    process_compat: tuple[str, ...] = ()
    is_connector: bool = False
    attachable_regions: tuple[AttachableRegionSpec, ...] = ()
    # V1 export gate (per spec §4.5): some modules can validate but not export.
    v1_export_blocked_reason: str | None = None


# ---------------------------------------------------------------------------
# Registries (process-global, populated at import).
# ---------------------------------------------------------------------------

MODULE_REGISTRY: dict[str, ModuleCatalogEntry] = {}
MODEL_REGISTRY: dict[str, Callable[..., Any]] = {}


def register_module(entry: ModuleCatalogEntry) -> None:
    if entry.id in MODULE_REGISTRY:
        raise ValueError(f"module {entry.id!r} already registered")
    MODULE_REGISTRY[entry.id] = entry


def register_model(key: str, fn: Callable[..., Any]) -> None:
    if key in MODEL_REGISTRY:
        raise ValueError(f"model {key!r} already registered")
    MODEL_REGISTRY[key] = fn


def resolve_model(key: str) -> Callable[..., Any]:
    if key not in MODEL_REGISTRY:
        raise KeyError(f"model {key!r} not registered")
    return MODEL_REGISTRY[key]


def list_catalog() -> tuple[ModuleCatalogEntry, ...]:
    """Stable-ordered tuple: production-tier first, then by id."""
    def _key(e: ModuleCatalogEntry) -> tuple[int, int, str]:
        tier_rank = {"refined": 0, "surrogate": 1, "research": 2, "geometric": 3}.get(e.validation_tier, 4)
        mfg_rank = {"clear": 0, "caveated": 1, "blocked": 2}.get(e.manufacturing_tier, 3)
        return (tier_rank, mfg_rank, e.id)
    return tuple(sorted(MODULE_REGISTRY.values(), key=_key))
