import { EdgeLabelRenderer, getBezierPath, type Edge, type EdgeProps } from '@xyflow/react'
import { memo } from 'react'
import { agentColor } from '../api'
import { useMotionPrefs } from '../motion'
import type { FlowEdgeData } from './flowModel'

const STATE_COLOR: Record<string, string> = {
  idle: '#2a4a44', planned: '#3d6d63', running: '#5ff2cf', approval: '#fbbf24', done: '#34d399', failed: '#fb7185',
}

/** Custom animated connection. Animation runs only while the real target step is running
 *  (or pulses while it waits for approval); idle/planned edges stay still. */
export const FlowEdge = memo(function FlowEdge({ id, sourceX, sourceY, targetX, targetY, sourcePosition, targetPosition, data }: EdgeProps<Edge<FlowEdgeData>>) {
  const { live } = useMotionPrefs()
  const state = data?.state ?? 'idle'
  const loop = !!data?.loop
  let path: string, lx: number, ly: number
  if (loop) {
    const dip = Math.max(sourceY, targetY) + 90
    path = `M${sourceX},${sourceY} C${sourceX},${dip} ${targetX},${dip} ${targetX},${targetY}`
    lx = (sourceX + targetX) / 2; ly = dip - 22
  } else {
    ;[path, lx, ly] = getBezierPath({ sourceX, sourceY, targetX, targetY, sourcePosition, targetPosition, curvature: 0.35 })
  }
  const color = STATE_COLOR[state]
  const fromC = agentColor(data?.from), toC = agentColor(data?.to)
  const gid = `afg-${id.replace(/[^a-z0-9]/gi, '')}`
  const mid = `afm-${gid}`
  const running = state === 'running'
  return (
    <g className={`af-edge ${loop ? 'af-edge-loop' : ''}`} data-state={state} data-testid={`edge-${data?.from}-${data?.to}`}>
      <defs>
        <linearGradient id={gid} gradientUnits="userSpaceOnUse" x1={sourceX} y1={sourceY} x2={targetX} y2={targetY}>
          <stop offset="0" stopColor={fromC} /><stop offset="1" stopColor={toC} />
        </linearGradient>
        <marker id={mid} viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
          <path d="M0,0 L10,5 L0,10 z" fill={running ? toC : color} />
        </marker>
      </defs>
      {/* wide invisible hit area */}
      <path d={path} stroke="transparent" strokeWidth={16} fill="none" />
      {(running || state === 'done') && <path d={path} className="af-edge-glow" stroke={running ? `url(#${gid})` : color} />}
      {state === 'approval' && <path d={path} className="af-edge-pulse" />}
      <path d={path} className="af-edge-base" markerEnd={`url(#${mid})`} style={running ? { stroke: `url(#${gid})`, opacity: 0.55 } : undefined}
        strokeDasharray={loop && state !== 'running' ? '4 6' : undefined} />
      {running && <path d={path} className="af-edge-dash" stroke={`url(#${gid})`} />}
      {running && live && (
        <g data-testid="edge-particles">
          {[0, 0.45, 0.9].map((b, i) => (
            <circle key={i} r={i === 0 ? 3.4 : 2.4} fill={toC} style={{ filter: `drop-shadow(0 0 4px ${toC})` }}>
              <animateMotion dur="1.35s" begin={`${b}s`} repeatCount="indefinite" path={path} />
            </circle>
          ))}
          <path d="M-5,-4.5 L3,0 L-5,4.5" fill="none" stroke="#eafff7" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
            <animateMotion dur="1.35s" begin="0.2s" repeatCount="indefinite" rotate="auto" path={path} />
          </path>
        </g>
      )}
      {data?.label && (
        <EdgeLabelRenderer>
          <div className="nodrag nopan pointer-events-none absolute rounded-full border border-white/10 bg-ink-900/90 px-1.5 py-px text-[9px] text-slate-400"
            style={{ transform: `translate(-50%,-50%) translate(${lx}px,${ly}px)`, color: state === 'idle' ? undefined : color }}>
            {loop ? 'revise' : `step ${data.label}`}
          </div>
        </EdgeLabelRenderer>
      )}
    </g>
  )
})
