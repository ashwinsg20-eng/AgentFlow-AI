import { AlertTriangle, Check, Clock, Code2, Cpu, Globe, Loader2, ScrollText, ShieldAlert, X } from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'
import { agentColor, api, fmtDuration, fmtTime, type ApprovalAction, type Run, type RunEvent } from '../api'
import type { LiveOutput } from '../useRunStream'
import { Markdown } from './Markdown'
import { ProgressBar } from './ui'

export function StatusBadge({ status }: { status: string }) {
  const map: Record<string, string> = {
    queued: 'bg-slate-500/15 text-slate-300', running: 'bg-mint-500/20 text-mint-200',
    awaiting_approval: 'bg-amber-500/20 text-amber-200', completed: 'bg-emerald-500/15 text-emerald-300',
    failed: 'bg-rose-500/20 text-rose-300', cancelled: 'bg-slate-500/15 text-slate-400',
    interrupted: 'bg-orange-500/15 text-orange-300',
  }
  return (
    <span className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-medium ${map[status] ?? map.queued}`}>
      {(status === 'running' || status === 'queued') && <Loader2 size={10} className="animate-spin" />}
      {status.replace('_', ' ')}
    </span>
  )
}

export function PanelHeader({ icon: Icon, title, right }: { icon: typeof Clock; title: string; right?: React.ReactNode }) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-2 border-b border-white/5 px-4 py-3">
      <div className="flex shrink-0 items-center gap-2 text-sm font-semibold text-slate-200">
        <Icon size={15} className="text-mint-400" /> {title}
      </div>
      {right && <div className="min-w-0 text-right">{right}</div>}
    </div>
  )
}

/* ---------------------------------------------------------------- progress */
export function ProgressPanel({ run }: { run: Run | null }) {
  const [now, setNow] = useState(Date.now() / 1000)
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now() / 1000), 1000)
    return () => clearInterval(t)
  }, [])
  const plan = run?.plan ?? []
  const done = plan.filter((p) => p.status === 'done').length
  const stages = plan.length + 2 // planning + steps + finalize
  const pct = !run ? 0 : run.status === 'completed' ? 100 : Math.round(((plan.length ? 1 : 0) + done) / stages * 100)
  const elapsed = run?.started_at ? (run.finished_at ?? now) - run.started_at : 0
  return (
    <div className="panel flex h-full flex-col">
      <PanelHeader icon={Clock} title="Task Progress" right={run && <StatusBadge status={run.status} />} />
      <div className="space-y-4 p-4">
        <div>
          <div className="mb-1.5 flex justify-between text-xs text-slate-400">
            <span>{done}/{plan.length || '–'} steps</span><span>{pct}%</span>
          </div>
          <ProgressBar value={pct} />
        </div>
        <div className="grid grid-cols-3 gap-2 text-center">
          {[['Elapsed', fmtDuration(elapsed)], ['LLM calls', String(run?.llm_calls ?? 0)], ['Model', run?.model ?? '—']].map(([k, v]) => (
            <div key={k} className="rounded-lg bg-ink-950/50 px-2 py-2">
              <div className="truncate text-sm font-semibold text-slate-100">{v}</div>
              <div className="text-[10px] uppercase tracking-wide text-slate-500">{k}</div>
            </div>
          ))}
        </div>
      </div>
      <div className="scroll-thin flex-1 space-y-2 overflow-y-auto px-4 pb-4">
        {!run && <p className="text-xs text-slate-500">Submit a task to see the supervisor's plan here.</p>}
        {run && !plan.length && TERMINAL_OR_ACTIVE(run)}
        {plan.map((p) => (
          <div key={p.index} className="animate-fade-in rounded-lg border border-white/5 bg-ink-950/40 p-2.5">
            <div className="flex items-center gap-2">
              <StepIcon status={p.status} />
              <span className="text-xs font-semibold" style={{ color: agentColor(p.agent) }}>{p.index + 1}. {p.agent}</span>
              {p.revision && <span className="rounded bg-teal-500/15 px-1.5 text-[10px] text-teal-300">revision</span>}
              <span className="ml-auto text-[10px] text-slate-500">
                {p.depends_on?.length ? `after ${p.depends_on.map((d) => d + 1).join(', ')}` : 'independent'}
              </span>
            </div>
            <p className="mt-1 line-clamp-3 pl-6 text-xs text-slate-400">{p.instruction}</p>
            {p.success_criteria && <p className="mt-1 line-clamp-2 pl-6 text-[10px] text-slate-500">✓ {p.success_criteria}</p>}
          </div>
        ))}
        {run?.review && (
          <div className={`rounded-lg border p-2.5 text-xs ${run.review.approved ? 'border-emerald-500/20 bg-emerald-500/5' : 'border-amber-500/20 bg-amber-500/5'}`}>
            <div className="font-semibold text-slate-200">Review: {run.review.approved ? 'approved' : 'not approved'} · score {run.review.score ?? '–'}/10</div>
            {run.review.model_approved !== undefined && run.review.model_approved !== run.review.approved && (
              <p className="mt-1 text-[10px] text-amber-300">Model approved, but the evidence checks overruled it.</p>
            )}
            {run.review.decision_basis && <p className="mt-1 text-[10px] text-mint-300">Decision: {run.review.decision_basis}</p>}
            <p className="mt-1 text-slate-400">{run.review.feedback}</p>
            {!!run.review.checks?.length && (
              <div className="mt-2 space-y-0.5">
                <div className="text-[10px] uppercase tracking-wide text-slate-500">Automated checks</div>
                {run.review.checks.map((c) => (
                  <div key={c.name} className="flex gap-1.5 text-[11px]">
                    <span className={c.passed ? 'text-emerald-400' : c.advisory ? 'text-amber-300' : 'text-rose-400'}>{c.passed ? '✓' : c.advisory ? '!' : '✗'}</span>
                    <span className="text-slate-300">{c.name}{c.advisory ? ' (advisory)' : ''}</span><span className="truncate text-slate-500">{c.detail}</span>
                  </div>
                ))}
              </div>
            )}
            {!!run.review.criteria?.length && (
              <div className="mt-2 space-y-1">
                <div className="text-[10px] uppercase tracking-wide text-slate-500">Criteria (evidence verified against output)</div>
                {run.review.criteria.map((c, i) => (
                  <div key={i} className="text-[11px]">
                    <span className={c.verified ? 'text-emerald-400' : 'text-rose-400'}>{c.verified ? '✓' : '✗'}</span>{' '}
                    <span className="text-slate-300">{c.criterion}</span>
                    {c.evidence && <div className="ml-3 truncate italic text-slate-500">“{c.evidence}”</div>}
                  </div>
                ))}
              </div>
            )}
          </div>
        )}
        {run?.error && <div className="rounded-lg border border-rose-500/20 bg-rose-500/5 p-2.5 text-xs text-rose-300">{run.error}</div>}
      </div>
    </div>
  )
}

function TERMINAL_OR_ACTIVE(run: Run) {
  return run.status === 'running' || run.status === 'queued'
    ? <p className="flex items-center gap-2 text-xs text-slate-400"><Loader2 size={12} className="animate-spin" /> Supervisor is planning…</p>
    : null
}

function StepIcon({ status }: { status: string }) {
  if (status === 'done') return <Check size={14} className="text-emerald-400" />
  if (status === 'running') return <Loader2 size={14} className="animate-spin text-mint-300" />
  if (status === 'awaiting_approval') return <ShieldAlert size={14} className="text-amber-300" />
  return <span className="mx-[3px] inline-block h-2 w-2 rounded-full border border-slate-500" />
}

/* ---------------------------------------------------------------- approval */
export function ApprovalCard({ action, onDone }: { action: ApprovalAction; onDone: () => void }) {
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  const decide = async (approved: boolean) => {
    setBusy(true)
    setErr('')
    try {
      await api.decide(action.approval_id, approved, approved ? '' : 'Rejected by user')
      onDone()
    } catch (e) {
      setErr((e as Error).message)
    } finally {
      setBusy(false)
    }
  }
  return (
    <div className="panel animate-fade-in border-amber-400/30 p-4" style={{ boxShadow: '0 0 0 1px rgba(251,191,36,0.15), 0 10px 40px -10px rgba(251,191,36,0.25)' }}>
      <div className="flex items-start gap-3">
        <div className="grid h-9 w-9 shrink-0 place-items-center rounded-lg bg-amber-500/15 text-amber-300">
          {action.tool === 'run_python' ? <Code2 size={18} /> : <Globe size={18} />}
        </div>
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-sm font-semibold text-amber-100">Human approval required</span>
            <span className="rounded bg-white/5 px-1.5 py-0.5 text-[10px] text-slate-400">{action.agent} · step {action.step + 1}</span>
            {action.external && <span className="rounded bg-rose-500/15 px-1.5 py-0.5 text-[10px] text-rose-300">external network</span>}
          </div>
          <p className="mt-1 text-xs text-slate-400">{action.label}. Nothing runs until you approve.</p>
          {action.payload.code && (
            <pre className="scroll-thin mt-3 max-h-64 overflow-auto rounded-lg border border-white/5 bg-ink-950/80 p-3 font-mono text-xs text-slate-200">{action.payload.code}</pre>
          )}
          {action.payload.tests && (
            <>
              <div className="mt-2 text-[10px] uppercase tracking-wide text-slate-500">Tests run after the code</div>
              <pre className="scroll-thin mt-1 max-h-40 overflow-auto rounded-lg border border-white/5 bg-ink-950/80 p-3 font-mono text-xs text-slate-200">{action.payload.tests}</pre>
            </>
          )}
          {action.payload.query && (
            <div className="mt-3 rounded-lg border border-white/5 bg-ink-950/80 p-3 font-mono text-xs text-slate-200">
              {action.tool === 'web_search'
                ? <>Web search (DuckDuckGo) “{action.payload.query}”, then fetch the top public https pages (private/local addresses blocked; page text treated as untrusted data)</>
                : <>GET en.wikipedia.org search: “{action.payload.query}”</>}
            </div>
          )}
          {err && <p className="mt-2 text-xs text-rose-300">{err}</p>}
          <div className="mt-3 flex gap-2">
            <button disabled={busy} onClick={() => decide(true)} className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-500/90 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-500 disabled:opacity-50"><Check size={14} />Approve & run</button>
            <button disabled={busy} onClick={() => decide(false)} className="inline-flex items-center gap-1.5 rounded-lg bg-white/5 px-3 py-1.5 text-xs font-semibold text-slate-200 hover:bg-white/10 disabled:opacity-50"><X size={14} />Reject</button>
          </div>
        </div>
      </div>
    </div>
  )
}

/* ---------------------------------------------------------------- logs */
const EVENT_TONE: Record<string, string> = {
  error: 'text-rose-300', run_failed: 'text-rose-300', tool_error: 'text-rose-300', tool_blocked: 'text-orange-300', tool_unauthorized: 'text-rose-300',
  injection_flagged: 'text-orange-300', url_blocked: 'text-orange-300', formula_check: 'text-cyan-300', citations: 'text-cyan-300',
  approval_required: 'text-amber-300', tool_rejected: 'text-amber-300', retry: 'text-orange-300',
  run_completed: 'text-emerald-300', tool_result: 'text-emerald-300', final: 'text-emerald-300',
}

export function LogPanel({ events, live, running }: { events: RunEvent[]; live: LiveOutput; running: boolean }) {
  const ref = useRef<HTMLDivElement>(null)
  const [follow, setFollow] = useState(true)
  useEffect(() => {
    if (follow && ref.current) ref.current.scrollTop = ref.current.scrollHeight
  }, [events, live, follow])
  return (
    <div className="panel flex h-full min-h-0 flex-col">
      <PanelHeader icon={ScrollText} title="Execution Logs" right={
        <label className="flex items-center gap-1.5 text-[11px] text-slate-500">
          <input type="checkbox" checked={follow} onChange={(e) => setFollow(e.target.checked)} className="accent-mint-500" /> auto-scroll
        </label>
      } />
      <div ref={ref} className="scroll-thin min-h-0 flex-1 space-y-1 overflow-y-auto p-3 font-mono text-[11.5px]">
        {!events.length && <p className="text-slate-500">No events yet.</p>}
        {events.map((e) => (
          <div key={e.id} className="animate-fade-in flex gap-2 leading-relaxed">
            <span className="shrink-0 text-slate-600">{fmtTime(e.ts)}</span>
            {e.agent && <span className="shrink-0 font-semibold" style={{ color: agentColor(e.agent) }}>[{e.agent}]</span>}
            <span className={`shrink-0 ${EVENT_TONE[e.type] ?? 'text-slate-500'}`}>{e.type}</span>
            <span className="min-w-0 break-words text-slate-300">{e.message}</span>
          </div>
        ))}
        {running && Object.entries(live.streams).filter(([, t]) => t).map(([key, text]) => {
          const [agent, step] = key.split('#')
          return (
            <div key={key} className="mt-2 rounded-lg border border-mint-500/20 bg-mint-500/5 p-2">
              <div className="mb-1 flex items-center gap-1.5 text-[10px] uppercase tracking-wider" style={{ color: agentColor(agent) }}>
                <Cpu size={11} /> live output · {agent}{step && step !== 'undefined' ? ` · step ${Number(step) + 1}` : ''}
              </div>
              <div className="caret whitespace-pre-wrap break-words text-slate-400">{text.slice(-1200)}</div>
            </div>
          )
        })}
      </div>
    </div>
  )
}

/* ---------------------------------------------------------------- output */
export function OutputPanel({ run }: { run: Run | null }) {
  const [tab, setTab] = useState<'final' | number>('final')
  const results = useMemo(() => run?.results ?? [], [run])
  useEffect(() => setTab('final'), [run?.id])
  const current = tab === 'final' ? null : results[tab]
  return (
    <div className="panel flex h-full min-h-0 flex-col">
      <div className="scroll-thin flex items-center gap-1 overflow-x-auto border-b border-white/5 px-3 py-2">
        <TabBtn active={tab === 'final'} onClick={() => setTab('final')}>Final output</TabBtn>
        {results.map((r, i) => (
          <TabBtn key={i} active={tab === i} onClick={() => setTab(i)} color={agentColor(r.agent)}>
            {r.step + 1}. {r.agent}
          </TabBtn>
        ))}
      </div>
      <div className="scroll-thin min-h-0 flex-1 overflow-y-auto p-4">
        {tab === 'final' && (run?.final_output
          ? <div className="animate-fade-in"><Markdown text={run.final_output} /></div>
          : <Empty run={run} />)}
        {current && (
          <div className="animate-fade-in space-y-3">
            <div className="text-xs text-slate-500">{current.instruction}</div>
            {current.summary && <div className="rounded-lg bg-ink-950/50 px-3 py-2 text-xs text-slate-300">{current.summary}</div>}
            <Markdown text={current.content} />
            {current.code && !current.content.includes(current.code) && <Markdown text={'```python\n' + current.code + '\n```'} />}
            {current.tool && (
              <div className="rounded-lg border border-white/5 bg-ink-950/50 p-3 text-xs">
                <span className="font-semibold text-slate-300">Tool {current.tool.name}:</span>{' '}
                <span className="text-slate-400">{current.tool.status}{current.tool.error ? ` — ${current.tool.error}` : ''}</span>
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  )
}

function Empty({ run }: { run: Run | null }) {
  if (!run) return <p className="text-sm text-slate-500">The final deliverable will appear here.</p>
  if (run.status === 'failed') return <p className="flex items-center gap-2 text-sm text-rose-300"><AlertTriangle size={16} />{run.error}</p>
  if (run.status === 'cancelled' || run.status === 'interrupted') return <p className="text-sm text-slate-400">Run {run.status}. Partial step outputs are available in the tabs above.</p>
  return <p className="flex items-center gap-2 text-sm text-slate-400"><Loader2 size={14} className="animate-spin" />Agents are working…</p>
}

function TabBtn({ active, onClick, children, color }: { active: boolean; onClick: () => void; children: React.ReactNode; color?: string }) {
  return (
    <button onClick={onClick} style={active && color ? { color } : undefined}
      className={`shrink-0 rounded-md px-2.5 py-1 text-xs font-medium transition ${active ? 'bg-white/10 text-white' : 'text-slate-400 hover:bg-white/5 hover:text-slate-200'}`}>
      {children}
    </button>
  )
}
