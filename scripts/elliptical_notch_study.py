"""Reproduce the stepped-beam and plane-stress comparisons for #23."""

from scipy.integrate import quad

from flexure_designer_gen3.builder.notch_plate_check import elliptical_notch_plate_compliance
from flexure_designer_gen3.builder.variable_section import (
    EllipticalNotchProfile,
    ProfileChain,
    UniformProfile,
    stepped_compliance,
    stepped_segments,
)

E, DEPTH = 200_000.0, 3.0
COUNTS = (8, 16, 32, 64)


def comparison(aspect, ratio):
    # All lengths in mm. The neck is 1 mm, so b/t equals b numerically.
    a, b = aspect * ratio, ratio
    notch = EllipticalNotchProfile(a, b, 1.0)
    block = UniformProfile(1 + 2 * b, 1 + 2 * b)
    profile = ProfileChain((block, notch, block))
    length = profile.length_mm

    def integral(power):
        def density(x):
            return 12 * (length - x) ** power / (E * DEPTH * profile.thickness_at(x) ** 3)

        return quad(
            density,
            0,
            length,
            points=[block.length_mm, length / 2, length - block.length_mm],
            epsabs=0,
            epsrel=1e-10,
        )[0]

    reference = integral(0), integral(2)
    convergence = []
    for count in COUNTS:
        matrix = stepped_compliance(stepped_segments(profile, count), E_mpa=E, depth_mm=DEPTH)
        beam = matrix[2, 2], matrix[1, 1]
        convergence.append(max(abs(v / r - 1) for v, r in zip(beam, reference, strict=True)))

    plates = []
    for across in (4, 8, 16):
        plate = elliptical_notch_plate_compliance(
            a,
            b,
            1.0,
            block_mm=block.length_mm,
            E_mpa=E,
            poisson=0.3,
            depth_mm=DEPTH,
            elements_across=across,
        )
        plates.append((plate.moment_compliance, plate.force_compliance))
    spread = max(
        abs(v / r - 1) for pair in plates[:2] for v, r in zip(pair, plates[2], strict=True)
    )
    errors = [v / r - 1 for v, r in zip(beam, plates[1], strict=True)]
    fine_change = max(abs(v / r - 1) for v, r in zip(plates[1], plates[2], strict=True))
    fine_errors = [v / r - 1 for v, r in zip(beam, plates[2], strict=True)]
    return convergence, spread, fine_change, errors, fine_errors


def main():
    print("| a/b | b/t | 8 | 16 | 32 | 64 | Mesh spread | 8 vs 16 | Moment | Force | Within 5% |")
    print("|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|:---:|")
    for aspect in (0.5, 2.0):
        for ratio in (1, 3, 5, 10, 20):
            convergence, spread, fine_change, errors, fine_errors = comparison(aspect, ratio)
            beam = " | ".join(f"{e:.3%}" for e in convergence)
            plate = " | ".join(f"{e:+.2%}" for e in errors)
            within = "yes" if max(map(abs, errors + fine_errors)) < 0.05 else "no"
            if fine_change > 0.005 or convergence[-1] > 0.002:
                raise SystemExit(f"Insufficient resolution at a/b={aspect}, b/t={ratio}")
            print(
                f"| {aspect:g} | {ratio} | {beam} | {spread:.3%} | {fine_change:.3%} | "
                f"{plate} | {within} |",
                flush=True,
            )


if __name__ == "__main__":
    main()
