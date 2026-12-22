import { ExternalLink, RefreshCw, Search, Trash2 } from 'lucide-react'
import { motion } from 'motion/react'
import { useEffect, useState } from 'react'
import { api, fmtDuration, TERMINAL, type RunSummary } from '../api'
import { StatusBadge } from '../components/Panels'
import { Page, PageTitle, rise, useConfirm, useToast } from '../components/ui'

export function History({ open, version }: { open: (id: string) => void; version: number }) {
  const [runs, setRuns] = useState<RunSummary[]>([])
  const [q, setQ] = useState('')
  const [err, setErr] = useState('')
  const load = () => api.runs(q).then(setRuns).catch((e) => setErr(e.message))
  useEffect(() => {
    const t = setTimeout(load, 200)
    return () => clearTimeout(t)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [q, version])
  const confirm = useConfirm()
  const toast = useToast()
  const remove = async (id: string) => {
    if (!await confirm({ title: 'Delete this run?', body: 'Its plan, logs and outputs are removed permanently. Memories already learned from it are kept.', action: 'Delete run', danger: true })) return
    try { await api.deleteRun(id); toast({ tone: 'info', title: 'Run deleted' }); load() } catch (e) { setErr((e as Error).message) }
  }
  return (
    <Page className="space-y-4">
      <PageTitle title="Task History" subtitle={`Every run, its plan, logs and outputs are stored in SQLite.${runs.length ? ` Showing ${runs.length}.` : ''}`} right={
        <div className="flex items-center gap-2">
          <div className="flex items-center gap-2 rounded-lg border border-white/10 bg-ink-950/60 px-3 py-2">
            <Search size={14} className="text-slate-500" />
            <input value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search tasks" placeholder="Search tasks…" className="w-48 bg-transparent text-xs text-slate-200 outline-none" />
          </div>
          <button onClick={load} aria-label="Refresh" className="rounded-lg border border-white/10 p-2 text-slate-400 hover:text-white"><RefreshCw size={14} /></button>
        </div>} />
      {err && <p className="text-xs text-rose-300">{err}</p>}
      <motion.div variants={rise} className="panel overflow-hidden">
        <div className="hidden grid-cols-[1fr_120px_90px_70px_130px_70px] gap-3 border-b border-white/5 px-4 py-2 text-[10px] uppercase tracking-wider text-slate-500 md:grid">
          <span>Task</span><span>Status</span><span>Duration</span><span>LLM calls</span><span>Created</span><span />
        </div>
        {!runs.length && <p className="p-6 text-center text-sm text-slate-500">No runs yet.</p>}
        <motion.div initial="hidden" animate="show" variants={{ show: { transition: { staggerChildren: 0.02 } } }}>
        {runs.map((r) => (
          <motion.div variants={rise} key={r.id} className="grid grid-cols-1 gap-1 border-b border-white/5 px-4 py-3 text-xs transition hover:bg-white/[0.02] md:grid-cols-[1fr_120px_90px_70px_130px_70px] md:items-center md:gap-3">
            <button onClick={() => open(r.id)} className="min-w-0 text-left">
              <div className="truncate font-medium text-slate-200">{r.task}</div>
              <div className="truncate text-slate-500">{r.error ?? r.preview ?? '—'}</div>
            </button>
            <span><StatusBadge status={r.status} /></span>
            <span className="text-slate-400">{r.started_at ? fmtDuration((r.finished_at ?? Date.now() / 1000) - r.started_at) : '—'}</span>
            <span className="text-slate-400">{r.llm_calls}</span>
            <span className="text-slate-500">{new Date(r.created_at * 1000).toLocaleString()}</span>
            <span className="flex gap-1">
              <button onClick={() => open(r.id)} title="Open" className="rounded p-1.5 text-slate-400 hover:bg-white/5 hover:text-white"><ExternalLink size={14} /></button>
              {TERMINAL.includes(r.status) && <button onClick={() => remove(r.id)} title="Delete" className="rounded p-1.5 text-slate-500 hover:bg-rose-500/10 hover:text-rose-300"><Trash2 size={14} /></button>}
            </span>
          </motion.div>
        ))}
        </motion.div>
      </motion.div>
    </Page>
  )
}
