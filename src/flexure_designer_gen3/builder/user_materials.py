"""User-defined materials for Freeform designs and the API (issue #45, stage 1).

A user material travels inside the composition that uses it, under ``user_materials``.
Its id contains a hash of the definition, so:

- one id always means one set of values, whichever project it came from;
- two projects can use the same display name for different values;
- a definition edited by hand no longer matches its id and is refused.

Every given value has a status (measured, published or estimated) and a source. A
property that is not given is unknown, and the results that need it are unavailable.
Nothing falls back to a built-in material's value. Only E is required.

Fatigue data is kept and shown with its conditions. No life or fatigue margin is
calculated from it, because there is no supported life model for an arbitrary material.

The model is isotropic and linear elastic. Orthotropic materials are not covered.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

ID_PREFIX = "user-"
PROPERTIES = ("E_mpa", "nu", "yield_mpa", "strain_limit_percent", "density_kg_m3", "fatigue_mpa")
ISOTROPIC_NOTE = ("The model is isotropic and linear elastic. Grain, ply layup, creep and "
                  "moisture are not modelled.")

_Text = Annotated[str, Field(max_length=500)]


class _Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False,
                              str_strip_whitespace=True)


class UserProperty(_Record):
    """One value with its uncertainty label, source and test or validity conditions."""

    value: float = Field(gt=0, strict=True)
    status: Literal["measured", "published", "estimated"]
    source: _Text = Field(min_length=1)
    conditions: _Text = ""


class UserMaterial(_Record):
    """A user-supplied isotropic material. Build one with :func:`user_material`."""

    name: str = Field(min_length=1, max_length=80)
    stock: _Text = ""  # grade, ply construction, condition: what the values belong to
    thickness_mm: tuple[float, float] | None = None  # sheet thickness the values belong to
    note: _Text = ""
    E_mpa: UserProperty
    nu: UserProperty | None = None
    yield_mpa: UserProperty | None = None
    strain_limit_percent: UserProperty | None = None
    density_kg_m3: UserProperty | None = None
    fatigue_mpa: UserProperty | None = None

    @model_validator(mode="after")
    def _check(self):
        if self.yield_mpa and self.strain_limit_percent:
            raise ValueError("give a yield stress or a strain limit, not both")
        if self.nu and self.nu.value >= 0.5:
            raise ValueError("Poisson's ratio must be below 0.5")
        if self.strain_limit_percent and self.strain_limit_percent.value > 100:
            raise ValueError("the strain limit is in percent and cannot exceed 100")
        if self.fatigue_mpa and not self.fatigue_mpa.conditions:
            raise ValueError(
                "a fatigue value needs its conditions (cycles, stress ratio, specimen)")
        if self.thickness_mm:
            low, high = self.thickness_mm
            if not 0 < low <= high:
                raise ValueError("the thickness range must be positive, smallest first")
        return self

    @property
    def id(self) -> str:
        text = json.dumps(self.model_dump(), sort_keys=True, separators=(",", ":"))
        slug = re.sub(r"[^a-z0-9]+", "-", self.name.lower()).strip("-")[:32].strip("-")
        return f"{ID_PREFIX}{slug or 'material'}-{hashlib.sha256(text.encode()).hexdigest()[:12]}"

    @property
    def strength_mpa(self) -> float | None:
        """The static stress limit: the yield stress, or E times the strain limit."""
        if self.yield_mpa:
            return self.yield_mpa.value
        if self.strain_limit_percent:
            return self.E_mpa.value * self.strain_limit_percent.value / 100
        return None

    @property
    def strength_basis(self) -> str:
        if self.yield_mpa:
            return f"yield stress, {self.yield_mpa.status} ({self.yield_mpa.source})"
        if self.strain_limit_percent:
            p = self.strain_limit_percent
            return (f"E × strain limit = {self.E_mpa.value:g} MPa × {p.value:g} %, "
                    f"{p.status} ({p.source})")
        return "unavailable: no yield stress or strain limit given"

    def unavailable(self) -> list[str]:
        """The results this definition cannot support, one sentence each."""
        out = []
        if self.strength_mpa is None:
            out.append("Strength is unavailable: no yield stress or strain limit was given.")
        if self.nu is None:
            out.append("The 3D out-of-plane check and the plate modal and coupling checks are "
                       "unavailable: no Poisson's ratio was given.")
        if self.density_kg_m3 is None:
            out.append("Natural frequencies are unavailable: no density was given.")
        out.append("Fatigue life and margin are unavailable for a user-supplied material."
                   + (f" For reference only: {self.fatigue_mpa.value:g} MPa, "
                      f"{self.fatigue_mpa.status} ({self.fatigue_mpa.conditions})."
                      if self.fatigue_mpa else ""))
        return out

    def definition(self) -> dict[str, Any]:
        """The JSON definition that a composition stores."""
        return {"id": self.id, **self.model_dump(mode="json", exclude_none=True)}

    def report(self) -> dict[str, Any]:
        """The definition plus what the checks take from it, for results."""
        return {
            "id": self.id, "name": self.name, "user_supplied": True,
            "stock": self.stock, "note": self.note,
            "thickness_mm": list(self.thickness_mm) if self.thickness_mm else None,
            "properties": {
                key: (p.model_dump() if (p := getattr(self, key))
                      else {"value": None, "status": "unknown"})
                for key in PROPERTIES
            },
            "stress_limit_mpa": self.strength_mpa,
            "stress_limit_basis": self.strength_basis,
            "unavailable": self.unavailable(),
            "model_note": ISOTROPIC_NOTE,
        }


# Definitions seen by this process, by id. An id fixes its values, so an entry is never
# replaced by a different one and projects cannot affect each other.
_KNOWN: dict[str, UserMaterial] = {}


def user_material(definition: dict[str, Any] | None = None, /, **fields) -> UserMaterial:
    """Validate and register a user material. Its ``id`` then works as a material name.

    >>> sheet = user_material(
    ...     name="Test sheet",
    ...     E_mpa={"value": 10000, "status": "estimated", "source": "example only"})
    >>> sheet.id.startswith("user-test-sheet-")
    True

    Raises ValueError for an invalid definition, or if a given ``id`` does not match it.
    """
    data = {**(definition or {}), **fields}
    stored_id = data.pop("id", None)
    try:
        material = UserMaterial.model_validate(data)
    except ValidationError as exc:
        raise ValueError("invalid user material: " + "; ".join(
            ": ".join(filter(None, (".".join(map(str, e["loc"])),
                                    e["msg"].removeprefix("Value error, "))))
            for e in exc.errors())) from None
    if stored_id is not None and stored_id != material.id:
        raise ValueError(
            f"user material {stored_id!r} does not match its definition. A changed definition "
            f"needs a new id: {material.id!r}")
    return _KNOWN.setdefault(material.id, material)


def find_user_material(name: Any) -> UserMaterial | None:
    return _KNOWN.get(name) if isinstance(name, str) else None


def is_user_id(name: Any) -> bool:
    return isinstance(name, str) and name.startswith(ID_PREFIX)


def used_ids(modules) -> list[str]:
    """The user-material ids that ``modules`` refer to, sorted."""
    return sorted({name for m in modules
                   if is_user_id(name := (m.parameters or {}).get("material"))})


def used_materials(comp) -> list[UserMaterial]:
    """The known user materials in a composition, sorted by id."""
    return [_KNOWN[i] for i in used_ids(comp.modules) if i in _KNOWN]


def load_definitions(definitions: Any, modules) -> None:
    """Register a stored composition's definitions and check that none is missing."""
    if definitions is None:
        definitions = []
    if not isinstance(definitions, list) or not all(isinstance(d, dict) for d in definitions):
        raise ValueError("user_materials must be a list of material definitions")
    if any("id" not in d for d in definitions):
        raise ValueError("each stored user material needs its id")
    ids = {user_material(d).id for d in definitions}
    missing = [i for i in used_ids(modules) if i not in ids]
    if missing:
        raise ValueError(f"no definition in user_materials for {', '.join(missing)}")


__all__ = [
    "ID_PREFIX", "ISOTROPIC_NOTE", "PROPERTIES", "UserMaterial", "UserProperty",
    "find_user_material", "is_user_id", "load_definitions", "used_ids", "used_materials",
    "user_material",
]
