import type { Edge, Node } from '@xyflow/react'
import type { Agent, Run } from '../api'
import type { NodeStatus } from '../status'

/** Visual state of a connection, derived only from real run state (plan step status + event log). */
export type EdgeState = 'idle' | 'planned' | 'running' | 'approval' | 'done' | 'failed'

export type AgentNodeData = {
  id: string; label: string; sub: string; status: NodeStatus; steps: number[]
  tool: string | null; model: string | null; selected: boolean; loopIn: boolean; loopOut: boolean
}
export type FlowEdgeData = { state: EdgeState; loop: boolean; from: string; to: string; label?: string }

export const NODE_W = 184

function edgeState(src: NodeStatus | undefined, dst: NodeStatus | undefined): EdgeState {
  if (dst === 'running') return 'running'
  if (dst === 'awaiting') return 'approval'
  if (dst === 'failed') return 'failed'
  if (dst === 'done' && (src === 'done' || src === undefined)) return 'done'
  if (dst === 'planned') return 'planned'
  return 'idle'
}

/** Build the graph: task → supervisor → workers (with dependency edges for sequential steps,
 *  parallel branches otherwise) → reviewer → output, plus reviewer → agent loops for revisions. */
export function buildFlow(agents: Agent[], run: Run | null, statuses: Record<string, NodeStatus>, selected: string | null) {
  const plan = run?.plan ?? []
  const planned = new Set(plan.map((p) => p.agent))
  const workers = agents.filter((a) => a.kind === 'worker' && (a.enabled || planned.has(a.id)))
  const workerIds = new Set(workers.map((w) => w.id))
  const reviewer = agents.find((a) => a.kind === 'reviewer')
  const showReviewer = !!reviewer && (reviewer.enabled || !!run?.review)
  const stepAgent = new Map(plan.map((p) => [p.index, p.agent]))
  const stepsOf = (id: string) => plan.filter((p) => p.agent === id).map((p) => p.index)

  // agent-level dependencies from the real plan (first, non-revision steps)
  const deps = new Map<string, Set<string>>()
  for (const p of plan) {
    if (p.revision) continue
    for (const d of p.depends_on ?? []) {
      const from = stepAgent.get(d)
      if (from && from !== p.agent && workerIds.has(from)) {
        if (!deps.has(p.agent)) deps.set(p.agent, new Set())
        deps.get(p.agent)!.add(from)
      }
    }
  }
  const depth = new Map<string, number>()
  const depthOf = (id: string, seen = new Set<string>()): number => {
    if (depth.has(id)) return depth.get(id)!
    if (seen.has(id)) return 0
    seen.add(id)
    const d = Math.max(0, ...[...(deps.get(id) ?? [])].map((x) => depthOf(x, seen) + 1))
    depth.set(id, d)
    return d
  }
  workers.forEach((w) => depthOf(w.id))
  const maxDepth = Math.max(0, ...workers.map((w) => depth.get(w.id) ?? 0))
  const consumed = new Set([...deps.values()].flatMap((s) => [...s]))
  const loops = new Set(plan.filter((p) => p.revision && workerIds.has(p.agent)).map((p) => p.agent))

  const COL = 218, ROW = 104, X0 = 0
  const columns: string[][] = Array.from({ length: maxDepth + 1 }, () => [])
  workers.forEach((w) => columns[depth.get(w.id) ?? 0].push(w.id))
  const tallest = Math.max(1, ...columns.map((c) => c.length))
  const mid = ((tallest - 1) * ROW) / 2
  const pos = new Map<string, { x: number; y: number }>()
  columns.forEach((col, ci) => col.forEach((id, i) => pos.set(id, { x: X0 + COL * (2 + ci), y: mid - ((col.length - 1) * ROW) / 2 + i * ROW })))
  const afterWorkers = X0 + COL * (3 + maxDepth)

  const mk = (id: string, label: string, sub: string, x: number, y: number, extra: Partial<AgentNodeData> = {}): Node<AgentNodeData> => ({
    id, type: 'agent', position: { x, y }, draggable: true,
    data: {
      id, label, sub, status: statuses[id] ?? 'idle', steps: ['task', 'supervisor', 'output'].includes(id) ? [] : stepsOf(id),
      tool: null, model: null, selected: selected === id, loopIn: false, loopOut: false, ...extra,
    },
  })
  const agentById = new Map(agents.map((a) => [a.id, a]))
  const sup = agentById.get('supervisor')
  const nodes: Node<AgentNodeData>[] = [
    mk('task', 'Task', run ? run.model : 'Awaiting input', X0, mid),
    mk('supervisor', sup?.name ?? 'Supervisor', 'Plan & delegate', X0 + COL, mid, { model: sup?.model ?? null }),
    ...workers.map((w) => mk(w.id, w.name, w.tool ? `tool · ${w.tool}` : w.description.slice(0, 28), pos.get(w.id)!.x, pos.get(w.id)!.y,
      { tool: w.tool, model: w.model, loopIn: loops.has(w.id) })),
    ...(showReviewer ? [mk('reviewer', reviewer!.name, 'Quality gate', afterWorkers, mid, { model: reviewer!.model, loopOut: loops.size > 0 })] : []),
    mk('output', 'Final Output', run?.status ?? 'not started', showReviewer ? afterWorkers + COL : afterWorkers, mid),
  ]

  const edges: Edge<FlowEdgeData>[] = []
  const add = (from: string, to: string, label?: string, state?: EdgeState) => edges.push({
    id: `${from}->${to}`, source: from, target: to, type: 'flow',
    data: { state: state ?? edgeState(statuses[from], statuses[to]), loop: false, from, to, label },
  })
  add('task', 'supervisor', undefined, statuses.supervisor === 'running' ? 'running' : run ? (plan.length ? 'done' : 'idle') : 'idle')
  const sink = showReviewer ? 'reviewer' : 'output'
  for (const w of workers) {
    const steps = stepsOf(w.id).map((n) => n + 1).join(',')
    const ds = deps.get(w.id)
    if (ds?.size) ds.forEach((d) => add(d, w.id))
    else add('supervisor', w.id, steps || undefined)
    if (!consumed.has(w.id)) add(w.id, sink)
  }
  if (showReviewer) add('reviewer', 'output')
  for (const id of loops) {
    const revStep = plan.filter((p) => p.revision && p.agent === id).at(-1)!
    const st: EdgeState = revStep.status === 'running' ? 'running' : revStep.status === 'awaiting_approval' ? 'approval'
      : revStep.status === 'done' ? 'done' : (statuses[id] === 'failed' ? 'failed' : 'planned')
    edges.push({
      id: `reviewer->${id}:loop`, source: 'reviewer', target: id, sourceHandle: 'loop-out', targetHandle: 'loop-in', type: 'flow',
      data: { state: st, loop: true, from: 'reviewer', to: id, label: 'revise' },
    })
  }
  return { nodes, edges }
}
