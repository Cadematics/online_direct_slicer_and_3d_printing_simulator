"""Pydantic request and response schemas for the IGA non-planar slicer API."""

from typing import Literal

from pydantic import BaseModel, Field, model_validator


class NozzleEnvelope(BaseModel):
    """Physical nozzle-cone and fan-shroud clearance envelope around the nozzle tip."""

    nozzle_stickout_mm: float = Field(
        default=4.5,
        gt=0.5,
        le=30.0,
        description="Exposed vertical stickout of the nozzle cone below the heatblock/shroud in mm.",
    )
    nozzle_cone_angle_deg: float = Field(
        default=45.0,
        ge=10.0,
        le=80.0,
        description="Nozzle outer cone half-angle from vertical in degrees.",
    )
    shroud_radius_mm: float = Field(
        default=22.0,
        gt=1.0,
        le=100.0,
        description="Horizontal radius of the printhead fan shroud footprint in mm.",
    )
    shroud_clearance_z_mm: float = Field(
        default=3.5,
        ge=0.1,
        le=30.0,
        description="Vertical clearance from nozzle tip to bottom of the fan shroud in mm.",
    )


class PrinterPreset(BaseModel):
    """Hardware build volume, kinematics, and clearance envelope for a 3D printer preset."""

    id: str = Field(..., min_length=1)
    name: str = Field(..., min_length=1)
    bed_size_xy: float = Field(..., gt=20.0, le=1000.0)
    max_z: float = Field(..., gt=20.0, le=1000.0)
    kinematics: Literal["corexy", "cartesian"]
    nozzle_envelope: NozzleEnvelope


class UploadResponse(BaseModel):
    """Metadata returned by POST /api/upload for a validated and normalized 3D model."""

    upload_id: str
    filename: str
    format: str
    bbox_mm: list[float] = Field(..., min_length=3, max_length=3)
    triangle_count: int = Field(..., ge=0)
    warnings: list[str] = Field(default_factory=list)


class SliceRequest(BaseModel):
    """Input parameters controlling non-planar conformal surface slicing."""

    amplitude: float = Field(
        default=4.0,
        ge=0.0,
        le=50.0,
        description="Peak amplitude of the conformal wave field in mm.",
    )
    frequency: float = Field(
        default=2.0,
        gt=0.0,
        le=20.0,
        description="Spatial wave frequency across the print radius.",
    )
    layer_count: int = Field(
        default=12,
        ge=1,
        le=500,
        description="Number of stacked conformal layers.",
    )
    layer_height: float = Field(
        default=0.25,
        gt=0.02,
        le=2.0,
        description="Nominal vertical layer spacing in mm.",
    )
    nozzle_diameter: float = Field(
        default=0.4,
        gt=0.1,
        le=2.0,
        description="Extruder nozzle orifice diameter in mm.",
    )
    step_size: float = Field(
        default=1.5,
        gt=0.1,
        le=20.0,
        description="Target arc-length discretization step size in mm.",
    )
    bed_size_xy: float = Field(
        default=250.0,
        gt=20.0,
        le=1000.0,
        description="Square CoreXY build plate dimension in mm.",
    )
    print_radius: float = Field(
        default=35.0,
        gt=2.0,
        le=450.0,
        description="Outer radius of the conformal spiral toolpath in mm.",
    )
    feedrate: float = Field(
        default=1200.0,
        gt=60.0,
        le=30000.0,
        description="Printing feedrate in mm/min.",
    )
    mode: Literal[
        "planar_standard",
        "parametric_wave",
        "conformal_bspline",
        "stress_field",
        "hybrid_planar_iga",
    ] = Field(
        default="conformal_bspline",
        description="Slicing engine mode: standard planar slicing, analytical parametric wave, B-spline conformal patch, IGA scalar stress field, or hybrid planar-to-IGA.",
    )
    spline_degree: int = Field(
        default=2,
        ge=1,
        le=4,
        description="B-spline polynomial degree p (1..4) for IGA modes.",
    )
    iga_elements: int = Field(
        default=10,
        ge=4,
        le=24,
        description="Number of IGA B-spline elements per parametric axis (4..24).",
    )
    material: Literal["PLA", "PETG", "ASA", "PA_CF"] = Field(
        default="PLA",
        description="Filament material preset controlling temperatures, fan speed, density, and slope flow compensation.",
    )
    support_type: Literal["none", "contoured_pillars", "contoured_grid", "breakaway_interface"] = Field(
        default="none",
        description="Breakaway support structure strategy beneath overhanging non-planar regions.",
    )
    overhang_threshold_deg: float = Field(
        default=45.0,
        ge=5.0,
        le=85.0,
        description="Minimum local slope angle in degrees requiring support generation.",
    )
    printer_preset: str = Field(
        default="corexy_generic",
        description="Printer hardware preset ID (e.g., corexy_generic, bambu_x1c, prusa_mk4, voron_24, ender3_v3).",
    )
    nozzle_envelope: NozzleEnvelope | None = Field(
        default=None,
        description="Optional override for the printer preset nozzle/shroud clearance envelope.",
    )
    upload_id: str | None = Field(
        default=None,
        description="Optional uploaded geometry ID from POST /api/upload to sample top-surface heights from.",
    )
    part_position: list[float] = Field(
        default_factory=lambda: [0.0, 0.0, 0.0],
        min_length=3,
        max_length=3,
        description="Optional part placement offset [x, y, z] in mm (XY offset from bed center, Z offset from bed).",
    )
    part_rotation_deg: list[float] = Field(
        default_factory=lambda: [0.0, 0.0, 0.0],
        min_length=3,
        max_length=3,
        description="Optional part Euler XYZ rotation [rx, ry, rz] in degrees applied before slicing.",
    )
    part_scale: list[float] = Field(
        default_factory=lambda: [1.0, 1.0, 1.0],
        min_length=3,
        max_length=3,
        description="Optional part scale factors [sx, sy, sz] applied before slicing.",
    )

    @model_validator(mode="after")
    def validate_fits_on_bed(self) -> "SliceRequest":
        if self.print_radius * 2.0 > self.bed_size_xy:
            raise ValueError(
                f"print_radius ({self.print_radius} mm) exceeds half of bed_size_xy ({self.bed_size_xy} mm)."
            )
        if any(s <= 0.01 or s > 20.0 for s in self.part_scale):
            raise ValueError(
                f"part_scale values ({self.part_scale}) must each be in (0.01, 20.0]."
            )
        return self


class Segment(BaseModel):
    """Single linear toolpath move with surface normal, variable extrusion, and timing."""

    p0: list[float] = Field(..., min_length=3, max_length=3, description="Start point [x, y, z] in mm.")
    p1: list[float] = Field(..., min_length=3, max_length=3, description="End point [x, y, z] in mm.")
    normal: list[float] = Field(
        ..., min_length=3, max_length=3, description="Unit surface normal [nx, ny, nz] at segment midpoint."
    )
    width: float = Field(..., ge=0.0, description="Extruded bead width in mm (0 for travel).")
    height: float = Field(..., ge=0.0, description="Effective normal layer thickness in mm (0 for travel).")
    e_rate: float = Field(
        ..., ge=0.0, description="Variable filament extrusion rate (mm filament per mm path)."
    )
    field_val: float = Field(..., ge=0.0, le=1.0, description="Normalized scalar field value in [0, 1].")
    t_start: float = Field(..., ge=0.0, description="Segment start timestamp in seconds.")
    t_end: float = Field(..., ge=0.0, description="Segment end timestamp in seconds.")
    is_travel: bool = Field(..., description="True for non-extruding rapid/travel moves.")
    is_support: bool = Field(
        default=False,
        description="True for breakaway support structure segments.",
    )
    has_collision: bool = Field(
        default=False,
        description="True when the nozzle cone or fan shroud interferes with previously deposited plastic.",
    )
    collision_reason: str | None = Field(
        default=None,
        description="Human-readable collision diagnostic when has_collision is True.",
    )


class ComparisonMetrics(BaseModel):
    """Side-by-side comparison metrics between planar and non-planar IGA slicing."""

    iga_time_s: float = Field(..., ge=0.0)
    planar_time_s: float = Field(..., ge=0.0)
    iga_filament_g: float = Field(..., ge=0.0)
    planar_filament_g: float = Field(..., ge=0.0)
    max_overhang_deg: float = Field(..., ge=0.0, le=90.0)
    stair_step_reduction_pct: float = Field(..., ge=0.0, le=100.0)


class SliceMetadata(BaseModel):
    """Summary metadata describing the sliced non-planar toolpath."""

    total_segments: int = Field(..., ge=0)
    estimated_time_s: float = Field(..., ge=0.0)
    printer_type: Literal["corexy", "cartesian"] = "corexy"
    field_range: list[float] = Field(
        ..., min_length=2, max_length=2, description="Unnormalized [min, max] range of the evaluated scalar field."
    )
    mode: str | None = Field(
        default=None,
        description="Slicing engine mode used to generate this toolpath.",
    )
    solve_time_ms: float | None = Field(
        default=None,
        ge=0.0,
        description="IGA assembly/solve or surface field evaluation time in milliseconds.",
    )
    field_label: str | None = Field(
        default=None,
        description="Human-readable label describing the scalar field mapped to field_val.",
    )
    collision_count: int = Field(
        default=0,
        ge=0,
        description="Total number of segments with detected nozzle/shroud collisions.",
    )
    support_count: int = Field(
        default=0,
        ge=0,
        description="Total number of non-travel breakaway support segments generated.",
    )
    min_clearance_mm: float = Field(
        default=0.0,
        description="Minimum clearance in mm across the toolpath (negative values indicate interference).",
    )
    comparison: ComparisonMetrics | None = Field(
        default=None,
        description="Planar vs. non-planar IGA print time, filament weight, overhang, and stair-stepping metrics.",
    )


class SliceResponse(BaseModel):
    """Full response containing metadata, CoreXY G-code, and structured toolpath segments."""

    metadata: SliceMetadata
    gcode: str
    segments: list[Segment]
