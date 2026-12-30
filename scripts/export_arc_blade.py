"""Write an isolated nominal arc DXF after checking its radial material width."""

import argparse
import sys
from pathlib import Path

from flexure_designer_gen3.builder.arc_blade import ArcBlade
from flexure_designer_gen3.builder.process_limits import PROCESSES, resolve_limits


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New DXF path (existing files are preserved)")
    parser.add_argument("--radius-mm", type=float, required=True, help="Centreline radius")
    parser.add_argument("--sweep-deg", type=float, required=True, help="Signed sweep up to ±180°")
    parser.add_argument("--thickness-mm", type=float, required=True, help="Radial material width")
    parser.add_argument("--process", choices=PROCESSES, required=True)
    parser.add_argument("--min-feature-mm", type=float, help="Override the process feature floor")
    args = parser.parse_args()
    try:
        blade = ArcBlade(args.radius_mm, args.sweep_deg, args.thickness_mm)
        floor = resolve_limits(args.process, min_feature_mm=args.min_feature_mm).min_feature_mm
        source = "default" if args.min_feature_mm is None else "custom"
        check = f"{args.process} {source} minimum feature {floor} mm"
        if blade.thickness_mm < floor:
            parser.error(f"Blade width {blade.thickness_mm} mm is below {check}")
        arc_length = blade.length_mm
        data = blade.outline_dxf_bytes()
        with args.output.open("xb") as stream:
            stream.write(data)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    print(f"Wrote {args.output} (blade width {blade.thickness_mm} mm, {check}).")
    if arc_length < floor:
        print(
            f"Warning: arc length {arc_length:.6g} mm is below the selected minimum feature "
            f"{floor:g} mm. Check the sweep and confirm the length with the shop.",
            file=sys.stderr,
        )
    print("Width only. Slot clearance, kerf and mounting geometry were not checked.")


if __name__ == "__main__":
    main()
