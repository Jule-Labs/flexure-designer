"""Reproduce the circular cantilever study for #24 using the linear frame solver."""

import math

from scipy.integrate import quad

from flexure_designer_gen3.builder.arc_blade import ArcBlade
from flexure_designer_gen3.nonlinear import NonlinearModel
from flexure_designer_gen3.nonlinear_linear_solve import solve_linear_frame

RADIUS, WIDTH, DEPTH, E = 20.0, 0.4, 3.0, 200_000.0
COUNTS = (8, 16, 32, 64)


def continuous(sweep_deg):
    """Tip Y compliance under a global Y force, including axial extension."""
    angle = math.radians(abs(sweep_deg))
    ea = E * DEPTH * WIDTH
    ei = E * DEPTH * WIDTH**3 / 12

    def density(theta):
        arm = RADIUS * (math.sin(angle) - math.sin(theta))
        return RADIUS * (arm**2 / ei + math.sin(theta) ** 2 / ea)

    return quad(density, 0, angle, epsabs=0, epsrel=1e-12)[0]


def response(sweep_deg, count):
    arc = ArcBlade(RADIUS, sweep_deg, WIDTH)
    chain = arc.chain(count, E_mpa=E, depth_mm=DEPTH, instance_id="arc")
    root, tip = chain.nodes[0].name, chain.nodes[-1].name
    model = NonlinearModel(
        nodes=chain.nodes,
        elements=chain.elements,
        input_port=tip,
        output_port=tip,
        motion_transforms=(),
        witness_motion_transforms=(),
        mode="parametric",
        model_warnings=(),
    )
    result = solve_linear_frame(
        model, loads={tip: (0, 1, 0)}, fixed_dofs=[(root, i) for i in range(3)]
    )
    return result.displacements_mm[list(result.dof_map[tip])]


def main():
    print("| Sweep | Continuous mm/N | 8 | 16 | 32 | 64 |")
    print("|---:|---:|---:|---:|---:|---:|")
    worst = 0.0
    for sweep in (30, 60, 90, 120, 180):
        ref = continuous(sweep)
        errors = [response(sweep, n)[1] / ref - 1 for n in COUNTS]
        print(f"| {sweep}° | {ref:.7f} | " + " | ".join(f"{e:+.3%}" for e in errors) + " |")
        worst = max(worst, abs(errors[-1]))
    if worst > 0.002:
        raise SystemExit(f"64-chord error {worst:.3%} exceeds 0.2%")


if __name__ == "__main__":
    main()
