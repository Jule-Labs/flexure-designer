# src/flexure_designer_next/experiments.py
"""Hand-encoded V1 testbed and run-record I/O.

Per Q17 decision, Day 5 hand-encodes the WLI Z-stage testbed in Python rather
than translating from the Gen 1 YAML. A `from_legacy_spec()` translator is
deferred to v1 (post-Gate-3).
"""
from __future__ import annotations

from flexure_designer._json_strict import dumps_strict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from flexure_designer_next.problem import (
    Material2D,
    Port,
    PrecisionStageProblem,
    Region,
)


def aluminum_6061_t6() -> Material2D:
    return Material2D(
        name="al_6061_t6",
        youngs_modulus_mpa=68900.0,
        poissons_ratio=0.33,
        yield_mpa=276.0,
        density_kg_m3=2700.0,
    )


def wli_z_stage_testbed(
    *,
    target_stroke_mm: float = 0.010,
    max_input_force_n: float = 50.0,
    cross_coupling_max: float = 0.01,
    stroke_band_pct: float = 10.0,
) -> PrecisionStageProblem:
    """V1 WLI Z-stage testbed: 80×80×5 mm Al plate, bottom mount, top platform.

    Decisions baked in (per `docs/OPEN_DESIGN_QUESTIONS.md` Q11–Q14):
    - Q12: target_stroke 10 µm (sufficient for WLI, 7-µm fallback acceptable).
    - Q13: 1% cross-coupling cap (soft target).
    - Q14: aluminum 6061-T6.
    Force defaults to 50 N (Q11 says treat as free-axis frontier; 50 N is the
    middle of a stepper-screw-driven envelope).
    """
    domain_w = 80.0
    domain_h = 80.0
    mount_band_h = 8.0
    platform_band_h = 8.0
    mount_region = Region(0.0, 0.0, domain_w, mount_band_h)
    platform_region = Region(
        0.0, domain_h - platform_band_h, domain_w, domain_h
    )
    return PrecisionStageProblem(
        domain_width_mm=domain_w,
        domain_height_mm=domain_h,
        plate_thickness_mm=5.0,
        material=aluminum_6061_t6(),
        fixed_solid_regions=(mount_region,),
        fixed_void_regions=(),
        input_port=Port("actuator", platform_region, "y"),
        output_port=Port("platform", platform_region, "y"),
        target_stroke_mm=target_stroke_mm,
        stroke_band_pct=stroke_band_pct,
        max_input_force_n=max_input_force_n,
        cross_coupling_max=cross_coupling_max,
    )


def wli_z_stage_testbed_asymmetric(
    *,
    target_stroke_mm: float = 0.010,
    max_input_force_n: float = 50.0,
    cross_coupling_max: float = 0.01,
    stroke_band_pct: float = 10.0,
) -> PrecisionStageProblem:
    """Asymmetric WLI Z-stage variant: off-center input port, centered output port.

    Diagnostic / validation testbed for the cross-coupling (CC) adjoint, per
    Reviewer rec 4. The symmetric `wli_z_stage_testbed` produces left-right
    symmetric topologies for free, so the CC penalty (orthogonal x-displacement
    at the output port) trivially reads ~0 and the CC adjoint never does work.
    Here the input port is off-center on the LEFT, which creates a moment about
    the centered output region's centroid — the optimizer must actively use the
    CC penalty to suppress sideways translation/rotation, producing a visibly
    non-symmetric topology.

    Domain, mount, material, and defaults match the symmetric version. The only
    differences are the port geometries (now distinct rectangles).

    - Mount: full-width band, x=0..80 mm, y=0..8 mm.
    - Output port (where pure-y motion is measured): centered, x=24..56 mm,
      y=72..80 mm (32 mm wide, centered on x=40).
    - Input port (where the actuator pushes): off-center LEFT, x=4..20 mm,
      y=72..80 mm (16 mm wide). DOF = "y".
    """
    domain_w = 80.0
    domain_h = 80.0
    mount_band_h = 8.0
    platform_band_h = 8.0
    mount_region = Region(0.0, 0.0, domain_w, mount_band_h)
    output_region = Region(
        24.0, domain_h - platform_band_h, 56.0, domain_h
    )
    input_region = Region(
        4.0, domain_h - platform_band_h, 20.0, domain_h
    )
    return PrecisionStageProblem(
        domain_width_mm=domain_w,
        domain_height_mm=domain_h,
        plate_thickness_mm=5.0,
        material=aluminum_6061_t6(),
        fixed_solid_regions=(mount_region,),
        fixed_void_regions=(),
        input_port=Port("actuator", input_region, "y"),
        output_port=Port("platform", output_region, "y"),
        target_stroke_mm=target_stroke_mm,
        stroke_band_pct=stroke_band_pct,
        max_input_force_n=max_input_force_n,
        cross_coupling_max=cross_coupling_max,
    )


@dataclass(frozen=True)
class RunRecord:
    experiment_name: str
    seed: int
    config: dict[str, Any]
    density_final: np.ndarray
    metrics_history: list[dict[str, float]]


def save_run_record(record: RunRecord, base_dir: Path) -> Path:
    """Save record to `base_dir/<experiment>/<timestamp>/`.

    Writes: config.json (record.config + metadata), metrics.json (history
    list), density.npy (raw density array). Returns the run directory.
    """
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_dir = Path(base_dir) / record.experiment_name / timestamp
    out_dir.mkdir(parents=True, exist_ok=True)

    config_with_meta = {
        **record.config,
        "experiment_name": record.experiment_name,
        "seed": record.seed,
        "timestamp_utc": timestamp,
    }
    (out_dir / "config.json").write_text(dumps_strict(config_with_meta, indent=2))
    (out_dir / "metrics.json").write_text(dumps_strict(record.metrics_history, indent=2))
    np.save(out_dir / "density.npy", record.density_final)
    return out_dir
