"""Legacy preset names and units for YAML specs.

Shared materials inherit the builder's screening estimates, including the fatigue
anchor at 10⁶ cycles. Legacy-only presets retain their original approximate values.
"""

from __future__ import annotations

from dataclasses import dataclass

from flexure_designer_gen3.builder.materials import MATERIALS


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
    fatigue_endurance_mpa: float
    notes: str = ""


def _shared(name: str, key: str) -> MaterialPreset:
    mat = MATERIALS[key]
    if mat.fatigue_50pct_mpa is None:
        raise ValueError(f"{key} lacks a fatigue anchor for legacy presets")
    return MaterialPreset(name, mat.E_mpa / 1000, mat.nu, mat.yield_mpa,
                          mat.density_kg_m3, mat.fatigue_50pct_mpa, mat.source)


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
    "aluminum_6061_t6": _shared("aluminum_6061_t6", "Al6061T6"),
    "aluminum_7075_t6": MaterialPreset(
        name="aluminum_7075_t6",
        young_modulus_gpa=71.7,
        poisson_ratio=0.33,
        yield_mpa=503.0,
        density_kg_m3=2810.0,
        fatigue_endurance_mpa=150.0,  # ~0.3 * yield
        notes="high-strength aluminum, poor weldability",
    ),
    "titanium_ti_6al_4v": _shared("titanium_ti_6al_4v", "Ti6Al4V"),
    "petg": _shared("petg", "petg"),
    "pla": _shared("pla", "pla"),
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
