"""The single material registry, density mappings, and material-selection utilities.

This module is the ONE place flexure-compliant modules read Young's modulus,
Poisson's ratio, yield strength, fatigue strength, and density from. Print
materials (PLA, PETG) are supported in addition to traditional subtractive
materials (spring_steel, Al6061T6, Ti6Al4V, PEEK).

Public API:
    Material
        Frozen dataclass: name, E_mpa, nu, yield_mpa, fatigue_50pct_mpa,
        density_kg_m3, is_print, source, and (issue #22) grade, condition,
        thickness_mm, per-property provenance and fatigue_reference.
        fatigue_50pct_mpa may be None (life and fatigue margin unavailable).

    FatigueReference
        Fatigue data shown with its conditions but not used in a calculation.

    PropertySource
        Status (measured, published, estimated or unknown), source or
        derivation, and test or applicability conditions of one value.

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
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import TYPE_CHECKING, Literal

from flexure_designer_gen3.builder.user_materials import (
    find_user_material,
    is_user_id,
    used_ids,
)

if TYPE_CHECKING:
    from flexure_designer_gen3.builder.composition import Composition

# How a property value was obtained (issue #22). "unknown" means no value.
Status = Literal["measured", "published", "estimated", "unknown"]
PROPERTY_NAMES = ("E_mpa", "nu", "yield_mpa", "fatigue_50pct_mpa", "density_kg_m3")


@dataclass(frozen=True)
class PropertySource:
    """Where one property value comes from.

    ``source`` names the publication and printed page, or the derivation for an
    estimate. ``conditions`` records test or applicability conditions (cycles,
    loading, specimen, a typical value for an alloy class), so a value is not
    read without them.
    """

    status: Status
    source: str
    conditions: str = ""

    def __post_init__(self):
        if self.status not in ("measured", "published", "estimated", "unknown"):
            raise ValueError(f"unknown property status {self.status!r}")
        if self.status != "unknown" and not self.source.strip():
            raise ValueError("a property value needs a source or derivation")


@dataclass(frozen=True)
class FatigueReference:
    """Fatigue data to show with its conditions, never to calculate a life or margin from.

    For data with no supported life model: a finite-life test result, or an estimate
    whose stress ratio or surface is not stated.
    """

    value_mpa: float
    source: PropertySource

    def __post_init__(self):
        if self.source.status == "unknown" or not self.source.conditions.strip():
            raise ValueError("fatigue reference data needs a known status and its conditions")

    def to_dict(self) -> dict:
        return {"value_mpa": self.value_mpa, "status": self.source.status,
                "source": self.source.source, "conditions": self.source.conditions}


@dataclass(frozen=True)
class Material:
    """One registry entry.

    ``fatigue_50pct_mpa`` is the value the life estimate and the audit margin use as an
    endurance limit near 10⁶ cycles. It is ``None`` when no value supports that reading;
    life and margin are then reported as unavailable. Other fatigue data belongs in
    ``fatigue_reference``, which no calculation reads.
    ``provenance`` maps a property name to its
    ``PropertySource``. Entries added before issue #22 keep their single
    ``source`` note and have no per-property record ("not recorded").
    ``grade``, ``condition`` and ``thickness_mm`` (min, max) identify the stock
    the values belong to.
    """

    name: str
    E_mpa: float
    nu: float
    yield_mpa: float
    fatigue_50pct_mpa: float | None
    density_kg_m3: float
    is_print: bool
    source: str
    grade: str = ""
    condition: str = ""
    thickness_mm: tuple[float, float] | None = None
    provenance: Mapping[str, PropertySource] = field(default_factory=dict)
    fatigue_reference: FatigueReference | None = None
    alpha_per_k: float | None = None

    def __post_init__(self):
        unknown = set(self.provenance) - set(PROPERTY_NAMES)
        if unknown:
            raise ValueError(f"{self.name}: provenance for unknown properties {sorted(unknown)}")
        for prop in PROPERTY_NAMES:
            value, record = getattr(self, prop), self.provenance.get(prop)
            if record is not None and (value is None) != (record.status == "unknown"):
                raise ValueError(f"{self.name}.{prop}: a value needs a known status and "
                                 "a missing value needs status 'unknown'")
        if self.fatigue_50pct_mpa is None and "fatigue_50pct_mpa" not in self.provenance:
            raise ValueError(f"{self.name}: mark a missing fatigue value as 'unknown'")
        object.__setattr__(self, "provenance", MappingProxyType(dict(self.provenance)))

    def property_source(self, prop: str) -> PropertySource | None:
        """The recorded source of ``prop``, or ``None`` when not recorded."""
        if prop not in PROPERTY_NAMES:
            raise ValueError(f"unknown property {prop!r}")
        return self.provenance.get(prop)

    def fatigue_basis(self) -> dict:
        """How the fatigue value may be read, for results: value, status, source, conditions.

        ``value_mpa`` is the value used as an endurance limit. ``status`` is
        ``"unavailable"`` when there is none (``conditions`` then says why) and
        ``"not recorded"`` for older entries without a per-property source.
        ``reference`` is fatigue data that no calculation uses, or ``None``.
        """
        record = self.provenance.get("fatigue_50pct_mpa")
        if self.fatigue_50pct_mpa is None:
            status = "unavailable"
        else:
            status = record.status if record else "not recorded"
        return {"material": self.name, "value_mpa": self.fatigue_50pct_mpa, "status": status,
                "source": record.source if record else self.source,
                "conditions": record.conditions if record else "",
                "reference": self.fatigue_reference.to_dict() if self.fatigue_reference else None}

    def to_dict(self) -> dict:
        """JSON-ready entry with its per-property sources."""
        return {
            "alpha_per_k": self.alpha_per_k,
            "name": self.name, "grade": self.grade, "condition": self.condition,
            "thickness_mm": list(self.thickness_mm) if self.thickness_mm else None,
            "is_print": self.is_print, "note": self.source,
            "properties": {
                prop: {
                    "value": getattr(self, prop),
                    **({"status": r.status, "source": r.source, "conditions": r.conditions}
                       if (r := self.provenance.get(prop)) else {"status": "not recorded"}),
                }
                for prop in PROPERTY_NAMES
            },
            "fatigue_reference": (self.fatigue_reference.to_dict()
                                  if self.fatigue_reference else None),
        }


_ATI_304 = "ATI 302/304/304L/305 Technical Data Sheet, version 1, 2014"
_DIETER = "G. E. Dieter, Mechanical Metallurgy, McGraw-Hill, 1961, Table 2-1, p. 38"
_EPRI_CS = "EPRI, Carbon Steel Handbook, report 1014670, 2007, Table 5-1, p. 5-2"
_FDE_1008 = ("SAE FD+E fatigue data archive, SAE 1008 hot-rolled sheet, data of T. Parker, "
             "SAE technical paper 790463, 1979")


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


_PRINT_FATIGUE = PropertySource(
    "estimated", "Registry placeholder (about 30% of nominal yield), no cited S-N data.",
    "Print orientation unspecified. For screening only, not a cycle-life rating.",
)


def _print_sources(grade: str, path: str, modulus: tuple[float, float],
                   strength: tuple[float, float]) -> dict[str, PropertySource]:
    """Keep the generic inputs separate from grade-specific comparison data."""
    source = (
        "Generic isotropic estimate with no recorded test orientation. "
        f"For comparison only, Polymaker PolyLite {grade} (ISO 527, GB/T 1040) "
        "https://wiki.polymaker.com/polymaker-products/more-about-our-products/"
        f"documents/technical-data-sheets/{path}"
    )
    return {
        "E_mpa": PropertySource(
            "estimated", source,
            f"Young’s modulus was {modulus[0]} MPa in X-Y and {modulus[1]} MPa in Z.",
        ),
        "yield_mpa": PropertySource(
            "estimated", source,
            f"Tensile strength was {strength[0]} MPa in X-Y and {strength[1]} MPa in Z. "
            "These measurements do not establish yield strength.",
        ),
        "fatigue_50pct_mpa": _PRINT_FATIGUE,
    }


# Screening anchors. The cycle count and endurance plateau are model assumptions.
MATERIALS: dict[str, Material] = {
    "spring_steel": Material("spring_steel", 200000.0, 0.30, 1500.0, 600.0, 7850.0, False,
                             "Estimated reversed-bending strength", alpha_per_k=12e-6,
                             provenance={"fatigue_50pct_mpa": PropertySource(
                                 "estimated",
                                 "Approximate 1095 chart reading in docs/materials.md [13,14]",
                                 "1 mm strip, reversed bending. Cycle count unspecified. "
                                 "No published value at 2.5–3.5 mm.")}),
    "Al6061T6": Material("Al6061T6", 69000.0, 0.33, 276.0, 96.0, 2700.0, False,
                         "PLACEHOLDER fatigue 0.35×yield; aluminium has no endurance limit",
                         alpha_per_k=23.6e-6,
        provenance={"fatigue_50pct_mpa": PropertySource(
            "estimated", "PLACEHOLDER fatigue 0.35×yield; aluminium has no endurance limit",
            "No true endurance limit. 97 MPa at 5 × 10⁸ cycles in docs/materials.md [9].")}),
    "Ti6Al4V": Material("Ti6Al4V", 113800.0, 0.34, 880.0, 510.0, 4430.0, False,
                        "PLACEHOLDER fatigue 0.58×yield",
        provenance={"fatigue_50pct_mpa": PropertySource(
            "estimated", "PLACEHOLDER fatigue 0.58×yield",
            "No cited S-N data or surface condition.")}),
    "PEEK": Material("PEEK", 3600.0, 0.38, 97.0, 35.0, 1320.0, False,
                     "PLACEHOLDER fatigue ~0.36×yield",
        provenance={"fatigue_50pct_mpa": PropertySource(
            "estimated", "PLACEHOLDER fatigue ~0.36×yield",
            "No cited S-N data or specimen condition.")}),
    "pla": Material("pla", 3500.0, 0.36, 50.0, 15.0, 1240.0, True,
                    "nominal isotropic 100%-infill coupon values; FDM anisotropy NOT modelled",
                    provenance=_print_sources("PLA", "pla/polylite-tm-pla",
                                              (3426.9, 3064.9), (52.3, 40.5))),
    "petg": Material("petg", 2100.0, 0.40, 47.0, 14.0, 1270.0, True,
                     "nominal isotropic 100%-infill coupon values; FDM anisotropy NOT modelled",
                     alpha_per_k=65e-6,
                     provenance=_print_sources("PETG", "petg-pet/polylite-tm-petg",
                                               (2116.8, 1898.7), (50.8, 42.8))),
    # Issue #22. Every property records its status, source and conditions.
    "ss304_annealed": Material(
        "ss304_annealed", 200000.0, 0.28, 205.0, None, 7900.0, False,
        "Annealed 304 stainless plate, sheet and strip to ASTM A240. Data sheet values are "
        "typical or minimums, not design allowables. Cut edges are not covered.",
        grade="AISI 304 (ASTM A240)", condition="annealed",
        provenance={
            "E_mpa": PropertySource("published", f"{_ATI_304}, p. 3",
                                    "modulus of elasticity in tension"),
            "nu": PropertySource("published", _DIETER,
                                 "typical room-temperature value for 18-8 stainless steel as "
                                 "a class, not for this grade"),
            "yield_mpa": PropertySource("published", f"{_ATI_304}, p. 4",
                                        "0.2 % offset minimum for annealed plate, sheet and "
                                        "strip required by ASTM A240"),
            "fatigue_50pct_mpa": PropertySource(
                "unknown", "", "no supported endurance value: the only figure is an estimate "
                "with no stated stress ratio or surface"),
            "density_kg_m3": PropertySource("published", f"{_ATI_304}, p. 3"),
        },
        fatigue_reference=FatigueReference(180.0, PropertySource(
            "estimated", f"0.35 × 515 MPa = 180.25 MPa, rounded down: the data sheet's rule of "
            f"about 35 % of tensile strength ({_ATI_304}, p. 7) applied to the A240 minimum "
            "tensile strength (p. 4)",
            "10⁷ cycles in air per the data sheet; stress ratio and surface not stated"))),
    "sae1008_hr": Material(
        "sae1008_hr", 207000.0, 0.29, 250.0, None, 7850.0, False,
        "SAE 1008 hot-rolled sheet, two coils, 1.7-4.6 mm, tested by T. Parker (SAE 790463). "
        "Test data, not a specification minimum.",
        grade="SAE 1008", condition="hot rolled", thickness_mm=(1.7, 4.6),
        provenance={
            "E_mpa": PropertySource("estimated", f"{_FDE_1008}: E assumed in the paper",
                                    "not measured"),
            "nu": PropertySource("published", _EPRI_CS,
                                 "typical value for carbon steel as a class, not for this grade"),
            "yield_mpa": PropertySource("measured", _FDE_1008,
                                        "average of the tested sheet, 1.7-4.6 mm"),
            "fatigue_50pct_mpa": PropertySource(
                "unknown", "", "no supported endurance value: the longest test lasted "
                "8.2 × 10⁵ cycles"),
            "density_kg_m3": PropertySource("published", _EPRI_CS,
                                            "typical value for carbon steel as a class"),
        },
        # The archive lists reversals (2Nf); cycles are reversals / 2. 24 of its 67 tests
        # lasted at least 2 × 10⁵ cycles. The 146 MPa test lasted 1.8 × 10⁵ and is not one.
        fatigue_reference=FatigueReference(112.0, PropertySource(
            "measured", _FDE_1008,
            "lowest stress amplitude among the 24 tests that lasted at least 2 × 10⁵ cycles "
            "(112-144 MPa, longest 8.2 × 10⁵ cycles); fully reversed strain control, zero "
            "mean stress, sheet specimens. Not an endurance limit and not a 10⁶-cycle value"))),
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


def flexure_materials(comp: Composition) -> dict[str, list[str]]:
    """The material of every participating flexure, as ``{material: [instance_id, ...]}``.

    A module takes part if its module_id is in COMPLIANT_MODULE_IDS or it declares a
    "material" parameter; a compliant module without one is spring steel. The audit's
    stress and fatigue ceilings and the life estimate all read this set.
    """
    out: dict[str, list[str]] = {}
    for m in comp.modules:
        params = m.parameters or {}
        if m.module_id in COMPLIANT_MODULE_IDS or "material" in params:
            out.setdefault(params.get("material", "spring_steel"), []).append(m.instance_id)
    return out


def print_warnings(comp: Composition) -> list[str]:
    """Stroke limits alone do not tell us whether a flexure stays deflected."""

    printed = [name for name in sorted(flexure_materials(comp))
               if name in MATERIALS and MATERIALS[name].is_print]
    if not printed:
        return []
    message = (
        f"{', '.join(name.upper() for name in printed)}: The model ignores print orientation. "
        "Under constant load, creep can increase deflection. At fixed deflection, "
        "stress relaxation can reduce holding force."
    )
    if any(MATERIALS[n].property_source("fatigue_50pct_mpa") == _PRINT_FATIGUE for n in printed):
        message += " The fatigue values are placeholders and cannot establish cycle life."
    return [message]


def fatigue_unavailable(comp: Composition) -> list[dict]:
    """The flexures whose material has no supported endurance value, one row per material.

    Second review on #68: one such flexure makes the automatic life and the fatigue
    margin unavailable for the whole design, whichever material is dominant. Covers
    registry entries with ``fatigue_50pct_mpa`` None (issue #22) and every user-supplied
    material (issue #45), whose fatigue data is for reference only. Each row gives
    ``material``, ``instance_ids`` and ``user_supplied``, and the reference data:
    ``fatigue_basis`` for a registry entry, ``name`` and ``fatigue_reference`` for a user
    material. A name that is neither registered nor user-supplied is skipped, as in the
    audit. Sorted by material name.
    """
    rows = []
    for name, ids in sorted(flexure_materials(comp).items()):
        if name in MATERIALS:
            if MATERIALS[name].fatigue_50pct_mpa is not None:
                continue
            rows.append({"material": name, "instance_ids": ids, "user_supplied": False,
                         "fatigue_basis": MATERIALS[name].fatigue_basis()})
        elif is_user_id(name):
            user = find_user_material(name)
            rows.append({
                "material": name, "instance_ids": ids, "user_supplied": True,
                "name": user.name if user else None,
                "fatigue_reference": (user.fatigue_mpa.model_dump()
                                      if user and user.fatigue_mpa else None)})
    return rows


def describe_fatigue_unavailable(rows: list[dict]) -> str:
    """One phrase naming each blocking material and its flexures, for notes."""
    return "; ".join(
        ("user-supplied material " if r["user_supplied"] else "")
        + f"{r['material']} ({', '.join(r['instance_ids'])})" for r in rows)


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
