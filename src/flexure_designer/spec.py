"""Pydantic models for the YAML constraint spec.

The same models back the YAML loader today and (deferred to v1.1+) the
HTTP/REST schema and (v1.3+) the web UI form state.
"""

from __future__ import annotations

from enum import Enum
from pathlib import Path
from typing import Annotated, Literal, Union

import yaml
from pydantic import BaseModel, Field, field_validator, model_validator

from .materials import MaterialPreset, get_material_preset


class Project(BaseModel):
    name: str
    description: str = ""


class Material(BaseModel):
    name: str = "custom"
    young_modulus_gpa: float = Field(gt=0)
    poisson_ratio: float = Field(ge=-1.0, le=0.5)
    yield_mpa: float = Field(gt=0)
    # Optional in 1.x: legacy callers fall back to 1000 kg/m^3 (water-ish) for
    # informational mass estimates. Phase 3 #18 requires this be set
    # explicitly when ``Fab.polish_strategy`` requests an additive
    # mass-minimisation polish — the polish reports a no-op otherwise.
    density_kg_m3: float | None = Field(default=None, gt=0)
    # Phase 5 (#18): fully-reversed (R=-1) fatigue endurance limit at 1e7
    # cycles. Optional for back-compat; populated automatically when the
    # spec uses a ``preset:`` shortcut. Will feed the manufacturing-polish
    # high-cycle-fatigue check once the polish stage adopts it.
    fatigue_endurance_mpa: float | None = Field(default=None, gt=0)

    @model_validator(mode="before")
    @classmethod
    def _expand_preset(cls, data: object) -> object:
        """Expand a ``preset: <name>`` shortcut into the explicit fields.

        Per-field overrides on top of the preset win — useful when a user
        wants e.g. ``aluminum_6061_t6`` but with a tighter yield because
        their stock has documented prior straining.
        """
        if not isinstance(data, dict):
            return data
        preset_name = data.get("preset")
        if preset_name is None:
            return data
        preset = get_material_preset(str(preset_name))
        # Build the resolved dict: preset values, then user-provided keys
        # override (except the ``preset`` key itself, which we drop).
        resolved: dict[str, object] = {
            "name": preset.name,
            "young_modulus_gpa": preset.young_modulus_gpa,
            "poisson_ratio": preset.poisson_ratio,
            "yield_mpa": preset.yield_mpa,
            "density_kg_m3": preset.density_kg_m3,
            "fatigue_endurance_mpa": preset.fatigue_endurance_mpa,
        }
        for k, v in data.items():
            if k == "preset":
                continue
            resolved[k] = v
        return resolved

    @field_validator("young_modulus_gpa")
    @classmethod
    def _warn_extreme_modulus(cls, v: float) -> float:
        # rough sanity: most engineering materials between 0.001 and 1000 GPa.
        if v < 0.001 or v > 1000:
            raise ValueError(
                f"young_modulus_gpa={v} is outside expected range 0.001..1000 GPa "
                "— check units (likely MPa or Pa confusion)"
            )
        return v

    @classmethod
    def from_preset(cls, preset_name: str) -> Material:
        """Build a :class:`Material` from a named preset.

        Programmatic counterpart to the ``material: { preset: ... }`` YAML
        shortcut. Useful for tests and scripted spec generation.
        """
        p: MaterialPreset = get_material_preset(preset_name)
        return cls(
            name=p.name,
            young_modulus_gpa=p.young_modulus_gpa,
            poisson_ratio=p.poisson_ratio,
            yield_mpa=p.yield_mpa,
            density_kg_m3=p.density_kg_m3,
            fatigue_endurance_mpa=p.fatigue_endurance_mpa,
        )


Point2 = Annotated[tuple[float, float], Field(min_length=2, max_length=2)]


class Plate(BaseModel):
    outline: list[Point2] = Field(min_length=3)
    thickness: float = Field(gt=0)
    material: Material


class Rectangle(BaseModel):
    shape: Literal["rectangle"]
    xy: Point2  # bottom-left corner
    size: Point2  # (width, height)


class Circle(BaseModel):
    shape: Literal["circle"]
    center: Point2
    radius: float = Field(gt=0)


Region = Annotated[Union[Rectangle, Circle], Field(discriminator="shape")]


class FixedMount(BaseModel):
    shape: Literal["rectangle", "circle"]
    xy: Point2 | None = None
    size: Point2 | None = None
    center: Point2 | None = None
    radius: float | None = None


class MovingPlatform(BaseModel):
    shape: Literal["rectangle", "circle"]
    xy: Point2 | None = None
    size: Point2 | None = None
    center: Point2 | None = None
    radius: float | None = None
    payload_mass_g: float = Field(default=0.0, ge=0)


class ActuatorPad(BaseModel):
    shape: Literal["rectangle", "circle"]
    xy: Point2 | None = None
    size: Point2 | None = None
    center: Point2 | None = None
    radius: float | None = None


class ActuatorAllowedArea(BaseModel):
    shape: Literal["rectangle", "circle"]
    xy: Point2 | None = None
    size: Point2 | None = None
    center: Point2 | None = None
    radius: float | None = None


class EndStopRegion(BaseModel):
    """Declarative end-stop bumper: a U-shaped cut that preserves a rigid
    bumper protrusion limiting platform travel.

    Phase 3 #15. The bumper is plate material that the GA's cut-set may
    not remove; the U-cut wrapping it is emitted automatically when
    ``Fab.use_end_stops`` is true.

    Parameters
    ----------
    anchor_xy:
        Point on (or just inside) the plate edge from which the bumper
        protrudes. Picks which side of the bumper rectangle stays uncut
        (the "neck" facing the anchor).
    bumper_xy:
        Bottom-left corner of the bumper rectangle (preserved material).
    bumper_size:
        ``(width, height)`` of the bumper rectangle.
    gap_mm:
        Optional designed clearance to the moving platform's nearest
        edge. ``None`` means "use ``1.5 × motion.target_stroke``" — this
        default is resolved by ``Fab.resolved_end_stop_gap`` at the call
        site, not stored on the model, so a YAML spec edited later
        picks up the new stroke automatically.
    """

    anchor_xy: Point2
    bumper_xy: Point2
    bumper_size: Point2
    gap_mm: float | None = Field(default=None, gt=0)


class Regions(BaseModel):
    fixed_mount: FixedMount
    moving_platform: MovingPlatform
    actuator_pad: ActuatorPad
    actuator_allowed_area: ActuatorAllowedArea | None = None
    # Phase 3 #15 — declarative mechanical end-stops. Empty by default;
    # opt-in via ``fab.use_end_stops``.
    end_stops: list[EndStopRegion] = Field(default_factory=list)


class FixedHole(BaseModel):
    center: Point2
    radius: float = Field(gt=0)


class Symmetry(BaseModel):
    mirror_axis: Literal["x", "y"]
    at_x: float | None = None
    at_y: float | None = None

    @model_validator(mode="after")
    def _axis_position_required(self) -> Symmetry:
        if self.mirror_axis == "y" and self.at_x is None:
            raise ValueError("symmetry.at_x is required when mirror_axis is 'y'")
        if self.mirror_axis == "x" and self.at_y is None:
            raise ValueError("symmetry.at_y is required when mirror_axis is 'x'")
        return self


PolishStrategy = Literal[
    "additive_mass_min",
    "subtractive_clearance_min",
    "density_polish",
    "density_mechanism",
]


class Fab(BaseModel):
    method: Literal["wire_edm", "fdm_3d_print", "laser_cut", "waterjet"] = "wire_edm"
    min_web_thickness: float = Field(gt=0)
    min_cut_radius: float = Field(gt=0)
    # Phase 3 #18 — optional manufacturing-aware secondary polish stage.
    # ``additive_mass_min``: minimise mass under a compliance-softening cap
    # (3D printing). ``subtractive_clearance_min``: queued, not yet wired.
    # ``None`` (default) skips the polish entirely.
    polish_strategy: PolishStrategy | None = Field(
        default=None,
        description=(
            "Optional post-CMA-ES manufacturing polish. 'additive_mass_min' "
            "minimises printed mass while keeping the BCM compliance within "
            "spec. 'subtractive_clearance_min' is queued for a future task "
            "and currently a no-op. 'density_polish' runs SIMP/OC density "
            "polish with the (legacy) min-compliance objective on the "
            "candidate's bounding-box grid. 'density_mechanism' runs the same "
            "SIMP/OC pipeline with the Sigmund-1997 mutual-strain-energy "
            "compliant-mechanism objective (input force at actuator_pad, "
            "dummy unit load at moving_platform); preferred for flexure "
            "mechanisms where preserving kinematic symmetry / cross-coupling "
            "matters."
        ),
    )
    # Phase 3 #15 — emit U-cut bumpers around each ``regions.end_stops``
    # entry on every candidate (seeders + GA offspring). Off by default
    # so existing presets and tests are unchanged.
    use_end_stops: bool = Field(
        default=False,
        description=(
            "If True and spec.regions.end_stops is non-empty, every realized "
            "candidate gets U-cut bumpers preserving each declared end-stop "
            "region. Mechanical over-travel limit; contact-aware nonlinear "
            "FEA is a separate follow-up."
        ),
    )
    # Width of the U-cut slot legs around each end-stop bumper. Defaults
    # to 2 × min_cut_radius (the wire-EDM kerf floor); explicit values let
    # users widen the gap for laser/waterjet processes with bigger HAZ.
    end_stop_cut_width_mm: float | None = Field(
        default=None,
        gt=0,
        description=(
            "Width of each leg of the U-cut around an end-stop bumper. "
            "None ⇒ 2 × min_cut_radius."
        ),
    )

    @model_validator(mode="after")
    def _min_web_at_least_diameter(self) -> Fab:
        if self.min_web_thickness < 2 * self.min_cut_radius:
            raise ValueError(
                f"min_web_thickness ({self.min_web_thickness}) must be at least "
                f"2 × min_cut_radius ({2 * self.min_cut_radius})"
            )
        return self


class Motion(BaseModel):
    intended_dof: Literal["x", "y", "theta_z"]
    actuator_dof: Literal["x", "y", "theta_z"] | None = None
    target_stroke: float = Field(gt=0)
    max_actuator_force_n: float = Field(gt=0)
    amplification_ratio: float = Field(
        default=1.0,
        gt=0,
        description="Target output_displacement / input_displacement. 1.0 = no amplification (default for v1).",
    )
    cross_coupling_max: float | None = Field(
        default=None,
        ge=0,
        description=(
            "Maximum tolerated cross-coupling ratio at the moving platform "
            "under intended-direction input loading. Defined as "
            "|disp_parasitic| / |disp_intended| where the displacements are "
            "the orthogonal-to-intended and intended components of the same "
            "single-load FEA solve (Q6, cross-coupling metric for amplifier "
            "and compound-parallelogram topologies). When set, the oracle's "
            "`cross_coupling_max` feasibility check will reject candidates "
            "whose ratio exceeds this value. None (default) = check skipped, "
            "preserving back-compat for single-stage parallel-blade specs."
        ),
    )

    @model_validator(mode="after")
    def _default_actuator_dof(self) -> Motion:
        if self.actuator_dof is None:
            self.actuator_dof = self.intended_dof
        return self


class FitnessWeights(BaseModel):
    parasitic_ratio_log: float = 1.0
    stroke_achievement: float = 1.0
    stress_margin: float = 0.5
    amplification: float = 1.0
    rotational_stiffness_log: float = 0.3
    off_axis_penalty: float = Field(default=1.0, ge=0)
    over_travel_penalty: float = Field(
        default=0.5,
        ge=0,
        description="Penalty weight for designs whose realised stroke exceeds target_stroke (over-travel without end stops). Set to 0 to disable.",
    )


class FitnessConfig(BaseModel):
    parasitic_ratio_min: float = Field(default=100.0, gt=0)
    yield_safety_factor: float = Field(default=2.0, gt=0)
    weights: FitnessWeights = Field(default_factory=FitnessWeights)
    # V1 precision-flexure formulation flags (back-compat default = legacy).
    # ``v1_min_force`` answers a different question than ``v1_precision``: given
    # a target stroke, find the most-compliant feasible flexure (i.e. the one
    # that needs the lowest force to reach the target). The feasibility gate
    # becomes ``stroke >= target_stroke under max_actuator_force_n`` instead
    # of a stroke band; cross-coupling and stress caps still bind.
    formulation: Literal["legacy", "v1_precision", "v1_min_force"] = "legacy"
    stroke_constraint_mode: Literal["penalty", "gate"] = "penalty"
    stroke_tolerance_pct: float = Field(default=10.0, gt=0, le=50)
    parasitic_compliance_weight: float = Field(default=1.0, ge=0)


# ---------------------------------------------------------------------------
# Pipeline configuration models (v1.4 Step 2.3)
# ---------------------------------------------------------------------------


class EvaluatorMethod(str, Enum):
    PRBM = "prbm"
    BCM = "bcm"
    FEA = "fea"


class EvaluatorConfig(BaseModel):
    method: EvaluatorMethod
    enabled: bool = True
    score_weight: float = Field(default=1.0, ge=0)
    validation_only: bool = False
    promote_top_n: int | None = Field(default=None, gt=0)
    target_mesh_size: float | None = None
    prefilter_enabled: bool = Field(
        default=True,
        description=(
            "If True, run a topology+PRBM pre-filter before FEA to skip "
            "obviously-broken candidates. Phase 2 #10: now defaults to True "
            "because the per-candidate parser cache amortizes parse_topology "
            "to one call per pipeline pass — the prefilter cost reduces to a "
            "PRBM solve (cheap), so net wins on every workload."
        ),
    )

    @model_validator(mode="after")
    def _check_validation_only_promote_n(self) -> "EvaluatorConfig":
        if self.validation_only and self.promote_top_n is None:
            raise ValueError(
                "validation_only=true requires promote_top_n (how many top "
                "candidates per generation to validate)"
            )
        return self


class ParserFallback(str, Enum):
    PENALTY = "penalty"
    FEA_ONLY = "fea_only"
    HYBRID = "hybrid"


class SeederTemplate(str, Enum):
    PARALLEL_DOUBLE_BLADE = "parallel_double_blade"
    COMPOUND_PARALLEL_BLADE = "compound_parallel_blade"
    BRIDGE_AMPLIFIER_FIXED = "bridge_amplifier_fixed"
    BRIDGE_AMPLIFIER_PARAMETRIC = "bridge_amplifier_parametric"
    RANDOM = "random"
    BLANK = "blank"
    CROSS_PIVOT = "cross_pivot"
    LEVER_ARM = "lever_arm"
    DOUBLE_PARALLELOGRAM = "double_parallelogram"


class SeederConfig(BaseModel):
    template: SeederTemplate
    enabled: bool = True
    count: int = Field(default=10, ge=0)
    v_angle_deg: float | None = None  # bridge_amplifier_* only


class PipelineConfig(BaseModel):
    evaluators: list[EvaluatorConfig] = Field(
        default_factory=lambda: [EvaluatorConfig(method=EvaluatorMethod.FEA)]
    )
    parser_fallback: ParserFallback = ParserFallback.PENALTY
    seeders: list[SeederConfig] | None = None  # None = use optimizer.seeding


# ---------------------------------------------------------------------------
# Optimizer / seeding
# ---------------------------------------------------------------------------


class SeedTemplate(BaseModel):
    # Phase 5 audit-fix: previously this Literal accepted only 3 names, so
    # YAMLs could request the broader 12-template registry only via
    # ``pipeline.seeders``. Broadening to the full ``SeederTemplate`` enum
    # used by ``pipeline.seeders`` is purely additive — every existing YAML
    # already uses one of the three legacy names.
    template: SeederTemplate
    count: int = Field(gt=0)


class OptimizerConfig(BaseModel):
    population: int = Field(default=100, gt=0)
    generations: int = Field(default=50, gt=0)
    exploration_mode: Literal["fast", "standard", "deep"] = Field(
        default="standard",
        description=(
            "Path A v0 (Phase 5 #18): coarse knob that tunes the GA's "
            "exploration budget *and* enables topology-level mutations. "
            "``fast`` caps pop/gens for smoke tests and disables topology "
            "mutations; ``standard`` (default) uses spec values verbatim and "
            "enables topology mutations at low rate; ``deep`` raises pop/gens "
            "to a floor (300 / 100) when the user's explicit values sit below "
            "it, so the GA has enough budget to actually cross topology "
            "family boundaries. Explicit user values that exceed the floor "
            "win — this knob never *shrinks* a deliberately-large budget."
        ),
    )
    seeding: list[SeedTemplate] = Field(default_factory=list)
    mutation_rate: float = Field(default=0.3, ge=0, le=1)
    crossover_rate: float = Field(default=0.6, ge=0, le=1)
    workers: int | Literal["auto"] = "auto"
    polish_with_cmaes: bool | None = Field(
        default=None,
        description=(
            "Run a CMA-ES polish phase on top-K candidates per topology class after "
            "the GA finishes. None = auto (polish iff at least one feasible candidate "
            "was found), True = always polish, False = never polish."
        ),
    )
    cmaes_max_evals: int = Field(
        default=100,
        ge=10,
        le=2000,
        description="Max function evaluations per polish run.",
    )
    # === NSGA-II (Item 6) ===
    multi_objective: bool = Field(
        default=False,
        description="Run NSGA-II Pareto-frontier search instead of scalarised GA.",
    )
    objectives: list[str] = Field(
        default_factory=lambda: ["parasitic_ratio", "stroke_achievement", "stress_margin"],
        description=(
            "Which objective axes to optimise when multi_objective=True. Available: "
            "parasitic_ratio, stroke_achievement, stress_margin, amplification, "
            "rotational_stiffness, off_axis_coupling."
        ),
    )
    # === end NSGA-II ===

    # === Diversity controls (Item 7) ===
    diversity_min_per_species: int = Field(
        default=0,
        ge=0,
        description=(
            "Minimum elite slots reserved per topology family in the next "
            "generation. Species are grouped by candidate.topology.__class__. "
            "0 disables species protection (default — back-compat)."
        ),
    )
    novelty_weight: float = Field(
        default=0.0,
        ge=0,
        description=(
            "Weight on the novelty bonus added to the lex score during "
            "tournament selection. Novelty = mean distance to K=5 nearest "
            "neighbours in log-scaled behaviour space (intended_compliance, "
            "parasitic_ratio, peak_stress_mpa). 0 disables (default)."
        ),
    )
    penalty_continuation: bool = Field(
        default=False,
        description=(
            "If True, ramp the over_travel_penalty weight from 0.3× to 1.0× "
            "linearly across generations (continuation schedule). Lets the GA "
            "find broad regions of good behaviour before strict feasibility "
            "constraints take over."
        ),
    )
    # === end diversity controls ===

    # === Surrogate screening (Item 8) ===
    surrogate_enabled: bool = Field(
        default=False,
        description=(
            "If True, train a Gaussian-process surrogate on FEA observations "
            "during the GA and skip FEA on candidates the surrogate is "
            "highly confident will score badly. Default False (no behaviour "
            "change)."
        ),
    )
    surrogate_warmup_evals: int = Field(
        default=20,
        ge=5,
        description=(
            "Minimum number of real FEA evaluations before the surrogate is "
            "allowed to skip any candidate."
        ),
    )
    surrogate_sigma_threshold: float = Field(
        default=2.0,
        gt=0,
        description=(
            "Number of stdevs of slack added to the surrogate mean before "
            "comparing against the score floor. Higher = more conservative."
        ),
    )
    surrogate_score_floor_ratio: float = Field(
        default=0.5,
        ge=0,
        description=(
            "Skip a candidate only if its predicted upper-confidence-bound "
            "is below current_best × score_floor_ratio."
        ),
    )
    # === end surrogate screening ===

    # === AP-position search inside actuator_allowed_area ===
    search_actuator_position: bool = Field(
        default=True,
        description=(
            "If True (default) AND spec.regions.actuator_allowed_area is set, "
            "the GA explores actuator-pad placements within AA by jittering the "
            "AP centre uniformly inside AA per evaluation. The best AP centre "
            "found across the run is returned in the run-log dict as "
            "``best_actuator_pad_center``. No-op when AA is absent."
        ),
    )
    # === end AP-position search ===


class Spec(BaseModel):
    project: Project
    units: Literal["mm"] = "mm"
    plate: Plate
    regions: Regions
    fixed_holes: list[FixedHole] = Field(default_factory=list)
    symmetry: Symmetry | None = None
    fab: Fab
    motion: Motion
    fitness: FitnessConfig
    optimizer: OptimizerConfig
    pipeline: PipelineConfig | None = None

    @model_validator(mode="after")
    def _validate_geometry(self) -> Spec:
        from shapely.geometry import Point, Polygon, box

        plate = Polygon(self.plate.outline)
        if not plate.is_valid:
            raise ValueError("plate.outline is not a valid simple polygon")

        def region_to_geom(
            r: FixedMount | MovingPlatform | ActuatorPad | ActuatorAllowedArea,
        ):
            if r.shape == "rectangle":
                if r.xy is None or r.size is None:
                    raise ValueError(f"rectangle region missing xy or size: {r}")
                x, y = r.xy
                w, h = r.size
                return box(x, y, x + w, y + h)
            if r.shape == "circle":
                if r.center is None or r.radius is None:
                    raise ValueError(f"circle region missing center or radius: {r}")
                return Point(*r.center).buffer(r.radius)
            raise ValueError(f"unknown region shape: {r.shape}")

        for name, r in [
            ("fixed_mount", self.regions.fixed_mount),
            ("moving_platform", self.regions.moving_platform),
            ("actuator_pad", self.regions.actuator_pad),
        ]:
            g = region_to_geom(r)
            if not plate.contains(g) and not plate.contains(g.buffer(-1e-9)):
                raise ValueError(f"region '{name}' is outside the plate outline")

        if self.regions.actuator_allowed_area is not None:
            allowed_area = region_to_geom(self.regions.actuator_allowed_area)
            if not plate.contains(allowed_area) and not plate.contains(
                allowed_area.buffer(-1e-9)
            ):
                raise ValueError("region 'actuator_allowed_area' is outside the plate outline")

        for hole in self.fixed_holes:
            g = Point(*hole.center).buffer(hole.radius)
            if not plate.contains(g):
                raise ValueError(f"fixed_hole at {hole.center} is outside the plate outline")

        # Region INTERIORS don't overlap (touching boundaries OK)
        regs = {
            "fixed_mount": region_to_geom(self.regions.fixed_mount),
            "moving_platform": region_to_geom(self.regions.moving_platform),
            "actuator_pad": region_to_geom(self.regions.actuator_pad),
        }
        names = list(regs.keys())
        for i in range(len(names)):
            for j in range(i + 1, len(names)):
                a, b = regs[names[i]], regs[names[j]]
                if a.intersection(b).area > 1e-9:
                    raise ValueError(
                        f"regions '{names[i]}' and '{names[j]}' have overlapping interiors"
                    )

        if self.regions.actuator_allowed_area is not None:
            allowed_area = region_to_geom(self.regions.actuator_allowed_area)
            # AA defines where the actuator MAY be placed. By construction it
            # may (and typically does) overlap actuator_pad — that's the whole
            # point. It must NOT overlap fixed_mount or moving_platform (those
            # are kinematic keep-outs the actuator can never enter).
            for name, reg in regs.items():
                if name == "actuator_pad":
                    continue
                if allowed_area.intersection(reg).area > 1e-9:
                    raise ValueError(
                        "region 'actuator_allowed_area' overlaps the interior of "
                        f"region '{name}'"
                    )
            # AA may also coincide with a fixed_hole (the actuator is allowed
            # to drop into the hole if that's how the spec is wired), but for
            # safety we keep the previous prohibition on hole overlap.
            for hole in self.fixed_holes:
                hole_geom = Point(*hole.center).buffer(hole.radius)
                if allowed_area.intersection(hole_geom).area > 1e-9:
                    raise ValueError(
                        "region 'actuator_allowed_area' overlaps a fixed hole at "
                        f"{hole.center}"
                    )
            # NOTE: we deliberately do NOT enforce "AP must be inside AA" here.
            # It's a UI ergonomic (the canvas clamps AP-drag into AA), not a
            # spec invariant. Letting AP sit outside AA is fine on load — the
            # GA may still optimise within AA when that becomes a search axis.

        return self


def load_spec(path: Path | str) -> Spec:
    """Load and validate a YAML spec file."""
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"Spec file not found: {p}")
    with p.open() as f:
        data = yaml.safe_load(f)
    return Spec.model_validate(data)
