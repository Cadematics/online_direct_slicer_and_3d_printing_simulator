import { Layers, Play } from 'lucide-react'
import { useEffect } from 'react'
import { GcodeTerminal } from './components/GcodeTerminal'
import { HudOverlay } from './components/HudOverlay'
import { PrepareToolbar } from './components/PrepareToolbar'
import { SlicerPanel } from './components/SlicerPanel'
import { TimelineBar } from './components/TimelineBar'
import { Viewport } from './components/Viewport'
import { useSimStore } from './store/useSimStore'

export function App() {
  const viewMode = useSimStore((s) => s.viewMode)
  const setViewMode = useSimStore((s) => s.setViewMode)
  const fetchPrinters = useSimStore((s) => s.fetchPrinters)
  const fetchSlice = useSimStore((s) => s.fetchSlice)

  useEffect(() => {
    void fetchPrinters()
    void fetchSlice()
  }, [fetchPrinters, fetchSlice])

  return (
    <div className="relative h-screen w-screen overflow-hidden bg-slate-950 font-sans text-slate-100">
      {/* 3D Engineering Viewport */}
      <Viewport />

      {/* Top-center workspace mode toggle pill: Prepare / Slice | Simulate Print */}
      <nav
        aria-label="Workspace stage"
        className="pointer-events-auto absolute top-4 left-1/2 z-20 flex -translate-x-1/2 items-center gap-1 rounded-full border border-slate-700/80 bg-slate-900/92 p-1 shadow-2xl backdrop-blur-md"
      >
        <button
          type="button"
          aria-pressed={viewMode === 'prepare'}
          onClick={() => setViewMode('prepare')}
          className="inline-flex min-h-8 items-center gap-1.5 rounded-full px-3.5 py-1 text-xs font-semibold tracking-wide text-slate-300 transition hover:text-white aria-pressed:bg-sky-500 aria-pressed:text-slate-950 aria-pressed:shadow"
        >
          <Layers className="h-3.5 w-3.5" aria-hidden="true" />
          Prepare / Slice
        </button>

        <button
          type="button"
          aria-pressed={viewMode === 'simulate'}
          onClick={() => setViewMode('simulate')}
          className="inline-flex min-h-8 items-center gap-1.5 rounded-full px-3.5 py-1 text-xs font-semibold tracking-wide text-slate-300 transition hover:text-white aria-pressed:bg-sky-500 aria-pressed:text-slate-950 aria-pressed:shadow"
        >
          <Play className="h-3.5 w-3.5" aria-hidden="true" />
          Simulate Print
        </button>
      </nav>

      {/* Top-left compact telemetry HUD & visualization toolbar */}
      <HudOverlay />

      {/* Right-hand stack: collapsible Slicer drawer (top) + collapsible G-code terminal (Simulate mode) */}
      <div className="pointer-events-none absolute top-4 right-4 bottom-20 z-10 flex flex-col items-end justify-between gap-2.5">
        <SlicerPanel />
        {viewMode === 'simulate' && <GcodeTerminal />}
      </div>

      {/* Bottom floating controls: Placement bar in Prepare mode, Timeline bar in Simulate mode */}
      {viewMode === 'prepare' ? <PrepareToolbar /> : <TimelineBar />}
    </div>
  )
}

export default App
