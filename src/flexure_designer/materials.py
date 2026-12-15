"""Named material presets for common flexure substrates.

Phase 5 (#18): a small registry of named materials so spec authors can write
``material: { preset: aluminum_6061_t6 }`` instead of typing out every
property. The preset table is the single source of truth for the engineering
defaults; per-spec overrides are still allowed via the YAML loader.

Sources / conventions
---------------------
Stiffness, Poisson ratio, yield, and density are taken from generic mechanical
engineering tables (MMPDS-style); values are typical for the listed temper, not
guaranteed minimums for a specific lot. The fatigue endurance limit is the
fully-reversed (R=-1) stress amplitude at 1e7 cycles. Conventions used here:

  * Steels (ferritic, no clear endurance knee): ``S_e ≈ 0.5 * S_y``. This is
    the textbook Goodman/Shigley approximation for low-stress flexure designs
    and is conservative when ``S_y`` is well below ultimate.
  * Aluminium / titanium / polymers (no true endurance limit): we report the
    1e7-cycle fatigue strength conservatively as ``≈ 0.3 * S_y``. (The more
    common literature value is ``0.3 * S_ut``, but flexures usually run far
    from ultimate; using yield as the basis avoids over-stating life.)

These values are rough engineering defaults — for a real WLI Z-stage build the
user should override with vendor data. The preset system makes that override
ergonomic (override only the differing field; everything else inherited).
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class MaterialPreset:
    """A named bundle of material properties.

    Frozen so callers cannot mutate the registry by accident.
    """

    name: str
    young_modulus_gpa: float
    poisson_ratio: float
    yield_mpa: float
    density_kg_m3: float
    fatigue_endurance_mpa: float  # at 1e7 cycles, R=-1
    notes: str = ""


# Numerical preset table. Keep the keys lowercase + underscored — the lookup
# helper below normalises hyphens, spaces, and case to match this canonical
# form, so user-facing names like "Aluminum-6061-T6" still resolve.
MATERIAL_PRESETS: dict[str, MaterialPreset] = {
    "steel_aisi_1018": MaterialPreset(
        name="steel_aisi_1018",
        young_modulus_gpa=200.0,
        poisson_ratio=0.30,
        yield_mpa=250.0,
        density_kg_m3=7850.0,
        fatigue_endurance_mpa=125.0,  # 0.5 * yield
        notes="low-carbon steel, common stock for water-jet/laser flexures",
    ),
    "steel_4140": MaterialPreset(
        name="steel_4140",
        young_modulus_gpa=205.0,
        poisson_ratio=0.29,
        yield_mpa=655.0,
        density_kg_m3=7850.0,
        fatigue_endurance_mpa=327.0,  # 0.5 * yield
        notes="Cr-Mo, common spring/flexure stock",
    ),
    "aluminum_6061_t6": MaterialPreset(
        name="aluminum_6061_t6",
        young_modulus_gpa=69.0,
        poisson_ratio=0.33,
        yield_mpa=276.0,
        density_kg_m3=2700.0,
        fatigue_endurance_mpa=83.0,  # ~0.3 * yield
        notes="common machined aluminum, weldable",
    ),
    "aluminum_7075_t6": MaterialPreset(
        name="aluminum_7075_t6",
        young_modulus_gpa=71.7,
        poisson_ratio=0.33,
        yield_mpa=503.0,
        density_kg_m3=2810.0,
        fatigue_endurance_mpa=150.0,  # ~0.3 * yield
        notes="high-strength aluminum, poor weldability",
    ),
    "titanium_ti_6al_4v": MaterialPreset(
        name="titanium_ti_6al_4v",
        young_modulus_gpa=114.0,
        poisson_ratio=0.34,
        yield_mpa=880.0,
        density_kg_m3=4430.0,
        fatigue_endurance_mpa=264.0,  # ~0.3 * yield
        notes="biocompatible alpha-beta Ti, expensive but excellent strength/density",
    ),
    "petg": MaterialPreset(
        name="petg",
        young_modulus_gpa=2.0,
        poisson_ratio=0.40,
        yield_mpa=50.0,
        density_kg_m3=1270.0,
        fatigue_endurance_mpa=15.0,  # ~0.3 * yield, FDM is anisotropic — coarse
        notes="FDM-printable, ductile",
    ),
    "pla": MaterialPreset(
        name="pla",
        young_modulus_gpa=3.5,
        poisson_ratio=0.36,
        yield_mpa=60.0,
        density_kg_m3=1240.0,
        fatigue_endurance_mpa=18.0,  # ~0.3 * yield
        notes="FDM-printable, brittle (lower fatigue life than PETG in practice)",
    ),
    "abs": MaterialPreset(
        name="abs",
        young_modulus_gpa=2.3,
        poisson_ratio=0.35,
        yield_mpa=40.0,
        density_kg_m3=1040.0,
        fatigue_endurance_mpa=12.0,  # ~0.3 * yield
        notes="FDM-printable, ductile",
    ),
}


def _normalise_preset_key(name: str) -> str:
    """Canonical form: lowercase, hyphens/spaces -> underscores."""
    return name.strip().lower().replace("-", "_").replace(" ", "_")


def get_material_preset(name: str) -> MaterialPreset:
    """Look up a material preset by name.

    Lookup is case-insensitive and treats hyphens/spaces as underscores, so
    ``"Aluminum-6061-T6"`` resolves to ``aluminum_6061_t6``.
    """
    key = _normalise_preset_key(name)
    if key not in MATERIAL_PRESETS:
        raise ValueError(
            f"Unknown material preset {name!r}. "
            f"Available: {sorted(MATERIAL_PRESETS)}"
        )
    return MATERIAL_PRESETS[key]


def list_material_presets() -> list[str]:
    """Return the canonical preset names, sorted. Useful for UI dropdowns."""
    return sorted(MATERIAL_PRESETS)
