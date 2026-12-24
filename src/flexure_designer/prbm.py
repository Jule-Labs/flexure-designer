"""Pseudo-Rigid-Body Model (PRBM) kinetostatic solver.

Models
------
``PrbModel.prb_3r``
    Three Gauss pivots for the multi-body solver. Matches linear bending
    compliance for arbitrary transverse end force and moment.
``PrbModel.legacy_prb_3r``
    Reproduces the historical 1.01 L geometry and compliance offset.
``PrbModel.prb_2r_fixed_guided``
    Fixed-guided beam with two pivots. Solved by ``prbm_2r_fixed_guided``.
``PrbModel.prb_1r``
    Cantilever with a transverse end force.

References
----------
L. L. Howell, *Compliant Mechanisms*, Wiley, 2001: Table 5.1 (p. 151) and
eq. (5.72) (p. 157) for PRB-1R.

P. Liu and P. Yan, "A modified pseudo-rigid-body modeling approach for compliant
mechanisms with fixed-guided beam flexures", Mech. Sci. 8:359-368, 2017,
doi:10.5194/ms-8-359-2017: eqs. (12), (15) (p. 361) and (23) (p. 363) for the
fixed-guided model.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import scipy.optimize


@dataclass
class PrbModel:
    """PRB matrix Ω: each row = [gamma_i, k_ex_i, k_theta_i].
    Use np.inf for absent springs (rigid segment).

    k_theta_i is the whole dimensionless spring constant: the spring is
    k_theta_i·EI/L. Howell's stiffness coefficient K_Θ is defined without the
    factor γ, so a model in his notation stores γ·K_Θ here."""
    segments: np.ndarray  # shape (n, 3)

    @classmethod
    def prb_1r(cls) -> "PrbModel":
        """Cantilever with a transverse end force (Howell's n = 0).

        γ = 0.8517 and K_Θ = 2.67617 (Howell 2001, Table 5.1, p. 151). The pivot
        spring is K = γ·K_Θ·EI/l (eq. 5.72, p. 157). The constants are fitted over
        a large deflection range, up to a pivot angle of 58.5° for K_Θ, so the
        small-deflection stiffness is K_Θ/γ = 3.14 EI/l³, 4.7 % above 3EI/l³."""
        gamma, k_big_theta = 0.8517, 2.67617
        return cls(np.array([[1 - gamma, np.inf, np.inf],
                              [gamma,     np.inf, gamma * k_big_theta]]))

    @classmethod
    def prb_3r(cls) -> "PrbModel":
        """Three Gauss-Legendre pivots on the unit span with free end rotation.

        Linear bending energy integrates [M + F(L-x)]²/(2EI) over x.
        At quadrature node i with normalized weight w_i, a spring of
        EI/(L w_i) stores exactly the corresponding energy contribution.
        This integrates the quadratic exactly for constant EI. Finite
        rotation changes the moment arms, so accuracy there is approximate.
        """
        half_spacing = np.sqrt(3.0 / 5.0) / 2
        end = 0.5 - half_spacing
        return cls(np.array([[end,          np.inf, np.inf],
                             [half_spacing, np.inf, 18 / 5],
                             [half_spacing, np.inf, 9 / 4],
                             [end,          np.inf, 18 / 5]]))

    @classmethod
    def legacy_prb_3r(cls) -> "PrbModel":
        """Legacy model. 4 segments, 3 torsion springs.
        Segment lengths sum to 1.01.
        K_theta values are dimensionless (multiply by EI/L to get N·mm/rad).

        Known offset (issue #2): with both end angles held, the small-deflection
        compliance is 1.111·L³/(12EI). The coefficients are unchanged so that
        earlier results can be reproduced. For a fixed-guided beam use
        :meth:`prb_2r_fixed_guided`."""
        return cls(np.array([[0.11, np.inf, np.inf],
                              [0.40, np.inf, 3.51],
                              [0.35, np.inf, 2.99],
                              [0.15, np.inf, 2.58]]))

    @classmethod
    def prb_2r_fixed_guided(cls) -> PrbModel:
        """Fixed-guided beam. 3 segments, 2 equal torsion springs.

        The beam is two cantilevers of length L/2 joined at the inflection point
        (Liu and Yan 2017, Fig. 4). Their load-dependent coefficients are used at
        zero load: eq. (12) gives γ = 5/6, and eqs. (15) and (23) give a spring of
        2·k_θ = 25/6 (times EI/L) at each pivot. The pivots are γL apart.

        Only for an end that translates without rotating. An end moment turns this
        model by 0.48·ML/EI, a beam by ML/EI. Use :func:`prbm_2r_fixed_guided`."""
        gamma, k_theta = 5.0 / 6.0, 25.0 / 12.0
        return cls(np.array([[(1 - gamma) / 2, np.inf, np.inf],
                              [gamma,           np.inf, 2 * k_theta],
                              [(1 - gamma) / 2, np.inf, 2 * k_theta]]))


@dataclass
class PrbBeamState:
    """State of a single PRB beam (angles of each rigid segment)."""
    thetas: np.ndarray   # shape (n_segments,) — current angles (rad)
    lengths: np.ndarray  # shape (n_segments,) — current lengths (mm, for extensible springs)
    theta0: float        # undeflected angle (rad) of the whole beam
    length0: float       # total undeflected length (mm)
    EI: float            # bending stiffness (N·mm²)
    model: PrbModel

    @property
    def k_thetas(self) -> np.ndarray:
        """Spring stiffnesses in N·mm/rad (or 0 if Inf)."""
        k_col = self.model.segments[:, 2]
        return np.where(np.isinf(k_col), 0.0, k_col * self.EI / self.length0)

    def tip_position(self) -> tuple[float, float]:
        """Tip (x, y) relative to root, in beam-local frame (root at origin, undeflected along +x)."""
        x, y = 0.0, 0.0
        for i, seg in enumerate(self.model.segments):
            L_seg = seg[0] * self.length0
            x += L_seg * np.cos(self.thetas[i])
            y += L_seg * np.sin(self.thetas[i])
        return x, y

    def spring_energy(self) -> float:
        """Total elastic potential energy in torsion springs (N·mm)."""
        k = self.k_thetas
        U = 0.0
        # First spring: between segment 0 and segment 1
        for i in range(1, len(self.thetas)):
            U += 0.5 * k[i] * (self.thetas[i] - self.thetas[i - 1]) ** 2
        return U

    def spring_gradient(self) -> np.ndarray:
        """Gradient of spring_energy wrt thetas, shape (n_segments,)."""
        k = self.k_thetas
        grad = np.zeros(len(self.thetas))
        for i in range(1, len(self.thetas)):
            delta = self.thetas[i] - self.thetas[i - 1]
            grad[i]     +=  k[i] * delta
            grad[i - 1] += -k[i] * delta
        return grad

    def spring_hessian(self) -> np.ndarray:
        """Hessian of spring_energy wrt thetas, shape (n_segments, n_segments)."""
        k = self.k_thetas
        n = len(self.thetas)
        H = np.zeros((n, n))
        for i in range(1, n):
            H[i, i]         +=  k[i]
            H[i - 1, i - 1] +=  k[i]
            H[i, i - 1]     += -k[i]
            H[i - 1, i]     += -k[i]
        return H


@dataclass(frozen=True)
class FixedGuided2rResult:
    """Guided-end motion from :func:`prbm_2r_fixed_guided`."""

    transverse_mm: float    # along the transverse force
    axial_mm: float         # along the beam, negative = toward the fixed end
    pivot_angle_rad: float  # rotation of the link between the pivots


def prbm_2r_fixed_guided(
    length_mm: float,
    EI_n_mm2: float,
    transverse_n: float,
    axial_n: float = 0.0,
) -> FixedGuided2rResult:
    """Guided-end motion of a fixed-guided beam (``PrbModel.prb_2r_fixed_guided``).

    Moment balance of the link between the pivots, with K the spring at each pivot:

        2·K·Θ = γL·(F·cosΘ − P·sinΘ)

    Parameters
    ----------
    length_mm : beam length (mm)
    EI_n_mm2 : bending stiffness E·I (N·mm²)
    transverse_n : force F on the guided end, perpendicular to the undeflected beam (N)
    axial_n : force P on the guided end along the undeflected beam (N), tension positive

    Accuracy
    --------
    At small deflection the stiffness is 12EI/L³ + 1.2·P/L. Against the elastica
    (tests/flexure_designer_gen3/builder/test_prbm_fixed_guided.py):

    - P = 0: deflection within 0.1 % to 0.1 L and 1.1 % to 0.66 L, shortening
      within 0.2 % and 4.3 %.
    - −5 ≤ P·L²/EI ≤ 10, to 0.28 L: deflection within 1 %, shortening within 3 %.
    - Outside that axial range the error grows: 4 % at −8, 3 % at +40.

    The beam is inextensible (no P·L/EA stretch) and has no shear deformation.

    Raises
    ------
    ValueError
        If length or EI is not positive, if a force is not finite, or if the
        compression reaches the model's buckling load 10·EI/L² (a beam buckles
        at π²·EI/L²).
    """
    if not (length_mm > 0 and EI_n_mm2 > 0):
        raise ValueError("length_mm and EI_n_mm2 must be positive")
    segments = PrbModel.prb_2r_fixed_guided().segments
    gamma, k = float(segments[1, 0]), float(segments[1, 2])
    # Normalised by EI/L²; the sign of F only mirrors the result.
    f = abs(transverse_n) * length_mm ** 2 / EI_n_mm2
    p = axial_n * length_mm ** 2 / EI_n_mm2
    if not (np.isfinite(f) and np.isfinite(p)):
        raise ValueError("forces must be finite")
    if 2 * k + gamma * p <= 1e-9:
        raise ValueError(
            f"axial compression {-axial_n:g} N reaches the buckling load of the model, "
            f"{2 * k / gamma * EI_n_mm2 / length_mm ** 2:g} N"
        )

    def moment(theta: float) -> float:
        return 2 * k * theta + gamma * (p * np.sin(theta) - f * np.cos(theta))

    # moment(0) <= 0 < moment(pi/2), and moment increases monotonically in between.
    theta = scipy.optimize.brentq(moment, 0.0, np.pi / 2, xtol=1e-15) if f else 0.0
    return FixedGuided2rResult(
        transverse_mm=float(np.copysign(gamma * length_mm * np.sin(theta), transverse_n)),
        axial_mm=float(-2 * gamma * length_mm * np.sin(theta / 2) ** 2),
        pivot_angle_rad=float(np.copysign(theta, transverse_n)),
    )


def prbm_fixed_guided_compliance(
    length_mm: float,
    EI_n_mm2: float,
    load_direction: tuple[float, float] = (1.0, 0.0),
    load_n: float = 1.0,
) -> float:
    """Transverse compliance in mm/N for a beam normal to the load direction.

    Use the two-pivot model because both end rotations are constrained.
    Orientation in the plane cannot change the transverse compliance.
    """
    direction = np.asarray(load_direction, dtype=float)
    if direction.shape != (2,) or not np.isfinite(direction).all() or not direction.any():
        raise ValueError("load_direction must be a nonzero finite 2-vector")
    if load_n == 0:
        raise ValueError("load_n must be nonzero for compliance")
    return prbm_2r_fixed_guided(length_mm, EI_n_mm2, load_n).transverse_mm / load_n


def legacy_prbm_fixed_guided_compliance(
    length_mm: float,
    EI_n_mm2: float,
    load_direction: tuple[float, float] = (1.0, 0.0),
    load_n: float = 1.0,
) -> float:
    """Compute tip compliance of a fixed-guided beam using the legacy PRB-3R.

    Returns C = tip_displacement / load_n (mm/N).

    At small deflection the result is 11 % above L³/(12EI) (issue #2). It is kept
    for reproducibility. :func:`prbm_2r_fixed_guided` does not have this offset.

    The beam is oriented perpendicular to the load direction (load_direction
    defines the transverse/bending direction). Both ends are clamped in
    rotation (fixed-guided boundary condition), enforced as equality
    constraints on the first and last segment angles.

    Parameters
    ----------
    length_mm : beam length (mm)
    EI_n_mm2 : bending stiffness E·I (N·mm²)
    load_direction : unit force direction applied at tip (transverse to beam axis)
    load_n : force magnitude (N)

    Notes
    -----
    The SLSQP optimizer starts from a small perturbation around the clamped
    angle to avoid the degenerate zero-gradient trivial solution at theta=0.
    The beam axis angle is set perpendicular to the load direction so that
    the force is always transverse (bending), not axial.
    """
    model = PrbModel.legacy_prb_3r()
    n_segs = len(model.segments)
    beam = PrbBeamState(
        thetas=np.zeros(n_segs),
        lengths=model.segments[:, 0] * length_mm,
        theta0=0.0,
        length0=length_mm,
        EI=EI_n_mm2,
        model=model,
    )
    ld = np.array(load_direction, dtype=float)
    ld /= np.linalg.norm(ld)

    def total_energy(thetas: np.ndarray) -> float:
        beam.thetas = thetas
        U_spring = beam.spring_energy()
        x_tip, y_tip = beam.tip_position()
        V_force = -(ld[0] * x_tip + ld[1] * y_tip) * load_n
        return U_spring + V_force

    def gradient(thetas: np.ndarray) -> np.ndarray:
        beam.thetas = thetas
        g_spring = beam.spring_gradient()
        # Gradient of -F·r wrt thetas
        g_force = np.zeros(n_segs)
        for i in range(n_segs):
            L_seg = model.segments[i, 0] * length_mm
            # Partial of x_tip wrt theta_i = -L_seg * sin(theta_i) (only segment i contributes)
            # Partial of y_tip wrt theta_i =  L_seg * cos(theta_i)
            dx_dtheta_i = -L_seg * np.sin(thetas[i])
            dy_dtheta_i =  L_seg * np.cos(thetas[i])
            g_force[i] = -(ld[0] * dx_dtheta_i + ld[1] * dy_dtheta_i) * load_n
        return g_spring + g_force

    # Determine beam orientation: beam axis is perpendicular to load direction.
    # For load in (1,0) → beam along y (theta_clamp = pi/2).
    # For load in (0,1) → beam along x (theta_clamp = 0).
    # General: theta_clamp = pi/2 - atan2(ld[1], ld[0])
    ld_angle = float(np.arctan2(ld[1], ld[0]))
    theta_clamp = np.pi / 2.0 - ld_angle

    # Fixed-guided constraints: theta_0 = theta_{n-1} = theta_clamp
    constraints = [
        {'type': 'eq', 'fun': lambda t: t[0] - theta_clamp},
        {'type': 'eq', 'fun': lambda t: t[-1] - theta_clamp},
    ]

    # Small perturbation around theta_clamp to give the optimizer a non-zero initial gradient
    # (at exactly theta_clamp, d/dtheta[V_force]=0 since load is transverse and sin(theta_clamp)=0)
    x0 = np.array([theta_clamp, theta_clamp + 0.001,
                   theta_clamp - 0.001, theta_clamp])
    result = scipy.optimize.minimize(
        total_energy, x0,
        jac=gradient,
        method='SLSQP',
        constraints=constraints,
        options={'ftol': 1e-12, 'maxiter': 500},
    )
    if not result.success:
        raise RuntimeError(f"PRBM solve failed: {result.message}")

    beam.thetas = result.x
    x_tip, y_tip = beam.tip_position()
    tip_displacement = ld[0] * x_tip + ld[1] * y_tip
    return float(tip_displacement / load_n)


# ---------------------------------------------------------------------------
# Step 2.2 — Multi-body kinetostatic solver
# ---------------------------------------------------------------------------


@dataclass
class KinetostaticResult:
    """Kinetostatic analysis output from solve_mechanism_prbm."""

    intended_compliance: float      # mm/N  — displacement in intended DOF per unit force
    parasitic_compliance: float     # mm/N  — displacement perpendicular to intended DOF
    achieved_amplification: float   # output_disp / actuator_pad_disp
    converged: bool


def _body_attachment_points(
    neck,
    bodies_by_id: dict,
) -> tuple[tuple[float, float], tuple[float, float]]:
    """Return (root_world, tip_world) attachment points of a FlexureNeck.

    The attachment points are estimated as the centroids of the neck polygon's
    intersection with each connected body.  If the intersection is empty
    (numerical rounding), fall back to the nearest point on the body boundary.
    """
    body_a = bodies_by_id[neck.body_a]
    body_b = bodies_by_id[neck.body_b]
    neck_poly = neck.polygon

    def _attach(body, neck_poly):
        inter = neck_poly.intersection(body.polygon)
        if not inter.is_empty:
            c = inter.centroid
            return (float(c.x), float(c.y))
        # Fallback: nearest point on boundary
        c = neck_poly.centroid
        nearest = body.polygon.boundary.interpolate(
            body.polygon.boundary.project(c)
        )
        return (float(nearest.x), float(nearest.y))

    root = _attach(body_a, neck_poly)
    tip = _attach(body_b, neck_poly)
    return root, tip


def _apply_body_transform(
    point_world: tuple[float, float],
    body_centroid: tuple[float, float],
    body_dof: tuple[float, float, float],  # (dx, dy, dtheta)
) -> tuple[float, float]:
    """Compute world position of a body-fixed point after rigid-body motion.

    point_world : original world position (before motion)
    body_centroid : body centroid (rotation pivot)
    body_dof : (dx, dy, dtheta) displacement of the body centroid
    """
    dx, dy, dtheta = body_dof
    cx, cy = body_centroid
    # Vector from centroid to point in original frame
    r_x = point_world[0] - cx
    r_y = point_world[1] - cy
    # Rotated vector
    cos_t = np.cos(dtheta)
    sin_t = np.sin(dtheta)
    new_x = cx + dx + cos_t * r_x - sin_t * r_y
    new_y = cy + dy + sin_t * r_x + cos_t * r_y
    return (new_x, new_y)


def solve_mechanism_prbm(
    graph,  # MechanismGraph (imported inside to avoid circular import)
    spec,   # Spec
    prb_model: PrbModel | None = None,
    load_n: float = 1.0,
) -> "KinetostaticResult":
    """Run the energy-minimization kinetostatic solver on a MechanismGraph.

    Each FlexureNeck becomes a PRB-3R beam clamped to two bodies.  Non-ground
    RigidBody transforms are the kinematic DOFs.  Returns compliance and
    amplification metrics.

    Parameters
    ----------
    graph : MechanismGraph
    spec  : Spec — provides E, I (via plate.material and neck dimensions)
    prb_model : override the PRB model (default: PrbModel.prb_3r())
    load_n : applied force magnitude (N); default 1.0 for compliance extraction.

    Returns
    -------
    KinetostaticResult

    Algorithm
    ---------
    DOF vector layout (for K non-ground bodies and M beams, PRB-3R has 4 segs):
      [body_0_dx, body_0_dy, body_0_dtheta, ..., body_{K-1}_dx, ...,
       beam_0_t1, beam_0_t2, beam_1_t1, beam_1_t2, ...]

    Total DOFs = 3K + 2M  (only 2 internal angles per PRB-3R beam, since the
    first and last segment angles are constrained by body rotations).

    Constraints:
      For each beam j connecting body_a (root) and body_b (tip):
        1. Tip closure x: PRB_tip_x == world_tip_x - world_root_x
        2. Tip closure y: PRB_tip_y == world_tip_y - world_root_y
      (The root/tip clamp angles t0 and t3 are computed from body DOFs inline.)

    Objective:
      min  sum_j spring_energy_j(t0_j, t1_j, t2_j, t3_j)
           - F . displacement_of_load_point
    """
    if prb_model is None:
        prb_model = PrbModel.prb_3r()

    n_segs = len(prb_model.segments)
    if n_segs != 4:
        raise ValueError(
            "solve_mechanism_prbm requires PRB-3R (4 segments). The fixed-guided 2R model "
            "does not represent end rotation, which the bodies here are free to have."
        )

    # ------------------------------------------------------------------
    # Build index structures
    # ------------------------------------------------------------------
    bodies_by_id = {b.id: b for b in graph.bodies}
    ground_ids = {b.id for b in graph.bodies if b.is_ground}
    output_ids = {b.id for b in graph.bodies if b.is_output}
    non_ground = [b for b in graph.bodies if b.id not in ground_ids]
    non_ground.sort(key=lambda b: b.id)

    # body_dof_idx[body_id] → slice start in global DOF vector (or None for ground)
    K = len(non_ground)
    body_dof_start: dict[int, int | None] = {}
    for i, b in enumerate(non_ground):
        body_dof_start[b.id] = 3 * i
    for gid in ground_ids:
        body_dof_start[gid] = None  # ground: zero displacement

    M = len(graph.necks)
    n_dofs = 3 * K + 2 * M  # 2 internal angles per PRB-3R beam

    # ------------------------------------------------------------------
    # Material + EI per beam
    # ------------------------------------------------------------------
    E_mpa = float(spec.plate.material.young_modulus_gpa * 1000.0)
    t_mm = float(spec.plate.thickness)  # out-of-plane depth

    def _EI(neck) -> float:
        w_mm = float(neck.width_mm)
        I = t_mm * w_mm ** 3 / 12.0
        return E_mpa * I

    # ------------------------------------------------------------------
    # Per-beam geometry: attachment points and axis angle
    # ------------------------------------------------------------------
    beam_geoms: list[dict] = []
    for neck in graph.necks:
        root0, tip0 = _body_attachment_points(neck, bodies_by_id)
        # Beam axis angle (long axis of the neck, in radians, world frame)
        alpha = float(np.deg2rad(neck.angle_deg))
        EI = _EI(neck)
        L = float(neck.length_mm)
        beam_geoms.append({
            "neck": neck,
            "root0": root0,   # world position of root attachment (undeformed)
            "tip0": tip0,     # world position of tip attachment (undeformed)
            "alpha": alpha,   # beam axis angle (rad)
            "EI": EI,
            "L": L,
        })

    # ------------------------------------------------------------------
    # Helper: get body DOF from global DOF vector
    # ------------------------------------------------------------------
    def get_body_dof(dofs: np.ndarray, body_id: int) -> tuple[float, float, float]:
        idx = body_dof_start[body_id]
        if idx is None:
            return (0.0, 0.0, 0.0)
        return (float(dofs[idx]), float(dofs[idx + 1]), float(dofs[idx + 2]))

    def get_beam_internal(dofs: np.ndarray, beam_idx: int) -> tuple[float, float]:
        base = 3 * K + 2 * beam_idx
        return (float(dofs[base]), float(dofs[base + 1]))

    # ------------------------------------------------------------------
    # Build a PrbBeamState for each beam and compute energy/gradient
    # ------------------------------------------------------------------
    def _beam_thetas(dofs: np.ndarray, j: int) -> np.ndarray:
        """Return the 4 segment angles for beam j, given global DOFs."""
        bg = beam_geoms[j]
        neck = bg["neck"]
        alpha = bg["alpha"]

        # Root/tip body rotations
        _, _, dtheta_a = get_body_dof(dofs, neck.body_a)
        _, _, dtheta_b = get_body_dof(dofs, neck.body_b)

        # Fixed-guided BCs: first seg = alpha + body_a_rotation,
        #                   last seg  = alpha + body_b_rotation
        t0 = alpha + dtheta_a
        t3 = alpha + dtheta_b
        t1, t2 = get_beam_internal(dofs, j)
        return np.array([t0, t1, t2, t3])

    def _beam_spring_energy(dofs: np.ndarray, j: int) -> float:
        bg = beam_geoms[j]
        model_segs = prb_model.segments
        L = bg["L"]
        EI = bg["EI"]
        thetas = _beam_thetas(dofs, j)

        beam = PrbBeamState(
            thetas=thetas,
            lengths=model_segs[:, 0] * L,
            theta0=bg["alpha"],
            length0=L,
            EI=EI,
            model=prb_model,
        )
        return beam.spring_energy()

    # ------------------------------------------------------------------
    # Compute world tip position for beam j given body DOFs
    # ------------------------------------------------------------------
    def _beam_tip_world(dofs: np.ndarray, j: int) -> tuple[float, float]:
        bg = beam_geoms[j]
        neck = bg["neck"]
        root0 = bg["root0"]
        tip0 = bg["tip0"]

        dof_a = get_body_dof(dofs, neck.body_a)
        dof_b = get_body_dof(dofs, neck.body_b)
        centroid_a = bg["neck"]  # placeholder — get from body
        centroid_a_xy = (
            float(bodies_by_id[neck.body_a].polygon.centroid.x),
            float(bodies_by_id[neck.body_a].polygon.centroid.y),
        )
        centroid_b_xy = (
            float(bodies_by_id[neck.body_b].polygon.centroid.x),
            float(bodies_by_id[neck.body_b].polygon.centroid.y),
        )
        # Current world position of root and tip attachments
        root_world = _apply_body_transform(root0, centroid_a_xy, dof_a)
        tip_world = _apply_body_transform(tip0, centroid_b_xy, dof_b)
        return root_world, tip_world

    # ------------------------------------------------------------------
    # Objective: total spring energy - force work
    # ------------------------------------------------------------------
    def _intended_dir(spec) -> np.ndarray:
        dof = spec.motion.intended_dof
        if dof == "x":
            return np.array([1.0, 0.0])
        if dof == "y":
            return np.array([0.0, 1.0])
        # theta_z: treat as x for now
        return np.array([1.0, 0.0])

    def _total_energy(dofs: np.ndarray, force_dir: np.ndarray, F: float) -> float:
        U = 0.0
        for j in range(M):
            U += _beam_spring_energy(dofs, j)

        # Work done by external force on the output body centroid
        # Find output body (first one with is_output=True)
        if output_ids:
            out_id = next(iter(output_ids))
            out_start = body_dof_start[out_id]
            if out_start is not None:
                dx_out = dofs[out_start]
                dy_out = dofs[out_start + 1]
                U -= F * (force_dir[0] * dx_out + force_dir[1] * dy_out)
        return U

    # ------------------------------------------------------------------
    # Constraints: loop-closure for each beam
    # Loop closure: PRB tip (relative to root) must match world tip - world root
    # ------------------------------------------------------------------
    def _make_constraints(force_dir: np.ndarray) -> list[dict]:
        cons = []
        for j in range(M):
            bg = beam_geoms[j]
            L = bg["L"]

            def _ceq_x(dofs, j=j, bg=bg, L=L):
                thetas = _beam_thetas(dofs, j)
                # PRB tip in beam frame (root at origin)
                x_prb = float(np.sum(
                    prb_model.segments[:, 0] * L * np.cos(thetas)
                ))
                root_w, tip_w = _beam_tip_world(dofs, j)
                return x_prb - (tip_w[0] - root_w[0])

            def _ceq_y(dofs, j=j, bg=bg, L=L):
                thetas = _beam_thetas(dofs, j)
                y_prb = float(np.sum(
                    prb_model.segments[:, 0] * L * np.sin(thetas)
                ))
                root_w, tip_w = _beam_tip_world(dofs, j)
                return y_prb - (tip_w[1] - root_w[1])

            cons.append({'type': 'eq', 'fun': _ceq_x})
            cons.append({'type': 'eq', 'fun': _ceq_y})
        return cons

    # ------------------------------------------------------------------
    # Initial guess: beams at undeflected state, bodies undeflected
    # ------------------------------------------------------------------
    dofs0 = np.zeros(n_dofs)
    # Initialize beam internal angles to match undeflected beam axis
    for j, bg in enumerate(beam_geoms):
        alpha = bg["alpha"]
        base = 3 * K + 2 * j
        dofs0[base] = alpha      # t1
        dofs0[base + 1] = alpha  # t2

    def _run_solve(force_dir: np.ndarray, F: float) -> tuple[np.ndarray, bool]:
        constraints = _make_constraints(force_dir)

        result = scipy.optimize.minimize(
            lambda d: _total_energy(d, force_dir, F),
            dofs0.copy(),
            method='SLSQP',
            constraints=constraints,
            options={'ftol': 1e-10, 'maxiter': 1000, 'disp': False},
        )
        return result.x, result.success

    force_dir_intended = _intended_dir(spec)
    force_dir_parasitic = np.array([-force_dir_intended[1], force_dir_intended[0]])

    # ------------------------------------------------------------------
    # Solve for intended compliance
    # ------------------------------------------------------------------
    sol_i, conv_i = _run_solve(force_dir_intended, load_n)

    # Extract output body displacement in intended direction
    def _output_displacement(sol: np.ndarray, direction: np.ndarray) -> float:
        if not output_ids:
            return 0.0
        out_id = next(iter(output_ids))
        out_start = body_dof_start[out_id]
        if out_start is None:
            return 0.0
        dx = sol[out_start]
        dy = sol[out_start + 1]
        return float(direction[0] * dx + direction[1] * dy)

    u_intended = _output_displacement(sol_i, force_dir_intended)
    intended_compliance = u_intended / load_n if load_n != 0 else 0.0

    # ------------------------------------------------------------------
    # Solve for parasitic compliance
    # ------------------------------------------------------------------
    sol_p, conv_p = _run_solve(force_dir_parasitic, load_n)
    u_parasitic = _output_displacement(sol_p, force_dir_parasitic)
    parasitic_compliance = u_parasitic / load_n if load_n != 0 else 0.0

    # ------------------------------------------------------------------
    # Amplification: ratio of output displacement to input displacement
    # For parallel-blade (amplification_ratio=1): output == input body
    # We report output_centroid_disp / actuator_pad_disp approximation.
    # For now, amplification = 1.0 (same body = output).
    # ------------------------------------------------------------------
    achieved_amplification = 1.0  # will be improved in v1.5 when actuator pad is a separate body

    converged = bool(conv_i and conv_p)

    return KinetostaticResult(
        intended_compliance=float(intended_compliance),
        parasitic_compliance=float(abs(parasitic_compliance)),
        achieved_amplification=achieved_amplification,
        converged=converged,
    )
