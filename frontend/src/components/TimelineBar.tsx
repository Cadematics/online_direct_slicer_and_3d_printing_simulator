import { Pause, Play, RotateCcw } from 'lucide-react'
import type { CSSProperties } from 'react'
import { useSimStore } from '../store/useSimStore'

const SPEED_OPTIONS = [1, 5, 20, 50] as const

function formatDuration(seconds: number): string {
  const safe = Math.max(0, Number.isFinite(seconds) ? seconds : 0)
  const mins = Math.floor(safe / 60)
  const secs = safe - mins * 60
  const wholeSecs = Math.floor(secs)
  const tenths = Math.floor((secs - wholeSecs) * 10)
  return `${String(mins).padStart(2, '0')}:${String(wholeSecs).padStart(2, '0')}.${tenths}`
}

export function TimelineBar() {
  const data = useSimStore((s) => s.data)
  const playing = useSimStore((s) => s.playing)
  const speed = useSimStore((s) => s.speed)
  const currentTime = useSimStore((s) => s.currentTime)

  const togglePlay = useSimStore((s) => s.togglePlay)
  const setCurrentTime = useSimStore((s) => s.setCurrentTime)
  const setSpeed = useSimStore((s) => s.setSpeed)

  const totalTime = data?.metadata.estimated_time_s ?? 0
  const clampedTime = totalTime > 0 ? Math.min(currentTime, totalTime) : 0
  const progressPct = totalTime > 0 ? (clampedTime / totalTime) * 100 : 0

  const sliderStyle = {
    '--slider-progress': `${progressPct.toFixed(2)}%`,
  } as CSSProperties

  return (
    <footer className="absolute right-4 bottom-4 left-4 z-10 mx-auto flex max-w-3xl items-center gap-3 rounded-xl border border-slate-800/90 bg-slate-900/92 px-4 py-2 shadow-2xl backdrop-blur-md">
      <div
        role="toolbar"
        aria-label="Playback controls"
        className="flex shrink-0 items-center gap-1.5"
      >
        <button
          type="button"
          onClick={togglePlay}
          disabled={totalTime <= 0}
          aria-label={playing ? 'Pause simulation' : 'Play simulation'}
          title={playing ? 'Pause' : 'Play'}
          className="flex h-8 w-8 items-center justify-center rounded-lg bg-sky-500 text-slate-950 transition hover:bg-sky-400 disabled:cursor-not-allowed disabled:opacity-45"
        >
          {playing ? (
            <Pause className="h-4 w-4" aria-hidden="true" />
          ) : (
            <Play className="h-4 w-4 translate-x-px" aria-hidden="true" />
          )}
        </button>

        <button
          type="button"
          onClick={() => setCurrentTime(0)}
          disabled={totalTime <= 0}
          aria-label="Reset simulation time"
          title="Reset to start"
          className="flex h-8 w-8 items-center justify-center rounded-lg border border-slate-700/80 bg-slate-800/80 text-slate-200 transition hover:bg-slate-700 disabled:cursor-not-allowed disabled:opacity-45"
        >
          <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
        </button>
      </div>

      {/* Interactive range scrubber */}
      <div className="flex min-w-0 flex-1 items-center gap-3">
        <input
          type="range"
          aria-label="Simulation timeline"
          aria-valuetext={`${formatDuration(clampedTime)} of ${formatDuration(totalTime)}`}
          min={0}
          max={totalTime > 0 ? totalTime : 1}
          step={0.05}
          value={clampedTime}
          disabled={totalTime <= 0}
          onChange={(e) => setCurrentTime(Number(e.target.value))}
          style={sliderStyle}
          className="eng-slider flex-1"
        />

        <span className="shrink-0 font-mono text-xs text-slate-300 tabular-nums">
          <span>{formatDuration(clampedTime)}</span>
          <span className="text-slate-500"> / {formatDuration(totalTime)}</span>
        </span>
      </div>

      {/* Speed selector */}
      <div
        role="group"
        aria-label="Playback speed"
        className="flex shrink-0 items-center gap-1 border-l border-slate-800 pl-3"
      >
        {SPEED_OPTIONS.map((opt) => (
          <button
            key={opt}
            type="button"
            aria-pressed={speed === opt}
            onClick={() => setSpeed(opt)}
            className="min-h-7 min-w-8 rounded px-1.5 font-mono text-xs text-slate-400 transition hover:bg-slate-800 hover:text-slate-100 aria-pressed:bg-sky-500/20 aria-pressed:text-sky-300 aria-pressed:ring-1 aria-pressed:ring-sky-400/50"
          >
            {opt}x
          </button>
        ))}
      </div>
    </footer>
  )
}
