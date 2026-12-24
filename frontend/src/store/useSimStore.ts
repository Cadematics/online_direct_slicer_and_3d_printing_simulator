import { create } from 'zustand'
import type {
  NozzleEnvelope,
  PrinterPreset,
  Segment,
  SliceRequest,
  SliceResponse,
  ToolpathRenderMode,
  TransformMode,
  UploadResponse,
  Vec3,
  ViewMode,
} from '../types/slicer'

const API_BASE_URL =
  import.meta.env.VITE_API_BASE_URL ?? 'http://localhost:8000'

export const DEFAULT_NOZZLE_ENVELOPE: NozzleEnvelope = {
  nozzle_stickout_mm: 4.5,
  nozzle_cone_angle_deg: 45.0,
  shroud_radius_mm: 22.0,
  shroud_clearance_z_mm: 3.5,
}

export const DEFAULT_SLICE_PARAMS: SliceRequest = {
  amplitude: 4.0,
  frequency: 2.0,
  layer_count: 12,
  layer_height: 0.25,
  nozzle_diameter: 0.4,
  step_size: 1.5,
  bed_size_xy: 250.0,
  print_radius: 35.0,
  feedrate: 1200.0,
  mode: 'conformal_bspline',
  spline_degree: 2,
  iga_elements: 10,
  material: 'PLA',
  support_type: 'none',
  overhang_threshold_deg: 45.0,
  printer_preset: 'corexy_generic',
  nozzle_envelope: { ...DEFAULT_NOZZLE_ENVELOPE },
  upload_id: null,
  part_position: [0.0, 0.0, 0.0],
  part_rotation_deg: [0.0, 0.0, 0.0],
  part_scale: [1.0, 1.0, 1.0],
}

interface PlaybackSample {
  activeSegmentIndex: number
  nozzlePos: Vec3
  activeNormal: Vec3
  activeFieldVal: number
  activeERate: number
  activeIsTravel: boolean
}

function findSegmentIndexAtTime(segments: Segment[], t: number): number {
  const n = segments.length
  if (n === 0) return 0
  if (t <= segments[0].t_start) return 0
  if (t >= segments[n - 1].t_end) return n - 1

  let lo = 0
  let hi = n - 1
  while (lo <= hi) {
    const mid = (lo + hi) >>> 1
    const seg = segments[mid]
    if (t < seg.t_start) {
      hi = mid - 1
    } else if (t > seg.t_end) {
      lo = mid + 1
    } else {
      return mid
    }
  }
  return Math.min(Math.max(lo, 0), n - 1)
}

function sampleAtTime(
  segments: Segment[],
  t: number,
  bedSize: number,
): PlaybackSample {
  if (segments.length === 0) {
    return {
      activeSegmentIndex: 0,
      nozzlePos: [bedSize * 0.5, bedSize * 0.5, 10],
      activeNormal: [0, 0, 1],
      activeFieldVal: 0,
      activeERate: 0,
      activeIsTravel: true,
    }
  }

  const idx = findSegmentIndexAtTime(segments, t)
  const seg = segments[idx]
  const dur = seg.t_end - seg.t_start
  const alpha = dur > 1e-9 ? Math.min(Math.max((t - seg.t_start) / dur, 0), 1) : 1

  const nozzlePos: Vec3 = [
    seg.p0[0] + (seg.p1[0] - seg.p0[0]) * alpha,
    seg.p0[1] + (seg.p1[1] - seg.p0[1]) * alpha,
    seg.p0[2] + (seg.p1[2] - seg.p0[2]) * alpha,
  ]

  return {
    activeSegmentIndex: idx,
    nozzlePos,
    activeNormal: seg.normal,
    activeFieldVal: seg.field_val,
    activeERate: seg.e_rate,
    activeIsTravel: seg.is_travel,
  }
}

export interface SimState {
  data: SliceResponse | null
  loading: boolean
  error: string | null

  playing: boolean
  speed: number
  currentTime: number

  activeSegmentIndex: number
  nozzlePos: Vec3
  activeNormal: Vec3
  activeFieldVal: number
  activeERate: number
  activeIsTravel: boolean

  sliceParams: SliceRequest
  printerPresets: Record<string, PrinterPreset>
  uploadedGeometry: UploadResponse | null
  uploading: boolean
  uploadError: string | null

  renderMode: ToolpathRenderMode
  showTravels: boolean

  viewMode: ViewMode
  transformMode: TransformMode
  showPrepareToolpath: boolean
  partBboxMm: Vec3
  partMinZMm: number

  fetchPrinters: () => Promise<void>
  uploadGeometry: (file: File) => Promise<void>
  clearUploadedGeometry: () => void
  fetchSlice: (overrides?: Partial<SliceRequest>) => Promise<boolean>
  sliceAndSimulate: (overrides?: Partial<SliceRequest>) => Promise<void>
  stepTime: (dt: number) => void
  setCurrentTime: (t: number) => void
  togglePlay: () => void
  setSpeed: (s: number) => void
  setRenderMode: (mode: ToolpathRenderMode) => void
  toggleTravels: () => void
  setViewMode: (mode: ViewMode) => void
  setTransformMode: (mode: TransformMode) => void
  togglePrepareToolpath: () => void
  setPartTransform: (
    patch: Partial<
      Pick<SliceRequest, 'part_position' | 'part_rotation_deg' | 'part_scale'>
    >,
  ) => void
  setPartBounds: (bboxMm: Vec3, minZMm: number) => void
  centerPartOnBed: () => void
  dropPartToBed: () => void
  resetPartTransform: () => void
}

export const useSimStore = create<SimState>((set, get) => ({
  data: null,
  loading: false,
  error: null,

  playing: true,
  speed: 5,
  currentTime: 0,

  activeSegmentIndex: 0,
  nozzlePos: [
    DEFAULT_SLICE_PARAMS.bed_size_xy * 0.5,
    DEFAULT_SLICE_PARAMS.bed_size_xy * 0.5,
    10,
  ],
  activeNormal: [0, 0, 1],
  activeFieldVal: 0,
  activeERate: 0,
  activeIsTravel: true,

  sliceParams: {
    ...DEFAULT_SLICE_PARAMS,
    nozzle_envelope: { ...DEFAULT_NOZZLE_ENVELOPE },
  },
  printerPresets: {},
  uploadedGeometry: null,
  uploading: false,
  uploadError: null,

  renderMode: 'beads',
  showTravels: true,

  viewMode: 'prepare',
  transformMode: 'translate',
  showPrepareToolpath: true,
  partBboxMm: [70, 70, 7],
  partMinZMm: 0,

  fetchPrinters: async () => {
    try {
      const response = await fetch(`${API_BASE_URL}/api/printers`)
      if (!response.ok) return
      const presets = (await response.json()) as Record<string, PrinterPreset>
      set({ printerPresets: presets })
    } catch {
      // Keep fallback defaults if printers endpoint is unreachable
    }
  },

  uploadGeometry: async (file: File) => {
    set({ uploading: true, uploadError: null })
    try {
      const formData = new FormData()
      formData.append('file', file)
      const response = await fetch(`${API_BASE_URL}/api/upload`, {
        method: 'POST',
        body: formData,
      })
      if (!response.ok) {
        const detail = await response.text()
        throw new Error(`Upload failed (${response.status}): ${detail}`)
      }
      const uploaded = (await response.json()) as UploadResponse
      set({
        uploadedGeometry: uploaded,
        uploading: false,
        uploadError: null,
        partBboxMm: uploaded.bbox_mm,
        partMinZMm: 0,
      })
      await get().fetchSlice({
        upload_id: uploaded.upload_id,
        part_position: [0, 0, 0],
        part_rotation_deg: [0, 0, 0],
        part_scale: [1, 1, 1],
      })
    } catch (err: unknown) {
      const message =
        err instanceof Error ? err.message : 'Failed to upload geometry file'
      set({ uploading: false, uploadError: message })
    }
  },

  clearUploadedGeometry: () => {
    set({ uploadedGeometry: null, uploadError: null })
    void get().fetchSlice({
      upload_id: null,
      part_position: [0, 0, 0],
      part_rotation_deg: [0, 0, 0],
      part_scale: [1, 1, 1],
    })
  },

  fetchSlice: async (overrides?: Partial<SliceRequest>) => {
    const nextParams: SliceRequest = overrides
      ? { ...get().sliceParams, ...overrides }
      : get().sliceParams

    set({ loading: true, error: null, sliceParams: nextParams })

    try {
      const response = await fetch(`${API_BASE_URL}/api/slice`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(nextParams),
      })

      if (!response.ok) {
        const detail = await response.text()
        throw new Error(`Slice request failed (${response.status}): ${detail}`)
      }

      const data = (await response.json()) as SliceResponse
      const sample = sampleAtTime(data.segments, 0, nextParams.bed_size_xy)
      const isSimulating = get().viewMode === 'simulate'

      set({
        data,
        loading: false,
        error: null,
        currentTime: 0,
        playing: isSimulating,
        ...sample,
      })
      return true
    } catch (err: unknown) {
      const message =
        err instanceof Error ? err.message : 'Failed to fetch slice data'
      set({ loading: false, error: message })
      return false
    }
  },

  sliceAndSimulate: async (overrides?: Partial<SliceRequest>) => {
    const ok = await get().fetchSlice(overrides)
    if (!ok) return
    const { data, sliceParams } = get()
    const sample = sampleAtTime(
      data?.segments ?? [],
      0,
      sliceParams.bed_size_xy,
    )
    set({
      viewMode: 'simulate',
      currentTime: 0,
      playing: true,
      ...sample,
    })
  },

  stepTime: (dt: number) => {
    const { playing, data, currentTime, speed, sliceParams } = get()
    if (!playing || !data || data.segments.length === 0) return

    const totalTime = data.metadata.estimated_time_s
    if (totalTime <= 0) return

    const clampedDt = Math.min(Math.max(dt, 0), 0.1)
    const rawNext = currentTime + clampedDt * speed

    if (rawNext >= totalTime) {
      const sample = sampleAtTime(
        data.segments,
        totalTime,
        sliceParams.bed_size_xy,
      )
      set({
        currentTime: totalTime,
        playing: false,
        ...sample,
      })
      return
    }

    const sample = sampleAtTime(
      data.segments,
      rawNext,
      sliceParams.bed_size_xy,
    )
    set({
      currentTime: rawNext,
      ...sample,
    })
  },

  setCurrentTime: (t: number) => {
    const { data, sliceParams } = get()
    const totalTime = data?.metadata.estimated_time_s ?? 0
    const clamped = Math.min(Math.max(t, 0), totalTime)
    const sample = sampleAtTime(
      data?.segments ?? [],
      clamped,
      sliceParams.bed_size_xy,
    )
    set({
      currentTime: clamped,
      ...sample,
    })
  },

  togglePlay: () => {
    const { playing, data, currentTime, sliceParams } = get()
    if (!playing && data && currentTime >= data.metadata.estimated_time_s) {
      const sample = sampleAtTime(data.segments, 0, sliceParams.bed_size_xy)
      set({
        playing: true,
        currentTime: 0,
        ...sample,
      })
      return
    }
    set({ playing: !playing })
  },

  setSpeed: (s: number) => {
    set({ speed: Math.max(0.1, s) })
  },

  setRenderMode: (mode: ToolpathRenderMode) => {
    set({ renderMode: mode })
  },

  toggleTravels: () => {
    set((state) => ({ showTravels: !state.showTravels }))
  },

  setViewMode: (mode: ViewMode) => {
    set((state) => ({
      viewMode: mode,
      playing: mode === 'prepare' ? false : state.playing,
    }))
  },

  setTransformMode: (mode: TransformMode) => {
    set({ transformMode: mode })
  },

  togglePrepareToolpath: () => {
    set((state) => ({ showPrepareToolpath: !state.showPrepareToolpath }))
  },

  setPartTransform: (patch) => {
    set((state) => ({
      sliceParams: {
        ...state.sliceParams,
        ...patch,
      },
    }))
  },

  setPartBounds: (bboxMm: Vec3, minZMm: number) => {
    set({ partBboxMm: bboxMm, partMinZMm: minZMm })
  },

  centerPartOnBed: () => {
    set((state) => ({
      sliceParams: {
        ...state.sliceParams,
        part_position: [0, 0, state.sliceParams.part_position[2]],
      },
    }))
  },

  dropPartToBed: () => {
    set((state) => {
      const [px, py, pz] = state.sliceParams.part_position
      const nextZ = Math.round((pz - state.partMinZMm) * 100) / 100
      return {
        sliceParams: {
          ...state.sliceParams,
          part_position: [px, py, nextZ],
        },
        partMinZMm: 0,
      }
    })
  },

  resetPartTransform: () => {
    set((state) => ({
      sliceParams: {
        ...state.sliceParams,
        part_position: [0, 0, 0],
        part_rotation_deg: [0, 0, 0],
        part_scale: [1, 1, 1],
      },
    }))
  },
}))
