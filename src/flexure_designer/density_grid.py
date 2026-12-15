from dataclasses import dataclass
import numpy as np
import scipy.sparse as sp
from skimage import measure
from shapely.geometry import Polygon, Point
from shapely.geometry import Polygon as ShapelyPolygon
from shapely.prepared import prep


@dataclass(frozen=True)
class GridSpec:
    """Uniform 2D grid covering [x_min, x_max] x [y_min, y_max] with given cell size.

    Density array shape is (ny, nx) where rho[j, i] corresponds to cell at
    column i, row j; cell center is at (x_min + (i + 0.5) * cell_size,
    y_min + (j + 0.5) * cell_size). Row-major (numpy default).
    """
    x_min: float
    x_max: float
    y_min: float
    y_max: float
    cell_size: float

    @property
    def nx(self) -> int:
        return int(round((self.x_max - self.x_min) / self.cell_size))

    @property
    def ny(self) -> int:
        return int(round((self.y_max - self.y_min) / self.cell_size))

    def cell_center(self, i: int, j: int) -> tuple[float, float]:
        return (self.x_min + (i + 0.5) * self.cell_size,
                self.y_min + (j + 0.5) * self.cell_size)


def rasterize_polygon(poly: Polygon, grid: GridSpec) -> np.ndarray:
    """Rasterize a Shapely polygon to a density array on `grid`.

    Each cell is 1.0 if its centroid is inside the polygon, else 0.0.
    """
    rho = np.zeros((grid.ny, grid.nx), dtype=np.float64)
    prepared = prep(poly)
    for j in range(grid.ny):
        for i in range(grid.nx):
            x, y = grid.cell_center(i, j)
            if prepared.contains(Point(x, y)):
                rho[j, i] = 1.0
    return rho


def build_fixed_mask(grid: GridSpec, fixed_polys: list[Polygon]) -> np.ndarray:
    mask = np.zeros((grid.ny, grid.nx), dtype=bool)
    for poly in fixed_polys:
        prepared = prep(poly)
        for j in range(grid.ny):
            for i in range(grid.nx):
                x, y = grid.cell_center(i, j)
                if prepared.contains(Point(x, y)):
                    mask[j, i] = True
    return mask


def helmholtz_filter(field: np.ndarray, grid: GridSpec, r_min: float) -> np.ndarray:
    """Apply Helmholtz PDE filter:  -r^2 nabla^2 rho_tilde + rho_tilde = rho.

    Uses 5-point Laplacian with Neumann BCs. r = r_min / (2*sqrt(3)) per Lazarov & Sigmund 2011.
    """
    nx, ny = grid.nx, grid.ny
    h = grid.cell_size
    r = r_min / (2.0 * np.sqrt(3.0))
    n = nx * ny
    rows, cols, data = [], [], []
    coef = r * r / (h * h)
    for j in range(ny):
        for i in range(nx):
            idx = j * nx + i
            n_neighbors = 0
            for di, dj in [(-1, 0), (1, 0), (0, -1), (0, 1)]:
                ni, nj = i + di, j + dj
                if 0 <= ni < nx and 0 <= nj < ny:
                    rows.append(idx)
                    cols.append(nj * nx + ni)
                    data.append(-coef)
                    n_neighbors += 1
            rows.append(idx)
            cols.append(idx)
            data.append(1.0 + n_neighbors * coef)
    A = sp.csr_matrix((data, (rows, cols)), shape=(n, n))
    rhs = field.flatten()
    sol = sp.linalg.spsolve(A.tocsc(), rhs)
    return sol.reshape(ny, nx)


def heaviside_projection(
    rho: np.ndarray, beta: float, eta: float = 0.5
) -> np.ndarray:
    """Smoothed Heaviside projection (Wang/Lazarov/Sigmund 2011 eq. 5).

    Maps the (filtered) density field to a near-binary projected field for
    use with β-continuation: at small β the map is nearly identity, at
    large β it approaches a step at ``eta``. Endpoints are exact:
    ``H(0) = 0`` and ``H(1) = 1`` for any ``beta > 0``.
    """
    num = np.tanh(beta * eta) + np.tanh(beta * (rho - eta))
    den = np.tanh(beta * eta) + np.tanh(beta * (1 - eta))
    return num / den


def heaviside_derivative(
    rho: np.ndarray, beta: float, eta: float = 0.5
) -> np.ndarray:
    """Derivative ``dH/drho`` for the chain-rule sensitivity transform.

    Companion to :func:`heaviside_projection`. ``H'(rho) = beta * sech^2(
    beta * (rho - eta)) / (tanh(beta*eta) + tanh(beta*(1-eta)))``.
    """
    sech2 = 1.0 - np.tanh(beta * (rho - eta)) ** 2
    den = np.tanh(beta * eta) + np.tanh(beta * (1 - eta))
    return beta * sech2 / den


def extract_polygon(
    rho: np.ndarray,
    grid: GridSpec,
    threshold: float = 0.5,
    min_island_area: float = 0.0,
    return_multipolygon: bool = False,
):
    """Extract a polygon from the density field.

    Two-stage strategy:

    1. Try marching squares (:func:`skimage.measure.find_contours`). When the
       field is simply connected this gives a smooth curved contour and is
       accurate to ~5 % on the area round-trip.
    2. If that's not applicable (e.g. the field is multiply connected — a
       flexure with internal slot voids — and marching squares produces a
       self-intersecting contour that misrepresents the topology), fall back
       to a cell-rectangle union: build a Shapely box for every solid cell,
       union them, keep the largest piece. This is exact on area but has
       stair-step boundaries; we apply a light Douglas-Peucker simplification
       (tolerance = 0.5·cell_size) to remove obvious orthogonal noise without
       distorting the silhouette.

    Parameters
    ----------
    min_island_area:
        Drop any connected solid component whose area (in the density-field's
        coordinate units) is strictly less than this value. Useful for
        filtering speckles that are larger than a single cell but still
        smaller than any real feature. Defaults to 0.0 (no filtering).
    return_multipolygon:
        If True and more than one component survives the ``min_island_area``
        filter, return them as a :class:`shapely.geometry.MultiPolygon`
        instead of silently keeping only the largest. Defaults to False
        (legacy behaviour: largest component only).

    Returns a Shapely Polygon (largest surviving solid region), a
    MultiPolygon (when ``return_multipolygon=True`` and >1 components
    survive), or None if no cells exceed the threshold / all components are
    below ``min_island_area``.
    """
    from shapely.geometry import box as _box
    from shapely.geometry import MultiPolygon
    from shapely.ops import unary_union

    # NOTE: Stage 1 (marching squares) is only short-circuited when
    # `len(contours) == 1`, so multiply-connected geometry (slot holes,
    # disconnected islands) always falls through to Stage 2. Documented
    # rather than fixed: Stage 2 handles those cases correctly.

    solid_mask = rho > threshold
    if not solid_mask.any():
        return None

    # --- Stage 1: marching squares ------------------------------------------
    # Only trust the contour result if it produces a single closed curve and
    # round-trip area matches the cell-count area to ~10 %. Otherwise we
    # silently fall through to the cell-union path. (We don't want to ship
    # a topology-unaware fallback masquerading as a smooth contour.)
    contours = measure.find_contours(rho, level=threshold)
    h = grid.cell_size
    cell_area = float(solid_mask.sum()) * h * h
    if len(contours) == 1:
        c = contours[0]
        rows, cols = c[:, 0], c[:, 1]
        xs = grid.x_min + (cols + 0.5) * h
        ys = grid.y_min + (rows + 0.5) * h
        if len(xs) >= 4:
            try:
                p = ShapelyPolygon(zip(xs, ys))
                if not p.is_valid:
                    p = p.buffer(0)
                if p.is_valid and p.area > 0:
                    rel_err = abs(p.area - cell_area) / max(cell_area, 1e-9)
                    if rel_err < 0.10 and isinstance(p, ShapelyPolygon):
                        if p.area >= min_island_area:
                            return p
                        return None
            except Exception:
                pass

    # --- Stage 2: cell-rectangle union --------------------------------------
    js, is_ = np.where(solid_mask)
    if len(js) == 0:
        return None
    boxes = [
        _box(
            grid.x_min + i * h,
            grid.y_min + j * h,
            grid.x_min + (i + 1) * h,
            grid.y_min + (j + 1) * h,
        )
        for j, i in zip(js.tolist(), is_.tolist(), strict=False)
    ]
    union = unary_union(boxes)

    # Collect candidate components.
    if isinstance(union, MultiPolygon):
        polys = list(union.geoms)
    elif isinstance(union, ShapelyPolygon):
        polys = [union]
    else:
        return None

    # Filter by min_island_area.
    polys = [p for p in polys if p.area >= min_island_area]
    if not polys:
        return None

    # Light simplification to remove single-pixel jaggies. Tolerance is half
    # the cell size: small enough that no real feature gets shaved, large
    # enough that orthogonal staircase artefacts collapse to straight runs.
    simplified_polys = []
    for p in polys:
        s = p.simplify(0.5 * h, preserve_topology=True)
        if s.is_empty or s.area <= 0 or not isinstance(s, ShapelyPolygon):
            if isinstance(p, ShapelyPolygon):
                simplified_polys.append(p)
        else:
            simplified_polys.append(s)
    if not simplified_polys:
        return None

    if return_multipolygon and len(simplified_polys) > 1:
        return MultiPolygon(simplified_polys)
    # Legacy behaviour: return the largest single polygon.
    return max(simplified_polys, key=lambda g: g.area)
