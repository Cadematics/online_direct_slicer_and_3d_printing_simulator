"""Fast CPU-friendly 2D heightmap collision checker for non-planar toolpaths.

Maintains an incrementally updated 2D deposited-plastic height grid across the
active print footprint and checks every printing and travel segment against the
nozzle cone and fan-shroud clearance envelope.
"""

from __future__ import annotations

from dataclasses import dataclass
import math

import numpy as np

try:
    from .schemas import NozzleEnvelope, Segment
except ImportError:
    from schemas import NozzleEnvelope, Segment


@dataclass(frozen=True)
class CollisionReport:
    """Summary collision metrics across an entire sliced toolpath."""

    collision_count: int
    min_clearance_mm: float


def check_toolpath_collisions(
    segments: list[Segment],
    envelope: NozzleEnvelope,
    tolerance_mm: float = 0.05,
    grid_resolution_mm: float = 1.0,
) -> CollisionReport:
    """Evaluate nozzle-cone and fan-shroud collisions in-place on ``segments``.

    Updates ``seg.has_collision`` and ``seg.collision_reason`` on every segment
    and returns ``CollisionReport(collision_count, min_clearance_mm)``.
    """
    if not segments:
        return CollisionReport(collision_count=0, min_clearance_mm=0.0)

    # Compute active XY bounds of all non-travel segments (fallback to all segments)
    print_pts: list[list[float]] = []
    for seg in segments:
        if not seg.is_travel:
            print_pts.append(seg.p0)
            print_pts.append(seg.p1)
    if not print_pts:
        for seg in segments:
            print_pts.append(seg.p0)
            print_pts.append(seg.p1)

    pts_arr = np.asarray(print_pts, dtype=np.float64)
    pad = max(envelope.shroud_radius_mm, 5.0) + 2.0 * grid_resolution_mm
    x_min = float(np.min(pts_arr[:, 0])) - pad
    x_max = float(np.max(pts_arr[:, 0])) + pad
    y_min = float(np.min(pts_arr[:, 1])) - pad
    y_max = float(np.max(pts_arr[:, 1])) + pad

    res = max(grid_resolution_mm, 0.25)
    nx = max(int(math.ceil((x_max - x_min) / res)) + 1, 4)
    ny = max(int(math.ceil((y_max - y_min) / res)) + 1, 4)

    # -inf indicates no deposited plastic yet at cell (ix, iy)
    heightmap = np.full((nx, ny), -np.inf, dtype=np.float64)

    # Precompute circular neighborhood kernel around the nozzle tip
    tan_half_angle = math.tan(math.radians(min(max(envelope.nozzle_cone_angle_deg, 5.0), 85.0)))
    cone_top_r = envelope.nozzle_stickout_mm * tan_half_angle
    max_r = max(envelope.shroud_radius_mm, cone_top_r, 2.0)
    r_cells = int(math.ceil(max_r / res))

    offsets = np.arange(-r_cells, r_cells + 1, dtype=np.int32)
    dx_grid, dy_grid = np.meshgrid(offsets, offsets, indexing="ij")
    dist_grid = np.hypot(dx_grid * res, dy_grid * res)

    # Cone clearance offset above nozzle tip: z_cone_rel(r) = r / tan(theta)
    cone_rel_z = dist_grid / max(tan_half_angle, 1e-6)
    shroud_rel_z = float(envelope.shroud_clearance_z_mm)

    # Masks within the square patch (2*r_cells+1, 2*r_cells+1)
    shroud_base_mask = dist_grid <= envelope.shroud_radius_mm
    cone_base_mask = (dist_grid <= cone_top_r) & (cone_rel_z <= envelope.nozzle_stickout_mm + 1e-9)

    collision_count = 0
    global_min_clearance = float("inf")
    has_any_deposit = False

    def evaluate_pose(
        x: float,
        y: float,
        z: float,
        self_excl_r: float,
        is_travel: bool,
    ) -> tuple[float, str | None]:
        """Return ``(min_clearance_mm, collision_reason_or_None)`` for nozzle at (x, y, z)."""
        if not has_any_deposit:
            return float("inf"), None

        ix = int(round((x - x_min) / res))
        iy = int(round((y - y_min) / res))
        if ix < -r_cells or ix >= nx + r_cells or iy < -r_cells or iy >= ny + r_cells:
            return float("inf"), None

        gx0 = max(0, ix - r_cells)
        gx1 = min(nx, ix + r_cells + 1)
        gy0 = max(0, iy - r_cells)
        gy1 = min(ny, iy + r_cells + 1)

        kx0 = gx0 - (ix - r_cells)
        kx1 = kx0 + (gx1 - gx0)
        ky0 = gy0 - (iy - r_cells)
        ky1 = ky0 + (gy1 - gy0)

        h_patch = heightmap[gx0:gx1, gy0:gy1]
        deposited = np.isfinite(h_patch)
        if not np.any(deposited):
            return float("inf"), None

        d_sub = dist_grid[kx0:kx1, ky0:ky1]
        cone_z_sub = cone_rel_z[kx0:kx1, ky0:ky1]
        outside_self = deposited & (d_sub > self_excl_r)

        best_clearance = float("inf")
        reason: str | None = None

        # 1. Travel nozzle-tip collision directly under tip
        if is_travel:
            tip_mask = deposited & (d_sub <= max(0.75, self_excl_r))
            if np.any(tip_mask):
                tip_clr = float(np.min(z - h_patch[tip_mask]))
                if tip_clr < best_clearance:
                    best_clearance = tip_clr
                if tip_clr < -tolerance_mm:
                    reason = (
                        f"Travel tip collision with deposited plastic "
                        f"(interference {-tip_clr:.2f} mm)"
                    )

        # 2. Nozzle cone check (outside active bead self-contact radius)
        cone_mask = outside_self & cone_base_mask[kx0:kx1, ky0:ky1]
        if np.any(cone_mask):
            cone_clr = float(np.min((z + cone_z_sub[cone_mask]) - h_patch[cone_mask]))
            if cone_clr < best_clearance:
                best_clearance = cone_clr
            if cone_clr < -tolerance_mm and reason is None:
                reason = (
                    f"Nozzle cone collision with deposited geometry "
                    f"(interference {-cone_clr:.2f} mm)"
                )

        # 3. Fan-shroud clearance box/cylinder check
        shroud_mask = outside_self & shroud_base_mask[kx0:kx1, ky0:ky1]
        if np.any(shroud_mask):
            shroud_clr = float(np.min((z + shroud_rel_z) - h_patch[shroud_mask]))
            if shroud_clr < best_clearance:
                best_clearance = shroud_clr
            if shroud_clr < -tolerance_mm and (
                reason is None or shroud_clr < best_clearance + 1e-9
            ):
                reason = (
                    f"Fan shroud clearance violation "
                    f"(shroud Z+{shroud_rel_z:.2f} mm, interference {-shroud_clr:.2f} mm)"
                )

        return best_clearance, reason

    def deposit_segment(p0: list[float], p1: list[float]) -> None:
        nonlocal has_any_deposit
        dx = p1[0] - p0[0]
        dy = p1[1] - p0[1]
        dz = p1[2] - p0[2]
        dist_xy = math.hypot(dx, dy)
        steps = max(2, int(math.ceil(dist_xy / (0.5 * res))) + 1)
        ts = np.linspace(0.0, 1.0, steps, dtype=np.float64)
        xs = p0[0] + dx * ts
        ys = p0[1] + dy * ts
        zs = p0[2] + dz * ts

        ixs = np.clip(np.rint((xs - x_min) / res).astype(np.int32), 0, nx - 1)
        iys = np.clip(np.rint((ys - y_min) / res).astype(np.int32), 0, ny - 1)
        np.maximum.at(heightmap, (ixs, iys), zs)
        has_any_deposit = True

    for seg in segments:
        p0 = seg.p0
        p1 = seg.p1
        seg_len = math.sqrt(
            (p1[0] - p0[0]) ** 2 + (p1[1] - p0[1]) ** 2 + (p1[2] - p0[2]) ** 2
        )

        if seg.is_travel:
            # Sample intermediate poses along rapid travel moves
            n_samples = max(2, min(16, int(math.ceil(seg_len / max(2.5 * res, 2.0))) + 1))
            ts = np.linspace(0.0, 1.0, n_samples, dtype=np.float64)
            self_r = 0.5
        else:
            # Check midpoint and endpoint for printing moves; exclude active bead neighborhood
            ts = np.array([0.5, 1.0], dtype=np.float64)
            self_r = max(1.75 * max(seg.width, 0.4), 1.5 * res)

        seg_min_clr = float("inf")
        seg_reason: str | None = None

        for t in ts:
            xt = p0[0] + (p1[0] - p0[0]) * float(t)
            yt = p0[1] + (p1[1] - p0[1]) * float(t)
            zt = p0[2] + (p1[2] - p0[2]) * float(t)
            clr, reason = evaluate_pose(xt, yt, zt, self_excl_r=self_r, is_travel=seg.is_travel)
            if clr < seg_min_clr:
                seg_min_clr = clr
                if reason is not None:
                    seg_reason = reason
            elif reason is not None and seg_reason is None:
                seg_reason = reason

        if seg_min_clr < global_min_clearance:
            global_min_clearance = seg_min_clr

        if seg_reason is not None:
            seg.has_collision = True
            seg.collision_reason = seg_reason
            collision_count += 1
        else:
            seg.has_collision = False
            seg.collision_reason = None

        if not seg.is_travel:
            deposit_segment(p0, p1)

    if not math.isfinite(global_min_clearance):
        global_min_clearance = 0.0

    return CollisionReport(
        collision_count=collision_count,
        min_clearance_mm=round(global_min_clearance, 4),
    )
