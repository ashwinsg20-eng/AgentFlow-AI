import { Handle, Position, type Node, type NodeProps } from '@xyflow/react'
import { BarChart3, Brain, CheckCircle2, Code2, FileText, Flag, Search, ShieldCheck, Sparkles, Users, Wrench } from 'lucide-react'
import { memo } from 'react'
import { agentColor } from '../api'
import type { NodeStatus } from '../status'
import type { AgentNodeData } from './flowModel'

export const AGENT_ICONS: Record<string, typeof Brain> = {
  task: Flag, supervisor: Brain, research: Search, coding: Code2, analysis: BarChart3,
  writing: FileText, reviewer: ShieldCheck, output: Sparkles,
}
export const agentIcon = (id: string) => AGENT_ICONS[id] ?? Users

export const STATUS_STYLE: Record<NodeStatus, { label: string; cls: string }> = {
  idle: { label: 'Idle', cls: 'bg-slate-500/15 text-slate-400' },
  planned: { label: 'Planned', cls: 'bg-teal-500/15 text-teal-200' },
  running: { label: 'Running', cls: 'bg-mint-400/20 text-mint-200' },
  awaiting: { label: 'Approval', cls: 'bg-amber-500/20 text-amber-200' },
  done: { label: 'Done', cls: 'bg-emerald-500/15 text-emerald-300' },
  failed: { label: 'Failed', cls: 'bg-rose-500/20 text-rose-300' },
  skipped: { label: 'Skipped', cls: 'bg-slate-500/10 text-slate-500' },
}

const hidden = '!h-2 !w-2 !min-w-0 !border-0 !bg-ink-700'

export const AgentNode = memo(function AgentNode({ data }: NodeProps<Node<AgentNodeData>>) {
  const Icon = agentIcon(data.id)
  const color = agentColor(data.id)
  const st = STATUS_STYLE[data.status]
  const active = data.status === 'running' || data.status === 'awaiting'
  const ring = data.status === 'awaiting' ? 'rgba(251,191,36,0.55)' : `${color}88`
  return (
    <div data-testid={`node-${data.id}`} data-status={data.status}
      className={`group relative w-[184px] rounded-2xl border bg-ink-850/90 px-3 py-2.5 shadow-[0_10px_30px_-12px_rgba(0,0,0,0.8)] backdrop-blur transition-[border-color,box-shadow,transform] duration-300 hover:-translate-y-0.5 ${active ? 'af-node-ring' : ''}`}
      style={{
        borderColor: data.selected ? color : active ? (data.status === 'awaiting' ? '#fbbf24' : color) : data.status === 'done' ? `${color}55` : data.status === 'failed' ? '#fb718588' : 'rgba(148,184,174,0.14)',
        ['--ring' as string]: ring,
        boxShadow: data.selected ? `0 0 0 1px ${color}, 0 0 24px -6px ${color}` : undefined,
      }}>
      <div className="pointer-events-none absolute inset-x-3 top-0 h-px" style={{ background: `linear-gradient(90deg, transparent, ${color}, transparent)` }} />
      <Handle type="target" position={Position.Left} className={hidden} />
      <div className="flex items-center gap-2.5">
        <div className="grid h-9 w-9 shrink-0 place-items-center rounded-xl" style={{ background: `${color}1f`, color, boxShadow: `inset 0 0 0 1px ${color}33` }}>
          {data.status === 'done' && data.id === 'output' ? <CheckCircle2 size={17} /> : <Icon size={17} />}
        </div>
        <div className="min-w-0">
          <div className="truncate text-[13px] font-semibold text-slate-100">{data.label}</div>
          <div className="flex items-center gap-1 truncate text-[10px] text-slate-500">
            {data.tool && <Wrench size={9} />}{data.sub}
          </div>
        </div>
      </div>
      <div className="mt-2 flex items-center justify-between gap-2">
        <span className={`inline-flex items-center rounded-full px-2 py-0.5 text-[10px] font-medium ${st.cls}`}>
          {active && <span className="af-loop mr-1 inline-block h-1.5 w-1.5 animate-pulse rounded-full bg-current" />}
          {st.label}
        </span>
        {data.steps.length > 0 && <span className="truncate text-[10px] text-slate-500">step {data.steps.map((n) => n + 1).join(', ')}</span>}
      </div>
      <Handle type="source" position={Position.Right} className={hidden} />
      {data.loopOut && <Handle id="loop-out" type="source" position={Position.Bottom} className={hidden} />}
      {data.loopIn && <Handle id="loop-in" type="target" position={Position.Bottom} className={hidden} />}
    </div>
  )
})
