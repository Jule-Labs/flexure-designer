"""Write a nominal two-slot plate with a linearly tapered blade. All lengths are in mm."""

import argparse
import sys
from pathlib import Path

from flexure_designer_gen3.builder.process_limits import resolve_limits
from flexure_designer_gen3.builder.taper_plate import taper_band_warnings, taper_plate_dxf
from flexure_designer_gen3.builder.variable_section import LinearTaperProfile


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New DXF path (existing files are preserved)")
    parser.add_argument("--process", choices=("laser", "wire_edm"), required=True)
    parser.add_argument("--length-mm", type=float, required=True)
    parser.add_argument("--start-mm", type=float, required=True, help="In-plane width at x = 0")
    parser.add_argument("--end-mm", type=float, required=True, help="In-plane width at x = length")
    parser.add_argument("--slot-mm", type=float, default=2, help="Gap at the wider end (default 2)")
    parser.add_argument("--margin-mm", type=float, default=5, help="Frame width (default 5)")
    parser.add_argument("--min-feature-mm", type=float, help="Override the material width floor")
    parser.add_argument("--min-slot-mm", type=float, help="Override the cut width floor")
    parser.add_argument(
        "--reference",
        choices=("fixed_guided_blade", "fixed_fixed_blade"),
        help="Compare dimensions with a straight blade catalog entry",
    )
    parser.add_argument("--stock-mm", type=float, help="Sheet thickness for --reference")
    args = parser.parse_args()
    if args.stock_mm is not None and not args.reference:
        parser.error("--stock-mm requires --reference for the catalog comparison")
    try:
        blade = LinearTaperProfile(args.length_mm, args.start_mm, args.end_mm)
        limits = resolve_limits(args.process, args.min_feature_mm, args.min_slot_mm)
        if args.reference:
            for warning in taper_band_warnings(
                blade, args.reference, out_of_plane_thickness_mm=args.stock_mm
            ):
                print(f"Warning: {warning}", file=sys.stderr)
        data = taper_plate_dxf(
            blade,
            process=args.process,
            slot_mm=args.slot_mm,
            margin_mm=args.margin_mm,
            min_feature_mm=limits.min_feature_mm,
            min_slot_mm=limits.min_slot_mm,
        )
        with args.output.open("xb") as stream:
            stream.write(data)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    print(f"Wrote {args.output} with a minimum web of {blade.min_thickness_mm} mm.")
    print(
        f"{args.process} limits in mm: material {limits.min_feature_mm}, slot {limits.min_slot_mm}."
    )
    print("Nominal geometry only. Check kerf, corner radii and process suitability separately.")


if __name__ == "__main__":
    main()
