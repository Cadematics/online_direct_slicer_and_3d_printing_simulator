import {
  AlertCircle,
  Boxes,
  ChevronDown,
  ChevronUp,
  GitCommitHorizontal,
  Layers,
  RefreshCw,
  Route,
} from 'lucide-react'
import { useState } from 'react'
import { useSimStore } from '../store/useSimStore'

function formatCompactDuration(seconds: number): string {
  if (seconds < 60) return `${seconds.toFixed(1)}s`
  const mins = Math.floor(seconds / 60)
  const rem = Math.round(seconds % 60)
  return `${mins}m ${rem}s`
}

export function HudOverlay() {
  const data = useSimStore((s) => s.data)
  const loading = useSimStore((s) => s.loading)
  const error = useSimStore((s) => s.error)
  const nozzlePos = useSimStore((s) => s.nozzlePos)
  const activeERate = useSimStore((s) => s.activeERate)
  const activeFieldVal = useSimStore((s) => s.activeFieldVal)
  const activeIsTravel = useSimStore((s) => s.activeIsTravel)
  const activeSegmentIndex = useSimStore((s) => s.activeSegmentIndex)
  const renderMode = useSimStore((s) => s.renderMode)
  const showTravels = useSimStore((s) => s.showTravels)

  const fetchSlice = useSimStore((s) => s.fetchSlice)
  const setRenderMode = useSimStore((s) => s.setRenderMode)
  const toggleTravels = useSimStore((s) => s.toggleTravels)

  const [comparisonOpen, setComparisonOpen] = useState(true)

  const totalSegments = data?.metadata.total_segments ?? 0
  const displaySegment = totalSegments > 0 ? activeSegmentIndex + 1 : 0
  const fieldRange = data?.metadata.field_range
  const fieldLabel = data?.metadata.field_label ?? 'Viridis Field'
  const solveTimeMs = data?.metadata.solve_time_ms
  const collisionCount = data?.metadata.collision_count ?? 0
  const minClearanceMm = data?.metadata.min_clearance_mm
  const comparison = data?.metadata.comparison
  const printerTypeLabel =
    data?.metadata.printer_type === 'cartesian' ? 'Cartesian' : 'CoreXY'
  const isDimensionlessField = data?.metadata.mode === 'stress_field'
  const fieldPct = Math.min(Math.max(activeFieldVal * 100, 0), 100)

  return (
    <header className="pointer-events-none absolute top-4 left-4 z-10 flex max-w-sm flex-col gap-2">
      {/* Compact telemetry HUD badge */}
      <section
        aria-label="Live printer telemetry"
        className="pointer-events-auto rounded-xl border border-slate-800/90 bg-slate-900/88 px-3.5 py-2.5 shadow-xl backdrop-blur-md"
      >
        <div className="flex items-center justify-between gap-3">
          <div className="flex items-center gap-2">
            <span
              className={`h-2 w-2 rounded-full ${
                loading
                  ? 'animate-pulse bg-amber-400 shadow-[0_0_8px_#fbbf24]'
                  : activeIsTravel
                    ? 'bg-slate-400'
                    : 'bg-sky-400 shadow-[0_0_8px_#38bdf8]'
              }`}
              aria-hidden="true"
            />
            <h1 className="text-xs font-semibold tracking-wide text-slate-100">
              IGA Print Simulator
            </h1>
          </div>

          <div className="flex items-center gap-1.5">
            <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] uppercase text-sky-300">
              {printerTypeLabel}
            </span>
            <span
              className={`rounded px-1.5 py-0.5 font-mono text-[10px] uppercase ${
                activeIsTravel
                  ? 'bg-slate-800 text-slate-400'
                  : 'bg-emerald-500/15 text-emerald-300'
              }`}
            >
              {activeIsTravel ? 'Travel' : 'Extrude'}
            </span>
            {data && (
              <span
                title={
                  typeof minClearanceMm === 'number'
                    ? `Minimum nozzle/shroud clearance: ${minClearanceMm.toFixed(2)} mm`
                    : 'Nozzle/shroud collision check'
                }
                className={`rounded px-1.5 py-0.5 font-mono text-[10px] tabular-nums ${
                  collisionCount > 0
                    ? 'bg-rose-500/20 text-rose-300 ring-1 ring-rose-500/40'
                    : 'bg-emerald-500/15 text-emerald-300'
                }`}
              >
                {collisionCount > 0
                  ? `${collisionCount} Collisions`
                  : 'Clear'}
                {typeof minClearanceMm === 'number'
                  ? ` (${minClearanceMm.toFixed(1)}mm)`
                  : ''}
              </span>
            )}
          </div>
        </div>

        {/* XYZ Coordinates */}
        <dl className="mt-2 grid grid-cols-3 gap-1.5 border-t border-slate-800/80 pt-2 font-mono text-xs">
          <div className="rounded-md bg-slate-950/70 px-2 py-1">
            <dt className="text-[10px] text-slate-400">X (mm)</dt>
            <dd className="font-semibold text-slate-100 tabular-nums">
              {nozzlePos[0].toFixed(2)}
            </dd>
          </div>
          <div className="rounded-md bg-slate-950/70 px-2 py-1">
            <dt className="text-[10px] text-slate-400">Y (mm)</dt>
            <dd className="font-semibold text-slate-100 tabular-nums">
              {nozzlePos[1].toFixed(2)}
            </dd>
          </div>
          <div className="rounded-md bg-slate-950/70 px-2 py-1">
            <dt className="text-[10px] text-slate-400">Z (mm)</dt>
            <dd className="font-semibold text-sky-300 tabular-nums">
              {nozzlePos[2].toFixed(2)}
            </dd>
          </div>
        </dl>

        {/* E-rate, Field Val & Active Segment Count */}
        <dl className="mt-1.5 grid grid-cols-3 gap-1.5 font-mono text-xs">
          <div className="rounded-md bg-slate-950/70 px-2 py-1">
            <dt className="text-[10px] text-slate-400">E-rate</dt>
            <dd className="font-semibold text-emerald-300 tabular-nums">
              {activeERate.toFixed(4)}
            </dd>
          </div>
          <div className="rounded-md bg-slate-950/70 px-2 py-1">
            <dt className="text-[10px] text-slate-400">Field Val</dt>
            <dd className="font-semibold text-amber-300 tabular-nums">
              {activeFieldVal.toFixed(3)}
            </dd>
          </div>
          <div className="rounded-md bg-slate-950/70 px-2 py-1">
            <dt className="flex items-baseline justify-between gap-1 text-[10px] text-slate-400">
              <span>Segment</span>
              {typeof solveTimeMs === 'number' && (
                <span
                  className="text-[9px] text-slate-500 tabular-nums"
                  title="Solver time"
                >
                  {solveTimeMs >= 100
                    ? `${Math.round(solveTimeMs)}ms`
                    : `${solveTimeMs.toFixed(1)}ms`}
                </span>
              )}
            </dt>
            <dd className="font-semibold text-slate-200 tabular-nums">
              {displaySegment.toLocaleString()}
              <span className="text-slate-500">
                /{totalSegments.toLocaleString()}
              </span>
            </dd>
          </div>
        </dl>

        {/* Compact Viridis conformal field scale */}
        {fieldRange && (
          <div className="mt-2 border-t border-slate-800/80 pt-1.5">
            <div className="mb-1 flex items-baseline justify-between gap-2 font-mono text-[10px]">
              <span className="truncate font-medium text-slate-300">
                {fieldLabel}
              </span>
              <span className="shrink-0 text-slate-500">Viridis</span>
            </div>
            <div className="relative h-1.5 w-full rounded-full bg-slate-800">
              <div
                className="h-full w-full rounded-full"
                style={{
                  background:
                    'linear-gradient(90deg, #440154 0%, #3b528b 25%, #21918c 50%, #5ec962 75%, #fde725 100%)',
                }}
              />
              <span
                className="absolute top-1/2 h-2.5 w-1 -translate-x-1/2 -translate-y-1/2 rounded-full bg-white shadow"
                style={{ left: `${fieldPct}%` }}
                aria-hidden="true"
              />
            </div>
            <div className="mt-1 flex justify-between font-mono text-[10px] text-slate-400 tabular-nums">
              <span>
                {fieldRange[0].toFixed(2)}
                {isDimensionlessField ? '' : ' mm'}
              </span>
              <span>
                {fieldRange[1].toFixed(2)}
                {isDimensionlessField ? '' : ' mm'}
              </span>
            </div>
          </div>
        )}
      </section>

      {/* Visualization mode toolbar */}
      <div
        role="toolbar"
        aria-label="Toolpath visualization mode"
        className="pointer-events-auto flex w-fit items-center gap-1 rounded-xl border border-slate-800/90 bg-slate-900/88 p-1 shadow-xl backdrop-blur-md"
      >
        <div role="group" aria-label="Render mode" className="flex items-center gap-1">
          <button
            type="button"
            aria-pressed={renderMode === 'beads'}
            onClick={() => setRenderMode('beads')}
            className="inline-flex min-h-8 items-center gap-1.5 rounded-lg px-2.5 py-1 text-xs font-medium text-slate-300 transition hover:bg-slate-800 hover:text-white aria-pressed:bg-sky-500/20 aria-pressed:text-sky-300 aria-pressed:ring-1 aria-pressed:ring-sky-400/50"
          >
            <Boxes className="h-3.5 w-3.5" aria-hidden="true" />
            Beads
          </button>

          <button
            type="button"
            aria-pressed={renderMode === 'centerlines'}
            onClick={() => setRenderMode('centerlines')}
            className="inline-flex min-h-8 items-center gap-1.5 rounded-lg px-2.5 py-1 text-xs font-medium text-slate-300 transition hover:bg-slate-800 hover:text-white aria-pressed:bg-sky-500/20 aria-pressed:text-sky-300 aria-pressed:ring-1 aria-pressed:ring-sky-400/50"
          >
            <GitCommitHorizontal className="h-3.5 w-3.5" aria-hidden="true" />
            Centerlines
          </button>
        </div>

        <span
          role="separator"
          aria-orientation="vertical"
          className="mx-0.5 h-5 border-l border-slate-700/80"
        />

        <button
          type="button"
          aria-pressed={showTravels}
          onClick={toggleTravels}
          title="Toggle dashed travel moves"
          className="inline-flex min-h-8 items-center gap-1.5 rounded-lg px-2.5 py-1 text-xs font-medium text-slate-400 transition hover:bg-slate-800 hover:text-slate-100 aria-pressed:bg-slate-800 aria-pressed:text-slate-100"
        >
          <Route className="h-3.5 w-3.5" aria-hidden="true" />
          Travels
        </button>
      </div>

      {/* Planar vs. IGA comparison readout */}
      {comparison && (
        <section
          aria-label="Planar versus IGA comparison"
          className="pointer-events-auto rounded-xl border border-slate-800/90 bg-slate-900/88 shadow-xl backdrop-blur-md"
        >
          <button
            type="button"
            aria-expanded={comparisonOpen}
            aria-controls="planar-vs-iga-body"
            onClick={() => setComparisonOpen((v) => !v)}
            className="flex w-full items-center justify-between gap-2 px-3 py-2 text-left transition hover:bg-slate-800/60"
          >
            <span className="flex items-center gap-1.5 text-[11px] font-semibold tracking-wide text-slate-200">
              <Layers className="h-3.5 w-3.5 text-sky-400" aria-hidden="true" />
              Planar vs. IGA
            </span>
            <span className="flex items-center gap-1.5 font-mono text-[10px] text-emerald-300 tabular-nums">
              -{comparison.stair_step_reduction_pct.toFixed(0)}% stair-step
              {comparisonOpen ? (
                <ChevronUp className="h-3.5 w-3.5 text-slate-400" aria-hidden="true" />
              ) : (
                <ChevronDown className="h-3.5 w-3.5 text-slate-400" aria-hidden="true" />
              )}
            </span>
          </button>

          {comparisonOpen && (
            <div
              id="planar-vs-iga-body"
              className="grid grid-cols-2 gap-1.5 border-t border-slate-800/80 px-3 py-2 font-mono text-[11px]"
            >
              <div className="rounded-md bg-slate-950/70 px-2 py-1">
                <div className="text-[9px] uppercase text-slate-400">
                  Print Time
                </div>
                <div className="tabular-nums">
                  <span className="font-semibold text-sky-300">
                    {formatCompactDuration(comparison.iga_time_s)}
                  </span>
                  <span className="text-[10px] text-slate-500">
                    {' '}
                    vs {formatCompactDuration(comparison.planar_time_s)}
                  </span>
                </div>
              </div>

              <div className="rounded-md bg-slate-950/70 px-2 py-1">
                <div className="text-[9px] uppercase text-slate-400">
                  Filament
                </div>
                <div className="tabular-nums">
                  <span className="font-semibold text-emerald-300">
                    {comparison.iga_filament_g.toFixed(2)}g
                  </span>
                  <span className="text-[10px] text-slate-500">
                    {' '}
                    vs {comparison.planar_filament_g.toFixed(2)}g
                  </span>
                </div>
              </div>

              <div className="rounded-md bg-slate-950/70 px-2 py-1">
                <div className="text-[9px] uppercase text-slate-400">
                  Max Overhang
                </div>
                <div className="font-semibold text-amber-300 tabular-nums">
                  {comparison.max_overhang_deg.toFixed(1)}°
                </div>
              </div>

              <div className="rounded-md bg-slate-950/70 px-2 py-1">
                <div className="text-[9px] uppercase text-slate-400">
                  Stair-Step Cut
                </div>
                <div className="font-semibold text-emerald-300 tabular-nums">
                  {comparison.stair_step_reduction_pct.toFixed(1)}%
                </div>
              </div>
            </div>
          )}
        </section>
      )}

      {/* Slicer API error banner */}
      {error && (
        <div
          role="alert"
          className="pointer-events-auto flex items-start gap-2.5 rounded-xl border border-rose-500/40 bg-rose-950/90 px-3.5 py-2.5 text-xs text-rose-200 shadow-lg backdrop-blur-md"
        >
          <AlertCircle
            className="mt-0.5 h-4 w-4 shrink-0 text-rose-400"
            aria-hidden="true"
          />
          <div className="flex-1">
            <p className="font-medium text-rose-100">Slicer API unreachable</p>
            <p className="mt-0.5 text-rose-300/90">{error}</p>
          </div>
          <button
            type="button"
            onClick={() => void fetchSlice()}
            className="inline-flex items-center gap-1 rounded-md bg-rose-500/20 px-2 py-1 font-medium text-rose-100 hover:bg-rose-500/30"
          >
            <RefreshCw className="h-3 w-3" aria-hidden="true" />
            Retry
          </button>
        </div>
      )}
    </header>
  )
}
