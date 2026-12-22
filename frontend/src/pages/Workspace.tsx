import { Brain, CheckCircle2, GitBranch, Loader2, Play, Radio, Settings2, Sparkles, Square, Wrench } from 'lucide-react'
import { AnimatePresence, motion } from 'motion/react'
import { useEffect, useMemo, useRef, useState } from 'react'
import { agentColor, api, TERMINAL, type Agent, type ApprovalAction, type Health, type User } from '../api'
import { ApprovalCard, LogPanel, OutputPanel, ProgressPanel, StatusBadge } from '../components/Panels'
import { useToast } from '../components/ui'
import { agentIcon, STATUS_STYLE } from '../flow/AgentNode'
import { FlowCanvas } from '../flow/FlowCanvas'
import { deriveStatuses } from '../status'
import { useRunStream } from '../useRunStream'
import { AgentCard } from './Agents'

const EXAMPLES = [
  'Write a Python function that returns the first N Fibonacci numbers and verify it for N=10.',
  'Compare SQLite and PostgreSQL for a small internal tool and recommend one.',
  'Explain how photosynthesis works for a 12-year-old, in under 200 words.',
]
type Tab = 'agent' | 'run' | 'output'

export function Workspace({ agents, health, user, runId, setRunId, onRunsChanged, selected, setSelected, reloadAgents }: {
  agents: Agent[]; health: Health | null; user: User; runId: string | null
  setRunId: (id: string | null) => void; onRunsChanged: () => void
  selected: string | null; setSelected: (id: string | null) => void; reloadAgents: () => void
}) {
  const [task, setTask] = useState('')
  const [model, setModel] = useState<string>('preset:fast')
  const [tools, setTools] = useState(true)
  const [useMemory, setUseMemory] = useState(true)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  const [tab, setTab] = useState<Tab>(runId ? 'run' : 'agent')
  const [celebrate, setCelebrate] = useState(false)
  const { run, events, live, connected } = useRunStream(runId)
  const statuses = useMemo(() => deriveStatuses(run, events), [run, events])
  const active = !!run && !TERMINAL.includes(run.status)
  const toast = useToast()

  const pending: ApprovalAction | null = useMemo(() => {
    if (run?.status !== 'awaiting_approval') return null
    for (let i = events.length - 1; i >= 0; i--) {
      if (events[i].type === 'approval_decision') return null
      if (events[i].type === 'approval_required') return events[i].data as unknown as ApprovalAction
    }
    return null
  }, [run?.status, events])

  // react to real status transitions of the run (never on replay of an already finished run)
  const prevStatus = useRef<{ id: string; status: string } | null>(null)
  useEffect(() => {
    if (!run) return
    const prev = prevStatus.current
    prevStatus.current = { id: run.id, status: run.status }
    if (!prev || prev.id !== run.id || prev.status === run.status || TERMINAL.includes(prev.status as never)) return
    if (run.status === 'completed') {
      toast({ tone: 'success', title: 'Run completed', body: run.review ? `Reviewer ${run.review.approved ? 'approved' : 'did not approve'} the result` : undefined })
      setTab('output'); setCelebrate(true); setTimeout(() => setCelebrate(false), 1800)
    } else if (run.status === 'failed') { toast({ tone: 'error', title: 'Run failed', body: run.error ?? undefined }); setTab('output') }
    else if (run.status === 'cancelled') toast({ tone: 'info', title: 'Run cancelled' })
    else if (run.status === 'awaiting_approval') toast({ tone: 'warning', title: 'Approval needed', body: 'An agent is waiting for your decision.' })
  }, [run, toast])

  const submit = async () => {
    if (!task.trim()) return
    setBusy(true); setErr('')
    try {
      const preset = model.startsWith('preset:') ? model.slice(7) : null
      const r = await api.createRun(task, preset || !model ? null : model, tools, useMemory, preset)
      setRunId(r.id); setTab('run'); onRunsChanged()
    } catch (e) {
      setErr((e as Error).message)
    } finally { setBusy(false) }
  }
  const cancel = async () => {
    if (!run) return
    try { await api.cancelRun(run.id) } catch (e) { setErr((e as Error).message) }
  }
  const select = (id: string) => { setSelected(id); setTab('agent') }

  const field = 'rounded-xl border border-white/10 bg-ink-950/60 px-3 py-2 text-xs text-slate-200 outline-none transition focus:border-mint-400/50'
  return (
    <div className="flex flex-col gap-3 xl:h-[calc(100vh-5.5rem)]">
      {/* command bar */}
      <div className="panel spot min-w-0 p-3">
        <div className="flex flex-col gap-2.5 lg:flex-row lg:items-start">
          <div className="min-w-0 flex-1">
            <textarea value={task} onChange={(e) => setTask(e.target.value)} rows={2} maxLength={4000}
              onKeyDown={(e) => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) submit() }}
              placeholder="Describe a task for the agent team… (Ctrl+Enter to run)"
              className="w-full resize-none rounded-xl border border-white/10 bg-ink-950/60 px-3.5 py-2.5 text-sm text-slate-100 placeholder-slate-500 outline-none transition focus:border-mint-400/60 focus:ring-2 focus:ring-mint-400/15" />
            <div className="mt-1.5 flex gap-1.5 overflow-x-auto scroll-thin">
              {EXAMPLES.map((ex) => (
                <button key={ex} onClick={() => setTask(ex)} className="max-w-[300px] shrink-0 truncate rounded-full border border-white/5 bg-white/[0.03] px-2.5 py-1 text-[11px] text-slate-400 transition hover:border-mint-400/30 hover:text-slate-200">{ex}</button>
              ))}
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-2 lg:w-[430px] lg:justify-end">
            <select value={model} onChange={(e) => setModel(e.target.value)} className={`${field} w-full sm:w-auto sm:min-w-[210px] sm:flex-1 lg:w-[200px] lg:flex-none`} aria-label="Model preset">
              {health?.presets?.map((p) => (
                <option key={p.id} value={`preset:${p.id}`} disabled={!p.available}>{p.label} · {p.model}{p.available ? '' : ' (not installed)'}</option>
              ))}
              <optgroup label="Specific model">
                <option value="">Default: {health?.default_model ?? 'default'}</option>
                {health?.models.map((m) => <option key={m} value={m}>{m}</option>)}
              </optgroup>
            </select>
            {active ? (
              <motion.button whileTap={{ scale: 0.96 }} onClick={cancel} className="inline-flex items-center gap-2 rounded-xl bg-rose-500/90 px-4 py-2 text-sm font-semibold text-white hover:bg-rose-500">
                <Square size={14} /> Cancel run
              </motion.button>
            ) : (
              <button onClick={submit} disabled={busy || !task.trim() || !health?.ollama} aria-busy={busy}
                title={!health?.ollama ? 'Ollama is offline' : !task.trim() ? 'Describe a task first' : undefined}
                className="btn-run w-full sm:w-auto">
                {busy
                  ? <><Loader2 size={16} strokeWidth={2.6} className="animate-spin" /> Starting run…</>
                  : <><Play size={16} fill="currentColor" strokeWidth={0} /> Run agents</>}
              </button>
            )}
            <label className={`${field} flex items-center gap-2 text-slate-300`}>
              <input type="checkbox" checked={tools} onChange={(e) => setTools(e.target.checked)} className="accent-mint-500" />
              <Wrench size={12} /> Allow tool requests
            </label>
            <label className={`${field} flex items-center gap-2 text-slate-300`} title="Recall and store long-term memories">
              <input type="checkbox" checked={useMemory} onChange={(e) => setUseMemory(e.target.checked)} className="accent-mint-500" />
              <Brain size={12} /> Use long-term memory
            </label>
          </div>
        </div>
        {err && <p className="mt-2 text-xs text-rose-300" role="alert">{err}</p>}
      </div>

      <div className="grid min-h-0 flex-1 grid-cols-[minmax(0,1fr)] gap-3 xl:grid-cols-[minmax(0,1fr)_400px]">
        {/* canvas */}
        <div className="panel relative flex h-[440px] min-h-0 flex-col overflow-hidden sm:h-[520px] xl:h-auto">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 border-b border-white/5 px-4 py-2.5">
            <div className="flex items-center gap-2 text-sm font-semibold text-slate-200"><GitBranch size={15} className="text-mint-400" /> Workflow</div>
            {run && <StatusBadge status={run.status} />}
            {run && <span className="min-w-0 flex-1 truncate text-[11px] text-slate-500" title={run.task}>Run {run.id} · {run.task}</span>}
            <span className="ml-auto flex items-center gap-1.5 text-[10px] text-slate-500" title="Animation follows live backend events">
              <Radio size={11} className={connected ? 'text-emerald-400' : 'text-slate-600'} />
              {connected ? 'live' : run ? 'stream closed' : 'no run'} · up to {health?.parallel?.max_parallel_steps ?? 1} parallel
            </span>
          </div>
          <div className="min-h-0 flex-1">
            <FlowCanvas agents={agents} run={run} statuses={statuses} selected={selected} onSelect={select} />
          </div>
          <Legend />
          <AnimatePresence>
            {celebrate && (
              <motion.div className="pointer-events-none absolute inset-0 grid place-items-center" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }}>
                <motion.div initial={{ scale: 0.4 }} animate={{ scale: 1 }} transition={{ type: 'spring', stiffness: 220, damping: 12 }}
                  className="flex items-center gap-2 rounded-full border border-emerald-400/40 bg-ink-900/90 px-4 py-2 text-sm font-semibold text-emerald-200 shadow-[0_0_60px_-10px_rgba(52,211,153,0.7)]">
                  <CheckCircle2 size={16} /> Workflow completed
                </motion.div>
              </motion.div>
            )}
          </AnimatePresence>
        </div>

        {/* inspector */}
        <section className="flex min-h-0 flex-col gap-3" aria-label="Inspector">
          {pending && <ApprovalCard key={pending.approval_id} action={pending} onDone={() => {}} />}
          <div className="panel flex min-h-[520px] flex-1 flex-col overflow-hidden xl:min-h-0">
            <div role="tablist" className="flex gap-1 border-b border-white/5 p-1.5">
              {([['agent', 'Agent', Settings2], ['run', 'Run', Radio], ['output', 'Output', Sparkles]] as const).map(([id, label, Icon]) => (
                <button key={id} role="tab" aria-selected={tab === id} onClick={() => setTab(id)}
                  className={`relative flex flex-1 items-center justify-center gap-1.5 rounded-lg px-2 py-1.5 text-xs font-medium transition ${tab === id ? 'text-white' : 'text-slate-400 hover:text-slate-200'}`}>
                  {tab === id && <motion.span layoutId="insp-tab" className="absolute inset-0 rounded-lg bg-white/[0.07] ring-1 ring-mint-400/25" transition={{ type: 'spring', stiffness: 400, damping: 32 }} />}
                  <Icon size={13} className="relative" /><span className="relative">{label}</span>
                </button>
              ))}
            </div>
            <div className="min-h-0 flex-1 overflow-hidden">
              <AnimatePresence mode="wait" initial={false}>
                <motion.div key={tab} className="h-full" initial={{ opacity: 0, x: 10 }} animate={{ opacity: 1, x: 0 }} exit={{ opacity: 0, x: -10 }} transition={{ duration: 0.18 }}>
                  {tab === 'agent' && <AgentInspector agents={agents} health={health} user={user} run={run} statuses={statuses} selected={selected} setSelected={setSelected} reload={reloadAgents} />}
                  {tab === 'run' && (
                    <div className="flex h-full flex-col gap-0">
                      <div className="shrink-0 [&>.panel]:rounded-none [&>.panel]:border-0 [&>.panel]:bg-transparent [&>.panel]:shadow-none"><ProgressPanel run={run} /></div>
                      <div className="min-h-[280px] flex-1 [&>.panel]:rounded-none [&>.panel]:border-0 [&>.panel]:bg-transparent [&>.panel]:shadow-none"><LogPanel events={events} live={live} running={active} /></div>
                    </div>
                  )}
                  {tab === 'output' && <div className="h-full [&>.panel]:rounded-none [&>.panel]:border-0 [&>.panel]:bg-transparent"><OutputPanel run={run} /></div>}
                </motion.div>
              </AnimatePresence>
            </div>
          </div>
        </section>
      </div>
    </div>
  )
}

function Legend() {
  const items: [string, string][] = [['idle', '#2a4a44'], ['running', '#5ff2cf'], ['approval', '#fbbf24'], ['done', '#34d399'], ['failed', '#fb7185']]
  return (
    <div className="pointer-events-none absolute left-3 top-12 hidden flex-col gap-1 rounded-lg border border-white/5 bg-ink-900/70 px-2 py-1.5 text-[10px] text-slate-400 backdrop-blur sm:flex">
      {items.map(([k, c]) => <span key={k} className="flex items-center gap-1.5"><span className="h-0.5 w-4 rounded" style={{ background: c }} />{k}</span>)}
      <span className="flex items-center gap-1.5"><span className="h-0 w-4 border-t border-dashed border-violet-300" />revision loop</span>
    </div>
  )
}

function AgentInspector({ agents, health, user, run, statuses, selected, setSelected, reload }: {
  agents: Agent[]; health: Health | null; user: User; run: ReturnType<typeof useRunStream>['run']
  statuses: ReturnType<typeof deriveStatuses>; selected: string | null; setSelected: (id: string | null) => void; reload: () => void
}) {
  const agent = agents.find((a) => a.id === selected) ?? null
  const steps = (run?.plan ?? []).filter((p) => p.agent === selected)
  const results = (run?.results ?? []).filter((r) => r.agent === selected)
  const st = selected ? statuses[selected] ?? 'idle' : 'idle'
  return (
    <div className="scroll-thin h-full space-y-3 overflow-y-auto p-3">
      <div className="flex gap-1.5 overflow-x-auto pb-1 scroll-thin">
        {agents.map((a) => {
          const Icon = agentIcon(a.id)
          return (
            <button key={a.id} onClick={() => setSelected(a.id)} title={a.name}
              className={`grid h-8 w-8 shrink-0 place-items-center rounded-lg border transition ${selected === a.id ? 'border-white/30 bg-white/10' : 'border-white/5 hover:bg-white/5'}`}
              style={{ color: agentColor(a.id) }}><Icon size={15} /></button>
          )
        })}
      </div>
      {!agent ? (
        <p className="rounded-xl border border-dashed border-white/10 p-4 text-center text-xs text-slate-500">
          {selected === 'task' || selected === 'output' ? 'This node is the run itself. See the Run and Output tabs.' : 'Select a node on the canvas to inspect an agent.'}
        </p>
      ) : (
        <>
          <div className="flex items-center gap-2">
            <span className={`rounded-full px-2 py-0.5 text-[10px] font-medium ${STATUS_STYLE[st].cls}`}>{STATUS_STYLE[st].label}</span>
            <span className="text-[11px] text-slate-500">{run ? `in run ${run.id}` : 'no run selected'}</span>
          </div>
          {steps.length > 0 && (
            <div className="space-y-1.5">
              {steps.map((p) => {
                const res = results.find((r) => r.step === p.index)
                return (
                  <div key={p.index} className="rounded-xl border border-white/5 bg-ink-950/50 p-2.5 text-[11px]">
                    <div className="flex items-center justify-between gap-2 text-slate-300">
                      <span className="font-semibold">Step {p.index + 1}{p.revision ? ' · revision' : ''}</span>
                      <span className="text-slate-500">{p.status.replace('_', ' ')}{p.depends_on?.length ? ` · after ${p.depends_on.map((d) => d + 1).join(',')}` : ''}</span>
                    </div>
                    <p className="mt-1 line-clamp-3 text-slate-400">{p.instruction}</p>
                    {res?.tool && <p className="mt-1 text-slate-500">Tool {res.tool.name}: {res.tool.status}</p>}
                    {res?.summary && <p className="mt-1 line-clamp-2 text-slate-300">{res.summary}</p>}
                  </div>
                )
              })}
            </div>
          )}
          {user.role !== 'admin' && <p className="text-[11px] text-slate-500">Only the administrator can change agent settings.</p>}
          <AgentCard key={agent.id + agent.model + agent.temperature + agent.enabled} agent={agent} models={health?.models ?? []} reload={reload} compact />
        </>
      )}
    </div>
  )
}
