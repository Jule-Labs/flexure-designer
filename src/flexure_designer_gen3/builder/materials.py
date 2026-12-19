"""The single material registry, density mappings, and material-selection utilities.

This module is the ONE place flexure-compliant modules read Young's modulus,
Poisson's ratio, yield strength, fatigue strength, and density from. Print
materials (PLA, PETG) are supported in addition to traditional subtractive
materials (spring_steel, Al6061T6, Ti6Al4V, PEEK).

Public API:
    Material
        Frozen dataclass: name, E_mpa, nu, yield_mpa, fatigue_50pct_mpa,
        density_kg_m3, is_print, source.

    MATERIALS: dict[str, Material]
        The registry. Every compliant module (see COMPLIANT_MODULE_IDS) reads
        its Young's modulus from here via material_E_mpa, instead of
        hardcoding its own E / material table.

    material_props(name) -> Material
        Looks up a Material by name. Raises ValueError (never KeyError)
        listing the available choices if the name is not registered.

    material_E_mpa(name) -> float
        Convenience accessor for material_props(name).E_mpa.

    COMPLIANT_MODULE_IDS: frozenset[str]
        Module ids of compliant (non-rigid-stub) primitives that read their
        material from this registry: fixed_guided_blade, fixed_fixed_blade,
        lever, notch_hinge, cross_spring_pivot. Rigid-stub modules
        (rigid_island, rigid_link_straight) are intentionally excluded —
        their stiffness is a modelling convention, not a material claim.

    MATERIAL_DENSITY_KG_M3: dict[str, float]
        Mapping from material name to density in kg/m³, derived from
        MATERIALS. Kept for backward compatibility with callers that only
        need density.

    density_for_composition(comp, default=7850.0) -> float
        Returns the density for a composition, based on the most-common material
        parameter among its modules (defaulting to "spring_steel" if absent).
        A mixed-material composition is a screen-level simplification: it is
        priced entirely at the dominant material's density, not per-module.
        Unrecognized material names fail soft to `default` rather than raise.

    with_material(comp, material) -> Composition
        Returns a modified DEEP COPY of comp with every compliant module's
        (module_id in COMPLIANT_MODULE_IDS) "material" parameter set, plus
        any module that already declares a "material" parameter. The input
        composition is never mutated. Raises ValueError if the material name
        is not registered.

User-defined materials (issue #45) live in builder/user_materials.py. Their ids
work as material names here. find_material and material_props return them too.
A property that the user did not give is None, with no fallback value.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import TYPE_CHECKING

from flexure_designer_gen3.builder.user_materials import (
    find_user_material,
    is_user_id,
    used_ids,
)

if TYPE_CHECKING:
    from flexure_designer_gen3.builder.composition import Composition


@dataclass(frozen=True)
class Material:
    name: str
    E_mpa: float
    nu: float
    yield_mpa: float
    fatigue_50pct_mpa: float
    density_kg_m3: float
    is_print: bool
    source: str


@dataclass(frozen=True)
class SuppliedMaterial:
    """A user-supplied material (issue #45) with the registry's field names.

    None means the user gave no value. ``fatigue_50pct_mpa`` is always None: user
    fatigue data is for reference and is not used as an endurance limit.
    """

    name: str
    E_mpa: float
    nu: float | None
    yield_mpa: float | None  # the yield stress, or E × strain limit
    density_kg_m3: float | None
    fatigue_50pct_mpa: None = None
    is_print: bool = False
    source: str = "user-supplied"


# The material registry. fatigue_50pct_mpa values for steels are conservative
# textbook endurance limits (R=-1, polished surface); for non-ferrous metals
# and polymers they are placeholders pending real S-N test data (aluminum and
# most polymers have no true endurance limit). Print materials (PLA, PETG) use
# nominal isotropic 100%-infill coupon values; FDM anisotropy is NOT modeled.
MATERIALS: dict[str, Material] = {
    "spring_steel": Material("spring_steel", 200000.0, 0.30, 1500.0, 750.0, 7850.0, False,
                             "textbook R=-1 polished endurance limit"),
    "Al6061T6": Material("Al6061T6", 69000.0, 0.33, 276.0, 96.0, 2700.0, False,
                         "PLACEHOLDER fatigue 0.35×yield; aluminium has no endurance limit"),
    "Ti6Al4V": Material("Ti6Al4V", 113800.0, 0.34, 880.0, 510.0, 4430.0, False,
                        "PLACEHOLDER fatigue 0.58×yield"),
    "PEEK": Material("PEEK", 3600.0, 0.38, 97.0, 35.0, 1320.0, False, "PLACEHOLDER fatigue ~0.36×yield"),
    "pla": Material("pla", 3500.0, 0.36, 50.0, 15.0, 1240.0, True,
                    "nominal isotropic 100%-infill coupon values; FDM anisotropy NOT modelled"),
    "petg": Material("petg", 2100.0, 0.40, 47.0, 14.0, 1270.0, True,
                     "nominal isotropic 100%-infill coupon values; FDM anisotropy NOT modelled"),
}

# Derived from MATERIALS for backward compatibility with callers that only need density.
MATERIAL_DENSITY_KG_M3: dict[str, float] = {k: m.density_kg_m3 for k, m in MATERIALS.items()}

# Compliant (non-rigid-stub) module ids that read their material from this
# registry. Rigid-stub modules (rigid_island, rigid_link_straight) are
# intentionally excluded — their E is a modelling convention, not a material
# claim; see _E_MPA_RIGID in those modules.
COMPLIANT_MODULE_IDS = frozenset(
    {"fixed_guided_blade", "fixed_fixed_blade", "lever", "notch_hinge", "cross_spring_pivot"})


def find_material(name: str) -> Material | SuppliedMaterial | None:
    """Look up a registry or user-supplied material. None if the name is unknown."""
    if name in MATERIALS:
        return MATERIALS[name]
    user = find_user_material(name)
    if user is None:
        return None
    return SuppliedMaterial(
        name=user.id, E_mpa=user.E_mpa.value, nu=user.nu and user.nu.value,
        yield_mpa=user.strength_mpa,
        density_kg_m3=user.density_kg_m3 and user.density_kg_m3.value)


def material_props(name: str) -> Material | SuppliedMaterial:
    """Look up a material by name. Raises ValueError (never KeyError)."""
    material = find_material(name)
    if material is None:
        if is_user_id(name):
            raise ValueError(f"no definition loaded for user material {name!r}")
        raise ValueError(f"unknown material {name!r}; choose from {sorted(MATERIALS)}")
    return material


def uses_user_material(comp: Composition) -> bool:
    """True if any module refers to a user-supplied material (issue #45)."""
    return bool(used_ids(comp.modules))


def modal_density(comp: Composition, default: float | None = 7850.0) -> float | None:
    """Density for a frequency estimate of ``comp``; None makes the estimate unavailable.

    With a user-supplied material this is the dominant material's density, or None if
    any user-supplied material in the design has no density. Other designs get
    ``default``, or the dominant material's density if ``default`` is None.
    """
    ids = used_ids(comp.modules)
    if not ids:
        return density_for_composition(comp) if default is None else default
    if any(material_props(i).density_kg_m3 is None for i in ids):
        return None
    return material_props(dominant_material(comp)).density_kg_m3


def user_plate_material(comp: Composition):
    """The plane-stress material for a design with a user-supplied material (issue #45).

    None for a design that uses registry materials only; the plate solvers then keep
    their own default. Raises ValueError if Poisson's ratio is missing, or if the
    flexures differ in material or sheet thickness.
    """
    if not uses_user_material(comp):
        return None
    from flexure_designer.analysis import PlaneStressMaterial
    from flexure_designer_gen3.builder.export_3mf import (
        composition_sheet_material,
        composition_sheet_thickness_mm,
    )
    props = material_props(composition_sheet_material(comp))
    from flexure_designer_gen3.builder.plywood import plywood_materials
    if plywood_materials(comp):
        raise ValueError("the plate model is isotropic, and the shear stiffness of plywood does "
                         "not fit it")
    if props.nu is None:
        raise ValueError("no Poisson's ratio was given for the user-supplied material")
    return PlaneStressMaterial(young_modulus_gpa=props.E_mpa / 1000, poisson_ratio=props.nu,
                               thickness=composition_sheet_thickness_mm(comp))


def material_E_mpa(name: str) -> float:
    """Convenience accessor for material_props(name).E_mpa."""
    return material_props(name).E_mpa


def dominant_material(comp: Composition) -> str:
    """Return the most-common material declared among a composition's modules.

    This is a plain majority vote over each module's "material" parameter
    (only modules that declare one are counted). It is a screen-level
    simplification, not a physically exact model: a mixed-material
    composition (e.g. one steel blade + one PLA blade) is NOT modeled as a
    genuine mix — it is treated as if it were built entirely from the single
    most-common material. Ties are broken deterministically by
    lexicographically-smallest material name, so the result is reproducible
    across runs/interpreters rather than depending on set/dict iteration
    order.

    Falls back to "spring_steel" if no module declares a "material"
    parameter. Does not consult MATERIAL_DENSITY_KG_M3 — the returned name
    may not be a registered material (callers that need a density should go
    through density_for_composition, which fails soft to a default density
    for unrecognized names — this fail-soft behavior is by design, since
    density lookups sit in prediction/estimation paths where an approximate
    answer beats a crash).

    Parameters:
        comp : Composition
            The composition to query.

    Returns:
        str
            The most-common material name (ties broken by lexicographically
            smallest name), or "spring_steel" if none declared.
    """
    # Collect material names from modules that declare a "material" parameter.
    materials = []
    for module in comp.modules:
        mat = (module.parameters or {}).get("material")
        if mat is not None:
            materials.append(mat)

    if not materials:
        return "spring_steel"

    # Deterministic majority vote: highest count wins; ties broken by
    # lexicographically smallest name (not set/dict iteration order, which
    # is nondeterministic across interpreter runs for non-hash-seeded types).
    names = sorted(set(materials))
    return min(names, key=lambda name: (-materials.count(name), name))


def density_for_composition(comp: Composition, default: float = 7850.0) -> float:
    """Return the effective material density for a composition.

    Finds the dominant material among the composition's modules (a majority
    vote via dominant_material — see that function's docstring for the
    tie-break rule), then looks up its density in MATERIAL_DENSITY_KG_M3.
    For a mixed-material composition this is a screen-level simplification:
    the whole composition is priced at the single dominant material's
    density, not a per-module weighted average.

    If the dominant material's name is not registered in
    MATERIAL_DENSITY_KG_M3 (e.g. a freeform name written directly into a
    module's parameters), this fails soft and returns `default` rather than
    raising — deliberate, since this function is used in prediction paths
    where an approximate density beats a crash.

    Parameters:
        comp : Composition
            The composition to query.
        default : float, optional
            Fallback density (kg/m³) if the material is not found in the table.
            Default is 7850.0 (spring_steel density).

    Returns:
        float
            The effective density in kg/m³.

    Raises:
        ValueError
            If the dominant material is user-supplied and has no density (issue #45).
    """
    material = dominant_material(comp)
    if is_user_id(material):
        density = material_props(material).density_kg_m3
        if density is None:
            raise ValueError(f"no density was given for user material {material!r}")
        return density
    return MATERIAL_DENSITY_KG_M3.get(material, default)


def with_material(comp: Composition, material: str) -> Composition:
    """Return a modified deep copy of comp with a material applied to its flexure modules.

    Deep-copies comp first, then sets parameters["material"] on the copy's
    modules that:
    - Already have a "material" parameter, OR
    - Have a module_id in COMPLIANT_MODULE_IDS.

    The input composition is never mutated — callers must use the returned
    value (`comp = with_material(comp, "pla")`, not a bare
    `with_material(comp, "pla")` statement).

    Parameters:
        comp : Composition
            The composition to derive the modified copy from. Not mutated.
        material : str
            The material name (e.g., "pla", "petg", "spring_steel").
            Must be a key in MATERIALS or the id of a user material.

    Returns:
        Composition
            A new, deep-copied Composition with the material applied.

    Raises:
        ValueError
            If the material name is not registered in MATERIALS.
    """
    if find_material(material) is None:
        raise ValueError(
            f"Unknown material: {material!r}. "
            f"Available materials: {sorted(MATERIALS.keys())}"
        )

    comp = copy.deepcopy(comp)

    for module in comp.modules:
        # Mutate the parameters dict on the (already-copied) module.
        if module.parameters is None:
            continue

        # Set material if the module already has the parameter, or if it's a compliant module.
        if "material" in module.parameters or module.module_id in COMPLIANT_MODULE_IDS:
            module.parameters["material"] = material

    return comp
