"""Fixed-interface sizing and verification for the requirements-driven Studio.

Only the dimensions in Size may vary during a search. The in-plane plate
check and the stroke-matched beam check have different domains of validity.
Both must agree with the requested limits before a design can pass.
"""

from __future__ import annotations

import math
from dataclasses import replace
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from flexure_designer_gen3.builder.audit import audit_composition
from flexure_designer_gen3.builder.composition import MountingHole, composition_to_dict
from flexure_designer_gen3.builder.design_bench import Requirements
from flexure_designer_gen3.builder.design_bench.evaluate import evaluate
from flexure_designer_gen3.builder.fabrication import (
    _PROCESS_FLOOR_MM,
    frame_fallback_provenance,
    minimum_web_between_loops,
    refine_slot_plate,
)
from flexure_designer_gen3.builder.fe_preview import fe_preview
from flexure_designer_gen3.builder.fixed_layout import make_layout
from flexure_designer_gen3.builder.lowering import compliant_body_model
from flexure_designer_gen3.builder.materials import MATERIALS
from flexure_designer_gen3.builder.point_layout import (
    COUPLER_WIDTHS_MM,
    Layout,
    Points,
    default_coupler_mm,
    resolve_points,
)
from flexure_designer_gen3.builder.stiffness_map import stiffness_map
from flexure_designer_gen3.design_agent.bounded import bounded_evaluate

PROCESS_NAMES = {"wire_edm": "Wire EDM", "laser": "Laser cutting", "fdm": "FDM"}


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


class Hole(Record):
    x: float = Field(ge=0, le=500, strict=True)
    y: float = Field(ge=0, le=500, strict=True)
    diameter: float = Field(ge=0.35, le=100, strict=True)


class Targets(Record):
    material_id: Literal[
        "spring_steel", "Al6061T6", "ss304_annealed", "sae1008_hr", "pla", "petg"
    ] = "spring_steel"
    process: Literal["wire_edm", "laser", "fdm"] = "wire_edm"
    stock_depth_mm: float | None = Field(default=None, ge=1, le=15, strict=True)
    # A reducer's coupler width. None lets the search choose it (issue #6).
    coupler_mm: float | None = Field(default=None, ge=0.2, le=2, strict=True)
    axis: Literal["x", "y"]
    width: float = Field(ge=25, le=500, strict=True)
    height: float = Field(ge=25, le=500, strict=True)
    stroke: float = Field(ge=0.01, le=3, strict=True)
    ratio: float = Field(ge=1, le=200, strict=True)
    tolerance: float = Field(ge=0.001, lt=100, strict=True)
    max_force: float = Field(gt=0, le=1e6, strict=True)
    min_cross: float = Field(gt=0, le=1e8, strict=True)
    min_z: float = Field(gt=0, le=1e8, strict=True)
    max_drift: float = Field(gt=0, le=100, strict=True)
    max_stress: float = Field(ge=1, strict=True)
    min_cross_n_mm: float | None = Field(default=None, gt=0, le=1e9, strict=True)
    min_z_n_mm: float | None = Field(default=None, gt=0, le=1e9, strict=True)
    max_travel_n_mm: float | None = Field(default=None, gt=0, le=1e9, strict=True)
    max_rotation_deg: float | None = Field(default=None, ge=1e-8, le=180, strict=True)
    holes: tuple[Hole, ...] = Field(default=(), max_length=32)

    @model_validator(mode="after")
    def check_stress(self):
        ceiling = MATERIALS[self.material_id].yield_mpa
        if self.max_stress > ceiling:
            raise ValueError(
                f"Review the stress limit for {self.material_id} (at most {ceiling:g} MPa)."
            )
        return self


class SupportRequest(Targets):
    kind: Literal["auto"]
    points: Points


class Brief(Targets):
    kind: Literal["guide", "reducer", "auto"]
    points: Points | None = None
    x: float | None = Field(default=None, ge=0, le=500, strict=True)
    y: float | None = Field(default=None, ge=0, le=500, strict=True)
    span: float | None = Field(default=None, gt=8, le=350, strict=True)
    reach: float | None = Field(default=None, ge=3, le=250, strict=True)
    length: float | None = Field(default=None, ge=4, le=250, strict=True)

    @model_validator(mode="after")
    def check_layout(self):
        sizes = (self.x, self.y, self.span, self.reach, self.length)
        if self.kind == "auto":
            if self.points is None or any(v is not None for v in sizes):
                raise ValueError("Provide four interface points instead of layout dimensions.")
            self.resolve()
        elif self.points is not None or any(v is None for v in sizes):
            raise ValueError("Supply the reference, span, reach and length or use point mode.")
        elif self.x >= self.width or self.y >= self.height:
            raise ValueError("Place the mounting reference inside the plate.")
        if (self.family == "guide") != (self.ratio == 1):
            raise ValueError("A guide needs a 1:1 ratio and a reducer needs a ratio above 1.")
        if self.family == "guide" and self.coupler_mm is not None:
            raise ValueError("A guide has no coupler. Clear the coupler width.")
        if self.family == "reducer" and self.ratio * (1 - self.tolerance / 100) <= 1:
            raise ValueError("Tighten the tolerance so the entire reduction range stays above 1:1.")
        return self

    def resolve(self) -> Layout | None:
        if self.points is None:
            return None
        return resolve_points(
            self.points, axis=self.axis, ratio=self.ratio, width=self.width, height=self.height
        )

    @property
    def family(self):
        if self.kind == "auto":
            return "guide" if self.ratio == 1 else "reducer"
        return self.kind

    @property
    def transverse(self):
        return "x" if self.axis == "y" else "y"

    def requirements(self) -> Requirements:
        delta = self.ratio * self.tolerance / 100
        return Requirements(
            spec_id="studio",
            tier="T1",
            goal_text="Fixed mounting points",
            kinematic_class=self.family,
            axis=self.axis,
            process=self.process,
            material_id=self.material_id,
            stroke_mm=self.stroke,
            ratio_in_over_out=self.ratio,
            ratio_band_in_over_out=(self.ratio - delta, self.ratio + delta),
            parasitic_max=self.max_drift / 100,
            parasitic_rotation_max_rad=(
                math.radians(self.max_rotation_deg) if self.max_rotation_deg is not None else None
            ),
            stiffness_floors={self.transverse: self.min_cross},
            envelope_wh_mm=(self.width, self.height),
            stress_fraction_max=self.max_stress / MATERIALS[self.material_id].yield_mpa,
        )


class Size(Record):
    thickness: float = Field(ge=0.35, le=2, strict=True)
    depth: float = Field(ge=1, le=15, strict=True)
    arm: float | None = Field(default=None, ge=3, le=150, strict=True)
    # Reducers only. None restores the earlier fixed rule (default_coupler_mm).
    coupler: float | None = Field(default=None, ge=0.2, le=2, strict=True)


def coupler_choices(s: Targets) -> tuple[float, ...]:
    """Coupler widths a reducer search tries: the locked width, or every
    sampled width at or above the process minimum."""
    if s.coupler_mm is not None:
        return (s.coupler_mm,)
    floor = _PROCESS_FLOOR_MM[s.process]
    return tuple(w for w in COUPLER_WIDTHS_MM if w >= floor - 1e-9)


def coupler_check(width: float, process: str) -> dict:
    """The coupler width against the process minimum web (issue #6)."""
    return _check(
        "coupler", "Coupler width", width, ">=", _PROCESS_FLOOR_MM[process], "mm",
        PROCESS_NAMES[process],
    )


class Selection(Size):
    spec: Brief

    @model_validator(mode="after")
    def check_arm(self):
        if self.spec.stock_depth_mm is not None and self.depth != self.spec.stock_depth_mm:
            raise ValueError("Selected depth differs from the specified sheet thickness.")
        if (self.spec.family == "reducer") != (self.arm is not None):
            raise ValueError("Only reducers require a first output arm.")
        if self.spec.family == "guide" and self.coupler is not None:
            raise ValueError("A guide has no coupler.")
        if (
            self.spec.coupler_mm is not None
            and self.coupler is not None
            and self.coupler != self.spec.coupler_mm
        ):
            raise ValueError("Selected coupler width differs from the locked coupler width.")
        return self

    @property
    def coupler_width(self) -> float | None:
        """The reducer's coupler width in mm: selected, locked, or the earlier rule."""
        if self.spec.family != "reducer":
            return None
        if self.coupler is not None:
            return self.coupler
        if self.spec.coupler_mm is not None:
            return self.spec.coupler_mm
        if self.spec.process == "fdm":
            return max(self.thickness, _PROCESS_FLOOR_MM["fdm"])
        return default_coupler_mm(self.thickness, self.spec.process == "laser")

    def build(self):
        s = self.spec
        layout = s.resolve()
        if layout is not None:
            c = layout.build(
                thickness=self.thickness,
                depth=self.depth,
                stroke=s.stroke,
                arm=self.arm,
                laser=s.process == "laser",
                material_id=s.material_id,
                coupler_t=self.coupler_width,
            )
        else:
            c = make_layout(
                kind=s.kind,
                axis=s.axis,
                width=s.width,
                height=s.height,
                x=s.x,
                y=s.y,
                span=s.span,
                reach=s.reach,
                length=s.length,
                stroke=s.stroke,
                thickness=self.thickness,
                depth=self.depth,
                arm=self.arm or 8.0,
                laser=s.process == "laser",
                material_id=s.material_id,
                coupler_t=self.coupler_width,
            )
        return replace(
            c,
            mounting_holes=tuple(
                MountingHole(f"hole_{i + 1}", h.x, h.y, h.diameter) for i, h in enumerate(s.holes)
            ),
        )


def fatigue_note(material_id: str) -> str | None:
    """A result note when the material has no supported endurance value (issue #22), with
    any reference data and its conditions. None for entries that have a value. Point
    design does not check fatigue."""
    basis = MATERIALS[material_id].fatigue_basis()
    if basis["status"] != "unavailable":
        return None
    note = "Fatigue life is unavailable: this material has no supported endurance value."
    reference = basis["reference"]
    if reference is None:
        return note
    if reference["status"] == "estimated":
        return (f"{note} For reference only: {reference['value_mpa']:g} MPa, an estimate "
                f"({reference['source']}; {reference['conditions']}).")
    return (f"{note} For reference only: {reference['value_mpa']:g} MPa, {reference['status']} "
            f"({reference['conditions']}).")


def _finite(value):
    return float(value) if value is not None and math.isfinite(value) else None


def _check(key, label, value, op, limit, unit, source, tolerance=None):
    value = _finite(value)
    ok = None
    if value is not None:
        if op == "±":
            ok = abs(value - limit) <= limit * tolerance / 100
        elif op == ">=":
            ok = value >= limit
        else:
            ok = value <= limit
    return {
        "key": key,
        "label": label,
        "value": value,
        "op": op,
        "limit": limit,
        "unit": unit,
        "ok": ok,
        "source": source,
    }


def _checks(s, k, ratio, force, stress, drift, *, rotation=None, full=False):
    # k values are free-input output stiffness. Rotation is reported separately.
    def multiple(key):
        return k[key] / k[s.axis] if k.get(key) and k.get(s.axis) else None

    checks = [
        _check(
            "ratio",
            "Input / output",
            ratio,
            "±",
            s.ratio,
            ":1",
            "Plate (linear)" if full else "Beam at stroke",
            s.tolerance,
        ),
        _check(
            "force",
            "Input force",
            force,
            "<=",
            s.max_force,
            "N",
            "Beam + plate estimate" if full else "Beam at stroke",
        ),
        _check(
            "cross",
            f"{s.transverse.upper()} / {s.axis.upper()} stiffness",
            multiple(s.transverse),
            ">=",
            s.min_cross,
            "×",
            "Linear beam",
        ),
        _check(
            "z",
            f"Z / {s.axis.upper()} stiffness",
            multiple("z"),
            ">=",
            s.min_z,
            "×",
            "3D beam estimate",
        ),
        _check(
            "drift",
            "Lateral drift",
            drift,
            "<=",
            s.max_drift,
            "%",
            "Beam + plate" if full else "Beam at stroke",
        ),
        _check(
            "stress",
            "Peak stress",
            stress,
            "<=",
            s.max_stress,
            "MPa",
            "Corrected beam" if full else "Beam at stroke",
        ),
    ]

    for key, axis, op, limit in (
        ("k_cross", s.transverse, ">=", s.min_cross_n_mm),
        ("k_z", "z", ">=", s.min_z_n_mm),
        ("k_travel", s.axis, "<=", s.max_travel_n_mm),
    ):
        if limit is not None:
            checks.append(
                _check(
                    key,
                    f"Output K{axis}",
                    k.get(axis),
                    op,
                    limit,
                    "N/mm",
                    "3D beam estimate" if axis == "z" else "Linear beam",
                )
            )
    if s.max_rotation_deg is not None:
        degrees = abs(math.degrees(rotation)) if rotation is not None else None
        checks.append(
            _check(
                "rotation",
                "Output rotation",
                degrees,
                "<=",
                s.max_rotation_deg,
                "°",
                "Beam at stroke",
            )
        )
    return checks


def _rank(checks):
    errors = []
    for c in checks:
        if c["value"] is None:
            return (math.inf, math.inf, math.inf)
        if not c["ok"]:
            errors.append(abs(c["value"] / c["limit"] - 1) if c["limit"] else 1.0)
    # Prefer the nearest feasible transfer, then the smaller drive load.
    ratio, force = checks[:2]
    return (
        len(errors),
        sum(errors),
        abs(ratio["value"] / ratio["limit"] - 1) + 0.02 * force["value"] / force["limit"],
    )


def _path(poly):
    def ring(r):
        return "M" + "L".join(f"{x:.6f},{y:.6f}" for x, y in r.coords) + "Z"

    return "".join(ring(r) for r in [poly.exterior, *poly.interiors])


def _motion(c, stroke):
    result = {}
    for key, amount in (("rest", 0.0), ("end", stroke)):
        preview = fe_preview(c, amount)
        if preview["preview_model"] != "linear_fe":
            return None
        result[key] = []
        for module in preview["per_module"]:
            material = module.get("material_preview")
            if material:
                result[key].extend(material["deformed_outline"])
                result[key].extend(material["deformed_holes"])
            else:
                result[key].extend(module["deformed_outline_world"])
    return result


def _status(checks, verified):
    if any(row["ok"] is None for row in checks):
        return "incomplete"
    if not all(row["ok"] for row in checks):
        return "fails"
    return "pass" if verified else "candidate"


def _web_below_floor(web, process):
    return web is not None and web < _PROCESS_FLOOR_MM[process] - 1e-8


def _measure(selection):
    candidate, plate, removal = _measure_composition(selection, selection.build())
    if removal:
        candidate["notes"].append(removal)
    return candidate, plate


def _removal_note(report, gate):
    count = report.get("components_dropped", 0)
    if not count:
        return None
    if (
        gate
        and gate.get("geometry_passed")
        and "dropped_piece" in gate.get("checks_run", ())
        and not any(f["check_id"] == "dropped_piece" for f in gate.get("failures", ()))
        and len(report.get("dropped_polys", ())) == count
        and report.get("dropped_mechanism_area_mm2") == 0
    ):
        noun = "interior slug" if count == 1 else "interior slugs"
        return f"The model removed {count} {noun} without cutting into the moving mechanism."
    return "The model removed disconnected material. Review the cut outline and geometry checks."


def _measure_composition(selection, c):
    s = selection.spec
    plate, report = refine_slot_plate(c, process=s.process)
    if plate.geom_type != "Polygon" or not plate.is_valid or plate.is_empty:
        raise ValueError("Layout did not produce a connected plate.")
    if any(abs(a - b) > 1e-6 for a, b in zip(plate.bounds, (0, 0, s.width, s.height), strict=True)):
        raise ValueError(
            "The mechanism needs more room for its frame. Move the mounts or enlarge the plate."
        )
    a = audit_composition(c, match_stroke=True, process=s.process)
    if a.badge in {"unchecked", "placement-only", "failed"}:
        raise ValueError("; ".join(a.composition_issues[:2]) or "Layout could not be connected.")
    k = {key: _finite(v) for key, v in stiffness_map(c).k.items()}
    at_stroke = a.coupled_input_stroke_ok and a.coupled_converged
    out = a.coupled_output_displacement_mm if at_stroke else None
    axial = int(s.axis == "y")
    travel = out[axial] if out else None
    drift = 100 * abs(out[1 - axial] / travel) if travel else None
    checks = _checks(
        s,
        k,
        a.coupled_signed_ratio if at_stroke else None,
        a.coupled_actuation_force_n if at_stroke else None,
        a.max_sum_stress_mpa if at_stroke else None,
        drift,
        rotation=out[2] if out else None,
    )
    notes = []
    if not at_stroke:
        notes.append(a.coupled_failure_reason or "Input stroke could not be reached.")
    if k["z"] and k[s.axis] and k["z"] < k[s.axis]:
        notes.append("The beam model predicts a softer output in Z than along travel.")
    if MATERIALS[s.material_id].is_print:
        notes.append(
            "Nominal isotropic 100% infill. Print orientation, creep, stress relaxation "
            "and fatigue life are outside this model."
        )
    if MATERIALS[s.material_id].is_print != (s.process == "fdm"):
        notes.append("Check stock and process compatibility before fabrication.")
    note = fatigue_note(s.material_id)
    if note:
        notes.append(note)
    process = PROCESS_NAMES[s.process]
    floor = _PROCESS_FLOOR_MM[s.process]
    # The stock left between distinct cut loops can be narrower than a nominal
    # blade at its root. Include the frame and mounting holes in this check.
    web = minimum_web_between_loops(plate)
    if _web_below_floor(web, s.process):
        notes.append(f"Web between cuts is {web:.4g} mm, below the {floor:g} mm {process} floor.")
        checks.append(_check("web", "Web between cuts", web, ">=", floor, "mm", process))
    coupler = selection.coupler_width
    if coupler is not None:
        # Issue #6: the coupler is sized like the hinges, so show it and check
        # it against the same process minimum.
        checks.append(coupler_check(coupler, s.process))
        if coupler < floor - 1e-8:
            notes.append(
                f"Coupler width is {coupler:g} mm, below the {floor:g} mm {process} floor."
            )
    gate = a.manufacturability_gate
    if not gate or not gate.get("passed"):
        issues = [
            f["message"] for f in (gate or {}).get("failures", []) if f.get("severity") != "warn"
        ]
        notes.extend(issues[:2] or [f"The {process} geometry check could not establish clearance."])
        checks.append(
            _check("geometry", "Geometry issues", max(1, len(issues)), "<=", 0, "", process)
        )
    if report.get("fusing_gaps"):
        notes.append(f"A slot may close at the {process} process limit.")
        checks.append(
            _check("slots", "Fusing gaps", len(report["fusing_gaps"]), "<=", 0, "", "Geometry")
        )
    return dict(
        **selection.model_dump(exclude={"spec", "coupler"}),
        coupler=coupler,
        stock={
            "material_id": s.material_id,
            "process": s.process,
            "floor_mm": floor,
            "web_between_loops_mm": web,
            "depth_mm": selection.depth,
            "E_mpa": MATERIALS[s.material_id].E_mpa,
            "yield_mpa": MATERIALS[s.material_id].yield_mpa,
            # Issue #22: per-property status and source, including fatigue.
            "material": MATERIALS[s.material_id].to_dict(),
        },
        layout=c.label.removeprefix("Fixed-port ").capitalize(),
        checks=checks,
        verified=False,
        status=_status(checks, False),
        notes=notes,
        path=_path(plate),
        anchors=[{"id": a.id, "role": a.role, "x": a.x_mm, "y": a.y_mm} for a in c.anchors],
        composition=composition_to_dict(c),
        output_k=k,
        output_travel=_finite(travel),
        rotation_rad=_finite(out[2]) if out else None,
        motion=_motion(c, s.stroke),
    ), plate, _removal_note(report, gate)


def _folded_arms(layout, ratio):
    # In a fold the second input arm extends *back* from the coupler.
    # Ideal R = length * (arm - span) / (arm * reach), span is signed.
    denominator = layout.length - ratio * layout.reach
    if denominator and layout.span * denominator > 0:
        ideal = layout.length * layout.span / denominator
        samples = {round(ideal * f, 2) for f in (0.85, 0.94, 1, 1.05, 1.1, 1.16, 1.25, 1.4)}
    else:
        # R is independent of arm for aligned pivots. For an unreachable
        # ideal ratio, still show how the nearest sampled designs miss.
        samples = set()
    lower = max(3.0, layout.span + 4)
    samples.update((lower, lower + 4, lower + 12))
    return sorted(a for a in samples if lower <= a <= 150)


def _sizes(s):
    layout = s.resolve() or s
    if s.family == "guide":
        arms, depths = (None,), (3, 4, 5, 6, 8, 10, 12, 15)
    elif s.points and layout.folded:
        arms = _folded_arms(layout, s.ratio)
        depths = (3, 4, 6, 8)
    else:
        # Ideal two-lever ratio = length*(span-arm)/(arm*reach).
        # Bracket the ideal arm and the offset seen in the S3 reference.
        ideal = layout.length * layout.span / (s.ratio * layout.reach + layout.length)
        arms = sorted({round(ideal * f, 2) for f in (1.0, 1.15, 1.27, 1.4)} | {8.0})
        # Keep the calibrated reference instead of near-duplicates.
        arms = [
            a
            for a in arms
            if 3 <= a <= min(150, layout.span - 4) and (a == 8.0 or abs(a - 8.0) >= 0.1)
        ]
        depths = (3, 4, 6, 8)
    thicknesses = (0.35, 0.4, 0.5, 0.6, 0.8)
    if s.points and layout.folded:
        thicknesses += (1.0, 1.1)
    if s.stock_depth_mm is not None:
        depths = (s.stock_depth_mm,)
    couplers = (None,) if s.family == "guide" else coupler_choices(s)
    for arm in arms:
        for t in thicknesses:
            if t < _PROCESS_FLOOR_MM[s.process]:
                continue
            for coupler in couplers:
                for d in depths:
                    yield Selection(spec=s, thickness=t, depth=d, arm=arm, coupler=coupler)


def _linear_rank(selection):
    # Use inexpensive unit-load solves before the full stroke-matching loop.
    c, s = selection.build(), selection.spec
    k = stiffness_map(c).k
    drive = stiffness_map(c, reference="input").k[s.axis]
    f = fe_preview(c, s.stroke)
    if f["preview_model"] != "linear_fe" or not f.get("output_displacement_mm"):
        raise ValueError("Couldn't resolve a driven output for this layout.")
    output = f["output_displacement_mm"]
    drift = abs(f[f"parasitic_{s.transverse}_mm"] / output) * 100
    # Stress is only estimated for ranking guides. No pass relies on this estimate.
    stress = (
        1.5
        * MATERIALS[s.material_id].E_mpa
        * selection.thickness
        * s.stroke
        / (s.resolve() or s).length ** 2
        if s.family == "guide"
        else 0
    )
    return _rank(
        _checks(
            s,
            k,
            s.stroke / output,
            drive * s.stroke,
            stress,
            drift,
            rotation=f.get("output_rotation_rad"),
        )
    )


def _fits(selection):
    frame = frame_fallback_provenance(selection.build(), frame_width_mm=8.0)
    return not (frame["fell_back"] or frame["expanded_for_mounts"])


@compliant_body_model()
def search(s: Brief):
    errors = []
    ranked = []
    tried = 0
    # Depth does not change the in-plane outline. Drop all depths of a
    # size that would silently enlarge the stock during plate construction.
    fits = {}
    for selection in _sizes(s):
        tried += 1
        try:
            if s.points:
                key = (selection.arm, selection.thickness, selection.coupler)
                if key not in fits:
                    fits[key] = _fits(selection)
                if not fits[key]:
                    continue
            ranked.append((_linear_rank(selection), selection))
        except (ValueError, ArithmeticError) as e:
            errors.append(str(e))
    if fits and not any(fits.values()):
        raise ValueError(
            "Leave 11 mm around the mechanism for the frame. Move the points or enlarge the plate."
        )
    candidates = []
    for _, selection in sorted(ranked, key=lambda pair: pair[0]):
        try:
            candidate, _ = _measure(selection)
        except (ValueError, ArithmeticError) as e:
            errors.append(str(e))
            continue
        candidates.append(candidate)
        if len(candidates) == 6:
            break
    if not candidates:
        raise ValueError(
            errors[-1] if errors else "No sizes fit this span. Increase the pivot spacing."
        )
    candidates.sort(key=lambda c: _rank(c["checks"]))
    return {"tried": tried, "candidates": candidates[:4]}


@compliant_body_model()
def restore(selection: Selection):
    """Recompute a saved size, even if it is outside the current search grid.

    Reopening a project restores geometry and beam predictions only. A
    saved file cannot supply a verification result or authorize export.
    """
    candidate, _ = _measure(selection)
    return {"tried": 1, "candidates": [candidate]}


@compliant_body_model()
def suggest(request: SupportRequest):
    """Compare support pairs using a small section sample, then size the best layouts."""
    from flexure_designer_gen3.builder.supports import propose_supports

    proposals = propose_supports(
        request.points,
        axis=request.axis,
        width=request.width,
        height=request.height,
        ratio=request.ratio,
    )
    ranked = []
    errors = []
    for points in proposals:
        try:
            spec = Brief(**request.model_dump(exclude={"points"}), points=points)
            scores = []
            for selection in _sizes(spec):
                if selection.depth != (spec.stock_depth_mm or 4) or selection.thickness not in (
                    0.5,
                    0.8,
                ):
                    continue
                # Compare support pairs at one coupler width. search() then sizes it.
                if selection.coupler not in (None, coupler_choices(spec)[0]):
                    continue
                try:
                    if _fits(selection):
                        scores.append(_linear_rank(selection))
                except (ValueError, ArithmeticError) as exc:
                    errors.append(str(exc))
            if scores:
                ranked.append((min(scores), spec))
        except ValueError as exc:
            errors.append(str(exc))
    # No support move during the actual sizing pass. Compare at most three
    # shortlisted pairs if the first one cannot meet the limits at stroke.
    results = []
    for _, spec in sorted(ranked, key=lambda pair: pair[0])[:3]:
        try:
            result = search(spec)
        except (ValueError, ArithmeticError) as exc:
            errors.append(str(exc))
            continue
        best = result["candidates"][0]
        results.append((_rank(best["checks"]), dict(result, points=spec.points.model_dump())))
        if best["status"] == "candidate":
            break
    if not results:
        raise ValueError(
            errors[-1] if errors else "No supports fit. Leave room for the frame and both arms."
        )
    return min(results, key=lambda pair: pair[0])[1]


@compliant_body_model()
def evaluate_studio(comp, req, *, tier):
    """Run by bounded_evaluate on the worker's main thread (gmsh requirement)."""
    return evaluate(comp, req, tier=tier)


def _full_checks(s, candidate, card):
    gi = card.gate_inputs

    def value(key):
        return _finite(gi[key].value) if key in gi else None

    force = value("G3.actuation_force_n")
    stiffness_factor = value("G2.k_realized_over_beam")
    if force is None or not stiffness_factor or stiffness_factor <= 0:
        force = None
    else:
        # Keep the more demanding drive estimate. This is a linear plate
        # stiffness correction to the nonlinear force, not nonlinear plate FEA.
        force *= max(1.0, stiffness_factor)
    beam_drift = value("G2.finite_stroke_parasitic")
    plate_drift = value("G2.realized_parasitic_ratio")
    drift = (
        100 * max(beam_drift, plate_drift)
        if beam_drift is not None and plate_drift is not None
        else None
    )
    checks = _checks(
        s,
        candidate["output_k"],
        value("G2.realized_ratio_in_over_out"),
        force,
        value("G3.corrected_stress_mpa"),
        drift,
        rotation=value("G2.output_rotation_rad"),
        full=True,
    )
    checks.append(
        _check(
            "beam_ratio",
            "Ratio at stroke",
            value("G2.audit_signed_ratio"),
            "±",
            s.ratio,
            ":1",
            "Beam at stroke",
            s.tolerance,
        )
    )
    # Preserve process failures that the general benchmark only warns about.
    checks.extend(
        row for row in candidate["checks"] if row["key"] in {"slots", "geometry", "web", "coupler"}
    )
    notes = candidate["notes"]
    for diag in card.diagnostics:
        if diag.margin_frac is not None and diag.margin_frac < 0:
            notes.append(diag.hint)
        elif diag.metric == "articulation_not_gated_for_reducer":
            notes.append(
                "Guide articulation test flagged this reducer. "
                "Signed ratio and drift decide reducer motion."
            )
    notes.extend(card.not_checked)
    notes.extend(n for n in card.notes if n.startswith(("error:", "non-finite")))
    if card.verdict != "pass":
        notes.append(f"Full model verdict: {card.verdict}.")
    status = _status(checks, True)
    if any("magnitude used, sign NOT checked" in n for n in card.notes):
        notes.append("The plate could not establish the output direction.")
        status = "incomplete"
    if card.verdict != "pass" or card.tier != "full":
        status = "fails" if card.verdict == "fail" else "incomplete"
    candidate.update(verified=True, checks=checks, status=status, scorecard=card.to_dict())


@compliant_body_model()
def verify(selection: Selection):
    return _verify_composition(selection, selection.build())


@compliant_body_model()
def _verify_composition(selection, comp):
    """Use one geometry for the beam, slot plate and independent full checks."""
    candidate, plate, removal = _measure_composition(selection, comp)
    # Running Gmsh in the main thread of an isolated child also keeps the
    # local web server responsive during the two mesh refinements.
    card = bounded_evaluate(
        comp,
        selection.spec.requirements(),
        target=__name__ + ":evaluate_studio",
        timeout_s=240.0,
    )
    _full_checks(selection.spec, candidate, card)
    # The finalist summary uses the first note to explain a failed simulation.
    if removal:
        candidate["notes"].append(removal)
    return candidate, plate
