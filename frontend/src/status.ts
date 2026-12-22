import type { Run, RunEvent } from './api'

export type NodeStatus = 'idle' | 'planned' | 'running' | 'awaiting' | 'done' | 'failed' | 'skipped'

/** Derive each agent's live status from the run snapshot and its event log. */
export function deriveStatuses(run: Run | null, events: RunEvent[]): Record<string, NodeStatus> {
  const s: Record<string, NodeStatus> = {}
  if (!run) return s
  const active = new Set<string>()
  for (const e of events) {
    if (!e.agent) continue
    if (e.type === 'agent_start') active.add(e.agent)
    if (e.type === 'agent_end') active.delete(e.agent)
  }
  const finished = ['completed', 'failed', 'cancelled', 'interrupted'].includes(run.status)

  s.supervisor = run.plan.length ? 'done' : active.has('supervisor') ? 'running' : 'idle'
  for (const step of run.plan) {
    const prev = s[step.agent]
    let cur: NodeStatus =
      step.status === 'running' ? 'running'
        : step.status === 'awaiting_approval' ? 'awaiting'
          : step.status === 'done' ? 'done' : 'planned'
    // an agent with several steps shows its most "active" state
    const rank: NodeStatus[] = ['idle', 'planned', 'done', 'awaiting', 'running']
    if (prev && rank.indexOf(prev) > rank.indexOf(cur)) cur = prev
    if (prev === 'planned' && cur === 'done') cur = 'planned'
    s[step.agent] = cur
  }
  if (run.review) s.reviewer = active.has('reviewer') ? 'running' : 'done'
  else if (active.has('reviewer')) s.reviewer = 'running'

  if (finished) {
    for (const k of Object.keys(s)) {
      if (s[k] === 'running' || s[k] === 'awaiting') s[k] = run.status === 'failed' ? 'failed' : 'skipped'
      else if (s[k] === 'planned') s[k] = 'skipped'
    }
  }
  s.task = 'done'
  s.output = run.status === 'completed' ? 'done' : run.status === 'failed' ? 'failed' : finished ? 'skipped' : 'idle'
  return s
}
