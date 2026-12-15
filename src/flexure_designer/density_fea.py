import numpy as np
import scipy.sparse as sp
import scipy.sparse.linalg

from flexure_designer.density_grid import GridSpec


def simp_E(rho: float | np.ndarray, E_0: float, E_min: float, p: float = 3.0):
    return E_min + (E_0 - E_min) * np.power(rho, p)


def _plane_stress_D(E: float, nu: float) -> np.ndarray:
    factor = E / (1.0 - nu * nu)
    return factor * np.array([
        [1.0, nu, 0.0],
        [nu, 1.0, 0.0],
        [0.0, 0.0, (1.0 - nu) / 2.0],
    ])


def quad4_element_K(E: float, nu: float, cell_size: float, thickness: float = 1.0) -> np.ndarray:
    """8x8 quad4 element stiffness for a square cell of side `cell_size`.

    Node ordering: [0]=(-1,-1), [1]=(+1,-1), [2]=(+1,+1), [3]=(-1,+1)
    DOF ordering: [u0, v0, u1, v1, u2, v2, u3, v3].
    """
    D = _plane_stress_D(E, nu)
    g = 1.0 / np.sqrt(3.0)
    gauss = [(-g, -g), (+g, -g), (+g, +g), (-g, +g)]
    K = np.zeros((8, 8))
    half = cell_size / 2.0
    detJ = half * half
    for xi, eta in gauss:
        dN_dxi = 0.25 * np.array([-(1 - eta), (1 - eta), (1 + eta), -(1 + eta)])
        dN_deta = 0.25 * np.array([-(1 - xi), -(1 + xi), (1 + xi), (1 - xi)])
        dN_dx = dN_dxi / half
        dN_dy = dN_deta / half
        B = np.zeros((3, 8))
        for k in range(4):
            B[0, 2 * k] = dN_dx[k]
            B[1, 2 * k + 1] = dN_dy[k]
            B[2, 2 * k] = dN_dy[k]
            B[2, 2 * k + 1] = dN_dx[k]
        K += thickness * (B.T @ D @ B) * detJ
    return K


def dof_map(grid: GridSpec) -> tuple[int, int]:
    """Return (n_nodes_x, n_nodes_y). Total DOF = 2 * n_nodes_x * n_nodes_y."""
    return (grid.nx + 1, grid.ny + 1)


def _node_dofs(i: int, j: int, n_nodes_x: int) -> tuple[int, int]:
    """Return (u_dof, v_dof) global indices for node at (i, j)."""
    node_idx = j * n_nodes_x + i
    return (2 * node_idx, 2 * node_idx + 1)


def _element_dofs(ei: int, ej: int, n_nodes_x: int) -> list[int]:
    """Return 8 global DOFs for element at (ei, ej) in node order
    [0]=(ei, ej), [1]=(ei+1, ej), [2]=(ei+1, ej+1), [3]=(ei, ej+1)."""
    nodes = [(ei, ej), (ei + 1, ej), (ei + 1, ej + 1), (ei, ej + 1)]
    dofs: list[int] = []
    for ni, nj in nodes:
        u, v = _node_dofs(ni, nj, n_nodes_x)
        dofs.extend([u, v])
    return dofs


def assemble_K(
    rho: np.ndarray,
    grid: GridSpec,
    E_0: float,
    E_min: float,
    nu: float,
    p: float = 3.0,
    thickness: float = 1.0,
) -> sp.csr_matrix:
    n_nodes_x, n_nodes_y = dof_map(grid)
    n_dof = 2 * n_nodes_x * n_nodes_y
    K_base = quad4_element_K(E=1.0, nu=nu, cell_size=grid.cell_size, thickness=thickness)
    rows: list[int] = []
    cols: list[int] = []
    data: list[float] = []
    for ej in range(grid.ny):
        for ei in range(grid.nx):
            E_eff = simp_E(rho[ej, ei], E_0=E_0, E_min=E_min, p=p)
            K_e = E_eff * K_base
            edofs = _element_dofs(ei, ej, n_nodes_x)
            for a in range(8):
                for b in range(8):
                    rows.append(edofs[a])
                    cols.append(edofs[b])
                    data.append(K_e[a, b])
    return sp.csr_matrix((data, (rows, cols)), shape=(n_dof, n_dof))


def solve_static(
    rho: np.ndarray,
    grid: GridSpec,
    fixed_dofs: list[int],
    f: np.ndarray,
    E_0: float,
    E_min: float,
    nu: float,
    p: float = 3.0,
    thickness: float = 1.0,
) -> tuple[np.ndarray, sp.csr_matrix]:
    """Apply Dirichlet (zero-disp) BC to fixed_dofs, solve K u = f.

    Returns (u, K) -- full vectors with zeros at fixed DOFs.
    """
    K = assemble_K(rho, grid, E_0=E_0, E_min=E_min, nu=nu, p=p, thickness=thickness)
    n_dof = K.shape[0]
    free_mask = np.ones(n_dof, dtype=bool)
    free_mask[fixed_dofs] = False
    free = np.where(free_mask)[0]
    K_ff = K[free][:, free]
    f_f = f[free]
    u_f = sp.linalg.spsolve(K_ff.tocsc(), f_f)
    u = np.zeros(n_dof)
    u[free] = u_f
    return u, K


def compliance_and_sensitivity(
    rho: np.ndarray,
    grid: GridSpec,
    fixed_dofs: list[int],
    f: np.ndarray,
    E_0: float,
    E_min: float,
    nu: float,
    p: float = 3.0,
    thickness: float = 1.0,
) -> tuple[float, np.ndarray]:
    """Compute c = u^T K u and dc/drho via element-wise adjoint.

    For self-adjoint compliance minimization, the adjoint is just u itself,
    so dc/drho_e = -p * rho_e^(p-1) * (E_0 - E_min) * u_e^T K_e^(unit) u_e.
    """
    u, K = solve_static(rho, grid, fixed_dofs, f, E_0=E_0, E_min=E_min, nu=nu, p=p, thickness=thickness)
    c = float(f @ u)
    K_base = quad4_element_K(E=1.0, nu=nu, cell_size=grid.cell_size, thickness=thickness)
    n_nodes_x, _ = dof_map(grid)
    dc = np.zeros_like(rho)
    for ej in range(grid.ny):
        for ei in range(grid.nx):
            edofs = _element_dofs(ei, ej, n_nodes_x)
            u_e = u[edofs]
            ke = u_e @ (K_base @ u_e)
            dc[ej, ei] = -p * (rho[ej, ei] ** (p - 1)) * (E_0 - E_min) * ke
    return c, dc


def stress_field(
    rho: np.ndarray,
    u: np.ndarray,
    grid: GridSpec,
    E_0: float,
    E_min: float,
    nu: float,
    p: float = 3.0,
    thickness: float = 1.0,
) -> np.ndarray:
    """Per-cell von Mises stress for a quad4 plane-stress element grid.

    Stress is evaluated at the element centroid (single Gauss point at
    xi=eta=0) using the SIMP-penalized Young's modulus:

        sigma_e = simp_E(rho_e) * D_unit @ B(0,0) @ u_e

    where D_unit is the plane-stress D for E=1 and B is the strain-displacement
    matrix at the centroid. Returns a (ny, nx) array of von Mises magnitudes
    in the same units as ``E_0``.

    The von Mises magnitude is computed in 2D plane stress as

        sqrt(sigma_x^2 - sigma_x*sigma_y + sigma_y^2 + 3*tau_xy^2)
    """
    n_nodes_x, _ = dof_map(grid)
    half = grid.cell_size / 2.0
    # B-matrix at element centroid (xi=eta=0).
    dN_dxi = 0.25 * np.array([-1.0, 1.0, 1.0, -1.0])
    dN_deta = 0.25 * np.array([-1.0, -1.0, 1.0, 1.0])
    dN_dx = dN_dxi / half
    dN_dy = dN_deta / half
    B = np.zeros((3, 8))
    for k in range(4):
        B[0, 2 * k] = dN_dx[k]
        B[1, 2 * k + 1] = dN_dy[k]
        B[2, 2 * k] = dN_dy[k]
        B[2, 2 * k + 1] = dN_dx[k]
    D_unit = _plane_stress_D(E=1.0, nu=nu)
    DB = D_unit @ B  # (3, 8)
    sigma = np.zeros_like(rho)
    for ej in range(grid.ny):
        for ei in range(grid.nx):
            edofs = _element_dofs(ei, ej, n_nodes_x)
            u_e = u[edofs]
            E_eff = simp_E(rho[ej, ei], E_0=E_0, E_min=E_min, p=p)
            s = E_eff * (DB @ u_e)  # [sigma_x, sigma_y, tau_xy]
            sx, sy, txy = s[0], s[1], s[2]
            sigma[ej, ei] = float(
                np.sqrt(sx * sx - sx * sy + sy * sy + 3.0 * txy * txy)
            )
    return sigma


def p_norm_stress(
    rho: np.ndarray,
    u: np.ndarray,
    grid: GridSpec,
    E_0: float,
    E_min: float,
    nu: float,
    p_simp: float = 3.0,
    p_norm: float = 8.0,
    thickness: float = 1.0,
) -> float:
    """Aggregate per-cell von Mises stress via p-norm.

    Returns ``(sum_e sigma_e^p_norm)^(1/p_norm)``, where the sum runs over
    cells with ``rho > 1e-3`` (void cells contribute negligibly anyway, but
    excluding them avoids underflow when raising small numbers to a high
    power). Higher ``p_norm`` more closely approximates ``max(sigma)``;
    typical values 8-16. Returns 0.0 for an all-void design.
    """
    sigma = stress_field(
        rho, u, grid, E_0=E_0, E_min=E_min, nu=nu, p=p_simp, thickness=thickness,
    )
    mask = rho > 1e-3
    if not np.any(mask):
        return 0.0
    return float((np.sum(sigma[mask] ** p_norm)) ** (1.0 / p_norm))


def mutual_strain_energy_and_sensitivity(
    rho: np.ndarray,
    grid: GridSpec,
    fixed_dofs: list[int],
    f_in: np.ndarray,
    f_d: np.ndarray,
    E_0: float,
    E_min: float,
    nu: float,
    p: float = 3.0,
    thickness: float = 1.0,
    output_spring_k: float = 0.0,
) -> tuple[float, np.ndarray]:
    """Compute MSE = f_d^T u_in and its sensitivity w.r.t. each cell's rho.

    Sigmund 1997 ("On the Design of Compliant Mechanisms Using Topology
    Optimization"). Solves K u_in = f_in and K u_d = f_d on the same K(rho),
    then computes the cross-element sensitivity:

        dMSE/drho_e = -p * rho_e^(p-1) * (E_0 - E_min) * u_d_e^T K_e^(unit) u_in_e

    Derivation: differentiating K u_in = f_in gives du_in/drho = -K^{-1} (dK/drho) u_in,
    so dMSE/drho = f_d^T du_in/drho = -u_d^T (dK/drho) u_in. The negative sign in
    the local-element formula matches the negative sign in the compliance
    self-adjoint sensitivity.

    Sign convention: returns MSE itself (not -MSE). Callers that want to
    maximize MSE should pass a sign flip into their update step.

    Parameters
    ----------
    output_spring_k:
        Liu 2020 fixed output-spring stiffness. When non-zero, the system is
        augmented as ``K_eff = K + k_out * sum_i e_i e_i^T`` for each output
        DOF (i.e. each DOF where ``f_d`` is nonzero). The spring restores
        definiteness at the output port and absorbs unbalanced sensitivity,
        making the OC bisection able to enforce the volume target. The
        sensitivity formula is unchanged because the spring has no
        rho-derivative.
    """
    K = assemble_K(rho, grid, E_0=E_0, E_min=E_min, nu=nu, p=p, thickness=thickness)
    n_dof = K.shape[0]
    if output_spring_k != 0.0:
        # Find output DOFs from the dummy load — exactly the DOFs Liu 2020
        # augments with the artificial spring stiffness.
        out_dofs = np.where(f_d != 0.0)[0]
        if len(out_dofs) > 0:
            # Build a diagonal sparse perturbation; csr/csc both add efficiently.
            diag = np.zeros(n_dof)
            diag[out_dofs] = output_spring_k
            K = K + sp.diags(diag, format="csr")
    free_mask = np.ones(n_dof, dtype=bool)
    free_mask[fixed_dofs] = False
    free = np.where(free_mask)[0]
    K_ff = K[free][:, free].tocsc()
    u_in = np.zeros(n_dof)
    u_d = np.zeros(n_dof)
    u_in[free] = sp.linalg.spsolve(K_ff, f_in[free])
    u_d[free] = sp.linalg.spsolve(K_ff, f_d[free])
    mse = float(f_d @ u_in)
    K_base = quad4_element_K(E=1.0, nu=nu, cell_size=grid.cell_size, thickness=thickness)
    n_nodes_x, _ = dof_map(grid)
    dmse = np.zeros_like(rho)
    for ej in range(grid.ny):
        for ei in range(grid.nx):
            edofs = _element_dofs(ei, ej, n_nodes_x)
            ud_e = u_d[edofs]
            uin_e = u_in[edofs]
            ke = ud_e @ (K_base @ uin_e)
            dmse[ej, ei] = -p * (rho[ej, ei] ** (p - 1)) * (E_0 - E_min) * ke
    return mse, dmse
