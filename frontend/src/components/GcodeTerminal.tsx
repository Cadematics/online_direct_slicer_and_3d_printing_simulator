import {
  ChevronDown,
  ChevronUp,
  Crosshair,
  Terminal,
} from 'lucide-react'
import { useMemo, useState, type WheelEvent } from 'react'
import { useSimStore } from '../store/useSimStore'

const VISIBLE_ROWS = 11
const HALF_WINDOW = Math.floor(VISIBLE_ROWS / 2)
const MOTION_LINE_RE = /^G[01]\b.*[XYZ]/

interface ParsedGcode {
  lines: string[]
  /** Maps segment index -> 0-based line index in `lines`. */
  segmentToLine: Int32Array
  /** Maps 0-based line index -> segment index, or -1 if non-motion/comment. */
  lineToSegment: Int32Array
}

function renderHighlightedLine(line: string) {
  const commentIdx = line.indexOf(';')
  const codePart = commentIdx >= 0 ? line.slice(0, commentIdx) : line
  const commentPart = commentIdx >= 0 ? line.slice(commentIdx) : ''

  const tokens = codePart.trim().length > 0 ? codePart.split(/(\s+)/) : []

  return (
    <>
      {tokens.map((tok, i) => {
        if (!tok || /^\s+$/.test(tok)) return tok
        const prefix = tok[0]
        if (tok === 'G0') {
          return (
            <span key={i} className="font-semibold text-amber-300">
              {tok}
            </span>
          )
        }
        if (tok === 'G1') {
          return (
            <span key={i} className="font-semibold text-sky-300">
              {tok}
            </span>
          )
        }
        if (prefix === 'G' || prefix === 'M') {
          return (
            <span key={i} className="font-semibold text-violet-300">
              {tok}
            </span>
          )
        }
        if (prefix === 'E') {
          return (
            <span key={i} className="text-emerald-300">
              {tok}
            </span>
          )
        }
        if (prefix === 'F') {
          return (
            <span key={i} className="text-amber-200/90">
              {tok}
            </span>
          )
        }
        if (prefix === 'Z') {
          return (
            <span key={i} className="text-sky-200">
              {tok}
            </span>
          )
        }
        return (
          <span key={i} className="text-slate-200">
            {tok}
          </span>
        )
      })}
      {commentPart && (
        <span className="text-slate-500">{commentPart}</span>
      )}
    </>
  )
}

export function GcodeTerminal() {
  const gcode = useSimStore((s) => s.data?.gcode ?? '')
  const segments = useSimStore((s) => s.data?.segments)
  const activeSegmentIndex = useSimStore((s) => s.activeSegmentIndex)
  const setCurrentTime = useSimStore((s) => s.setCurrentTime)

  const [open, setOpen] = useState(true)
  const [followActive, setFollowActive] = useState(true)
  const [manualStartLine, setManualStartLine] = useState(0)

  // Parse G-code lines and build O(1) segment <-> line index maps once per slice
  const parsed = useMemo<ParsedGcode>(() => {
    if (!gcode) {
      return {
        lines: [],
        segmentToLine: new Int32Array(0),
        lineToSegment: new Int32Array(0),
      }
    }

    const rawLines = gcode.split('\n')
    if (rawLines.length > 0 && rawLines[rawLines.length - 1] === '') {
      rawLines.pop()
    }

    const segToLineList: number[] = []
    const lineToSegment = new Int32Array(rawLines.length).fill(-1)

    for (let i = 0; i < rawLines.length; i++) {
      const trimmed = rawLines[i].trim()
      if (MOTION_LINE_RE.test(trimmed)) {
        const segIdx = segToLineList.length
        segToLineList.push(i)
        lineToSegment[i] = segIdx
      }
    }

    return {
      lines: rawLines,
      segmentToLine: Int32Array.from(segToLineList),
      lineToSegment,
    }
  }, [gcode])

  const totalLines = parsed.lines.length
  const activeLineIndex =
    parsed.segmentToLine.length > 0
      ? (parsed.segmentToLine[
          Math.min(
            Math.max(activeSegmentIndex, 0),
            parsed.segmentToLine.length - 1,
          )
        ] ?? 0)
      : -1

  const maxStart = Math.max(0, totalLines - VISIBLE_ROWS)
  const windowStart = followActive
    ? Math.min(Math.max(activeLineIndex - HALF_WINDOW, 0), maxStart)
    : Math.min(Math.max(manualStartLine, 0), maxStart)
  const windowEnd = Math.min(windowStart + VISIBLE_ROWS, totalLines)

  const handleWheel = (e: WheelEvent<HTMLDivElement>) => {
    if (totalLines <= VISIBLE_ROWS) return
    e.stopPropagation()
    const deltaRows = e.deltaY > 0 ? 3 : -3
    const base = followActive ? windowStart : manualStartLine
    const nextStart = Math.min(Math.max(base + deltaRows, 0), maxStart)
    setFollowActive(false)
    setManualStartLine(nextStart)
  }

  const handleSelectLine = (lineIdx: number) => {
    const segIdx = parsed.lineToSegment[lineIdx]
    if (segIdx < 0 || !segments || !segments[segIdx]) return
    setCurrentTime(segments[segIdx].t_start)
  }

  const visibleIndices: number[] = []
  for (let idx = windowStart; idx < windowEnd; idx++) {
    visibleIndices.push(idx)
  }

  return (
    <section
      aria-label="G-code terminal"
      className="pointer-events-auto flex w-96 max-w-[calc(100vw-2rem)] shrink-0 flex-col overflow-hidden rounded-xl border border-slate-800/90 bg-slate-950/92 shadow-2xl backdrop-blur-md"
    >
      {/* Header bar */}
      <div className="flex items-center justify-between gap-2 bg-slate-900/90 px-3 py-2">
        <button
          type="button"
          aria-expanded={open}
          aria-controls="gcode-terminal-body"
          onClick={() => setOpen((v) => !v)}
          className="flex flex-1 items-center gap-2 text-left"
        >
          <Terminal className="h-3.5 w-3.5 text-emerald-400" aria-hidden="true" />
          <span className="text-xs font-semibold tracking-wide text-slate-100">
            G-code Stream
          </span>
          <span className="font-mono text-[10px] text-slate-400 tabular-nums">
            {activeLineIndex >= 0
              ? `L${activeLineIndex + 1}/${totalLines}`
              : `${totalLines} lines`}
          </span>
        </button>

        <div className="flex items-center gap-1">
          {open && !followActive && (
            <button
              type="button"
              onClick={() => setFollowActive(true)}
              title="Resume auto-following active G-code command"
              className="inline-flex items-center gap-1 rounded bg-sky-500/20 px-1.5 py-0.5 font-mono text-[10px] text-sky-300 transition hover:bg-sky-500/30"
            >
              <Crosshair className="h-3 w-3" aria-hidden="true" />
              Follow
            </button>
          )}
          <button
            type="button"
            aria-label={open ? 'Collapse G-code terminal' : 'Expand G-code terminal'}
            onClick={() => setOpen((v) => !v)}
            className="flex h-6 w-6 items-center justify-center rounded text-slate-400 transition hover:bg-slate-800 hover:text-slate-100"
          >
            {open ? (
              <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
            ) : (
              <ChevronUp className="h-3.5 w-3.5" aria-hidden="true" />
            )}
          </button>
        </div>
      </div>

      {/* Windowed virtualized G-code viewport */}
      {open && (
        <div
          id="gcode-terminal-body"
          onWheel={handleWheel}
          className="border-t border-slate-800/80 px-1.5 py-1.5 font-mono text-[11px] leading-5"
        >
          {totalLines === 0 ? (
            <div className="px-2 py-6 text-center text-slate-500">
              Awaiting sliced G-code...
            </div>
          ) : (
            <div role="list" aria-label="Active G-code commands">
              {visibleIndices.map((lineIdx) => {
                const isActive = lineIdx === activeLineIndex
                const segIdx = parsed.lineToSegment[lineIdx]
                const isMotion = segIdx >= 0
                const seg = isMotion && segments ? segments[segIdx] : undefined
                const hasCollision = Boolean(seg?.has_collision)
                const collisionTooltip = hasCollision
                  ? (seg?.collision_reason ?? 'Nozzle/shroud collision detected')
                  : undefined
                const line = parsed.lines[lineIdx]

                return (
                  <div
                    key={lineIdx}
                    role="listitem"
                    title={collisionTooltip}
                    onClick={
                      isMotion ? () => handleSelectLine(lineIdx) : undefined
                    }
                    className={`flex items-center gap-2 rounded px-1.5 whitespace-nowrap ${
                      hasCollision ? 'border-l-2 border-rose-500 ' : ''
                    }${
                      isActive
                        ? 'bg-sky-500/20 ring-1 ring-sky-400/50'
                        : hasCollision
                          ? 'cursor-pointer bg-rose-500/10 hover:bg-rose-500/20'
                          : isMotion
                            ? 'cursor-pointer hover:bg-slate-800/60'
                            : 'opacity-80'
                    }`}
                  >
                    <span
                      className={`w-10 shrink-0 text-right text-[10px] tabular-nums ${
                        isActive ? 'font-bold text-sky-300' : 'text-slate-600'
                      }`}
                    >
                      {lineIdx + 1}
                    </span>
                    <span
                      className={`w-2 shrink-0 text-[10px] ${
                        isActive ? 'text-sky-400' : 'text-transparent'
                      }`}
                      aria-hidden="true"
                    >
                      ▶
                    </span>
                    <span className="min-w-0 flex-1 overflow-hidden text-ellipsis">
                      {renderHighlightedLine(line)}
                    </span>
                  </div>
                )
              })}
            </div>
          )}
        </div>
      )}
    </section>
  )
}
