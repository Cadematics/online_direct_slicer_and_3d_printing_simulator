export type Vec3 = [number, number, number]

export type SliceMode =
  | 'planar_standard'
  | 'parametric_wave'
  | 'conformal_bspline'
  | 'stress_field'
  | 'hybrid_planar_iga'

export type ViewMode = 'prepare' | 'simulate'

export type TransformMode = 'translate' | 'rotate' | 'scale'

export type ModelExportFormat = 'glb' | 'obj' | 'stl' | 'step'

export type MaterialType = 'PLA' | 'PETG' | 'ASA' | 'PA_CF'

export type SupportType =
  | 'none'
  | 'contoured_pillars'
  | 'contoured_grid'
  | 'breakaway_interface'

export interface NozzleEnvelope {
  nozzle_stickout_mm: number
  nozzle_cone_angle_deg: number
  shroud_radius_mm: number
  shroud_clearance_z_mm: number
}

export interface PrinterPreset {
  id: string
  name: string
  bed_size_xy: number
  max_z: number
  kinematics: 'corexy' | 'cartesian'
  nozzle_envelope: NozzleEnvelope
}

export interface UploadResponse {
  upload_id: string
  filename: string
  format: string
  bbox_mm: Vec3
  triangle_count: number
  warnings: string[]
}

export interface ComparisonMetrics {
  iga_time_s: number
  planar_time_s: number
  iga_filament_g: number
  planar_filament_g: number
  max_overhang_deg: number
  stair_step_reduction_pct: number
}

export interface SliceRequest {
  amplitude: number
  frequency: number
  layer_count: number
  layer_height: number
  nozzle_diameter: number
  step_size: number
  bed_size_xy: number
  print_radius: number
  feedrate: number
  mode: SliceMode
  spline_degree: number
  iga_elements: number
  material: MaterialType
  support_type: SupportType
  overhang_threshold_deg: number
  printer_preset: string
  nozzle_envelope?: NozzleEnvelope
  upload_id?: string | null
  part_position: Vec3
  part_rotation_deg: Vec3
  part_scale: Vec3
}

export interface Segment {
  p0: Vec3
  p1: Vec3
  normal: Vec3
  width: number
  height: number
  e_rate: number
  field_val: number
  t_start: number
  t_end: number
  is_travel: boolean
  is_support?: boolean
  has_collision?: boolean
  collision_reason?: string | null
}

export interface SliceMetadata {
  total_segments: number
  estimated_time_s: number
  printer_type: 'corexy' | 'cartesian'
  field_range: [number, number]
  mode?: SliceMode | string
  solve_time_ms?: number
  field_label?: string
  collision_count?: number
  support_count?: number
  min_clearance_mm?: number
  comparison?: ComparisonMetrics | null
}

export interface SliceResponse {
  metadata: SliceMetadata
  gcode: string
  segments: Segment[]
}

export type CameraPreset = 'ISO' | 'TOP' | 'FRONT'

export type ToolpathRenderMode = 'beads' | 'centerlines'
