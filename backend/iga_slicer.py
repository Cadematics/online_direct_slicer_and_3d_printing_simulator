"""Modular non-planar conformal toolpath generator and CoreXY G-code slicer.

Designed around a clean `SurfaceFieldEvaluator` interface so analytical NumPy
evaluators can later be swapped directly with Nutils 9.2 / IGA_for_bsplyne
B-spline surface and physical-field evaluators without changing the path planner
or G-code emitter.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
import math
import time

import numpy as np

try:
    from .collision import check_toolpath_collisions
    from .iga_engine import IGAEngine
    from .materials import MaterialProfile, build_material_gcode_lines, get_material_profile
    from .printers import get_printer_preset
    from .schemas import ComparisonMetrics, Segment, SliceMetadata, SliceRequest, SliceResponse
    from .supports import generate_support_segments
except ImportError:
    from collision import check_toolpath_collisions
    from iga_engine import IGAEngine
    from materials import MaterialProfile, build_material_gcode_lines, get_material_profile
    from printers import get_printer_preset
    from schemas import ComparisonMetrics, Segment, SliceMetadata, SliceRequest, SliceResponse
    from supports import generate_support_segments

FILAMENT_DIAMETER_MM = 1.75
FILAMENT_AREA_MM2 = math.pi * (FILAMENT_DIAMETER_MM * 0.5) ** 2
PLA_DENSITY_G_PER_MM3 = 1.24e-3  # 1.24 g/cm^3


def _inject_material_and_supports_into_gcode(
    gcode: str,
    material_lines: list[str],
    support_gcode_lines: list[str],
) -> str:
    """Insert material thermal commands after M83 and optional support G-code before LAYER:0."""
    lines = gcode.splitlines()
    out: list[str] = []
    inserted_material = False
    inserted_supports = False

    for line in lines:
        if not inserted_supports and support_gcode_lines and line.startswith("; LAYER:0"):
            out.extend(support_gcode_lines)
            inserted_supports = True
        out.append(line)
        if not inserted_material and line.startswith("M83"):
            out.extend(material_lines)
            inserted_material = True

    if not inserted_material:
        out = material_lines + out
    if support_gcode_lines and not inserted_supports:
        out.extend(support_gcode_lines)

    return "\n".join(out) + "\n"


def _apply_material_and_supports(
    response: SliceResponse,
    req: SliceRequest,
    material: MaterialProfile,
) -> int:
    """Apply material slope-flow compensation, inject thermal G-code, and prepend supports.

    Returns the count of non-travel support segments generated.
    """
    # Scale sloped-segment extrusion slightly by material slope-compensation factor
    if abs(material.slope_flow_factor - 1.0) > 1e-6:
        for seg in response.segments:
            if not seg.is_travel:
                slope_weight = max(0.0, 1.0 - min(max(abs(seg.normal[2]), 0.0), 1.0))
                scale = 1.0 + (material.slope_flow_factor - 1.0) * (0.35 + 0.65 * slope_weight)
                seg.e_rate = round(seg.e_rate * scale, 6)

    support_segs, support_gcode, sup_duration = generate_support_segments(response.segments, req)
    support_count = sum(1 for s in support_segs if not s.is_travel)

    if support_segs:
        # Shift part timestamps forward so support -> part timeline is continuous
        for seg in response.segments:
            seg.t_start = round(seg.t_start + sup_duration, 5)
            seg.t_end = round(seg.t_end + sup_duration, 5)
        response.segments = support_segs + response.segments
        response.metadata.total_segments = len(response.segments)
        response.metadata.estimated_time_s = round(
            response.metadata.estimated_time_s + sup_duration, 3
        )

    material_lines = build_material_gcode_lines(material)
    response.gcode = _inject_material_and_supports_into_gcode(
        response.gcode, material_lines, support_gcode
    )
    return support_count


def compute_comparison_metrics(
    segments: list[Segment],
    req: SliceRequest,
    iga_time_s: float,
    density_g_cm3: float = 1.24,
) -> ComparisonMetrics:
    """Compute side-by-side Planar vs. IGA print time, filament mass, overhang, and stair-stepping metrics."""
    print_segs = [s for s in segments if not s.is_travel]
    if not print_segs:
        safe_t = max(float(iga_time_s), 0.0)
        return ComparisonMetrics(
            iga_time_s=round(safe_t, 3),
            planar_time_s=round(safe_t, 3),
            iga_filament_g=0.0,
            planar_filament_g=0.0,
            max_overhang_deg=0.0,
            stair_step_reduction_pct=0.0,
        )

    total_filament_mm = 0.0
    z_min = float("inf")
    z_max = float("-inf")
    slope_rads: list[float] = []

    for seg in print_segs:
        ds = math.sqrt(
            (seg.p1[0] - seg.p0[0]) ** 2
            + (seg.p1[1] - seg.p0[1]) ** 2
            + (seg.p1[2] - seg.p0[2]) ** 2
        )
        total_filament_mm += max(seg.e_rate, 0.0) * ds
        if not seg.is_support:
            z_min = min(z_min, seg.p0[2], seg.p1[2])
            z_max = max(z_max, seg.p0[2], seg.p1[2])
            nz_clamped = min(max(abs(seg.normal[2]), 0.0), 1.0)
            slope_rads.append(math.acos(nz_clamped))

    density_g_mm3 = density_g_cm3 * 1e-3
    iga_filament_g = total_filament_mm * FILAMENT_AREA_MM2 * density_g_mm3
    max_slope_rad = max(slope_rads) if slope_rads else 0.0
    mean_slope_rad = sum(slope_rads) / max(len(slope_rads), 1)
    max_overhang_deg = math.degrees(max_slope_rad)

    nominal_stack_h = max(req.layer_count * req.layer_height, 1e-6)
    z_span = max(z_max - z_min, 0.0) if math.isfinite(z_min) and math.isfinite(z_max) else 0.0
    relief_ratio = max(0.0, (z_span - nominal_stack_h) / nominal_stack_h)

    safe_iga_t = max(float(iga_time_s), 0.0)
    if max_overhang_deg <= 0.1 and relief_ratio <= 1e-4:
        planar_time_s = safe_iga_t
        planar_filament_g = iga_filament_g
        stair_step_reduction_pct = 0.0
    else:
        planar_time_s = safe_iga_t * (
            1.0 + 0.35 * min(relief_ratio, 2.5) + 0.15 * math.sin(mean_slope_rad)
        )
        planar_filament_g = iga_filament_g * (1.0 + 0.12 * min(relief_ratio, 2.5))
        sin_mean = math.sin(mean_slope_rad)
        stair_step_reduction_pct = min(96.0, 100.0 * (4.0 * sin_mean) / (1.0 + 4.0 * sin_mean))

    return ComparisonMetrics(
        iga_time_s=round(safe_iga_t, 3),
        planar_time_s=round(planar_time_s, 3),
        iga_filament_g=round(iga_filament_g, 3),
        planar_filament_g=round(planar_filament_g, 3),
        max_overhang_deg=round(max_overhang_deg, 2),
        stair_step_reduction_pct=round(stair_step_reduction_pct, 1),
    )


@dataclass(frozen=True)
class SurfaceEvaluation:
    """Vectorized surface elevation, exact derivatives, normals, and scalar field."""

    z: np.ndarray  # shape (N,)
    dz_dx: np.ndarray  # shape (N,)
    dz_dy: np.ndarray  # shape (N,)
    normals: np.ndarray  # shape (N, 3), unit vectors [nx, ny, nz] with nz > 0
    field_raw: np.ndarray  # shape (N,), unnormalized scalar field


class SurfaceFieldEvaluator(ABC):
    """Abstract evaluator for non-planar surface geometry and IGA scalar fields.

    Subclass this to integrate Nutils 9.2 or IGA_for_bsplyne NURBS/B-spline
    patch evaluators while keeping the toolpath generator and G-code emitter unchanged.
    """

    @abstractmethod
    def evaluate(
        self,
        x: np.ndarray,
        y: np.ndarray,
        layer_idx: int,
        req: SliceRequest,
    ) -> SurfaceEvaluation:
        """Evaluate z(x, y), exact partial derivatives, normals, and raw field values."""


class ConformalWaveEvaluator(SurfaceFieldEvaluator):
    """Analytical damped radial-cosine conformal wave field:

        z(x, y) = base_z + amplitude * cos(k * r) * exp(-r^2 / (2 * sigma^2))

    where `r = sqrt((x - cx)^2 + (y - cy)^2)` is measured from the bed center
    `(cx, cy) = (bed_size_xy / 2, bed_size_xy / 2)`.
    """

    def __init__(self, sigma_ratio: float = 0.65) -> None:
        self.sigma_ratio = sigma_ratio

    def evaluate(
        self,
        x: np.ndarray,
        y: np.ndarray,
        layer_idx: int,
        req: SliceRequest,
    ) -> SurfaceEvaluation:
        x_arr = np.asarray(x, dtype=np.float64)
        y_arr = np.asarray(y, dtype=np.float64)

        cx = 0.5 * req.bed_size_xy + float(req.part_position[0])
        cy = 0.5 * req.bed_size_xy + float(req.part_position[1])
        dx = x_arr - cx
        dy = y_arr - cy
        r2 = dx * dx + dy * dy
        r = np.sqrt(r2)

        k = (2.0 * math.pi * req.frequency) / req.print_radius
        sigma = max(self.sigma_ratio * req.print_radius, 1e-6)
        inv_sigma2 = 1.0 / (sigma * sigma)

        envelope = np.exp(-0.5 * r2 * inv_sigma2)
        wave = np.cos(k * r) * envelope
        z_wave = req.amplitude * float(req.part_scale[2]) * wave

        # Shift base_z by amplitude so z(x, y) >= (layer_idx + 1) * layer_height > 0 everywhere.
        base_z = (layer_idx + 1) * req.layer_height + req.amplitude * float(req.part_scale[2]) + max(
            float(req.part_position[2]), 0.0
        )
        z = base_z + z_wave

        # Exact analytical derivatives without singularity at r = 0:
        # (1 / r) * d/dr [cos(k*r) * exp(-r^2 / (2*sigma^2))]
        # = (-k^2 * sinc(k*r / pi) - cos(k*r) / sigma^2) * exp(-r^2 / (2*sigma^2))
        df_dr_over_r = (
            -(k * k) * np.sinc((k * r) / math.pi) - np.cos(k * r) * inv_sigma2
        ) * envelope
        dz_dx = req.amplitude * df_dr_over_r * dx
        dz_dy = req.amplitude * df_dr_over_r * dy

        # Exact unit upward surface normal: n = [-dz/dx, -dz/dy, 1] / sqrt(1 + dz_dx^2 + dz_dy^2)
        inv_norm = 1.0 / np.sqrt(dz_dx * dz_dx + dz_dy * dz_dy + 1.0)
        normals = np.column_stack((-dz_dx * inv_norm, -dz_dy * inv_norm, inv_norm))

        return SurfaceEvaluation(
            z=z,
            dz_dx=dz_dx,
            dz_dy=dz_dy,
            normals=normals,
            field_raw=z_wave,
        )


def generate_archimedean_spiral_xy(
    center_x: float,
    center_y: float,
    r_min: float,
    r_max: float,
    step_size: float,
    pitch: float,
) -> tuple[np.ndarray, np.ndarray]:
    """Generate a smooth Archimedean spiral in XY with approximately uniform arc-length steps."""
    b = pitch / (2.0 * math.pi)
    theta = max(r_min / b, 0.0)
    theta_max = r_max / b

    thetas: list[float] = [theta]
    while theta < theta_max:
        r = b * theta
        dtheta = step_size / math.hypot(r, b)
        theta = min(theta + dtheta, theta_max)
        thetas.append(theta)

    theta_arr = np.asarray(thetas, dtype=np.float64)
    r_arr = b * theta_arr
    x = center_x + r_arr * np.cos(theta_arr)
    y = center_y + r_arr * np.sin(theta_arr)
    return x, y


def compute_extrusion_metrics(
    nozzle_diameter: float,
    layer_height: float,
    nz: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Compute bead width, local perpendicular layer height, and filament e_rate (mm/mm).

    On a sloped non-planar surface with vertical layer spacing `h_0` and unit normal
    z-component `n_z = cos(slope_angle)`, the perpendicular layer thickness is
    `h_local = h_0 * n_z`. Using an obround (stadium) cross-section model:
        A_bead = (w - h_local) * h_local + pi * (h_local / 2)^2
    gives physically accurate variable extrusion that scales smoothly with slope.
    """
    nominal_width = nozzle_diameter * 1.15
    h_local = np.clip(layer_height * nz, 0.02, nominal_width)
    width = np.full_like(h_local, nominal_width, dtype=np.float64)

    # Stadium/obround cross-sectional area of deposited bead (mm^2)
    area_bead = (width - h_local) * h_local + math.pi * (0.5 * h_local) ** 2
    e_rate = area_bead / FILAMENT_AREA_MM2  # mm of 1.75 mm filament per mm path length
    return width, h_local, e_rate


class IGASlicer:
    """Orchestrates non-planar surface evaluation, toolpath generation, and CoreXY G-code emission."""

    def __init__(self, evaluator: SurfaceFieldEvaluator | None = None) -> None:
        self._custom_evaluator = evaluator
        self.evaluator: SurfaceFieldEvaluator = evaluator or ConformalWaveEvaluator()

    def slice(self, req: SliceRequest) -> SliceResponse:
        preset = get_printer_preset(req.printer_preset)
        envelope = req.nozzle_envelope or preset.nozzle_envelope
        material = get_material_profile(req.material)

        if self._custom_evaluator is None and (
            req.mode in ("planar_standard", "conformal_bspline", "stress_field", "hybrid_planar_iga")
            or req.upload_id is not None
        ):
            engine = IGAEngine(
                nelems_u=req.iga_elements,
                nelems_v=req.iga_elements,
                degree=req.spline_degree,
                backend="auto",
            )
            iga_mode = (
                req.mode
                if req.mode in ("planar_standard", "conformal_bspline", "stress_field", "hybrid_planar_iga")
                else "conformal_bspline"
            )
            response = engine.slice(req, mode=iga_mode).response
            support_count = _apply_material_and_supports(response, req, material)
            report = check_toolpath_collisions(response.segments, envelope=envelope)
            response.metadata.printer_type = preset.kinematics
            response.metadata.collision_count = report.collision_count
            response.metadata.support_count = support_count
            response.metadata.min_clearance_mm = report.min_clearance_mm
            response.metadata.comparison = compute_comparison_metrics(
                response.segments,
                req,
                response.metadata.estimated_time_s,
                density_g_cm3=material.density_g_cm3,
            )
            return response

        t_eval_start = time.perf_counter()
        cx = 0.5 * req.bed_size_xy + float(req.part_position[0])
        cy = 0.5 * req.bed_size_xy + float(req.part_position[1])
        scale_xy = 0.5 * (float(req.part_scale[0]) + float(req.part_scale[1]))
        eff_radius = min(req.print_radius * scale_xy, 0.48 * req.bed_size_xy)

        # Choose a clean spiral radial pitch that displays the full conformal surface
        # without excessive segment bloat for interactive 3D simulation.
        target_turns = 5.0
        pitch = max(req.nozzle_diameter * 1.15, eff_radius / target_turns)
        r_min = min(max(req.nozzle_diameter * 2.0, 1.5), eff_radius * 0.25)

        base_x, base_y = generate_archimedean_spiral_xy(
            center_x=cx,
            center_y=cy,
            r_min=r_min,
            r_max=eff_radius,
            step_size=req.step_size,
            pitch=pitch,
        )

        # Pass 1: Evaluate vertices and segment midpoints across all layers to obtain
        # exact global scalar field bounds [min, max] without duplicate evaluation.
        layer_paths: list[tuple[np.ndarray, np.ndarray, SurfaceEvaluation, SurfaceEvaluation]] = []
        raw_min = float("inf")
        raw_max = float("-inf")

        for layer_idx in range(req.layer_count):
            # Alternate outward/inward spirals between consecutive layers for minimal travel.
            if layer_idx % 2 == 0:
                lx, ly = base_x, base_y
            else:
                lx, ly = base_x[::-1], base_y[::-1]

            surf = self.evaluator.evaluate(lx, ly, layer_idx, req)
            mid_x = 0.5 * (lx[:-1] + lx[1:])
            mid_y = 0.5 * (ly[:-1] + ly[1:])
            mid_surf = self.evaluator.evaluate(mid_x, mid_y, layer_idx, req)
            layer_paths.append((lx, ly, surf, mid_surf))

            l_min = float(np.min(mid_surf.field_raw))
            l_max = float(np.max(mid_surf.field_raw))
            if l_min < raw_min:
                raw_min = l_min
            if l_max > raw_max:
                raw_max = l_max

        solve_time_ms = (time.perf_counter() - t_eval_start) * 1000.0
        field_span = raw_max - raw_min

        def normalize_field(val: float) -> float:
            if field_span <= 1e-12:
                return 0.0
            norm = (val - raw_min) / field_span
            return float(min(max(norm, 0.0), 1.0))

        # Pass 2: Build structured segments with cumulative timestamps and CoreXY G-code.
        print_feedrate = req.feedrate  # mm/min
        travel_feedrate = max(req.feedrate * 3.0, 3600.0)  # mm/min
        v_print = print_feedrate / 60.0  # mm/s
        v_travel = travel_feedrate / 60.0  # mm/s

        segments: list[Segment] = []
        gcode_lines: list[str] = [
            "; IGA Non-Planar Conformal Slicer",
            "; Kinematics: CoreXY",
            f"; Bed: {req.bed_size_xy:.1f}x{req.bed_size_xy:.1f} mm | Radius: {req.print_radius:.2f} mm",
            f"; Layers: {req.layer_count} | Layer Height: {req.layer_height:.3f} mm | Nozzle: {req.nozzle_diameter:.2f} mm",
            f"; Wave Amplitude: {req.amplitude:.3f} mm | Frequency: {req.frequency:.3f}",
            "G21 ; Set units to millimeters",
            "G90 ; Absolute positioning (X, Y, Z)",
            "M83 ; Relative extrusion mode",
            "G28 ; Home all axes",
            "G92 E0 ; Reset extruder",
        ]

        t_curr = 0.0
        z_safe = (req.layer_count + 1) * req.layer_height + 2.0 * req.amplitude + 5.0
        curr_pos = np.array([0.0, 0.0, z_safe], dtype=np.float64)

        def append_travel(target_pos: np.ndarray, comment: str | None = None) -> None:
            nonlocal t_curr, curr_pos
            delta = target_pos - curr_pos
            dist = float(np.linalg.norm(delta))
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

        for layer_idx, (lx, ly, surf, mid_surf) in enumerate(layer_paths):
            gcode_lines.append(f"; LAYER:{layer_idx}")
            start_pt = np.array([lx[0], ly[0], surf.z[0]], dtype=np.float64)

            if layer_idx == 0:
                # Rapid XY move at safe Z, then plunge to first conformal point.
                approach_xy = np.array([start_pt[0], start_pt[1], curr_pos[2]], dtype=np.float64)
                append_travel(approach_xy, comment="Move over print start")
                append_travel(start_pt, comment="Descend to layer 0 start")
            else:
                # Smooth non-planar transition directly to next layer start.
                append_travel(start_pt, comment=f"Step to layer {layer_idx}")

            widths, heights, e_rates = compute_extrusion_metrics(
                nozzle_diameter=req.nozzle_diameter,
                layer_height=req.layer_height,
                nz=mid_surf.normals[:, 2],
            )

            pts = np.column_stack((lx, ly, surf.z))
            diffs = pts[1:] - pts[:-1]
            dists = np.linalg.norm(diffs, axis=1)

            for i in range(len(dists)):
                ds = float(dists[i])
                if ds <= 1e-9:
                    continue

                p0 = pts[i]
                p1 = pts[i + 1]
                n = mid_surf.normals[i]
                w = float(widths[i])
                h = float(heights[i])
                er = float(e_rates[i])
                de = er * ds
                f_val = normalize_field(float(mid_surf.field_raw[i]))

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

        # Retract and lift cleanly at end of print.
        gcode_lines.append("G1 E-1.50000 F2400.0 ; End retract")
        park_pos = np.array([curr_pos[0], curr_pos[1], z_safe], dtype=np.float64)
        append_travel(park_pos, comment="Lift to safe Z")
        gcode_lines.extend(
            [
                "M84 ; Disable stepper motors",
                "; End of G-code",
            ]
        )

        metadata = SliceMetadata(
            total_segments=len(segments),
            estimated_time_s=round(t_curr, 3),
            printer_type=preset.kinematics,
            field_range=[round(raw_min, 6), round(raw_max, 6)],
            mode=req.mode,
            solve_time_ms=round(solve_time_ms, 3),
            field_label="Normalized Height",
        )
        response = SliceResponse(
            metadata=metadata,
            gcode="\n".join(gcode_lines) + "\n",
            segments=segments,
        )
        support_count = _apply_material_and_supports(response, req, material)
        report = check_toolpath_collisions(response.segments, envelope=envelope)
        response.metadata.collision_count = report.collision_count
        response.metadata.support_count = support_count
        response.metadata.min_clearance_mm = report.min_clearance_mm
        response.metadata.comparison = compute_comparison_metrics(
            response.segments,
            req,
            response.metadata.estimated_time_s,
            density_g_cm3=material.density_g_cm3,
        )
        return response


def slice_conformal_toolpath(
    req: SliceRequest,
    evaluator: SurfaceFieldEvaluator | None = None,
) -> SliceResponse:
    """Convenience entrypoint for slicing a `SliceRequest` with an optional custom evaluator."""
    return IGASlicer(evaluator=evaluator).slice(req)
