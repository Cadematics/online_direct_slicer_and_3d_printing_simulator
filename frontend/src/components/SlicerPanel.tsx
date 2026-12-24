import {
  Box,
  ChevronDown,
  ChevronUp,
  Download,
  FileText,
  FileUp,
  Loader2,
  Package,
  Play,
  RefreshCw,
  RotateCcw,
  ShieldAlert,
  SlidersHorizontal,
  X,
} from 'lucide-react'
import {
  useRef,
  useState,
  type ChangeEvent,
  type CSSProperties,
  type DragEvent,
} from 'react'
import {
  DEFAULT_NOZZLE_ENVELOPE,
  DEFAULT_SLICE_PARAMS,
  useSimStore,
} from '../store/useSimStore'
import type {
  MaterialType,
  ModelExportFormat,
  NozzleEnvelope,
  SliceMode,
  SliceRequest,
  SupportType,
} from '../types/slicer'

const API_BASE_URL =
  import.meta.env.VITE_API_BASE_URL ?? 'http://localhost:8000'

type NumericControlKey =
  | 'amplitude'
  | 'frequency'
  | 'layer_count'
  | 'layer_height'
  | 'nozzle_diameter'
  | 'step_size'
  | 'spline_degree'
  | 'iga_elements'
  | 'overhang_threshold_deg'

interface SliderControlDef {
  key: NumericControlKey
  label: string
  unit: string
  min: number
  max: number
  step: number
  decimals: number
  igaOnly?: boolean
  supportOnly?: boolean
}

const MODE_OPTIONS: readonly { value: SliceMode; label: string }[] = [
  { value: 'planar_standard', label: 'Standard Planar' },
  { value: 'parametric_wave', label: 'Parametric Wave' },
  { value: 'conformal_bspline', label: 'Conformal B-Spline' },
  { value: 'stress_field', label: 'Stress Field' },
  { value: 'hybrid_planar_iga', label: 'Hybrid Planar + IGA' },
]

const MODEL_EXPORT_FORMATS: readonly {
  format: ModelExportFormat
  label: string
  hint: string
}[] = [
  { format: 'glb', label: '.glb (Blender)', hint: 'Viridis vertex colors' },
  { format: 'obj', label: '.obj', hint: 'Wavefront OBJ' },
  { format: 'stl', label: '.stl', hint: 'Binary STL' },
  { format: 'step', label: '.step', hint: 'CAD STEP solid' },
]

const MATERIAL_OPTIONS: readonly { value: MaterialType; label: string }[] = [
  { value: 'PLA', label: 'PLA (210°C)' },
  { value: 'PETG', label: 'PETG (240°C)' },
  { value: 'ASA', label: 'ASA (260°C)' },
  { value: 'PA_CF', label: 'PA-CF (290°C)' },
]

const SUPPORT_OPTIONS: readonly { value: SupportType; label: string }[] = [
  { value: 'none', label: 'None' },
  { value: 'contoured_pillars', label: 'Contoured Pillars' },
  { value: 'contoured_grid', label: 'Contoured Grid' },
  { value: 'breakaway_interface', label: 'Breakaway Interface' },
]

const SLIDER_CONTROLS: readonly SliderControlDef[] = [
  {
    key: 'spline_degree',
    label: 'Spline Degree (p)',
    unit: 'deg',
    min: 1,
    max: 4,
    step: 1,
    decimals: 0,
    igaOnly: true,
  },
  {
    key: 'iga_elements',
    label: 'IGA Grid Elements',
    unit: 'el/axis',
    min: 4,
    max: 24,
    step: 1,
    decimals: 0,
    igaOnly: true,
  },
  {
    key: 'amplitude',
    label: 'Wave Amplitude',
    unit: 'mm',
    min: 0,
    max: 16,
    step: 0.5,
    decimals: 1,
  },
  {
    key: 'frequency',
    label: 'Wave Frequency',
    unit: 'cyc',
    min: 0.5,
    max: 6,
    step: 0.25,
    decimals: 2,
  },
  {
    key: 'layer_count',
    label: 'Layer Count',
    unit: 'layers',
    min: 1,
    max: 50,
    step: 1,
    decimals: 0,
  },
  {
    key: 'layer_height',
    label: 'Layer Height',
    unit: 'mm',
    min: 0.1,
    max: 0.8,
    step: 0.05,
    decimals: 2,
  },
  {
    key: 'nozzle_diameter',
    label: 'Nozzle Diameter',
    unit: 'mm',
    min: 0.2,
    max: 1.2,
    step: 0.05,
    decimals: 2,
  },
  {
    key: 'step_size',
    label: 'Step Size',
    unit: 'mm',
    min: 0.5,
    max: 5,
    step: 0.25,
    decimals: 2,
  },
  {
    key: 'overhang_threshold_deg',
    label: 'Overhang Threshold',
    unit: '°',
    min: 15,
    max: 75,
    step: 5,
    decimals: 0,
    supportOnly: true,
  },
]

type EnvelopeKey = keyof NozzleEnvelope

interface EnvelopeInputDef {
  key: EnvelopeKey
  label: string
  unit: string
  min: number
  max: number
  step: number
}

const ENVELOPE_INPUTS: readonly EnvelopeInputDef[] = [
  {
    key: 'nozzle_stickout_mm',
    label: 'Stickout',
    unit: 'mm',
    min: 0.6,
    max: 30,
    step: 0.1,
  },
  {
    key: 'nozzle_cone_angle_deg',
    label: 'Cone Angle',
    unit: '°',
    min: 10,
    max: 80,
    step: 1,
  },
  {
    key: 'shroud_radius_mm',
    label: 'Shroud Radius',
    unit: 'mm',
    min: 2,
    max: 100,
    step: 0.5,
  },
  {
    key: 'shroud_clearance_z_mm',
    label: 'Shroud Clear Z',
    unit: 'mm',
    min: 0.1,
    max: 30,
    step: 0.1,
  },
]

type SlicerDraft = Pick<
  SliceRequest,
  | NumericControlKey
  | 'mode'
  | 'material'
  | 'support_type'
  | 'printer_preset'
  | 'bed_size_xy'
> & {
  nozzle_envelope: NozzleEnvelope
}

function pickControls(params: SliceRequest): SlicerDraft {
  return {
    mode: params.mode,
    material: params.material,
    support_type: params.support_type,
    printer_preset: params.printer_preset,
    bed_size_xy: params.bed_size_xy,
    nozzle_envelope: {
      ...(params.nozzle_envelope ?? DEFAULT_NOZZLE_ENVELOPE),
    },
    spline_degree: params.spline_degree,
    iga_elements: params.iga_elements,
    amplitude: params.amplitude,
    frequency: params.frequency,
    layer_count: params.layer_count,
    layer_height: params.layer_height,
    nozzle_diameter: params.nozzle_diameter,
    step_size: params.step_size,
    overhang_threshold_deg: params.overhang_threshold_deg,
  }
}

export function SlicerPanel() {
  const data = useSimStore((s) => s.data)
  const loading = useSimStore((s) => s.loading)
  const sliceParams = useSimStore((s) => s.sliceParams)
  const printerPresets = useSimStore((s) => s.printerPresets)
  const uploadedGeometry = useSimStore((s) => s.uploadedGeometry)
  const uploading = useSimStore((s) => s.uploading)
  const uploadError = useSimStore((s) => s.uploadError)
  const viewMode = useSimStore((s) => s.viewMode)
  const uploadGeometry = useSimStore((s) => s.uploadGeometry)
  const clearUploadedGeometry = useSimStore((s) => s.clearUploadedGeometry)
  const fetchSlice = useSimStore((s) => s.fetchSlice)
  const sliceAndSimulate = useSimStore((s) => s.sliceAndSimulate)

  const [open, setOpen] = useState(true)
  const [envelopeOpen, setEnvelopeOpen] = useState(false)
  const [dragging, setDragging] = useState(false)
  const [exportingKind, setExportingKind] = useState<
    '3mf' | 'pdf' | ModelExportFormat | null
  >(null)
  const [includeSupports, setIncludeSupports] = useState(true)
  const [modelExportNotice, setModelExportNotice] = useState<string | null>(null)
  const [overrides, setOverrides] = useState<Partial<SlicerDraft>>({})
  const fileInputRef = useRef<HTMLInputElement>(null)

  const baseControls = pickControls(sliceParams)
  const draft: SlicerDraft = {
    ...baseControls,
    ...overrides,
    nozzle_envelope: {
      ...baseControls.nozzle_envelope,
      ...(overrides.nozzle_envelope ?? {}),
    },
  }

  const isNonIgaMode =
    draft.mode === 'parametric_wave' || draft.mode === 'planar_standard'
  const modeTag =
    draft.mode === 'planar_standard'
      ? 'Planar'
      : draft.mode === 'parametric_wave'
        ? 'Analytical'
        : 'IGA Solver'
  const baseEnv = baseControls.nozzle_envelope
  const envDirty = ENVELOPE_INPUTS.some(
    ({ key }) => Math.abs(draft.nozzle_envelope[key] - baseEnv[key]) > 1e-6,
  )

  const isDirty =
    draft.mode !== sliceParams.mode ||
    draft.material !== sliceParams.material ||
    draft.support_type !== sliceParams.support_type ||
    draft.printer_preset !== sliceParams.printer_preset ||
    envDirty ||
    SLIDER_CONTROLS.some(
      ({ key }) => Math.abs(draft[key] - sliceParams[key]) > 1e-6,
    )

  const handleChange = (key: NumericControlKey, value: number) => {
    setOverrides((prev) => ({ ...prev, [key]: value }))
  }

  const handleModeChange = (mode: SliceMode) => {
    setOverrides((prev) => ({ ...prev, mode }))
  }

  const handleMaterialChange = (material: MaterialType) => {
    setOverrides((prev) => ({ ...prev, material }))
  }

  const handleSupportTypeChange = (support_type: SupportType) => {
    setOverrides((prev) => ({ ...prev, support_type }))
  }

  const handlePresetChange = (presetId: string) => {
    const preset = printerPresets[presetId]
    setOverrides((prev) => ({
      ...prev,
      printer_preset: presetId,
      ...(preset
        ? {
            bed_size_xy: preset.bed_size_xy,
            nozzle_envelope: { ...preset.nozzle_envelope },
          }
        : {}),
    }))
  }

  const handleEnvelopeChange = (key: EnvelopeKey, value: number) => {
    if (!Number.isFinite(value)) return
    setOverrides((prev) => ({
      ...prev,
      nozzle_envelope: {
        ...draft.nozzle_envelope,
        [key]: value,
      },
    }))
  }

  const handleReslice = () => {
    const next: Partial<SliceRequest> = {
      ...draft,
      nozzle_envelope: { ...draft.nozzle_envelope },
    }
    setOverrides({})
    void fetchSlice(next)
  }

  const handleSliceAndSimulate = () => {
    const next: Partial<SliceRequest> = {
      ...draft,
      nozzle_envelope: { ...draft.nozzle_envelope },
    }
    setOverrides({})
    void sliceAndSimulate(next)
  }

  const handleResetDefaults = () => {
    setOverrides(pickControls(DEFAULT_SLICE_PARAMS))
  }

  const handleFileSelected = (file: File | undefined) => {
    if (!file) return
    void uploadGeometry(file)
  }

  const handleFileInputChange = (e: ChangeEvent<HTMLInputElement>) => {
    handleFileSelected(e.target.files?.[0])
    e.target.value = ''
  }

  const handleDragOver = (e: DragEvent<HTMLDivElement>) => {
    e.preventDefault()
    if (!dragging) setDragging(true)
  }

  const handleDragLeave = (e: DragEvent<HTMLDivElement>) => {
    e.preventDefault()
    setDragging(false)
  }

  const handleDrop = (e: DragEvent<HTMLDivElement>) => {
    e.preventDefault()
    setDragging(false)
    handleFileSelected(e.dataTransfer.files?.[0])
  }

  const presetList = Object.values(printerPresets)

  const handleDownloadGcode = () => {
    if (!data?.gcode) return
    const blob = new Blob([data.gcode], { type: 'text/plain;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = `iga_${sliceParams.mode}_a${sliceParams.amplitude}_f${sliceParams.frequency}_L${sliceParams.layer_count}.gcode`
    document.body.appendChild(link)
    link.click()
    document.body.removeChild(link)
    URL.revokeObjectURL(url)
  }

  const handleDownloadExport = async (kind: '3mf' | 'pdf') => {
    setExportingKind(kind)
    setModelExportNotice(null)
    try {
      const response = await fetch(`${API_BASE_URL}/api/export/${kind}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(sliceParams),
      })
      if (!response.ok) return
      const blob = await response.blob()
      const url = URL.createObjectURL(blob)
      const link = document.createElement('a')
      link.href = url
      link.download =
        kind === '3mf'
          ? `iga_${sliceParams.mode}_${sliceParams.material.toLowerCase()}.3mf`
          : `iga_readiness_${sliceParams.mode}_${sliceParams.material.toLowerCase()}.pdf`
      document.body.appendChild(link)
      link.click()
      document.body.removeChild(link)
      URL.revokeObjectURL(url)
    } finally {
      setExportingKind(null)
    }
  }

  const handleDownloadModel = async (format: ModelExportFormat) => {
    setExportingKind(format)
    setModelExportNotice(null)
    try {
      const params = new URLSearchParams({
        format,
        include_supports: String(includeSupports),
      })
      const response = await fetch(
        `${API_BASE_URL}/api/export/model?${params.toString()}`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(sliceParams),
        },
      )
      if (!response.ok) {
        let message = `Export failed (${response.status})`
        try {
          const payload = (await response.json()) as { detail?: string }
          if (payload.detail) message = payload.detail
        } catch {
          const raw = await response.text()
          if (raw) message = raw
        }
        setModelExportNotice(message)
        return
      }

      const blob = await response.blob()
      const url = URL.createObjectURL(blob)
      const link = document.createElement('a')
      link.href = url
      link.download = `iga_${sliceParams.mode}_${sliceParams.material.toLowerCase()}.${format}`
      document.body.appendChild(link)
      link.click()
      document.body.removeChild(link)
      URL.revokeObjectURL(url)
    } catch (err: unknown) {
      setModelExportNotice(
        err instanceof Error ? err.message : 'Model export request failed',
      )
    } finally {
      setExportingKind(null)
    }
  }

  return (
    <aside
      aria-label="Slicer parameters"
      className="pointer-events-auto flex min-h-0 w-76 flex-col overflow-hidden rounded-xl border border-slate-800/90 bg-slate-900/90 shadow-2xl backdrop-blur-md"
    >
      {/* Collapsible header */}
      <button
        type="button"
        aria-expanded={open}
        aria-controls="slicer-drawer-body"
        onClick={() => setOpen((v) => !v)}
        className="flex w-full items-center justify-between gap-2 px-3.5 py-2.5 text-left transition hover:bg-slate-800/60"
      >
        <div className="flex items-center gap-2">
          <SlidersHorizontal
            className="h-3.5 w-3.5 text-sky-400"
            aria-hidden="true"
          />
          <span className="text-xs font-semibold tracking-wide text-slate-100">
            Conformal Slicer
          </span>
          {isDirty && (
            <span className="rounded bg-amber-500/20 px-1.5 py-0.5 font-mono text-[10px] text-amber-300">
              Modified
            </span>
          )}
        </div>
        {open ? (
          <ChevronUp className="h-4 w-4 text-slate-400" aria-hidden="true" />
        ) : (
          <ChevronDown className="h-4 w-4 text-slate-400" aria-hidden="true" />
        )}
      </button>

      {open && (
        <div
          id="slicer-drawer-body"
          className="flex min-h-0 flex-1 flex-col border-t border-slate-800/80"
        >
          {/* Scrollable mode selector & parameter sliders */}
          <div className="flex-1 space-y-2.5 overflow-y-auto px-3.5 py-3">
            {/* Drag-and-drop Part Upload (BYOG) */}
            <div className="space-y-1.5 border-b border-slate-800/80 pb-2.5">
              <div className="flex items-baseline justify-between gap-2 text-xs">
                <span className="font-medium text-slate-300">Part Upload</span>
                <span className="font-mono text-[10px] text-slate-500">
                  STL / 3MF / STEP
                </span>
              </div>

              <input
                ref={fileInputRef}
                type="file"
                accept=".stl,.3mf,.step,.iges,.stp,.igs"
                onChange={handleFileInputChange}
                className="sr-only"
                aria-label="Upload 3D geometry file"
              />

              {uploadedGeometry ? (
                <div className="space-y-1.5 rounded-lg border border-sky-500/35 bg-sky-500/10 p-2 text-[11px]">
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <p
                        className="truncate font-medium text-sky-200"
                        title={uploadedGeometry.filename}
                      >
                        {uploadedGeometry.filename}
                      </p>
                      <p className="font-mono text-[10px] text-slate-300 tabular-nums">
                        {uploadedGeometry.bbox_mm
                          .map((v) => v.toFixed(1))
                          .join(' × ')}{' '}
                        mm · {uploadedGeometry.triangle_count.toLocaleString()}{' '}
                        tris
                      </p>
                    </div>
                    <button
                      type="button"
                      onClick={clearUploadedGeometry}
                      disabled={loading || uploading}
                      title="Clear uploaded model and use parametric surface"
                      className="inline-flex shrink-0 items-center gap-0.5 rounded bg-slate-800/90 px-1.5 py-0.5 text-[10px] font-medium text-slate-200 transition hover:bg-slate-700"
                    >
                      <X className="h-3 w-3" aria-hidden="true" />
                      Clear
                    </button>
                  </div>

                  {uploadedGeometry.warnings.length > 0 && (
                    <ul className="space-y-0.5 text-[10px] text-amber-300">
                      {uploadedGeometry.warnings.map((w, idx) => (
                        <li key={idx}>• {w}</li>
                      ))}
                    </ul>
                  )}

                  <button
                    type="button"
                    onClick={clearUploadedGeometry}
                    disabled={loading || uploading}
                    className="w-full rounded border border-slate-700/80 bg-slate-900/80 px-2 py-1 text-[10px] font-medium text-slate-300 transition hover:bg-slate-800 hover:text-white"
                  >
                    Clear / Use Parametric
                  </button>
                </div>
              ) : (
                <div
                  onDragOver={handleDragOver}
                  onDragLeave={handleDragLeave}
                  onDrop={handleDrop}
                  className={`flex flex-col items-center justify-center gap-1 rounded-lg border border-dashed px-2.5 py-2 text-center transition ${
                    dragging
                      ? 'border-sky-400 bg-sky-500/15 text-sky-200'
                      : 'border-slate-700/90 bg-slate-950/60 text-slate-400 hover:border-slate-600'
                  }`}
                >
                  <button
                    type="button"
                    disabled={uploading}
                    onClick={() => fileInputRef.current?.click()}
                    className="inline-flex items-center gap-1.5 text-[11px] font-medium text-slate-200 hover:text-sky-300 disabled:opacity-50"
                  >
                    {uploading ? (
                      <Loader2
                        className="h-3.5 w-3.5 animate-spin text-sky-400"
                        aria-hidden="true"
                      />
                    ) : (
                      <FileUp
                        className="h-3.5 w-3.5 text-sky-400"
                        aria-hidden="true"
                      />
                    )}
                    {uploading ? 'Uploading mesh...' : 'Drop 3D part or browse'}
                  </button>
                </div>
              )}

              {uploadError && (
                <p
                  role="alert"
                  className="rounded border border-rose-500/40 bg-rose-950/70 px-2 py-1 text-[10px] text-rose-200"
                >
                  {uploadError}
                </p>
              )}
            </div>

            {/* Printer Preset dropdown */}
            <div className="space-y-1 border-b border-slate-800/80 pb-2.5">
              <div className="flex items-baseline justify-between gap-2 text-xs">
                <label
                  htmlFor="slicer-printer-preset"
                  className="font-medium text-slate-300"
                >
                  Printer Preset
                </label>
                <span className="font-mono text-[10px] uppercase text-slate-500">
                  {printerPresets[draft.printer_preset]?.kinematics ?? 'corexy'}
                </span>
              </div>
              <select
                id="slicer-printer-preset"
                value={draft.printer_preset}
                onChange={(e) => handlePresetChange(e.target.value)}
                className="w-full rounded-lg border border-slate-700/85 bg-slate-950/90 px-2.5 py-1.5 text-xs font-medium text-slate-100 transition hover:border-slate-600 focus:border-sky-400"
              >
                {presetList.length > 0 ? (
                  presetList.map((preset) => (
                    <option
                      key={preset.id}
                      value={preset.id}
                      className="bg-slate-900 text-slate-100"
                    >
                      {preset.name}
                    </option>
                  ))
                ) : (
                  <option
                    value={draft.printer_preset}
                    className="bg-slate-900 text-slate-100"
                  >
                    CoreXY Generic (250mm)
                  </option>
                )}
              </select>

              {/* Collapsible Nozzle & Shroud Envelope overrides */}
              <div className="pt-1">
                <button
                  type="button"
                  aria-expanded={envelopeOpen}
                  aria-controls="nozzle-envelope-inputs"
                  onClick={() => setEnvelopeOpen((v) => !v)}
                  className="flex w-full items-center justify-between gap-1.5 rounded-md px-1 py-1 text-[11px] font-medium text-slate-400 transition hover:bg-slate-800/60 hover:text-slate-200"
                >
                  <span className="flex items-center gap-1.5">
                    <ShieldAlert
                      className="h-3 w-3 text-amber-400"
                      aria-hidden="true"
                    />
                    Nozzle &amp; Shroud Envelope
                  </span>
                  {envelopeOpen ? (
                    <ChevronUp className="h-3.5 w-3.5" aria-hidden="true" />
                  ) : (
                    <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
                  )}
                </button>

                {envelopeOpen && (
                  <div
                    id="nozzle-envelope-inputs"
                    className="mt-1.5 grid grid-cols-2 gap-1.5 rounded-lg border border-slate-800/80 bg-slate-950/60 p-2"
                  >
                    {ENVELOPE_INPUTS.map((field) => {
                      const inputId = `env-${field.key}`
                      return (
                        <div key={field.key} className="space-y-0.5">
                          <label
                            htmlFor={inputId}
                            className="block text-[10px] text-slate-400"
                          >
                            {field.label} ({field.unit})
                          </label>
                          <input
                            id={inputId}
                            type="number"
                            min={field.min}
                            max={field.max}
                            step={field.step}
                            value={draft.nozzle_envelope[field.key]}
                            onChange={(e) =>
                              handleEnvelopeChange(
                                field.key,
                                Number(e.target.value),
                              )
                            }
                            className="w-full rounded border border-slate-700/80 bg-slate-900 px-1.5 py-1 font-mono text-[11px] text-sky-300 tabular-nums focus:border-sky-400"
                          />
                        </div>
                      )
                    })}
                  </div>
                )}
              </div>
            </div>

            {/* Compact IGA mode selector */}
            <div className="space-y-1 border-b border-slate-800/80 pb-2.5">
              <div className="flex items-baseline justify-between gap-2 text-xs">
                <label
                  htmlFor="slicer-mode"
                  className="font-medium text-slate-300"
                >
                  Slicing Mode
                </label>
                <span className="font-mono text-[10px] uppercase text-slate-500">
                  {modeTag}
                </span>
              </div>
              <select
                id="slicer-mode"
                value={draft.mode}
                onChange={(e) => handleModeChange(e.target.value as SliceMode)}
                className="w-full rounded-lg border border-slate-700/85 bg-slate-950/90 px-2.5 py-1.5 text-xs font-medium text-slate-100 transition hover:border-slate-600 focus:border-sky-400"
              >
                {MODE_OPTIONS.map((opt) => (
                  <option
                    key={opt.value}
                    value={opt.value}
                    className="bg-slate-900 text-slate-100"
                  >
                    {opt.label}
                  </option>
                ))}
              </select>
            </div>

            {/* Material & Support Strategy selectors */}
            <div className="grid grid-cols-2 gap-2 border-b border-slate-800/80 pb-2.5">
              <div className="space-y-1">
                <label
                  htmlFor="slicer-material"
                  className="block text-[11px] font-medium text-slate-300"
                >
                  Material
                </label>
                <select
                  id="slicer-material"
                  value={draft.material}
                  onChange={(e) =>
                    handleMaterialChange(e.target.value as MaterialType)
                  }
                  className="w-full rounded-lg border border-slate-700/85 bg-slate-950/90 px-2 py-1.5 text-[11px] font-medium text-slate-100 transition hover:border-slate-600 focus:border-sky-400"
                >
                  {MATERIAL_OPTIONS.map((opt) => (
                    <option
                      key={opt.value}
                      value={opt.value}
                      className="bg-slate-900 text-slate-100"
                    >
                      {opt.label}
                    </option>
                  ))}
                </select>
              </div>

              <div className="space-y-1">
                <label
                  htmlFor="slicer-support-type"
                  className="block text-[11px] font-medium text-slate-300"
                >
                  Supports
                </label>
                <select
                  id="slicer-support-type"
                  value={draft.support_type}
                  onChange={(e) =>
                    handleSupportTypeChange(e.target.value as SupportType)
                  }
                  className="w-full rounded-lg border border-slate-700/85 bg-slate-950/90 px-2 py-1.5 text-[11px] font-medium text-slate-100 transition hover:border-slate-600 focus:border-sky-400"
                >
                  {SUPPORT_OPTIONS.map((opt) => (
                    <option
                      key={opt.value}
                      value={opt.value}
                      className="bg-slate-900 text-slate-100"
                    >
                      {opt.label}
                    </option>
                  ))}
                </select>
              </div>
            </div>

            {SLIDER_CONTROLS.map((ctrl) => {
              if (ctrl.supportOnly && draft.support_type === 'none') {
                return null
              }
              const value = draft[ctrl.key]
              const disabled = Boolean(ctrl.igaOnly && isNonIgaMode)
              const pct = Math.min(
                Math.max(((value - ctrl.min) / (ctrl.max - ctrl.min)) * 100, 0),
                100,
              )
              const formatted = value.toFixed(ctrl.decimals)
              const inputId = `slicer-${ctrl.key}`

              return (
                <div
                  key={ctrl.key}
                  className={`space-y-0.5 transition-opacity ${
                    disabled ? 'opacity-45' : ''
                  }`}
                >
                  <div className="flex items-baseline justify-between gap-2 text-xs">
                    <label
                      htmlFor={inputId}
                      className="font-medium text-slate-300"
                    >
                      {ctrl.label}
                    </label>
                    <span className="font-mono text-[11px] text-sky-300 tabular-nums">
                      {formatted}{' '}
                      <span className="text-slate-500">{ctrl.unit}</span>
                    </span>
                  </div>
                  <input
                    id={inputId}
                    type="range"
                    min={ctrl.min}
                    max={ctrl.max}
                    step={ctrl.step}
                    value={value}
                    disabled={disabled}
                    aria-valuetext={`${formatted} ${ctrl.unit}`}
                    onChange={(e) =>
                      handleChange(ctrl.key, Number(e.target.value))
                    }
                    style={{ '--slider-progress': `${pct.toFixed(2)}%` } as CSSProperties}
                    className="eng-slider"
                  />
                </div>
              )
            })}
          </div>

          {/* Action buttons & 3D Model Export */}
          <div className="flex flex-col gap-2 border-t border-slate-800/80 bg-slate-950/50 px-3.5 py-2.5">
            {viewMode === 'prepare' ? (
              <div className="flex items-center gap-1.5">
                <button
                  type="button"
                  onClick={handleSliceAndSimulate}
                  disabled={loading}
                  className="inline-flex min-h-8 flex-1 items-center justify-center gap-1.5 rounded-lg bg-sky-500 px-3 py-1.5 text-xs font-semibold text-slate-950 transition hover:bg-sky-400 disabled:cursor-not-allowed disabled:opacity-55"
                >
                  {loading ? (
                    <Loader2
                      className="h-3.5 w-3.5 animate-spin"
                      aria-hidden="true"
                    />
                  ) : (
                    <Play
                      className="h-3.5 w-3.5 fill-current"
                      aria-hidden="true"
                    />
                  )}
                  {loading ? 'Slicing...' : 'Slice & Simulate'}
                </button>

                <button
                  type="button"
                  onClick={handleReslice}
                  disabled={loading}
                  title="Update toolpath preview on build plate"
                  aria-label="Slice preview on plate"
                  className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-slate-700/80 bg-slate-800/80 text-sky-300 transition hover:bg-slate-700 hover:text-white disabled:opacity-45"
                >
                  <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                </button>

                <button
                  type="button"
                  onClick={handleResetDefaults}
                  disabled={loading}
                  title="Reset sliders to defaults"
                  aria-label="Reset slicer parameters to defaults"
                  className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-slate-700/80 bg-slate-800/80 text-slate-300 transition hover:bg-slate-700 hover:text-white disabled:opacity-45"
                >
                  <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                </button>
              </div>
            ) : (
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={handleReslice}
                  disabled={loading}
                  className="inline-flex min-h-8 flex-1 items-center justify-center gap-1.5 rounded-lg bg-sky-500 px-3 py-1.5 text-xs font-semibold text-slate-950 transition hover:bg-sky-400 disabled:cursor-not-allowed disabled:opacity-55"
                >
                  {loading ? (
                    <Loader2
                      className="h-3.5 w-3.5 animate-spin"
                      aria-hidden="true"
                    />
                  ) : (
                    <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                  )}
                  {loading ? 'Slicing...' : 'Re-Slice'}
                </button>

                <button
                  type="button"
                  onClick={handleResetDefaults}
                  disabled={loading}
                  title="Reset sliders to defaults"
                  aria-label="Reset slicer parameters to defaults"
                  className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-slate-700/80 bg-slate-800/80 text-slate-300 transition hover:bg-slate-700 hover:text-white disabled:opacity-45"
                >
                  <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                </button>
              </div>
            )}

            <button
              type="button"
              onClick={handleDownloadGcode}
              disabled={!data?.gcode || loading}
              className="inline-flex min-h-8 w-full items-center justify-center gap-1.5 rounded-lg border border-slate-700/90 bg-slate-800/80 px-3 py-1.5 text-xs font-medium text-slate-200 transition hover:bg-slate-700 hover:text-white disabled:cursor-not-allowed disabled:opacity-45"
            >
              <Download className="h-3.5 w-3.5 text-sky-400" aria-hidden="true" />
              Download .gcode
            </button>

            <div className="grid grid-cols-2 gap-1.5">
              <button
                type="button"
                onClick={() => void handleDownloadExport('3mf')}
                disabled={!data || loading || exportingKind !== null}
                className="inline-flex min-h-8 items-center justify-center gap-1 rounded-lg border border-slate-700/90 bg-slate-800/70 px-2 py-1 text-[11px] font-medium text-slate-200 transition hover:bg-slate-700 hover:text-white disabled:cursor-not-allowed disabled:opacity-45"
              >
                {exportingKind === '3mf' ? (
                  <Loader2 className="h-3 w-3 animate-spin" aria-hidden="true" />
                ) : (
                  <Package className="h-3 w-3 text-emerald-400" aria-hidden="true" />
                )}
                Download .3mf
              </button>

              <button
                type="button"
                onClick={() => void handleDownloadExport('pdf')}
                disabled={!data || loading || exportingKind !== null}
                className="inline-flex min-h-8 items-center justify-center gap-1 rounded-lg border border-slate-700/90 bg-slate-800/70 px-2 py-1 text-[11px] font-medium text-slate-200 transition hover:bg-slate-700 hover:text-white disabled:cursor-not-allowed disabled:opacity-45"
              >
                {exportingKind === 'pdf' ? (
                  <Loader2 className="h-3 w-3 animate-spin" aria-hidden="true" />
                ) : (
                  <FileText className="h-3 w-3 text-amber-400" aria-hidden="true" />
                )}
                Export PDF Report
              </button>
            </div>

            {/* Export 3D Model (.glb, .obj, .stl, .step) */}
            <div className="space-y-1.5 border-t border-slate-800/80 pt-2">
              <div className="flex items-center justify-between gap-2">
                <span className="flex items-center gap-1.5 text-[11px] font-semibold text-slate-200">
                  <Box className="h-3 w-3 text-sky-400" aria-hidden="true" />
                  Export 3D Model
                </span>
                <label className="inline-flex cursor-pointer items-center gap-1.5 text-[10px] text-slate-300">
                  <input
                    type="checkbox"
                    checked={includeSupports}
                    onChange={(e) => setIncludeSupports(e.target.checked)}
                    className="h-3 w-3 rounded border-slate-600 bg-slate-900 accent-sky-400"
                  />
                  Include Supports
                </label>
              </div>

              <div className="grid grid-cols-2 gap-1.5">
                {MODEL_EXPORT_FORMATS.map(({ format, label, hint }) => (
                  <button
                    key={format}
                    type="button"
                    title={hint}
                    onClick={() => void handleDownloadModel(format)}
                    disabled={!data || loading || exportingKind !== null}
                    className="inline-flex min-h-7 items-center justify-center gap-1 rounded-lg border border-slate-700/85 bg-slate-900/90 px-2 py-1 text-[11px] font-medium text-slate-200 transition hover:border-sky-500/50 hover:bg-slate-800 hover:text-white disabled:cursor-not-allowed disabled:opacity-45"
                  >
                    {exportingKind === format ? (
                      <Loader2
                        className="h-3 w-3 animate-spin text-sky-400"
                        aria-hidden="true"
                      />
                    ) : (
                      <Download
                        className="h-3 w-3 text-sky-400"
                        aria-hidden="true"
                      />
                    )}
                    {label}
                  </button>
                ))}
              </div>

              {modelExportNotice && (
                <p
                  role="status"
                  className="rounded border border-amber-500/40 bg-amber-950/60 px-2 py-1 text-[10px] leading-snug text-amber-200"
                >
                  {modelExportNotice}
                </p>
              )}
            </div>
          </div>
        </div>
      )}
    </aside>
  )
}
