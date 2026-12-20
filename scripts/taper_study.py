"""Reproduce the #51 taper study with uv run python scripts/taper_study.py."""

from scipy.integrate import quad

from flexure_designer_gen3.builder.variable_section import (
    LinearTaperProfile,
    stepped_compliance,
    stepped_segments,
)

E_MPA, DEPTH_MM, LENGTH_MM = 200_000.0, 3.0, 20.0
CASES = ((0.4, 0.4), (0.8, 0.4), (0.4, 0.8), (1.6, 0.4), (0.4, 1.6))
COUNTS = (8, 16, 32, 64)
TOLERANCE = 0.002


def continuous(start, end):
    """Transverse mm/N under unit tip force, with free or restrained tip rotation."""
    # Integrate directly from the two dimensions, independent of the sampled profile.
    def moment(power):
        def integrand(x):
            width = start + (end - start) * x / LENGTH_MM
            return 12 * (LENGTH_MM - x) ** power / (E_MPA * DEPTH_MM * width**3)

        return quad(integrand, 0, LENGTH_MM, epsabs=0, epsrel=1e-12)[0]

    rotation, coupling, free = (moment(i) for i in range(3))
    return free, free - coupling**2 / rotation


def stepped(profile, count):
    c = stepped_compliance(stepped_segments(profile, count), E_mpa=E_MPA, depth_mm=DEPTH_MM)
    return c[1, 1], c[1, 1] - c[1, 2] ** 2 / c[2, 2]


def main():
    print("| Start → end (mm) | Tip | Continuous (mm/N) | 8 | 16 | 32 | 64 |")
    print("|---|---|---:|---:|---:|---:|---:|")
    worst = 0.0
    for start, end in CASES:
        profile = LinearTaperProfile(LENGTH_MM, start, end)
        samples = [stepped(profile, count) for count in COUNTS]
        for i, ref in enumerate(continuous(start, end)):
            errors = [sample[i] / ref - 1 for sample in samples]
            worst = max(worst, abs(errors[-1]))
            label = "Guided" if i else "Free"
            cells = " | ".join(f"{e:+.3%}" if abs(e) > 5e-6 else "0.000%" for e in errors)
            print(f"| {start} → {end} | {label} | {ref:.7f} | {cells} |")
    if worst > TOLERANCE:
        raise SystemExit(f"64-segment error {worst:.4%} exceeds {TOLERANCE:.2%}")


if __name__ == "__main__":
    main()
