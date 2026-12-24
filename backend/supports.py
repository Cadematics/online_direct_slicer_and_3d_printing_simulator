"""Modular breakaway support generation for non-planar IGA toolpaths.

Supports three strategies when ``req.support_type != "none"``:
- ``"contoured_pillars"``: vertical support pillars trimmed cleanly beneath overhanging regions.
- ``"contoured_grid"``: lightweight rectilinear grid support under regions exceeding ``overhang_threshold_deg``.
- ``"breakaway_interface"``: thin Z-gap breakaway interface raster right beneath the curved ceiling.
"""

from __future__ import annotations

import math

import numpy as np

try:
    from .schemas import Segment, SliceRequest
except ImportError:
    from schemas import Segment, SliceRequest

FILAMENT_DIAMETER_MM = 1.75
FILAMENT_AREA_MM2 = math.pi * (FILAMENT_DIAMETER_MM * 0.5) ** 2


def _support_e_rate(width: float, height: float) -> float:
    area = (width - height) * height + math.pi * (0.5 * height) ** 2
    return area / FILAMENT_AREA_MM2


def _extract_overhang_targets(
    part_segments: list[Segment],
    overhang_threshold_deg: float,
    layer_height: float,
) -> list[tuple[float, float, float]]:
    """Collect (x, y, z_ceiling) points under overhanging or elevated non-planar segments."""
    targets: list[tuple[float, float, float]] = []
    elevated_fallback: list[tuple[float, float, float]] = []

    z_min = min(
        (min(s.p0[2], s.p1[2]) for s in part_segments if not s.is_travel),
        default=0.0,
    )

    for seg in part_segments:
        if seg.is_travel or seg.is_support:
            continue
        nz = min(max(abs(seg.normal[2]), 0.0), 1.0)
        slope_deg = math.degrees(math.acos(nz))
        mx = 0.5 * (seg.p0[0] + seg.p1[0])
        my = 0.5 * (seg.p0[1] + seg.p1[1])
        mz = 0.5 * (seg.p0[2] + seg.p1[2])

        if slope_deg >= overhang_threshold_deg:
            targets.append((mx, my, mz))
        elif z_min >= 2.0 * layer_height and mz <= z_min + 1.5 * layer_height:
            # Part lifted above the build plate: support its bottom surface down to Z=0
            targets.append((mx, my, mz))
        elif mz >= z_min + 2.0 * layer_height:
            elevated_fallback.append((mx, my, mz))

    # If the part has no faces steeper than overhang_threshold_deg, support the highest
    # elevated curved ceiling regions when the user explicitly requested supports.
    if not targets and elevated_fallback:
        elevated_fallback.sort(key=lambda pt: pt[2], reverse=True)
        keep_n = max(4, len(elevated_fallback) // 5)
        targets = elevated_fallback[:keep_n]

    return targets


def generate_support_segments(
    part_segments: list[Segment],
    req: SliceRequest,
) -> tuple[list[Segment], list[str], float]:
    """Generate breakaway support segments and G-code lines for ``req.support_type``.

    Returns ``(support_segments, gcode_lines, duration_s)``. Returns empty lists and
    ``0.0`` when ``req.support_type == "none"`` or no supportable geometry exists.
    """
    if req.support_type == "none" or not part_segments:
        return [], [], 0.0

    targets = _extract_overhang_targets(
        part_segments=part_segments,
        overhang_threshold_deg=req.overhang_threshold_deg,
        layer_height=req.layer_height,
    )
    if not targets:
        return [], [], 0.0

    print_feedrate = max(req.feedrate * 0.85, 600.0)
    travel_feedrate = max(req.feedrate * 3.0, 3600.0)
    v_print = print_feedrate / 60.0
    v_travel = travel_feedrate / 60.0

    sup_width = max(req.nozzle_diameter * 0.95, 0.25)
    sup_height = req.layer_height
    sup_e_rate = _support_e_rate(sup_width, min(sup_height, sup_width))
    z_gap = max(req.layer_height, 0.2)

    pts_arr = np.asarray(targets, dtype=np.float64)
    x_min, y_min = float(np.min(pts_arr[:, 0])), float(np.min(pts_arr[:, 1]))
    x_max, y_max = float(np.max(pts_arr[:, 0])), float(np.max(pts_arr[:, 1]))

    # Build a coarse XY ceiling height lookup over overhanging points
    if req.support_type == "contoured_pillars":
        spacing = max(req.nozzle_diameter * 18.0, 7.5)
    elif req.support_type == "contoured_grid":
        spacing = max(req.nozzle_diameter * 14.0, 5.5)
    else:  # breakaway_interface
        spacing = max(req.nozzle_diameter * 6.0, 2.5)

    cell_ceilings: dict[tuple[int, int], tuple[float, float, float]] = {}
    for x, y, z in targets:
        ci = int(round((x - x_min) / spacing))
        cj = int(round((y - y_min) / spacing))
        key = (ci, cj)
        prev = cell_ceilings.get(key)
        if prev is None or z > prev[2]:
            cell_ceilings[key] = (x, y, z)

    segments: list[Segment] = []
    gcode_lines: list[str] = [f"; TYPE:SUPPORT ({req.support_type})"]
    t_curr = 0.0
    z_safe = float(np.max(pts_arr[:, 2])) + 5.0
    curr_pos = np.array([0.0, 0.0, z_safe], dtype=np.float64)

    def add_travel(target: np.ndarray) -> None:
        nonlocal t_curr, curr_pos
        dist = float(np.linalg.norm(target - curr_pos))
        if dist <= 1e-9:
            return
        dt = dist / v_travel
        t0, t1 = t_curr, t_curr + dt
        t_curr = t1
        segments.append(
            Segment(
                p0=[round(float(curr_pos[0]), 4), round(float(curr_pos[1]), 4), round(float(curr_pos[2]), 4)],
                p1=[round(float(target[0]), 4), round(float(target[1]), 4), round(float(target[2]), 4)],
                normal=[0.0, 0.0, 1.0],
                width=0.0,
                height=0.0,
                e_rate=0.0,
                field_val=0.0,
                t_start=round(t0, 5),
                t_end=round(t1, 5),
                is_travel=True,
                is_support=True,
            )
        )
        gcode_lines.append(
            f"G0 X{target[0]:.3f} Y{target[1]:.3f} Z{target[2]:.3f} F{travel_feedrate:.1f} ; Support travel"
        )
        curr_pos = target.copy()

    def add_print_polyline(polyline: list[np.ndarray]) -> None:
        nonlocal t_curr, curr_pos
        if len(polyline) < 2:
            return
        start = polyline[0]
        if float(np.linalg.norm(start[:2] - curr_pos[:2])) > 2.5:
            z_hop = max(curr_pos[2], start[2]) + 1.0
            add_travel(np.array([curr_pos[0], curr_pos[1], z_hop], dtype=np.float64))
            add_travel(np.array([start[0], start[1], z_hop], dtype=np.float64))
        add_travel(start)

        for i in range(len(polyline) - 1):
            p0 = polyline[i]
            p1 = polyline[i + 1]
            ds = float(np.linalg.norm(p1 - p0))
            if ds <= 1e-9:
                continue
            dt = ds / v_print
            t0, t1 = t_curr, t_curr + dt
            t_curr = t1
            de = sup_e_rate * ds
            segments.append(
                Segment(
                    p0=[round(float(p0[0]), 4), round(float(p0[1]), 4), round(float(p0[2]), 4)],
                    p1=[round(float(p1[0]), 4), round(float(p1[1]), 4), round(float(p1[2]), 4)],
                    normal=[0.0, 0.0, 1.0],
                    width=round(sup_width, 4),
                    height=round(sup_height, 4),
                    e_rate=round(sup_e_rate, 6),
                    field_val=0.0,
                    t_start=round(t0, 5),
                    t_end=round(t1, 5),
                    is_travel=False,
                    is_support=True,
                )
            )
            gcode_lines.append(
                f"G1 X{p1[0]:.3f} Y{p1[1]:.3f} Z{p1[2]:.3f} E{de:.5f} F{print_feedrate:.1f}"
            )
            curr_pos = p1.copy()

    if req.support_type == "contoured_pillars":
        # Vertical square breakaway pillars trimmed cleanly at z_ceiling - z_gap
        half_w = max(sup_width * 2.2, 1.0)
        sorted_cells = sorted(cell_ceilings.values(), key=lambda c: (round(c[0], 1), round(c[1], 1)))[:28]
        for cx, cy, z_ceil in sorted_cells:
            z_top = max(sup_height, z_ceil - z_gap)
            n_layers = max(1, min(int(math.floor(z_top / sup_height)), 12))
            z_levels = np.linspace(sup_height, z_top, n_layers, dtype=np.float64)
            for zl in z_levels:
                ring = [
                    np.array([cx - half_w, cy - half_w, zl], dtype=np.float64),
                    np.array([cx + half_w, cy - half_w, zl], dtype=np.float64),
                    np.array([cx + half_w, cy + half_w, zl], dtype=np.float64),
                    np.array([cx - half_w, cy + half_w, zl], dtype=np.float64),
                    np.array([cx - half_w, cy - half_w, zl], dtype=np.float64),
                ]
                add_print_polyline(ring)

    elif req.support_type == "contoured_grid":
        # Lightweight alternating X/Y support grid trimmed under overhanging regions
        z_max_sup = max(sup_height, float(np.max(pts_arr[:, 2])) - z_gap)
        n_layers = max(1, min(int(math.floor(z_max_sup / (sup_height * 2.0))), 8))
        z_levels = np.linspace(sup_height, z_max_sup, n_layers, dtype=np.float64)
        n_lines = max(3, min(10, int(round(max(x_max - x_min, y_max - y_min) / spacing)) + 1))
        xs = np.linspace(x_min, x_max, n_lines, dtype=np.float64)
        ys = np.linspace(y_min, y_max, n_lines, dtype=np.float64)

        for layer_i, zl in enumerate(z_levels):
            if layer_i % 2 == 0:
                for row_i, yv in enumerate(ys):
                    x_pair = (x_min, x_max) if row_i % 2 == 0 else (x_max, x_min)
                    add_print_polyline(
                        [
                            np.array([x_pair[0], yv, zl], dtype=np.float64),
                            np.array([x_pair[1], yv, zl], dtype=np.float64),
                        ]
                    )
            else:
                for col_i, xv in enumerate(xs):
                    y_pair = (y_min, y_max) if col_i % 2 == 0 else (y_max, y_min)
                    add_print_polyline(
                        [
                            np.array([xv, y_pair[0], zl], dtype=np.float64),
                            np.array([xv, y_pair[1], zl], dtype=np.float64),
                        ]
                    )

    elif req.support_type == "breakaway_interface":
        # Conformal thin Z-gap interface shell tracing directly underneath the curved overhang
        rows: dict[int, list[tuple[float, float, float]]] = {}
        for x, y, z in cell_ceilings.values():
            rj = int(round((y - y_min) / spacing))
            rows.setdefault(rj, []).append((x, y, max(sup_height, z - z_gap)))

        for idx, rj in enumerate(sorted(rows.keys())):
            row_pts = sorted(rows[rj], key=lambda p: p[0], reverse=(idx % 2 == 1))
            if len(row_pts) >= 2:
                add_print_polyline([np.array(p, dtype=np.float64) for p in row_pts])
            elif len(row_pts) == 1:
                px, py, pz = row_pts[0]
                add_print_polyline(
                    [
                        np.array([px - sup_width * 2.0, py, pz], dtype=np.float64),
                        np.array([px + sup_width * 2.0, py, pz], dtype=np.float64),
                    ]
                )

    return segments, gcode_lines, t_curr
