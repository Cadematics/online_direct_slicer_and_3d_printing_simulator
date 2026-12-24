import {
  AlignCenter,
  ArrowDownToLine,
  Eye,
  EyeOff,
  Loader2,
  Maximize2,
  Move,
  Play,
  RotateCcw,
  RotateCw,
} from 'lucide-react'
import { useSimStore } from '../store/useSimStore'
import type { TransformMode } from '../types/slicer'

const TRANSFORM_MODES: readonly {
  mode: TransformMode
  label: string
  icon: typeof Move
}[] = [
  { mode: 'translate', label: 'Move', icon: Move },
  { mode: 'rotate', label: 'Rotate', icon: RotateCw },
  { mode: 'scale', label: 'Scale', icon: Maximize2 },
]

export function PrepareToolbar() {
  const transformMode = useSimStore((s) => s.transformMode)
  const partBboxMm = useSimStore((s) => s.partBboxMm)
  const partPosition = useSimStore((s) => s.sliceParams.part_position)
  const showPrepareToolpath = useSimStore((s) => s.showPrepareToolpath)
  const hasSlice = useSimStore((s) => Boolean(s.data && s.data.segments.length > 0))
  const loading = useSimStore((s) => s.loading)

  const setTransformMode = useSimStore((s) => s.setTransformMode)
  const dropPartToBed = useSimStore((s) => s.dropPartToBed)
  const centerPartOnBed = useSimStore((s) => s.centerPartOnBed)
  const resetPartTransform = useSimStore((s) => s.resetPartTransform)
  const togglePrepareToolpath = useSimStore((s) => s.togglePrepareToolpath)
  const sliceAndSimulate = useSimStore((s) => s.sliceAndSimulate)

  return (
    <footer
      aria-label="Part placement and prepare controls"
      className="pointer-events-auto absolute right-4 bottom-4 left-4 z-10 mx-auto flex w-fit max-w-[calc(100vw-2rem)] flex-wrap items-center justify-center gap-2 rounded-xl border border-slate-800/90 bg-slate-900/92 px-3 py-2 shadow-2xl backdrop-blur-md"
    >
      {/* Translate / Rotate / Scale mode toggles */}
      <div
        role="toolbar"
        aria-label="Transform gizmo mode"
        className="flex items-center gap-1"
      >
        {TRANSFORM_MODES.map(({ mode, label, icon: Icon }) => (
          <button
            key={mode}
            type="button"
            aria-pressed={transformMode === mode}
            onClick={() => setTransformMode(mode)}
            className="inline-flex min-h-8 items-center gap-1.5 rounded-lg px-2.5 py-1 text-xs font-medium text-slate-300 transition hover:bg-slate-800 hover:text-white aria-pressed:bg-sky-500/20 aria-pressed:text-sky-300 aria-pressed:ring-1 aria-pressed:ring-sky-400/50"
          >
            <Icon className="h-3.5 w-3.5" aria-hidden="true" />
            {label}
          </button>
        ))}
      </div>

      <span
        role="separator"
        aria-orientation="vertical"
        className="h-5 border-l border-slate-700/80"
      />

      {/* Quick bed placement buttons */}
      <div className="flex items-center gap-1">
        <button
          type="button"
          onClick={dropPartToBed}
          title="Rest part flush on build plate (Z = 0)"
          className="inline-flex min-h-8 items-center gap-1.5 rounded-lg border border-slate-700/80 bg-slate-800/80 px-2.5 py-1 text-xs font-medium text-slate-200 transition hover:bg-slate-700 hover:text-white"
        >
          <ArrowDownToLine className="h-3.5 w-3.5 text-sky-400" aria-hidden="true" />
          Drop to Bed
        </button>

        <button
          type="button"
          onClick={centerPartOnBed}
          title="Center part on XY build plate origin"
          className="inline-flex min-h-8 items-center gap-1.5 rounded-lg border border-slate-700/80 bg-slate-800/80 px-2.5 py-1 text-xs font-medium text-slate-200 transition hover:bg-slate-700 hover:text-white"
        >
          <AlignCenter className="h-3.5 w-3.5 text-sky-400" aria-hidden="true" />
          Center on Bed
        </button>

        <button
          type="button"
          onClick={resetPartTransform}
          title="Reset part position, rotation, and scale"
          aria-label="Reset part placement"
          className="flex h-8 w-8 items-center justify-center rounded-lg border border-slate-700/80 bg-slate-800/80 text-slate-300 transition hover:bg-slate-700 hover:text-white"
        >
          <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
        </button>
      </div>

      <span
        role="separator"
        aria-orientation="vertical"
        className="h-5 border-l border-slate-700/80"
      />

      {/* Live part dimensions readout (X x Y x Z mm) */}
      <div
        className="flex items-center gap-2 rounded-lg bg-slate-950/80 px-2.5 py-1 font-mono text-[11px] tabular-nums"
        title={`Offset from bed center: X ${partPosition[0].toFixed(1)}, Y ${partPosition[1].toFixed(1)}, Z ${partPosition[2].toFixed(1)} mm`}
      >
        <span className="text-[10px] uppercase tracking-wider text-slate-400">
          Size
        </span>
        <span className="font-semibold text-sky-300">
          {partBboxMm[0].toFixed(1)} × {partBboxMm[1].toFixed(1)} ×{' '}
          {partBboxMm[2].toFixed(1)} mm
        </span>
      </div>

      {hasSlice && (
        <button
          type="button"
          aria-pressed={showPrepareToolpath}
          onClick={togglePrepareToolpath}
          title="Toggle sliced toolpath and support preview on the plate"
          className="inline-flex min-h-8 items-center gap-1.5 rounded-lg border border-slate-700/80 bg-slate-800/70 px-2.5 py-1 text-xs font-medium text-slate-300 transition hover:bg-slate-700 hover:text-white aria-pressed:border-emerald-500/40 aria-pressed:bg-emerald-500/15 aria-pressed:text-emerald-300"
        >
          {showPrepareToolpath ? (
            <Eye className="h-3.5 w-3.5" aria-hidden="true" />
          ) : (
            <EyeOff className="h-3.5 w-3.5" aria-hidden="true" />
          )}
          Preview
        </button>
      )}

      {/* Primary Slice & Simulate CTA */}
      <button
        type="button"
        disabled={loading}
        onClick={() => void sliceAndSimulate()}
        className="inline-flex min-h-8 items-center gap-1.5 rounded-lg bg-sky-500 px-3.5 py-1 text-xs font-semibold text-slate-950 shadow-sm transition hover:bg-sky-400 disabled:cursor-not-allowed disabled:opacity-55"
      >
        {loading ? (
          <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
        ) : (
          <Play className="h-3.5 w-3.5 fill-current" aria-hidden="true" />
        )}
        {loading ? 'Slicing...' : 'Slice & Simulate'}
      </button>
    </footer>
  )
}
