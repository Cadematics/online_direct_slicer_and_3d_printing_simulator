"""Isogeometric Analysis (IGA) non-planar slicing engine.

Implements a fast, CPU-friendly 2D B-spline IGA engine for interactive web slicing
with two selectable physical modes:

1. ``"conformal_bspline"``:
   Constructs a 2D B-spline surface patch ``z(u, v)`` via Galerkin L2 projection
   shaped by ``amplitude`` and ``frequency``, evaluates exact surface points and
   analytical partial derivatives ``(dS/du, dS/dv)`` to compute exact unit surface
   normals ``n = cross(du, dv) / |cross(du, dv)|``, and stacks ``layer_count``
   conformal curved toolpaths along the surface normal or Z-offset.

2. ``"stress_field"``:
   Solves a lightweight 2D steady scalar Poisson PDE (cantilever deflection /
   thermal stress proxy) on the B-spline domain using Nutils 9.x Galerkin assembly
   (with an algebraically identical SciPy ``BSpline`` Gauss-Legendre Galerkin
   fallback when Nutils is unavailable), evaluates the scalar field ``phi(u, v)``
   and its physical gradient magnitude ``|grad(phi)|``, normalizes ``phi`` to
   ``[0, 1]`` for ``field_val``, and modulates variable extrusion rate ``e_rate``
   by local slope and gradient magnitude.

Toolpaths are extracted with continuous 3D arc-length resampling based on
``step_size`` and smooth travel moves (``is_travel=True``) between layers and
contours, returning the standard ``SliceResponse`` alongside IGA solver metrics.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
import time
from typing import Literal

import numpy as np
from scipy.interpolate import BSpline
from scipy.sparse import csc_matrix, kron as sparse_kron
from scipy.sparse.linalg import spsolve
import trimesh

try:
    import treelog
    from nutils import expression_v2, function, mesh, solver

    HAS_NUTILS = True
except ImportError:
    HAS_NUTILS = False

try:
    from .geometry_loader import (
        load_normalized_mesh,
        rasterize_top_surface_heightfield,
    )
    from .schemas import Segment, SliceMetadata, SliceRequest, SliceResponse
except ImportError:
    from geometry_loader import (
        load_normalized_mesh,
        rasterize_top_surface_heightfield,
    )
    from schemas import Segment, SliceMetadata, SliceRequest, SliceResponse

IGAMode = Literal["planar_standard", "conformal_bspline", "stress_field", "hybrid_planar_iga"]
OffsetMode = Literal["normal", "z"]
PathPattern = Literal["spiral", "raster"]
BackendChoice = Literal["auto", "nutils", "scipy"]

FILAMENT_DIAMETER_MM = 1.75
FILAMENT_AREA_MM2 = math.pi * (FILAMENT_DIAMETER_MM * 0.5) ** 2


@dataclass(frozen=True)
class IGASolveStats:
    """Diagnostics captured from the B-spline IGA assembly and solve step."""

    mode: IGAMode
    backend: Literal["nutils", "scipy"]
    nelems_u: int
    nelems_v: int
    element_count: int
    degree: int
    dof_count: int
    solve_time_ms: float
    total_time_ms: float
    field_min: float
    field_max: float
    grad_max: float


@dataclass(frozen=True)
class IGASliceResult:
    """Bundled slicing response and IGA solver performance diagnostics."""

    response: SliceResponse
    stats: IGASolveStats


@dataclass(frozen=True)
class PatchEvaluation:
    """Exact B-spline surface geometry, analytical tangents, normals, and field."""

    points: np.ndarray  # (N, 3) surface coordinates [x, y, z] in mm
    du: np.ndarray  # (N, 3) analytical dS/du in mm
    dv: np.ndarray  # (N, 3) analytical dS/dv in mm
    normals: np.ndarray  # (N, 3) exact unit normals cross(du, dv) / |cross(du, dv)|
    field_raw: np.ndarray  # (N,) unnormalized scalar field
    grad_mag: np.ndarray  # (N,) physical gradient magnitude |grad(phi)|


def _open_uniform_knots(nelems: int, degree: int) -> np.ndarray:
    """Return an open uniform clamped knot vector on [0, 1] with ``nelems`` spans."""
    interior = np.linspace(0.0, 1.0, nelems + 1, dtype=np.float64)
    return np.concatenate(
        [
            np.zeros(degree, dtype=np.float64),
            interior,
            np.ones(degree, dtype=np.float64),
        ]
    )


def _greville_abscissae(knots: np.ndarray, degree: int) -> np.ndarray:
    """Compute Greville abscissae so B-spline X/Y control nets reproduce identity maps."""
    n_basis = len(knots) - degree - 1
    return np.array(
        [np.mean(knots[i + 1 : i + degree + 1]) for i in range(n_basis)],
        dtype=np.float64,
    )


def _bspline_basis_and_deriv(
    t: np.ndarray, knots: np.ndarray, degree: int
) -> tuple[np.ndarray, np.ndarray]:
    """Evaluate 1D B-spline basis ``B(t)`` and exact analytical derivative ``dB/dt(t)``.

    Uses ``scipy.interpolate.BSpline.design_matrix`` and the exact Cox-de Boor
    derivative recurrence:

        dB_{i,p}(t)/dt = p/(t_{i+p} - t_i) * B_{i,p-1}(t)
                       - p/(t_{i+p+1} - t_{i+1}) * B_{i+1,p-1}(t)
    """
    t_clipped = np.clip(np.asarray(t, dtype=np.float64), 0.0, 1.0)
    n_basis = len(knots) - degree - 1

    basis = BSpline.design_matrix(t_clipped, knots, degree).toarray()
    basis_m1 = BSpline.design_matrix(t_clipped, knots[1:-1], degree - 1).toarray()

    denom_l = knots[degree : degree + n_basis] - knots[:n_basis]
    denom_r = knots[degree + 1 : degree + 1 + n_basis] - knots[1 : n_basis + 1]

    dbasis = np.zeros_like(basis)
    for i in range(n_basis):
        if i > 0 and denom_l[i] > 0.0:
            dbasis[:, i] += (degree / denom_l[i]) * basis_m1[:, i - 1]
        if i < n_basis - 1 and denom_r[i] > 0.0:
            dbasis[:, i] -= (degree / denom_r[i]) * basis_m1[:, i]

    return basis, dbasis


def _gauss_quadrature_1d(
    nelems: int, degree: int, n_quad: int | None = None
) -> tuple[np.ndarray, np.ndarray]:
    """Composite Gauss-Legendre nodes and weights across all knot spans on [0, 1]."""
    nq = n_quad if n_quad is not None else (degree + 2)
    ref_x, ref_w = np.polynomial.legendre.leggauss(nq)
    edges = np.linspace(0.0, 1.0, nelems + 1, dtype=np.float64)
    a = edges[:-1, None]
    b = edges[1:, None]
    half_h = 0.5 * (b - a)
    mid = 0.5 * (a + b)
    nodes = (mid + half_h * ref_x[None, :]).ravel()
    weights = (half_h * ref_w[None, :]).ravel()
    return nodes, weights


class BSplineSurfacePatch:
    """2D tensor-product B-spline surface ``S(u, v) = [x, y, z]`` with scalar field ``phi(u, v)``."""

    def __init__(
        self,
        knots_u: np.ndarray,
        knots_v: np.ndarray,
        degree: int,
        ctrl_x: np.ndarray,
        ctrl_y: np.ndarray,
        ctrl_z: np.ndarray,
        ctrl_phi: np.ndarray,
        patch_width_mm: float,
    ) -> None:
        self.knots_u = knots_u
        self.knots_v = knots_v
        self.degree = degree
        self.ctrl_x = ctrl_x  # (nu, nv)
        self.ctrl_y = ctrl_y  # (nu, nv)
        self.ctrl_z = ctrl_z  # (nu, nv)
        self.ctrl_phi = ctrl_phi  # (nu, nv)
        self.patch_width_mm = patch_width_mm

    def evaluate(self, u: np.ndarray, v: np.ndarray) -> PatchEvaluation:
        """Evaluate exact surface points, analytical ``(du, dv)``, unit normals, ``phi``, and ``|grad(phi)|``."""
        bu, dbu = _bspline_basis_and_deriv(u, self.knots_u, self.degree)
        bv, dbv = _bspline_basis_and_deriv(v, self.knots_v, self.degree)

        x = np.einsum("ni,ij,nj->n", bu, self.ctrl_x, bv)
        y = np.einsum("ni,ij,nj->n", bu, self.ctrl_y, bv)
        z = np.einsum("ni,ij,nj->n", bu, self.ctrl_z, bv)

        dx_du = np.einsum("ni,ij,nj->n", dbu, self.ctrl_x, bv)
        dy_du = np.einsum("ni,ij,nj->n", dbu, self.ctrl_y, bv)
        dz_du = np.einsum("ni,ij,nj->n", dbu, self.ctrl_z, bv)

        dx_dv = np.einsum("ni,ij,nj->n", bu, self.ctrl_x, dbv)
        dy_dv = np.einsum("ni,ij,nj->n", bu, self.ctrl_y, dbv)
        dz_dv = np.einsum("ni,ij,nj->n", bu, self.ctrl_z, dbv)

        points = np.column_stack((x, y, z))
        du = np.column_stack((dx_du, dy_du, dz_du))
        dv = np.column_stack((dx_dv, dy_dv, dz_dv))

        # Exact unit normal: [nx, ny, nz] = cross(du, dv) / |cross(du, dv)|
        cross = np.cross(du, dv)
        cross_norm = np.linalg.norm(cross, axis=1, keepdims=True)
        safe_norm = np.where(cross_norm > 1e-12, cross_norm, 1.0)
        normals = cross / safe_norm

        # Scalar field and physical gradient magnitude |grad_{x,y}(phi)|
        phi = np.einsum("ni,ij,nj->n", bu, self.ctrl_phi, bv)
        dphi_du = np.einsum("ni,ij,nj->n", dbu, self.ctrl_phi, bv)
        dphi_dv = np.einsum("ni,ij,nj->n", bu, self.ctrl_phi, dbv)
        inv_l = 1.0 / max(self.patch_width_mm, 1e-9)
        grad_mag = np.hypot(dphi_du * inv_l, dphi_dv * inv_l)

        return PatchEvaluation(
            points=points,
            du=du,
            dv=dv,
            normals=normals,
            field_raw=phi,
            grad_mag=grad_mag,
        )


def _target_conformal_wave(
    u: np.ndarray, v: np.ndarray, amplitude: float, frequency: float
) -> np.ndarray:
    """Smooth damped conformal wave field defined on parametric domain [0, 1]^2."""
    uu = 2.0 * u - 1.0
    vv = 2.0 * v - 1.0
    r2 = uu * uu + vv * vv
    r = np.sqrt(r2)
    sigma = 0.65
    envelope = np.exp(-0.5 * r2 / (sigma * sigma))
    # Damped radial cosine wave blended with gentle biaxial ripple for clear 3D curvature
    k_r = 2.0 * math.pi * frequency
    return amplitude * (
        0.85 * np.cos(k_r * r) + 0.15 * np.sin(math.pi * frequency * uu) * np.cos(math.pi * frequency * vv)
    ) * envelope


def _pde_source_term(u: np.ndarray, v: np.ndarray, frequency: float) -> np.ndarray:
    """Smooth spatially varying source term f(u, v) for the 2D steady scalar Poisson PDE."""
    return 1.0 + 0.85 * u + 0.55 * np.cos(math.pi * frequency * (v - 0.5))


def _pde_tip_flux(v: np.ndarray, frequency: float) -> np.ndarray:
    """Natural Neumann boundary flux q(v) on the right edge (u = 1)."""
    return 0.45 * (1.0 + 0.35 * np.cos(math.pi * frequency * (v - 0.5)))


def _solve_conformal_nutils(
    nelems_u: int,
    nelems_v: int,
    degree: int,
    amplitude: float,
    frequency: float,
) -> np.ndarray:
    """Compute B-spline height control points via Nutils L2 Galerkin projection."""
    u_edges = np.linspace(0.0, 1.0, nelems_u + 1, dtype=np.float64)
    v_edges = np.linspace(0.0, 1.0, nelems_v + 1, dtype=np.float64)
    n_u = nelems_u + degree
    n_v = nelems_v + degree

    if amplitude == 0.0:
        return np.zeros((n_u, n_v), dtype=np.float64)

    with treelog.set(treelog.NullLog()):
        domain, geom = mesh.rectilinear([u_edges, v_edges])
        ns = expression_v2.Namespace()
        ns.u = geom
        ns.define_for("u", gradient="∇", normal="n", jacobians=("dV", "dS"))
        ns.basis = domain.basis("spline", degree=degree)
        ns.z = function.dotarg("zctrl", ns.basis)

        # Build exact analytical target expression in Nutils Namespace
        ns.uu = "2 u_0 - 1" @ ns
        ns.vv = "2 u_1 - 1" @ ns
        ns.r2 = "uu^2 + vv^2" @ ns
        ns.r = "sqrt(r2 + 1e-30)" @ ns
        ns.env = f"exp(-0.5 r2 / {0.65 * 0.65:.16g})" @ ns
        k_r = 2.0 * math.pi * frequency
        k_xy = math.pi * frequency
        ns.ztarget = (
            f"{amplitude:.16g} (0.85 cos({k_r:.16g} r) "
            f"+ 0.15 sin({k_xy:.16g} uu) cos({k_xy:.16g} vv)) env"
            @ ns
        )

        res = domain.integral("basis_n (z - ztarget) dV" @ ns, degree=2 * degree + 2)
        zctrl = solver.solve_linear("zctrl", res)

    return np.asarray(zctrl, dtype=np.float64).reshape(n_u, n_v)


def _project_heightfield_to_bspline(
    nelems_u: int,
    nelems_v: int,
    degree: int,
    z_quad: np.ndarray,
) -> np.ndarray:
    """L2-project a quadrature-grid heightfield ``z_quad`` onto the 2D B-spline basis."""
    knots_u = _open_uniform_knots(nelems_u, degree)
    knots_v = _open_uniform_knots(nelems_v, degree)
    qu, wu = _gauss_quadrature_1d(nelems_u, degree)
    qv, wv = _gauss_quadrature_1d(nelems_v, degree)

    bu = BSpline.design_matrix(qu, knots_u, degree).toarray()
    bv = BSpline.design_matrix(qv, knots_v, degree).toarray()

    mu = (bu.T * wu) @ bu
    mv = (bv.T * wv) @ bv
    rhs = (bu.T * wu) @ z_quad @ (bv * wv[:, None])
    tmp = np.linalg.solve(mu, rhs)
    return np.asarray(np.linalg.solve(mv, tmp.T).T, dtype=np.float64)


def _solve_conformal_scipy(
    nelems_u: int,
    nelems_v: int,
    degree: int,
    amplitude: float,
    frequency: float,
) -> np.ndarray:
    """Compute B-spline height control points via pure-SciPy Gauss-Legendre L2 projection."""
    n_u = nelems_u + degree
    n_v = nelems_v + degree
    if amplitude == 0.0:
        return np.zeros((n_u, n_v), dtype=np.float64)

    knots_u = _open_uniform_knots(nelems_u, degree)
    knots_v = _open_uniform_knots(nelems_v, degree)
    qu, wu = _gauss_quadrature_1d(nelems_u, degree)
    qv, wv = _gauss_quadrature_1d(nelems_v, degree)

    bu = BSpline.design_matrix(qu, knots_u, degree).toarray()
    bv = BSpline.design_matrix(qv, knots_v, degree).toarray()

    mu = (bu.T * wu) @ bu
    mv = (bv.T * wv) @ bv

    uu_grid, vv_grid = np.meshgrid(qu, qv, indexing="ij")
    target = _target_conformal_wave(uu_grid, vv_grid, amplitude, frequency)
    rhs = (bu.T * wu) @ target @ (bv * wv[:, None])

    # Exploit separability: (Mu kron Mv) vec(Z) = vec(rhs) -> Mu @ Z @ Mv^T = rhs
    tmp = np.linalg.solve(mu, rhs)
    zctrl = np.linalg.solve(mv, tmp.T).T
    return np.asarray(zctrl, dtype=np.float64)


def _solve_stress_pde_nutils(
    nelems_u: int,
    nelems_v: int,
    degree: int,
    frequency: float,
) -> np.ndarray:
    """Solve 2D steady scalar Poisson PDE on the B-spline domain using Nutils Galerkin assembly.

    Governing problem on parametric domain [0, 1]^2:
        -div(grad(phi)) = f(u, v)          in (0, 1)^2
        phi(0, v)       = 0                on left boundary (clamped root / sink)
        dphi/dn(1, v)   = q_tip(v)         on right boundary (tip load / heat flux)
        dphi/dn         = 0                on top/bottom boundaries (free/insulated)
    """
    u_edges = np.linspace(0.0, 1.0, nelems_u + 1, dtype=np.float64)
    v_edges = np.linspace(0.0, 1.0, nelems_v + 1, dtype=np.float64)
    n_u = nelems_u + degree
    n_v = nelems_v + degree

    with treelog.set(treelog.NullLog()):
        domain, geom = mesh.rectilinear([u_edges, v_edges])
        ns = expression_v2.Namespace()
        ns.u = geom
        ns.define_for("u", gradient="∇", normal="n", jacobians=("dV", "dS"))
        ns.basis = domain.basis("spline", degree=degree)
        ns.phi = function.dotarg("lhs", ns.basis)

        k_v = math.pi * frequency
        ns.f = f"1.0 + 0.85 u_0 + 0.55 cos({k_v:.16g} (u_1 - 0.5))" @ ns
        ns.qtip = f"0.45 (1.0 + 0.35 cos({k_v:.16g} (u_1 - 0.5)))" @ ns

        # Enforce homogeneous Dirichlet BC on left boundary u = 0
        sqr_bc = domain.boundary["left"].integral("phi^2 dS" @ ns, degree=2 * degree)
        cons = solver.optimize("lhs", sqr_bc, droptol=1e-12)

        # Galerkin weak form: int(grad(B_n) . grad(phi) - B_n f) dV - int_right(B_n qtip) dS = 0
        res = domain.integral(
            "(∇_i(basis_n) ∇_i(phi) - basis_n f) dV" @ ns, degree=2 * degree + 2
        ) - domain.boundary["right"].integral("basis_n qtip dS" @ ns, degree=2 * degree + 2)
        lhs = solver.solve_linear("lhs", res, constrain=cons)

    return np.asarray(lhs, dtype=np.float64).reshape(n_u, n_v)


def _solve_stress_pde_scipy(
    nelems_u: int,
    nelems_v: int,
    degree: int,
    frequency: float,
) -> np.ndarray:
    """Solve the identical 2D steady scalar Poisson PDE using SciPy BSpline Galerkin assembly."""
    n_u = nelems_u + degree
    n_v = nelems_v + degree
    knots_u = _open_uniform_knots(nelems_u, degree)
    knots_v = _open_uniform_knots(nelems_v, degree)

    qu, wu = _gauss_quadrature_1d(nelems_u, degree)
    qv, wv = _gauss_quadrature_1d(nelems_v, degree)

    bu, dbu = _bspline_basis_and_deriv(qu, knots_u, degree)
    bv, dbv = _bspline_basis_and_deriv(qv, knots_v, degree)

    mu = csc_matrix((bu.T * wu) @ bu)
    ku = csc_matrix((dbu.T * wu) @ dbu)
    mv = csc_matrix((bv.T * wv) @ bv)
    kv = csc_matrix((dbv.T * wv) @ dbv)

    stiff = sparse_kron(ku, mv, format="csc") + sparse_kron(mu, kv, format="csc")

    uu_grid, vv_grid = np.meshgrid(qu, qv, indexing="ij")
    f_vals = _pde_source_term(uu_grid, vv_grid, frequency)
    rhs_2d = (bu.T * wu) @ f_vals @ (bv * wv[:, None])

    # Add natural Neumann flux on u = 1 (only the last u-basis function is nonzero: B_{n_u-1}(1) = 1)
    q_vals = _pde_tip_flux(qv, frequency)
    rhs_2d[-1, :] += (bv.T * wv) @ q_vals

    # Enforce exact Dirichlet BC phi(0, v) = 0 -> DOFs with i = 0 (indices 0..n_v-1) are zero
    free_idx = np.arange(n_v, n_u * n_v)
    k_ff = stiff[free_idx, :][:, free_idx]
    rhs_f = rhs_2d.ravel()[free_idx]

    sol = np.zeros(n_u * n_v, dtype=np.float64)
    sol[free_idx] = spsolve(k_ff, rhs_f)
    return sol.reshape(n_u, n_v)


def _generate_dense_spiral_uv(
    r_min_norm: float,
    r_max_norm: float,
    turns: float,
    dense_step_uv: float,
) -> list[tuple[np.ndarray, np.ndarray]]:
    """Generate a single finely sampled Archimedean spiral in parametric [0, 1]^2."""
    pitch_norm = (r_max_norm - r_min_norm) / max(turns, 1.0)
    b = max(pitch_norm / (2.0 * math.pi), 1e-4)
    theta = max(r_min_norm / b, 0.0)
    theta_max = r_max_norm / b

    thetas: list[float] = [theta]
    while theta < theta_max:
        r = b * theta
        dtheta = dense_step_uv / math.hypot(r, b)
        theta = min(theta + dtheta, theta_max)
        thetas.append(theta)

    theta_arr = np.asarray(thetas, dtype=np.float64)
    r_arr = b * theta_arr
    u = np.clip(0.5 + r_arr * np.cos(theta_arr), 0.0, 1.0)
    v = np.clip(0.5 + r_arr * np.sin(theta_arr), 0.0, 1.0)
    return [(u, v)]


def _generate_dense_raster_uv(
    margin: float,
    line_count: int,
    dense_step_uv: float,
) -> list[tuple[np.ndarray, np.ndarray]]:
    """Generate ordered raster contours across [margin, 1 - margin]^2 for multi-contour slicing."""
    v_lines = np.linspace(margin, 1.0 - margin, max(line_count, 2), dtype=np.float64)
    n_pts = max(int(math.ceil((1.0 - 2.0 * margin) / dense_step_uv)) + 1, 8)
    u_fwd = np.linspace(margin, 1.0 - margin, n_pts, dtype=np.float64)

    contours: list[tuple[np.ndarray, np.ndarray]] = []
    for idx, v_val in enumerate(v_lines):
        u_line = u_fwd if idx % 2 == 0 else u_fwd[::-1]
        v_line = np.full_like(u_line, v_val)
        contours.append((u_line, v_line))
    return contours


def _resample_contour_arc_length(
    patch: BSplineSurfacePatch,
    u_dense: np.ndarray,
    v_dense: np.ndarray,
    step_size: float,
) -> tuple[np.ndarray, np.ndarray]:
    """Resample parametric curve ``(u, v)`` so 3D surface segments have uniform arc length ``~step_size``."""
    dense_eval = patch.evaluate(u_dense, v_dense)
    pts = dense_eval.points
    seg_lens = np.linalg.norm(pts[1:] - pts[:-1], axis=1)
    cum_s = np.concatenate(([0.0], np.cumsum(seg_lens)))
    total_s = float(cum_s[-1])

    if total_s <= 1e-9:
        return u_dense[:2], v_dense[:2]

    n_segs = max(2, int(round(total_s / max(step_size, 0.05))))
    s_uniform = np.linspace(0.0, total_s, n_segs + 1, dtype=np.float64)

    u_resamp = np.clip(np.interp(s_uniform, cum_s, u_dense), 0.0, 1.0)
    v_resamp = np.clip(np.interp(s_uniform, cum_s, v_dense), 0.0, 1.0)
    return u_resamp, v_resamp


def _euler_xyz_matrix(rot_deg: list[float]) -> np.ndarray:
    """Build 3x3 rotation matrix matching Three.js Euler(rx, ry, rz, 'XYZ') = Rx @ Ry @ Rz."""
    rx, ry, rz = np.deg2rad(np.asarray(rot_deg, dtype=np.float64))
    cx, sx = math.cos(rx), math.sin(rx)
    cy, sy = math.cos(ry), math.sin(ry)
    cz, sz = math.cos(rz), math.sin(rz)

    mat_x = np.array([[1.0, 0.0, 0.0], [0.0, cx, -sx], [0.0, sx, cx]], dtype=np.float64)
    mat_y = np.array([[cy, 0.0, sy], [0.0, 1.0, 0.0], [-sy, 0.0, cy]], dtype=np.float64)
    mat_z = np.array([[cz, -sz, 0.0], [sz, cz, 0.0], [0.0, 0.0, 1.0]], dtype=np.float64)
    return mat_x @ mat_y @ mat_z


def _apply_part_transform_to_mesh(
    src_mesh: trimesh.Trimesh,
    req: SliceRequest,
    place_on_bed: bool = True,
) -> trimesh.Trimesh:
    """Apply scale -> Euler XYZ rotation -> optional bed translation to a copy of ``src_mesh``."""
    mesh_copy = src_mesh.copy()
    verts = np.asarray(mesh_copy.vertices, dtype=np.float64)

    scale = np.asarray(req.part_scale, dtype=np.float64)
    verts = verts * scale[None, :]

    rot = _euler_xyz_matrix(req.part_rotation_deg)
    verts = verts @ rot.T

    if place_on_bed:
        cx = 0.5 * req.bed_size_xy
        cy = 0.5 * req.bed_size_xy
        tx, ty, tz = req.part_position
        verts = verts + np.array([cx + tx, cy + ty, tz], dtype=np.float64)[None, :]

    mesh_copy.vertices = verts
    return mesh_copy


def _build_parametric_solid_mesh(req: SliceRequest) -> trimesh.Trimesh:
    """Construct a closed watertight conformal-wave disk solid in local mm (XY centered, bottom at Z=0)."""
    n_theta = 48
    n_rings = 14
    radius = float(req.print_radius)
    base_h = max(req.layer_count * req.layer_height, req.layer_height * 2.0)

    thetas = np.linspace(0.0, 2.0 * math.pi, n_theta, endpoint=False, dtype=np.float64)
    radii = np.linspace(radius / n_rings, radius, n_rings, dtype=np.float64)

    # Top vertices: index 0 is center (0, 0), followed by n_rings * n_theta ring vertices
    top_xy: list[tuple[float, float]] = [(0.0, 0.0)]
    for r in radii:
        for th in thetas:
            top_xy.append((float(r * math.cos(th)), float(r * math.sin(th))))
    top_xy_arr = np.asarray(top_xy, dtype=np.float64)

    u_norm = np.clip(0.5 + top_xy_arr[:, 0] / max(2.0 * radius, 1e-6), 0.0, 1.0)
    v_norm = np.clip(0.5 + top_xy_arr[:, 1] / max(2.0 * radius, 1e-6), 0.0, 1.0)
    z_wave = _target_conformal_wave(u_norm, v_norm, req.amplitude, req.frequency)
    z_top = base_h + (z_wave - float(np.min(z_wave)))

    n_top = len(top_xy_arr)
    top_verts = np.column_stack((top_xy_arr, z_top))
    bot_center_idx = n_top
    bot_outer_start = n_top + 1

    outer_xy = top_xy_arr[1 + (n_rings - 1) * n_theta :]
    bot_verts = np.vstack(
        [
            np.array([[0.0, 0.0, 0.0]], dtype=np.float64),
            np.column_stack((outer_xy, np.zeros(n_theta, dtype=np.float64))),
        ]
    )
    vertices = np.vstack([top_verts, bot_verts])

    faces: list[tuple[int, int, int]] = []
    # Inner top fan around center (0)
    for j in range(n_theta):
        jn = (j + 1) % n_theta
        faces.append((0, 1 + j, 1 + jn))

    # Concentric top quads
    for ri in range(n_rings - 1):
        r0 = 1 + ri * n_theta
        r1 = 1 + (ri + 1) * n_theta
        for j in range(n_theta):
            jn = (j + 1) % n_theta
            faces.append((r0 + j, r1 + j, r1 + jn))
            faces.append((r0 + j, r1 + jn, r0 + jn))

    # Cylindrical side skirt connecting bottom outer ring to top outer ring
    top_outer_start = 1 + (n_rings - 1) * n_theta
    for j in range(n_theta):
        jn = (j + 1) % n_theta
        b0 = bot_outer_start + j
        b1 = bot_outer_start + jn
        t0 = top_outer_start + j
        t1 = top_outer_start + jn
        faces.append((b0, b1, t1))
        faces.append((b0, t1, t0))

    # Bottom flat disk cap at Z = 0 (downward normal -Z)
    for j in range(n_theta):
        jn = (j + 1) % n_theta
        faces.append((bot_center_idx, bot_outer_start + jn, bot_outer_start + j))

    return trimesh.Trimesh(
        vertices=vertices,
        faces=np.asarray(faces, dtype=np.int64),
        process=True,
    )


def _chain_plane_segments(segs_3d: np.ndarray, tol: float = 1e-2) -> list[np.ndarray]:
    """Stitch unordered 2D intersection segments (K, 2, 3) into ordered XY polyline loops."""
    if segs_3d is None or len(segs_3d) == 0:
        return []

    inv_tol = 1.0 / max(tol, 1e-5)

    def key_of(pt: np.ndarray) -> tuple[int, int]:
        return (int(round(float(pt[0]) * inv_tol)), int(round(float(pt[1]) * inv_tol)))

    adj: dict[tuple[int, int], list[tuple[int, int]]] = {}
    pts_2d = segs_3d[:, :, :2].astype(np.float64, copy=False)
    n_segs = len(pts_2d)

    for idx in range(n_segs):
        k0 = key_of(pts_2d[idx, 0])
        k1 = key_of(pts_2d[idx, 1])
        if k0 == k1:
            continue
        adj.setdefault(k0, []).append((idx, 1))
        adj.setdefault(k1, []).append((idx, 0))

    used = np.zeros(n_segs, dtype=bool)
    chains: list[np.ndarray] = []

    for start_idx in range(n_segs):
        if used[start_idx]:
            continue
        p0 = pts_2d[start_idx, 0]
        p1 = pts_2d[start_idx, 1]
        if key_of(p0) == key_of(p1):
            used[start_idx] = True
            continue

        used[start_idx] = True
        chain: list[np.ndarray] = [p0, p1]

        # Grow forward
        curr_key = key_of(p1)
        while True:
            nxt_edge: tuple[int, int] | None = None
            for cand_idx, end_slot in adj.get(curr_key, ()):
                if not used[cand_idx]:
                    nxt_edge = (cand_idx, end_slot)
                    break
            if nxt_edge is None:
                break
            cand_idx, end_slot = nxt_edge
            used[cand_idx] = True
            next_pt = pts_2d[cand_idx, end_slot]
            chain.append(next_pt)
            curr_key = key_of(next_pt)

        # Grow backward if open chain
        if key_of(chain[0]) != key_of(chain[-1]):
            front: list[np.ndarray] = []
            curr_key = key_of(chain[0])
            while True:
                nxt_edge = None
                for cand_idx, end_slot in adj.get(curr_key, ()):
                    if not used[cand_idx]:
                        nxt_edge = (cand_idx, end_slot)
                        break
                if nxt_edge is None:
                    break
                cand_idx, end_slot = nxt_edge
                used[cand_idx] = True
                prev_pt = pts_2d[cand_idx, end_slot]
                front.append(prev_pt)
                curr_key = key_of(prev_pt)
            if front:
                front.reverse()
                chain = front + chain

        if len(chain) >= 2:
            chains.append(np.asarray(chain, dtype=np.float64))

    return chains


def _resample_polyline_2d(pts: np.ndarray, step_size: float) -> np.ndarray:
    """Resample a 2D polyline while preserving corners and capping excessive micro-segments."""
    if len(pts) <= 2:
        return pts

    # Keep vertices that form sharp corners (> 22 deg) or exceed ~0.5 * step_size
    min_step = max(step_size * 0.45, 0.25)
    max_step = max(step_size * 1.5, 0.75)

    filtered: list[np.ndarray] = [pts[0]]
    for i in range(1, len(pts) - 1):
        prev_pt = filtered[-1]
        curr_pt = pts[i]
        next_pt = pts[i + 1]
        v1 = curr_pt - prev_pt
        v2 = next_pt - curr_pt
        l1 = float(np.hypot(v1[0], v1[1]))
        l2 = float(np.hypot(v2[0], v2[1]))
        if l1 < 1e-6:
            continue
        is_corner = False
        if l2 > 1e-6:
            cos_a = float(np.dot(v1, v2)) / (l1 * l2)
            if cos_a < 0.925:  # ~22 deg bend
                is_corner = True
        if is_corner or l1 >= min_step:
            filtered.append(curr_pt)
    filtered.append(pts[-1])

    # Subdivide any long edges exceeding max_step so animation playback is smooth
    out: list[np.ndarray] = [filtered[0]]
    for i in range(len(filtered) - 1):
        a = filtered[i]
        b = filtered[i + 1]
        dist = float(np.hypot(b[0] - a[0], b[1] - a[1]))
        if dist <= 1e-6:
            continue
        if dist > max_step:
            n_sub = max(2, int(math.ceil(dist / max(step_size, 0.3))))
            for k in range(1, n_sub + 1):
                t = k / n_sub
                out.append(a + t * (b - a))
        else:
            out.append(b)
    return np.asarray(out, dtype=np.float64)


def _generate_rectilinear_infill(
    segs_3d: np.ndarray,
    spacing: float,
    inset: float,
    angle_deg: float,
    step_size: float,
) -> list[np.ndarray]:
    """Generate serpentine rectilinear infill polylines inside a planar slice using scanlines."""
    if segs_3d is None or len(segs_3d) == 0:
        return []

    rad = math.radians(angle_deg)
    ca, sa = math.cos(rad), math.sin(rad)
    # Rotate contour edges into scanline frame (by -angle)
    rot_to_scan = np.array([[ca, sa], [-sa, ca]], dtype=np.float64)
    rot_from_scan = np.array([[ca, -sa], [sa, ca]], dtype=np.float64)

    e0 = segs_3d[:, 0, :2] @ rot_to_scan.T
    e1 = segs_3d[:, 1, :2] @ rot_to_scan.T

    y0 = e0[:, 1]
    y1 = e1[:, 1]
    x0 = e0[:, 0]
    x1 = e1[:, 0]

    y_min = float(min(np.min(y0), np.min(y1)))
    y_max = float(max(np.max(y0), np.max(y1)))
    if y_max - y_min <= spacing * 0.5:
        return []

    n_lines = min(120, max(1, int(math.floor((y_max - y_min) / spacing))))
    y_scans = np.linspace(y_min + 0.5 * spacing, y_max - 0.5 * spacing, n_lines, dtype=np.float64)

    max_seg_len = max(step_size * 2.5, 4.0)
    infill_lines: list[np.ndarray] = []

    for scan_idx, ys in enumerate(y_scans):
        # Half-open crossing test avoids double-counting shared polygon vertices
        crosses = ((y0 <= ys) & (ys < y1)) | ((y1 <= ys) & (ys < y0))
        if not np.any(crosses):
            continue
        dy = y1[crosses] - y0[crosses]
        t = (ys - y0[crosses]) / dy
        xs = x0[crosses] + t * (x1[crosses] - x0[crosses])
        xs.sort()

        spans: list[tuple[float, float]] = []
        for k in range(0, len(xs) - 1, 2):
            xa = float(xs[k]) + inset
            xb = float(xs[k + 1]) - inset
            if xb - xa >= max(0.4, inset):
                spans.append((xa, xb))

        if scan_idx % 2 == 1:
            spans = [(xb, xa) for xa, xb in reversed(spans)]

        for xa, xb in spans:
            length = abs(xb - xa)
            n_sub = max(1, int(math.ceil(length / max_seg_len)))
            xs_sub = np.linspace(xa, xb, n_sub + 1, dtype=np.float64)
            ys_sub = np.full_like(xs_sub, ys)
            scan_pts = np.column_stack((xs_sub, ys_sub))
            world_pts = scan_pts @ rot_from_scan.T
            infill_lines.append(world_pts)

    return infill_lines


def _compute_extrusion_metrics(
    nozzle_diameter: float,
    layer_height: float,
    nz: np.ndarray,
    grad_norm: np.ndarray | None = None,
    grad_gain: float = 0.0,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Compute bead width, local perpendicular layer height, and filament e_rate (mm/mm).

    Uses a stadium/obround bead cross-section model. When ``grad_gain > 0`` and
    ``grad_norm`` is provided (in ``[0, 1]``), bead width and extrusion rate are
    gently modulated by the local field gradient / surface slope.
    """
    nominal_width = nozzle_diameter * 1.15
    if grad_norm is not None and grad_gain > 0.0:
        # Smooth modulation in [1 - 0.5*gain, 1 + 0.5*gain]
        mod = 1.0 + grad_gain * (np.clip(grad_norm, 0.0, 1.0) - 0.5)
        width = nominal_width * mod
    else:
        width = np.full_like(nz, nominal_width, dtype=np.float64)

    h_local = np.clip(layer_height * np.clip(nz, 0.2, 1.0), 0.02, np.min(width))
    area_bead = (width - h_local) * h_local + math.pi * (0.5 * h_local) ** 2
    e_rate = area_bead / FILAMENT_AREA_MM2
    return width, h_local, e_rate


class IGAEngine:
    """Real Isogeometric Analysis (IGA) non-planar slicing engine."""

    def __init__(
        self,
        nelems_u: int = 12,
        nelems_v: int = 12,
        degree: int = 2,
        backend: BackendChoice = "auto",
    ) -> None:
        if nelems_u < 4 or nelems_v < 4:
            raise ValueError("nelems_u and nelems_v must be >= 4.")
        if not (1 <= degree <= 4):
            raise ValueError("degree must be in 1..4 for B-spline IGA discretization.")
        if backend == "nutils" and not HAS_NUTILS:
            raise RuntimeError("Nutils backend requested but nutils is not installed.")

        self.nelems_u = nelems_u
        self.nelems_v = nelems_v
        self.degree = degree
        self.backend: Literal["nutils", "scipy"] = (
            "nutils" if (backend == "nutils" or (backend == "auto" and HAS_NUTILS)) else "scipy"
        )

    def build_patch(
        self,
        req: SliceRequest,
        mode: IGAMode = "conformal_bspline",
    ) -> tuple[BSplineSurfacePatch, float]:
        """Assemble and solve the B-spline IGA patch for the requested mode.

        Returns ``(patch, solve_time_ms)``.
        """
        knots_u = _open_uniform_knots(self.nelems_u, self.degree)
        knots_v = _open_uniform_knots(self.nelems_v, self.degree)
        grev_u = _greville_abscissae(knots_u, self.degree)
        grev_v = _greville_abscissae(knots_v, self.degree)

        cx = 0.5 * req.bed_size_xy
        cy = 0.5 * req.bed_size_xy

        # If an uploaded mesh is provided, apply placement scale/rotation before rasterizing its top surface
        uploaded_z_ctrl: np.ndarray | None = None
        patch_width_x = 2.0 * req.print_radius * float(req.part_scale[0])
        patch_width_y = 2.0 * req.print_radius * float(req.part_scale[1])

        t0 = time.perf_counter()
        if req.upload_id:
            raw_mesh = load_normalized_mesh(req.upload_id)
            transformed = _apply_part_transform_to_mesh(raw_mesh, req, place_on_bed=False)
            u_axis, v_axis, z_grid = rasterize_top_surface_heightfield(transformed, grid_n=33)
            from scipy.interpolate import RegularGridInterpolator

            interp = RegularGridInterpolator(
                (u_axis, v_axis),
                z_grid,
                method="linear",
                bounds_error=False,
                fill_value=0.0,
            )
            qu, _ = _gauss_quadrature_1d(self.nelems_u, self.degree)
            qv, _ = _gauss_quadrature_1d(self.nelems_v, self.degree)
            uu_grid, vv_grid = np.meshgrid(qu, qv, indexing="ij")
            z_quad = np.asarray(
                interp(np.stack((uu_grid, vv_grid), axis=-1)),
                dtype=np.float64,
            )
            uploaded_z_ctrl = _project_heightfield_to_bspline(
                self.nelems_u, self.nelems_v, self.degree, z_quad
            )
            extents = np.asarray(transformed.extents, dtype=np.float64)
            max_span = req.bed_size_xy * 0.96
            raw_x = max(float(extents[0]), 4.0)
            raw_y = max(float(extents[1]), 4.0)
            fit_scale = min(1.0, max_span / max(raw_x, raw_y))
            patch_width_x = raw_x * fit_scale
            patch_width_y = raw_y * fit_scale
            part_tx = float(req.part_position[0])
            part_ty = float(req.part_position[1])
            part_tz = float(req.part_position[2])
        else:
            part_tx = float(req.part_position[0])
            part_ty = float(req.part_position[1])
            part_tz = float(req.part_position[2])

        patch_width = max(patch_width_x, patch_width_y)
        x_1d = -0.5 * patch_width_x + patch_width_x * grev_u
        y_1d = -0.5 * patch_width_y + patch_width_y * grev_v
        local_x, local_y = np.meshgrid(x_1d, y_1d, indexing="ij")

        if mode in ("conformal_bspline", "hybrid_planar_iga"):
            if uploaded_z_ctrl is not None:
                z_wave = uploaded_z_ctrl
            elif self.backend == "nutils":
                z_wave = _solve_conformal_nutils(
                    self.nelems_u, self.nelems_v, self.degree, req.amplitude, req.frequency
                ) * float(req.part_scale[2])
            else:
                z_wave = _solve_conformal_scipy(
                    self.nelems_u, self.nelems_v, self.degree, req.amplitude, req.frequency
                ) * float(req.part_scale[2])
            # Convex-hull shift guarantees z(u, v) >= layer_height > 0 everywhere on [0, 1]^2
            local_z = z_wave - float(np.min(z_wave)) + req.layer_height
            ctrl_phi = z_wave
        elif mode == "stress_field":
            if self.backend == "nutils":
                phi_ctrl = _solve_stress_pde_nutils(
                    self.nelems_u, self.nelems_v, self.degree, req.frequency
                )
            else:
                phi_ctrl = _solve_stress_pde_scipy(
                    self.nelems_u, self.nelems_v, self.degree, req.frequency
                )
            if uploaded_z_ctrl is not None:
                local_z = uploaded_z_ctrl - float(np.min(uploaded_z_ctrl)) + req.layer_height
            else:
                phi_min = float(np.min(phi_ctrl))
                phi_max = float(np.max(phi_ctrl))
                phi_span = max(phi_max - phi_min, 1e-12)
                phi_norm = (phi_ctrl - phi_min) / phi_span
                # Deflect the B-spline surface smoothly by the solved PDE field scaled by amplitude
                local_z = req.layer_height + req.amplitude * float(req.part_scale[2]) * phi_norm
            ctrl_phi = phi_ctrl
        else:
            raise ValueError(f"Unsupported IGA mode: {mode!r}")

        # Apply user rotation (for parametric patches; uploaded meshes were already rotated before rasterization)
        if req.upload_id is None and any(abs(a) > 1e-6 for a in req.part_rotation_deg):
            rot = _euler_xyz_matrix(req.part_rotation_deg)
            pts_local = np.stack([local_x, local_y, local_z], axis=-1)
            pts_rot = pts_local @ rot.T
            ctrl_x = pts_rot[..., 0] + cx + part_tx
            ctrl_y = pts_rot[..., 1] + cy + part_ty
            ctrl_z = pts_rot[..., 2] + part_tz
        else:
            ctrl_x = local_x + cx + part_tx
            ctrl_y = local_y + cy + part_ty
            ctrl_z = local_z + part_tz

        # Keep base of patch resting safely above bed if Z offset is near zero
        min_ctrl_z = float(np.min(ctrl_z))
        if min_ctrl_z < req.layer_height:
            ctrl_z = ctrl_z + (req.layer_height - min_ctrl_z)

        solve_time_ms = (time.perf_counter() - t0) * 1000.0

        patch = BSplineSurfacePatch(
            knots_u=knots_u,
            knots_v=knots_v,
            degree=self.degree,
            ctrl_x=ctrl_x,
            ctrl_y=ctrl_y,
            ctrl_z=ctrl_z,
            ctrl_phi=ctrl_phi,
            patch_width_mm=patch_width,
        )
        return patch, solve_time_ms

    def _slice_planar_standard(self, req: SliceRequest) -> IGASliceResult:
        """Slice active geometry into flat constant-Z horizontal layers with perimeters and rectilinear infill."""
        t_total_start = time.perf_counter()
        t_mesh_start = time.perf_counter()

        if req.upload_id:
            base_mesh = load_normalized_mesh(req.upload_id)
        else:
            base_mesh = _build_parametric_solid_mesh(req)

        placed_mesh = _apply_part_transform_to_mesh(base_mesh, req, place_on_bed=True)
        bounds = np.asarray(placed_mesh.bounds, dtype=np.float64)
        z_min_mesh = float(bounds[0, 2])
        z_max_mesh = float(bounds[1, 2])

        z_start = max(z_min_mesh + 0.5 * req.layer_height, 0.5 * req.layer_height)
        z_end = z_max_mesh - 0.1 * req.layer_height

        if z_end < z_start:
            z_levels = np.array([max(0.5 * (z_min_mesh + z_max_mesh), req.layer_height)], dtype=np.float64)
            eff_lh = req.layer_height
        else:
            z_span = z_end - z_start
            raw_count = int(math.floor(z_span / req.layer_height)) + 1
            max_layers = 220
            if raw_count > max_layers:
                z_levels = np.linspace(z_start, z_end, max_layers, dtype=np.float64)
                eff_lh = float(z_levels[1] - z_levels[0]) if len(z_levels) > 1 else req.layer_height
            else:
                z_levels = z_start + np.arange(raw_count, dtype=np.float64) * req.layer_height
                eff_lh = req.layer_height

        solve_time_ms = (time.perf_counter() - t_mesh_start) * 1000.0

        z_field_min = float(z_levels[0])
        z_field_max = float(z_levels[-1])
        z_field_span = max(z_field_max - z_field_min, 1e-9)

        nominal_width = req.nozzle_diameter * 1.15
        h_local = min(max(req.layer_height, 0.02), nominal_width)
        area_bead = (nominal_width - h_local) * h_local + math.pi * (0.5 * h_local) ** 2
        e_rate = area_bead / FILAMENT_AREA_MM2

        infill_spacing = max(nominal_width * 4.5, req.step_size * 1.8, 2.4)
        infill_inset = nominal_width * 0.65

        print_feedrate = req.feedrate
        travel_feedrate = max(req.feedrate * 3.0, 3600.0)
        v_print = print_feedrate / 60.0
        v_travel = travel_feedrate / 60.0
        z_hop = max(req.layer_height * 2.0, 0.8)
        z_safe = max(z_max_mesh, float(z_levels[-1])) + 5.0

        t_curr = 0.0
        curr_pos = np.array([0.0, 0.0, z_safe], dtype=np.float64)
        segments: list[Segment] = []
        gcode_lines: list[str] = [
            "; Standard Planar Horizontal Slicer",
            f"; Mode: planar_standard | Layers: {len(z_levels)} | Layer Height: {eff_lh:.3f} mm",
            f"; Bed: {req.bed_size_xy:.1f}x{req.bed_size_xy:.1f} mm | Nozzle: {req.nozzle_diameter:.2f} mm",
            f"; Placement: pos={req.part_position} rot={req.part_rotation_deg} scale={req.part_scale}",
            "G21 ; Set units to millimeters",
            "G90 ; Absolute positioning (X, Y, Z)",
            "M83 ; Relative extrusion mode",
            "G28 ; Home all axes",
            "G92 E0 ; Reset extruder",
        ]

        def append_travel(target_pos: np.ndarray, comment: str | None = None) -> None:
            nonlocal t_curr, curr_pos
            dist = float(np.linalg.norm(target_pos - curr_pos))
            if dist <= 1e-9:
                return
            dt = dist / v_travel
            t_start = t_curr
            t_end = t_curr + dt
            t_curr = t_end
            segments.append(
                Segment(
                    p0=[round(float(curr_pos[0]), 4), round(float(curr_pos[1]), 4), round(float(curr_pos[2]), 4)],
                    p1=[round(float(target_pos[0]), 4), round(float(target_pos[1]), 4), round(float(target_pos[2]), 4)],
                    normal=[0.0, 0.0, 1.0],
                    width=0.0,
                    height=0.0,
                    e_rate=0.0,
                    field_val=0.0,
                    t_start=round(t_start, 5),
                    t_end=round(t_end, 5),
                    is_travel=True,
                )
            )
            suffix = f" ; {comment}" if comment else ""
            gcode_lines.append(
                f"G0 X{target_pos[0]:.3f} Y{target_pos[1]:.3f} Z{target_pos[2]:.3f} F{travel_feedrate:.1f}{suffix}"
            )
            curr_pos = target_pos.copy()

        def emit_planar_polyline(
            pts_xy: np.ndarray,
            z_val: float,
            f_norm: float,
            first_move: bool,
            label: str,
        ) -> None:
            nonlocal t_curr, curr_pos
            if len(pts_xy) < 2:
                return
            xs = np.clip(pts_xy[:, 0], 0.0, req.bed_size_xy)
            ys = np.clip(pts_xy[:, 1], 0.0, req.bed_size_xy)
            start_pt = np.array([xs[0], ys[0], z_val], dtype=np.float64)

            if first_move:
                append_travel(np.array([start_pt[0], start_pt[1], curr_pos[2]]), comment="Move over print start")
                append_travel(start_pt, comment="Descend to layer 0 start")
            else:
                xy_jump = float(math.hypot(start_pt[0] - curr_pos[0], start_pt[1] - curr_pos[1]))
                if xy_jump > max(2.5 * req.step_size, 3.5):
                    z_clear = max(curr_pos[2], start_pt[2]) + z_hop
                    append_travel(np.array([curr_pos[0], curr_pos[1], z_clear]), comment=f"Lift ({label})")
                    append_travel(np.array([start_pt[0], start_pt[1], z_clear]), comment=f"Traverse ({label})")
                append_travel(start_pt, comment=label)

            for i in range(len(xs) - 1):
                p0 = np.array([xs[i], ys[i], z_val], dtype=np.float64)
                p1 = np.array([xs[i + 1], ys[i + 1], z_val], dtype=np.float64)
                ds = float(np.linalg.norm(p1 - p0))
                if ds <= 1e-6:
                    continue
                dt = ds / v_print
                t_start = t_curr
                t_end = t_curr + dt
                t_curr = t_end
                de = e_rate * ds
                segments.append(
                    Segment(
                        p0=[round(float(p0[0]), 4), round(float(p0[1]), 4), round(float(p0[2]), 4)],
                        p1=[round(float(p1[0]), 4), round(float(p1[1]), 4), round(float(p1[2]), 4)],
                        normal=[0.0, 0.0, 1.0],
                        width=round(nominal_width, 4),
                        height=round(h_local, 4),
                        e_rate=round(e_rate, 6),
                        field_val=round(f_norm, 6),
                        t_start=round(t_start, 5),
                        t_end=round(t_end, 5),
                        is_travel=False,
                    )
                )
                gcode_lines.append(
                    f"G1 X{p1[0]:.3f} Y{p1[1]:.3f} Z{p1[2]:.3f} E{de:.5f} F{print_feedrate:.1f}"
                )
                curr_pos = p1

        emitted_any = False
        for layer_idx, z_val in enumerate(z_levels):
            z_f = float(z_val)
            plane_segs = trimesh.intersections.mesh_plane(
                placed_mesh,
                plane_normal=np.array([0.0, 0.0, 1.0], dtype=np.float64),
                plane_origin=np.array([0.0, 0.0, z_f], dtype=np.float64),
            )
            if plane_segs is None or len(plane_segs) == 0:
                continue

            gcode_lines.append(f"; LAYER:{layer_idx}")
            f_norm = float(min(max((z_f - z_field_min) / z_field_span, 0.0), 1.0))

            # 1. Outer contour perimeters
            contours = _chain_plane_segments(plane_segs, tol=1e-2)
            for c_idx, chain in enumerate(contours):
                resampled = _resample_polyline_2d(chain, req.step_size)
                emit_planar_polyline(
                    resampled,
                    z_val=z_f,
                    f_norm=f_norm,
                    first_move=not emitted_any,
                    label=f"Layer {layer_idx} perimeter {c_idx}",
                )
                emitted_any = True

            # 2. Rectilinear infill alternating +45 deg / -45 deg each layer
            infill_angle = 45.0 if (layer_idx % 2 == 0) else -45.0
            infill_lines = _generate_rectilinear_infill(
                plane_segs,
                spacing=infill_spacing,
                inset=infill_inset,
                angle_deg=infill_angle,
                step_size=req.step_size,
            )
            for inf_idx, inf_pts in enumerate(infill_lines):
                emit_planar_polyline(
                    inf_pts,
                    z_val=z_f,
                    f_norm=f_norm,
                    first_move=not emitted_any,
                    label=f"Layer {layer_idx} infill {inf_idx}",
                )
                emitted_any = True

        gcode_lines.append("G1 E-1.50000 F2400.0 ; End retract")
        append_travel(np.array([curr_pos[0], curr_pos[1], z_safe]), comment="Lift to safe Z")
        gcode_lines.extend(["M84 ; Disable stepper motors", "; End of G-code"])

        total_time_ms = (time.perf_counter() - t_total_start) * 1000.0
        metadata = SliceMetadata(
            total_segments=len(segments),
            estimated_time_s=round(t_curr, 3),
            printer_type="corexy",
            field_range=[round(z_field_min, 6), round(z_field_max, 6)],
            mode="planar_standard",
            solve_time_ms=round(solve_time_ms, 3),
            field_label="Layer Height (Planar)",
        )
        response = SliceResponse(
            metadata=metadata,
            gcode="\n".join(gcode_lines) + "\n",
            segments=segments,
        )
        stats = IGASolveStats(
            mode="planar_standard",
            backend=self.backend,
            nelems_u=0,
            nelems_v=0,
            element_count=0,
            degree=1,
            dof_count=0,
            solve_time_ms=round(solve_time_ms, 3),
            total_time_ms=round(total_time_ms, 3),
            field_min=round(z_field_min, 6),
            field_max=round(z_field_max, 6),
            grad_max=0.0,
        )
        return IGASliceResult(response=response, stats=stats)

    def slice(
        self,
        req: SliceRequest,
        mode: IGAMode = "conformal_bspline",
        offset_mode: OffsetMode = "normal",
        pattern: PathPattern = "spiral",
    ) -> IGASliceResult:
        """Run full IGA solve, continuous arc-length sampling, toolpath extraction, and G-code emission."""
        if mode == "planar_standard":
            return self._slice_planar_standard(req)

        t_total_start = time.perf_counter()
        patch, solve_time_ms = self.build_patch(req, mode=mode)

        patch_width = 2.0 * req.print_radius
        dense_step_uv = max(0.25 * req.step_size / max(patch_width, 1e-6), 0.002)

        if pattern == "spiral":
            r_min_mm = min(max(req.nozzle_diameter * 2.0, 1.5), req.print_radius * 0.25)
            r_min_norm = r_min_mm / patch_width
            r_max_norm = 0.485  # stays cleanly inside [0, 1]^2 even under normal offsetting
            dense_contours = _generate_dense_spiral_uv(
                r_min_norm=r_min_norm,
                r_max_norm=r_max_norm,
                turns=5.0,
                dense_step_uv=dense_step_uv,
            )
        elif pattern == "raster":
            line_count = max(6, min(20, int(round(patch_width / max(req.nozzle_diameter * 8.0, 4.0)))))
            dense_contours = _generate_dense_raster_uv(
                margin=0.05,
                line_count=line_count,
                dense_step_uv=dense_step_uv,
            )
        else:
            raise ValueError(f"Unsupported toolpath pattern: {pattern!r}")

        # Resample every base contour to continuous uniform 3D arc length ~ step_size
        base_contours: list[tuple[np.ndarray, np.ndarray, PatchEvaluation, PatchEvaluation]] = []
        raw_min = float("inf")
        raw_max = float("-inf")
        grad_max = 0.0

        for u_dense, v_dense in dense_contours:
            u_res, v_res = _resample_contour_arc_length(patch, u_dense, v_dense, req.step_size)
            u_mid = 0.5 * (u_res[:-1] + u_res[1:])
            v_mid = 0.5 * (v_res[:-1] + v_res[1:])

            vert_eval = patch.evaluate(u_res, v_res)
            mid_eval = patch.evaluate(u_mid, v_mid)
            base_contours.append((u_res, v_res, vert_eval, mid_eval))

            raw_min = min(raw_min, float(np.min(mid_eval.field_raw)))
            raw_max = max(raw_max, float(np.max(mid_eval.field_raw)))
            grad_max = max(grad_max, float(np.max(mid_eval.grad_mag)))

        field_span = raw_max - raw_min
        safe_grad_max = max(grad_max, 1e-12)

        def normalize_field(val: float) -> float:
            if field_span <= 1e-12:
                return 0.0
            return float(min(max((val - raw_min) / field_span, 0.0), 1.0))

        # Kinematics & G-code setup
        print_feedrate = req.feedrate
        travel_feedrate = max(req.feedrate * 3.0, 3600.0)
        v_print = print_feedrate / 60.0
        v_travel = travel_feedrate / 60.0
        z_hop = max(req.layer_height * 2.0, 0.8)

        max_patch_z = float(np.max(patch.ctrl_z))
        z_safe = max_patch_z + req.layer_count * req.layer_height + 5.0
        t_curr = 0.0
        curr_pos = np.array([0.0, 0.0, z_safe], dtype=np.float64)

        segments: list[Segment] = []
        gcode_lines: list[str] = [
            "; IGA Non-Planar B-Spline Slicing Engine",
            f"; Mode: {mode} | Backend: {self.backend} | Grid: {self.nelems_u}x{self.nelems_v} (p={self.degree})",
            f"; Offset: {offset_mode} | Pattern: {pattern} | Kinematics: CoreXY",
            f"; Bed: {req.bed_size_xy:.1f}x{req.bed_size_xy:.1f} mm | Radius: {req.print_radius:.2f} mm",
            f"; Layers: {req.layer_count} | Layer Height: {req.layer_height:.3f} mm | Step: {req.step_size:.2f} mm",
            "G21 ; Set units to millimeters",
            "G90 ; Absolute positioning (X, Y, Z)",
            "M83 ; Relative extrusion mode",
            "G28 ; Home all axes",
            "G92 E0 ; Reset extruder",
        ]

        def append_travel(target_pos: np.ndarray, comment: str | None = None) -> None:
            nonlocal t_curr, curr_pos
            dist = float(np.linalg.norm(target_pos - curr_pos))
            if dist <= 1e-9:
                return
            dt = dist / v_travel
            t_start = t_curr
            t_end = t_curr + dt
            t_curr = t_end

            segments.append(
                Segment(
                    p0=[round(float(curr_pos[0]), 4), round(float(curr_pos[1]), 4), round(float(curr_pos[2]), 4)],
                    p1=[round(float(target_pos[0]), 4), round(float(target_pos[1]), 4), round(float(target_pos[2]), 4)],
                    normal=[0.0, 0.0, 1.0],
                    width=0.0,
                    height=0.0,
                    e_rate=0.0,
                    field_val=0.0,
                    t_start=round(t_start, 5),
                    t_end=round(t_end, 5),
                    is_travel=True,
                )
            )
            suffix = f" ; {comment}" if comment else ""
            gcode_lines.append(
                f"G0 X{target_pos[0]:.3f} Y{target_pos[1]:.3f} Z{target_pos[2]:.3f} F{travel_feedrate:.1f}{suffix}"
            )
            curr_pos = target_pos.copy()

        def append_smooth_hop(target_pos: np.ndarray, label: str) -> None:
            xy_jump = float(math.hypot(target_pos[0] - curr_pos[0], target_pos[1] - curr_pos[1]))
            if xy_jump <= max(2.0 * req.step_size, 3.0):
                append_travel(target_pos, comment=label)
            else:
                z_clear = max(curr_pos[2], target_pos[2]) + z_hop
                append_travel(np.array([curr_pos[0], curr_pos[1], z_clear]), comment=f"Lift ({label})")
                append_travel(np.array([target_pos[0], target_pos[1], z_clear]), comment=f"Traverse ({label})")
                append_travel(target_pos, comment=f"Descend ({label})")

        grad_gain = 0.25 if mode == "stress_field" else 0.0
        n_planar_base = max(1, req.layer_count // 3) if mode == "hybrid_planar_iga" else 0
        z_relief_ctrl = patch.ctrl_z - req.layer_height

        for layer_idx in range(req.layer_count):
            gcode_lines.append(f"; LAYER:{layer_idx}")
            layer_offset = layer_idx * req.layer_height
            reverse_layer = (layer_idx % 2 == 1)
            contour_order = list(reversed(base_contours)) if reverse_layer else base_contours

            # In hybrid_planar_iga, bottom layers stay planar (alpha=0) and smoothly ramp to conformal top (alpha=1)
            if mode == "hybrid_planar_iga":
                if layer_idx < n_planar_base:
                    alpha_hybrid = 0.0
                else:
                    denom = max(req.layer_count - 1 - n_planar_base, 1)
                    t_ramp = min(max((layer_idx - n_planar_base + 1) / (denom + 1), 0.0), 1.0)
                    # Smoothstep transition to full conformal B-spline at top layers
                    alpha_hybrid = t_ramp * t_ramp * (3.0 - 2.0 * t_ramp)
                layer_patch = BSplineSurfacePatch(
                    knots_u=patch.knots_u,
                    knots_v=patch.knots_v,
                    degree=patch.degree,
                    ctrl_x=patch.ctrl_x,
                    ctrl_y=patch.ctrl_y,
                    ctrl_z=(req.layer_height + layer_offset) + alpha_hybrid * z_relief_ctrl,
                    ctrl_phi=alpha_hybrid * patch.ctrl_phi,
                    patch_width_mm=patch.patch_width_mm,
                )
            else:
                layer_patch = None

            for c_idx, (u_res, v_res, vert_eval, mid_eval) in enumerate(contour_order):
                if layer_patch is not None:
                    u_mid = 0.5 * (u_res[:-1] + u_res[1:])
                    v_mid = 0.5 * (v_res[:-1] + v_res[1:])
                    l_vert = layer_patch.evaluate(u_res, v_res)
                    l_mid = layer_patch.evaluate(u_mid, v_mid)
                    pts = l_vert.points.copy()
                    normals = l_mid.normals
                    field_raw = l_mid.field_raw
                    grad_mag = l_mid.grad_mag
                else:
                    if offset_mode == "normal":
                        pts = vert_eval.points + layer_offset * vert_eval.normals
                    else:
                        pts = vert_eval.points.copy()
                        pts[:, 2] += layer_offset
                    normals = mid_eval.normals
                    field_raw = mid_eval.field_raw
                    grad_mag = mid_eval.grad_mag

                # Keep offset coordinates safely within bed bounds
                pts[:, 0] = np.clip(pts[:, 0], 0.0, req.bed_size_xy)
                pts[:, 1] = np.clip(pts[:, 1], 0.0, req.bed_size_xy)
                pts[:, 2] = np.maximum(pts[:, 2], 0.05)

                if reverse_layer:
                    pts = pts[::-1]
                    normals = normals[::-1]
                    field_raw = field_raw[::-1]
                    grad_mag = grad_mag[::-1]

                start_pt = pts[0]
                if layer_idx == 0 and c_idx == 0:
                    approach_xy = np.array([start_pt[0], start_pt[1], curr_pos[2]], dtype=np.float64)
                    append_travel(approach_xy, comment="Move over print start")
                    append_travel(start_pt, comment="Descend to layer 0 start")
                else:
                    label = f"Layer {layer_idx}" if c_idx == 0 else f"Layer {layer_idx} contour {c_idx}"
                    append_smooth_hop(start_pt, label=label)

                grad_norm = grad_mag / safe_grad_max if mode == "stress_field" else None
                eff_nz = np.ones_like(normals[:, 2]) if offset_mode == "normal" else normals[:, 2]
                widths, heights, e_rates = _compute_extrusion_metrics(
                    nozzle_diameter=req.nozzle_diameter,
                    layer_height=req.layer_height,
                    nz=eff_nz,
                    grad_norm=grad_norm,
                    grad_gain=grad_gain,
                )

                diffs = pts[1:] - pts[:-1]
                dists = np.linalg.norm(diffs, axis=1)

                for i in range(len(dists)):
                    ds = float(dists[i])
                    if ds <= 1e-9:
                        continue

                    p0 = pts[i]
                    p1 = pts[i + 1]
                    n = normals[i]
                    w = float(widths[i])
                    h = float(heights[i])
                    er = float(e_rates[i])
                    de = er * ds
                    f_val = normalize_field(float(field_raw[i]))

                    dt = ds / v_print
                    t_start = t_curr
                    t_end = t_curr + dt
                    t_curr = t_end

                    segments.append(
                        Segment(
                            p0=[round(float(p0[0]), 4), round(float(p0[1]), 4), round(float(p0[2]), 4)],
                            p1=[round(float(p1[0]), 4), round(float(p1[1]), 4), round(float(p1[2]), 4)],
                            normal=[round(float(n[0]), 6), round(float(n[1]), 6), round(float(n[2]), 6)],
                            width=round(w, 4),
                            height=round(h, 4),
                            e_rate=round(er, 6),
                            field_val=round(f_val, 6),
                            t_start=round(t_start, 5),
                            t_end=round(t_end, 5),
                            is_travel=False,
                        )
                    )
                    gcode_lines.append(
                        f"G1 X{p1[0]:.3f} Y{p1[1]:.3f} Z{p1[2]:.3f} E{de:.5f} F{print_feedrate:.1f}"
                    )

                curr_pos = pts[-1].copy()

        gcode_lines.append("G1 E-1.50000 F2400.0 ; End retract")
        park_pos = np.array([curr_pos[0], curr_pos[1], z_safe], dtype=np.float64)
        append_travel(park_pos, comment="Lift to safe Z")
        gcode_lines.extend(
            [
                "M84 ; Disable stepper motors",
                "; End of G-code",
            ]
        )

        total_time_ms = (time.perf_counter() - t_total_start) * 1000.0

        if mode == "stress_field":
            field_label = "Scalar Potential φ"
        elif mode == "hybrid_planar_iga":
            field_label = "Hybrid Blend Height"
        else:
            field_label = "Normalized Height"

        metadata = SliceMetadata(
            total_segments=len(segments),
            estimated_time_s=round(t_curr, 3),
            printer_type="corexy",
            field_range=[round(raw_min, 6), round(raw_max, 6)],
            mode=mode,
            solve_time_ms=round(solve_time_ms, 3),
            field_label=field_label,
        )
        response = SliceResponse(
            metadata=metadata,
            gcode="\n".join(gcode_lines) + "\n",
            segments=segments,
        )
        stats = IGASolveStats(
            mode=mode,
            backend=self.backend,
            nelems_u=self.nelems_u,
            nelems_v=self.nelems_v,
            element_count=self.nelems_u * self.nelems_v,
            degree=self.degree,
            dof_count=(self.nelems_u + self.degree) * (self.nelems_v + self.degree),
            solve_time_ms=round(solve_time_ms, 3),
            total_time_ms=round(total_time_ms, 3),
            field_min=round(raw_min, 6),
            field_max=round(raw_max, 6),
            grad_max=round(grad_max, 6),
        )
        return IGASliceResult(response=response, stats=stats)


def slice_iga_toolpath(
    req: SliceRequest,
    mode: IGAMode = "conformal_bspline",
    nelems_u: int = 12,
    nelems_v: int = 12,
    degree: int = 2,
    offset_mode: OffsetMode = "normal",
    pattern: PathPattern = "spiral",
    backend: BackendChoice = "auto",
) -> IGASliceResult:
    """Convenience entrypoint for running the IGA slicing engine."""
    engine = IGAEngine(
        nelems_u=nelems_u,
        nelems_v=nelems_v,
        degree=degree,
        backend=backend,
    )
    return engine.slice(req, mode=mode, offset_mode=offset_mode, pattern=pattern)


if __name__ == "__main__":
    req = SliceRequest(
        amplitude=4.0,
        frequency=2.0,
        layer_count=8,
        layer_height=0.25,
        nozzle_diameter=0.4,
        step_size=1.5,
        bed_size_xy=250.0,
        print_radius=35.0,
        feedrate=1200.0,
    )

    engine = IGAEngine(nelems_u=12, nelems_v=12, degree=2, backend="auto")
    modes: tuple[IGAMode, ...] = ("conformal_bspline", "stress_field")

    print(f"=== IGA Engine Quick Test (nutils available: {HAS_NUTILS}) ===")
    for run_mode in modes:
        result = engine.slice(req, mode=run_mode, offset_mode="normal", pattern="spiral")
        segs = result.response.segments
        stats = result.stats

        p0_arr = np.array([s.p0 for s in segs], dtype=np.float64)
        p1_arr = np.array([s.p1 for s in segs], dtype=np.float64)
        n_arr = np.array([s.normal for s in segs], dtype=np.float64)
        f_arr = np.array([s.field_val for s in segs], dtype=np.float64)
        e_arr = np.array([s.e_rate for s in segs if not s.is_travel], dtype=np.float64)

        assert len(segs) > 0, f"No segments generated for mode={run_mode}"
        assert not np.isnan(p0_arr).any() and np.isfinite(p0_arr).all(), f"Invalid values in p0 ({run_mode})"
        assert not np.isnan(p1_arr).any() and np.isfinite(p1_arr).all(), f"Invalid values in p1 ({run_mode})"
        assert not np.isnan(n_arr).any() and np.isfinite(n_arr).all(), f"Invalid values in normal ({run_mode})"
        assert not np.isnan(f_arr).any() and np.isfinite(f_arr).all(), f"Invalid values in field_val ({run_mode})"
        assert np.all((f_arr >= 0.0) & (f_arr <= 1.0)), f"field_val out of [0, 1] ({run_mode})"

        norms = np.linalg.norm(n_arr, axis=1)
        assert np.allclose(norms, 1.0, atol=1e-4), f"Normals are not unit vectors ({run_mode})"
        assert np.all(n_arr[:, 2] > 0.0), f"Normals must point upward ({run_mode})"

        n_travel = sum(1 for s in segs if s.is_travel)
        n_print = len(segs) - n_travel
        assert n_travel > 0 and n_print > 0, f"Expected both print and travel segments ({run_mode})"

        print(
            f"\n[{run_mode}] backend={stats.backend} | grid={stats.nelems_u}x{stats.nelems_v} "
            f"(elements={stats.element_count}, degree=p{stats.degree}, dofs={stats.dof_count})\n"
            f"  solve_time_ms = {stats.solve_time_ms:.2f} ms (total={stats.total_time_ms:.2f} ms)\n"
            f"  segments      = {len(segs)} (print={n_print}, travel={n_travel})\n"
            f"  field_range   = [{stats.field_min:.5f}, {stats.field_max:.5f}] | max|grad| = {stats.grad_max:.5f}\n"
            f"  e_rate_range  = [{float(e_arr.min()):.5f}, {float(e_arr.max()):.5f}] mm/mm\n"
            f"  NaN check     = PASSED (p0, p1, normal, field_val all finite)"
        )
