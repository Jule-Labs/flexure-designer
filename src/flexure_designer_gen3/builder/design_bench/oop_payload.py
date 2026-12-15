"""Out-of-plane payload modes of a reducer's output platform (design-bench amendment 17, 2026-11-11).

The in-plane payload gate (amendment 16) cannot see that a plate 3 mm deep carrying an objective whose centre
of gravity sits 30 mm above the stage rocks at 35 Hz. This module builds the out-of-plane stiffness of the
beam model with the input held and the mounts grounded, puts the payload on the output platform as a RIGID
BODY (mass, centre of gravity above the plate face, cylinder inertia) and solves the generalized eigenproblem
of the 6 x 6 platform stiffness against the payload mass matrix.

Model (what is and is not in it; the scorecard says the same):
  * Stiffness: the 3D frame of ``oop_frame`` (planar model lifted to 6 DOF per node) with TWO changes made here.
    (1) Timoshenko shear in the out-of-plane bending of every flexure: Phi = 12 E I / (kappa G A L^2),
    kappa = 5/6. ``oop_frame`` is Euler-Bernoulli only, which overstates the stiffness of short deep flexures
    (a 5 mm hinge in a 10 mm deep plate is 10 to 20 percent shear-governed). (2) Torsion constant of a
    rectangle with the thin-section correction J = t^3 h (1/3 - 0.21 (t/h)(1 - t^4/(12 h^4))); ``oop_frame``
    uses t^3 h / 3, which overstates J by up to 6 percent at t/h = 0.1 and more for thick blades.
    Rigid stubs (the lowering's stand-in for rigid bodies and clamped blade roots) are made rigid out of plane
    at ANY depth: ``oop_frame`` gives them I_op = I_z, which is a 1000 x blade stiffness in plane but becomes
    soft against a deep blade (t = 0.35, h = 20 gives a blade I_op 3000 x its I_z).
  * Not modelled (limits of the beam model, not corrected): where a rigid body overlaps a flexure the free
    length is shorter than modelled (Q-BEAM-FLEXURE-OVERLAP), which makes the real plate STIFFER out of plane,
    so this error is on the safe side; plate bending of the platform itself and of the lever arms is ignored
    (rigid), which is on the unsafe side for the lever arms (40 mm arms of a 3 mm plate are not rigid out of
    plane); no warping torsion; no preload; linear small displacement.
  * Mass: the payload (mass, CG on the platform centre at ``depth/2 + cg_above_face`` from the plate mid-plane,
    solid cylinder of diameter D and length Lc with its axis along the in-plane motion axis), plus the output
    platform's own plate mass (rho x w x h x depth, cuboid inertia) when the output body is a determinable
    rectangle. The moving levers and couplers carry no mass (they are mostly stationary with the input held,
    and in-plane the same convention is used).
  * Boundary conditions: mounts and pivot-grounded nodes as the in-plane solve (a node fixed in x and y also
    gets z fixed; a full clamp gets rx, ry fixed). The input node is held along its drive axis only (a screw
    tip pushes; it does not hold the lever in z). ``hold_input_all`` clamps all six DOF of the input node and is
    reported as a comparison.
  * Modes: all six rigid-body-payload modes are computed; a mode counts as OUT-OF-PLANE when more than half of
    its stiffness energy sits in (uz, rx, ry). The in-plane and out-of-plane blocks of a planar frame do not
    couple in the stiffness, but they do couple through the mass when the CG is above the plane (a tilt moves
    the CG sideways), which is why the full 6 x 6 problem is solved.
Units: N, mm, tonne (so N/mm / tonne = 1/s^2); frequencies in Hz.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
import scipy.linalg

_KAPPA = 5.0 / 6.0                 # Timoshenko shear coefficient, rectangular section
_STUB_OOP_FACTOR = 1.0e5           # rigid stub out-of-plane I_op = this x the largest blade I_op in the model
_DOF = ("ux", "uy", "uz", "rx", "ry", "rz")
_OOP = (2, 3, 4)                   # uz, rx, ry within a node's 6 DOF
_REF_STIFFNESS_NAME = {2: "z translation", 3: "rotation about x", 4: "rotation about y"}


def rect_torsion_constant(t: float, h: float) -> float:
    """St Venant torsion constant of a t x h rectangle (any order); thin-section series, error < 1 percent for h/t >= 2."""
    a, b = (min(t, h), max(t, h))
    return a ** 3 * b * (1.0 / 3.0 - 0.21 * (a / b) * (1.0 - a ** 4 / (12.0 * b ** 4)))


def _sections(elements, nu: float) -> list[dict]:
    """Per element: E, A, Iz, Iop, GJ, shear area (None for a rigid stub, which is rigid out of plane)."""
    blade_iops = []
    out: list[dict] = []
    for e in elements:
        E, A, Iz = float(e.E_mpa), float(e.area_mm2), float(e.inertia_mm4)
        G = E / (2.0 * (1.0 + nu))
        if e.family == "rigid_stub":
            out.append({"E": E, "A": A, "Iz": Iz, "G": G, "stub": True})
            continue
        n = max(1, int(getattr(e, "blade_count", 1) or 1))
        A1, I1 = A / n, Iz / n
        t = math.sqrt(12.0 * I1 / A1)          # in-plane thickness
        h = A1 / t                             # out-of-plane depth
        Iop = n * t * h ** 3 / 12.0
        J = n * rect_torsion_constant(t, h)
        blade_iops.append(Iop)
        out.append({"E": E, "A": A, "Iz": Iz, "G": G, "stub": False, "Iop": Iop, "GJ": G * J, "As": _KAPPA * A})
    big = _STUB_OOP_FACTOR * (max(blade_iops) if blade_iops else 1.0)
    for s in out:
        if s["stub"]:
            s["Iop"] = max(s["Iz"], big)
            s["GJ"] = s["G"] * s["Iop"]
            s["As"] = None
    return out


def _local_k(s: dict, L: float) -> np.ndarray:
    """12 x 12 local stiffness: Euler-Bernoulli in plane (as oop_frame), Timoshenko out of plane, St Venant torsion."""
    E, A, Iz, Iop, GJ = s["E"], s["A"], s["Iz"], s["Iop"], s["GJ"]
    k = np.zeros((12, 12))
    a = E * A / L
    t = GJ / L
    k[0, 0] = a; k[0, 6] = -a; k[6, 0] = -a; k[6, 6] = a
    k[3, 3] = t; k[3, 9] = -t; k[9, 3] = -t; k[9, 9] = t
    b1 = 12 * E * Iz / L ** 3; b2 = 6 * E * Iz / L ** 2; b3 = 4 * E * Iz / L; b4 = 2 * E * Iz / L
    for i, j, v in [(1, 1, b1), (1, 5, b2), (1, 7, -b1), (1, 11, b2), (5, 5, b3), (5, 7, -b2),
                    (5, 11, b4), (7, 7, b1), (7, 11, -b2), (11, 11, b3)]:
        k[i, j] = v; k[j, i] = v
    phi = 0.0 if s["As"] is None else 12.0 * E * Iop / (s["G"] * s["As"] * L ** 2)
    d = 1.0 + phi
    c1 = 12 * E * Iop / (L ** 3 * d); c2 = 6 * E * Iop / (L ** 2 * d)
    c3 = (4.0 + phi) * E * Iop / (L * d); c4 = (2.0 - phi) * E * Iop / (L * d)
    for i, j, v in [(2, 2, c1), (2, 4, -c2), (2, 8, -c1), (2, 10, -c2), (4, 4, c3), (4, 8, c2),
                    (4, 10, c4), (8, 8, c1), (8, 10, c2), (10, 10, c3)]:
        k[i, j] = v; k[j, i] = v
    return k


def assemble_k(model, nu: float = 0.3) -> tuple[np.ndarray, dict[str, int]]:
    """Global 6-DOF-per-node stiffness of the lowered 2D model with shear / torsion / rigid-stub fixes (see module doc)."""
    from flexure_designer_gen3.builder import oop_frame as of  # noqa: PLC0415
    dm = {n.name: 6 * i for i, n in enumerate(model.nodes)}
    pos = {n.name: (n.x_mm, n.y_mm) for n in model.nodes}
    K = np.zeros((6 * len(model.nodes),) * 2)
    secs = _sections(model.elements, nu)
    for e, s in zip(model.elements, secs):
        xa, ya = pos[e.node_a]; xb, yb = pos[e.node_b]
        L = math.hypot(xb - xa, yb - ya)
        if L <= 1e-9:
            raise ValueError(f"zero-length element {e.name}")
        T = of._transform_3d((xb - xa) / L, (yb - ya) / L)
        k = T.T @ _local_k(s, L) @ T
        ia, ib = dm[e.node_a], dm[e.node_b]
        idx = list(range(ia, ia + 6)) + list(range(ib, ib + 6))
        K[np.ix_(idx, idx)] += k
    for sp in getattr(model, "pivot_moment_springs", ()) or ():
        K[dm[sp.node_id] + 5, dm[sp.node_id] + 5] += float(sp.K_theta)
    return K, dm


def condense_to_node(K: np.ndarray, dm: dict[str, int], node: str, fixed: set[int]) -> np.ndarray:
    """6 x 6 stiffness at ``node`` with every other free DOF condensed out. Rows and columns of the node's own
    fixed DOFs are zero in the result (a held DOF carries no free motion)."""
    n = K.shape[0]
    free = np.array([i for i in range(n) if i not in fixed])
    pos = {int(g): i for i, g in enumerate(free)}
    keep_d = [d for d in range(6) if dm[node] + d in pos]
    ki = [pos[dm[node] + d] for d in keep_d]
    ks = set(ki)
    rest = [i for i in range(len(free)) if i not in ks]
    Kf = K[np.ix_(free, free)]
    Kkk = Kf[np.ix_(ki, ki)]
    if rest:
        Kkr = Kf[np.ix_(ki, rest)]
        Krr = Kf[np.ix_(rest, rest)]
        Kkk = Kkk - Kkr @ np.linalg.solve(Krr, Kkr.T)
    out = np.zeros((6, 6))
    out[np.ix_(keep_d, keep_d)] = Kkk
    return out


def _skew(r: np.ndarray) -> np.ndarray:
    return np.array([[0.0, -r[2], r[1]], [r[2], 0.0, -r[0]], [-r[1], r[0], 0.0]])


def rigid_body_mass(m_tonne: float, inertia_cg: np.ndarray, r: np.ndarray) -> np.ndarray:
    """6 x 6 mass matrix at a node of a rigid body whose CG is at ``r`` from the node (mm); inertia about the CG
    (tonne mm^2, 3 x 3, global axes). Node DOF order (u, theta); v_cg = u + theta x r."""
    S = _skew(np.asarray(r, float))
    M = np.zeros((6, 6))
    M[:3, :3] = m_tonne * np.eye(3)
    M[:3, 3:] = -m_tonne * S
    M[3:, :3] = m_tonne * S
    M[3:, 3:] = inertia_cg + m_tonne * (S @ S.T)
    return M


def cylinder_inertia(m_tonne: float, diameter_mm: float, length_mm: float, axis: int) -> np.ndarray:
    """Solid cylinder, axis along global axis 0 (x) or 1 (y): I_axis = m D^2 / 8, I_perp = m (3 D^2 / 4 + L^2) / 12."""
    ia = m_tonne * diameter_mm ** 2 / 8.0
    ip = m_tonne * (0.75 * diameter_mm ** 2 + length_mm ** 2) / 12.0
    d = [ip, ip, ip]
    d[axis] = ia
    return np.diag(d)


def cuboid_inertia(m_tonne: float, wx: float, wy: float, wz: float) -> np.ndarray:
    return np.diag([m_tonne * (wy ** 2 + wz ** 2) / 12.0, m_tonne * (wx ** 2 + wz ** 2) / 12.0,
                    m_tonne * (wx ** 2 + wy ** 2) / 12.0])


@dataclass
class OopPayloadResult:
    f_oop_hz: float | None                    # lowest out-of-plane mode
    modes: list[dict] = field(default_factory=list)      # all six: hz, oop_energy_frac, dominant, shares
    k_centre: dict = field(default_factory=dict)         # 'z' N/mm, 'rx','ry' N mm/rad at the platform centre, mid-plane
    centre_xy: tuple = (0.0, 0.0)
    r_node_to_cg: tuple = (0.0, 0.0, 0.0)
    depth_mm: float = 0.0
    platform_mass_kg: float = 0.0
    payload_mass_kg: float = 0.0
    k_pure_diag: dict = field(default_factory=dict)      # uncondensed-in-mass diagonal terms at the node (reference)


def oop_payload_modes(comp, *, payload_kg: float, cg_above_face_mm: float, diameter_mm: float, length_mm: float,
                      axis: str, depth_mm: float, density_kg_m3: float, platform_rect=None,
                      hold_input_all: bool = False, nu: float = 0.3,
                      cg_along_axis_mm: float = 0.0) -> OopPayloadResult:
    """Lowest out-of-plane payload mode of ``comp`` with the input held and the mounts grounded (module doc).

    ``cg_along_axis_mm`` (default 0) shifts the payload CG from the platform centre along the in-plane motion axis
    (signed; the caller evaluates both signs). The full 6 x 6 mass matrix carries it, so it couples the out-of-plane
    rocking about the perpendicular in-plane axis to z and the in-plane yaw to the motion-axis translation.

    ``platform_rect`` = (w_x, h_y, instance_id) from ``evaluate._output_body_rect`` or None. Raises on a model
    that does not lower or whose output / input node cannot be found."""
    from flexure_designer_gen3.builder import oop_frame as of  # noqa: PLC0415
    from flexure_designer_gen3.builder.lowering import lower_composition_to_model  # noqa: PLC0415
    from flexure_designer_gen3.nonlinear_compiler import get_pivot_grounded_dofs  # noqa: PLC0415

    lo = lower_composition_to_model(comp)
    model = lo.model
    fixed2 = list(dict.fromkeys(list(lo.fixed_dofs) + list(get_pivot_grounded_dofs(model))))
    K, dm = assemble_k(model, nu)
    onode = lo.output_dof[0]
    inode, idof = lo.input_dof
    if not onode or not inode:
        raise RuntimeError("input or output anchor did not resolve to a model node")
    fixed = {dm[n] + d for n, d in of._fixed_dofs_3d(fixed2)}
    if hold_input_all:
        fixed |= {dm[inode] + d for d in range(6)}
    else:
        fixed.add(dm[inode] + {0: 0, 1: 1}[idof])
    Kn = condense_to_node(K, dm, onode, fixed)
    Kn = 0.5 * (Kn + Kn.T)

    pos = {n.name: (n.x_mm, n.y_mm) for n in model.nodes}
    ox, oy = pos[onode]
    outs = [a for a in comp.anchors if a.role == "output"]
    cx, cy = outs[0].x_mm, outs[0].y_mm
    if platform_rect is not None:
        body = next((m for m in comp.modules if m.instance_id == platform_rect[2]), None)
        if body is not None and body.module_id == "rigid_island":
            cx, cy = body.x_mm, body.y_mm
    ax = {"x": 0, "y": 1}[axis]
    m_pay = payload_kg * 1e-3                     # tonne
    r_cg = np.array([cx - ox, cy - oy, depth_mm / 2.0 + cg_above_face_mm])
    r_cg[ax] += float(cg_along_axis_mm)           # payload hangs off the platform centre along the motion axis (amendment 18)
    M = rigid_body_mass(m_pay, cylinder_inertia(m_pay, diameter_mm, length_mm, ax), r_cg)
    m_plate = 0.0
    if platform_rect is not None:
        w, h = float(platform_rect[0]), float(platform_rect[1])
        m_plate = density_kg_m3 * 1e-12 * w * h * depth_mm          # tonne
        r_pl = np.array([cx - ox, cy - oy, 0.0])
        M = M + rigid_body_mass(m_plate, cuboid_inertia(m_plate, w, h, depth_mm), r_pl)

    # kinematic transform node <- platform centre (mid-plane), for reporting the 3 x 3 at the centre
    d = np.array([ox - cx, oy - cy, 0.0])        # node relative to centre
    T = np.eye(6)
    T[:3, 3:] = -_skew(d)
    Kc = T.T @ Kn @ T
    k_centre = {"z": float(Kc[2, 2]), "rx": float(Kc[3, 3]), "ry": float(Kc[4, 4])}
    k_diag = {"z": float(Kn[2, 2]), "rx": float(Kn[3, 3]), "ry": float(Kn[4, 4])}

    lam, V = scipy.linalg.eigh(Kn, M)
    modes = []
    for i in range(6):
        v = V[:, i]
        # Kn is block diagonal (in-plane {0,1,5} / out-of-plane {2,3,4}) so the block energies are exact
        e_oop = float(v[list(_OOP)] @ Kn[np.ix_(_OOP, _OOP)] @ v[list(_OOP)])
        e_all = float(v @ Kn @ v)
        frac = e_oop / e_all if e_all > 0 else 0.0
        # which motion carries the stiffness energy, referred to the platform centre (diagonal terms of Kc)
        vc = np.linalg.solve(T, v)
        e = {nm: float(vc[j] ** 2 * Kc[j, j]) for nm, j in (("uz", 2), ("rx", 3), ("ry", 4))}
        tot = sum(e.values()) or 1.0
        shares = {nm: x / tot for nm, x in e.items()}
        dom = max(shares, key=shares.get) if frac > 0.5 else "in-plane"
        hz = math.sqrt(max(float(lam[i]), 0.0)) / (2.0 * math.pi)
        modes.append({"hz": hz, "oop_energy_frac": frac, "dominant": dom, "shares": shares})
    f_oop = next((m["hz"] for m in modes if m["oop_energy_frac"] > 0.5), None)
    return OopPayloadResult(f_oop, modes, k_centre, (cx, cy), tuple(float(x) for x in r_cg), depth_mm,
                            m_plate * 1e3, payload_kg, k_diag)


DOMINANT_TEXT = {
    "uz": "z translation (the whole stage bobbing)",
    "rx": "rocking about the x axis",
    "ry": "rocking about the y axis",
}


def with_plate_depth(comp, depth_mm: float):
    """Copy of ``comp`` with ``out_of_plane_thickness_mm`` set to ``depth_mm`` on every module that has a flexure
    thickness parameter or already carries the key (the plate is one thickness, so every flexure shares it)."""
    import dataclasses  # noqa: PLC0415
    from flexure_designer_gen3.builder.manufacturability_gate import _FLEXURE_THICKNESS_KEYS  # noqa: PLC0415
    mods = []
    for m in comp.modules:
        p = dict(m.parameters or {})
        if "out_of_plane_thickness_mm" in p or any(k in p for k in _FLEXURE_THICKNESS_KEYS):
            p["out_of_plane_thickness_mm"] = float(depth_mm)
            m = dataclasses.replace(m, parameters=p)
        mods.append(m)
    return dataclasses.replace(comp, modules=tuple(mods))
