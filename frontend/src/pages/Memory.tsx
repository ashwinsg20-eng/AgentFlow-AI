import { Brain, Database, Search, Trash2 } from 'lucide-react'
import { motion } from 'motion/react'
import { useEffect, useState } from 'react'
import { Card, Counter, Page, PageTitle, rise, useConfirm, useToast } from '../components/ui'
import { api, type Health, type Memory as Mem } from '../api'

export function Memory({ health }: { health: Health | null }) {
  const [items, setItems] = useState<Mem[]>([])
  const [backend, setBackend] = useState('')
  const [q, setQ] = useState('')
  const [err, setErr] = useState('')
  const load = () => api.memories(q).then((r) => { setItems(r.items); setBackend(r.backend); setErr('') }).catch((e) => setErr(e.message))
  useEffect(() => {
    const t = setTimeout(load, 350)
    return () => clearTimeout(t)
  }, [q]) // eslint-disable-line react-hooks/exhaustive-deps
  const confirm = useConfirm()
  const toast = useToast()
  const remove = async (id: string) => {
    if (!await confirm({ title: 'Delete this memory?', body: 'It is removed from SQLite and the Qdrant index and will no longer be recalled.', action: 'Delete', danger: true })) return
    try { await api.deleteMemory(id); toast({ tone: 'info', title: 'Memory deleted' }); load() } catch (e) { setErr((e as Error).message) } }
  const m = health?.memory
  return (
    <Page className="space-y-4">
      <PageTitle title="Long-term Memory" subtitle={`Distilled from completed runs (outcome summaries and reviewer lessons). Stored in SQLite, indexed in Qdrant, embedded with ${m?.embed_model ?? 'nomic-embed-text'}.`} right={
        <div className="flex items-center gap-2 rounded-lg border border-white/10 bg-ink-950/60 px-3 py-2">
          <Search size={14} className="text-slate-500" />
          <input value={q} onChange={(e) => setQ(e.target.value)} aria-label="Semantic memory search" placeholder="Semantic search…" className="w-56 bg-transparent text-xs text-slate-200 outline-none" />
        </div>} />
      <motion.div variants={rise} className="flex flex-wrap gap-2 text-[11px]">
        <span className="rounded-full bg-white/5 px-2.5 py-1 text-slate-300"><Database size={11} className="mr-1 inline" /><Counter value={m?.count ?? 0} /> memories</span>
        <span className={`rounded-full px-2.5 py-1 ${m?.qdrant ? 'bg-emerald-500/10 text-emerald-300' : 'bg-amber-500/10 text-amber-300'}`}>
          Qdrant {m?.qdrant ? 'online' : 'offline (SQLite fallback search)'}
        </span>
        {q && <span className="rounded-full bg-white/5 px-2.5 py-1 text-slate-400">search via {backend}</span>}
      </motion.div>
      {err && <p className="text-xs text-rose-300">{err}</p>}
      <motion.div key={q} initial="hidden" animate="show" variants={{ show: { transition: { staggerChildren: 0.03 } } }} className="grid gap-3 lg:grid-cols-2">
        {!items.length && <p className="text-sm text-slate-500">No memories yet. They are created when a run completes with memory enabled.</p>}
        {items.map((it) => (
          <Card key={it.id} className="p-4">
            <div className="flex items-start justify-between gap-2">
              <div className="flex items-center gap-2 text-xs">
                <Brain size={14} className={it.kind === 'lesson' ? 'text-amber-300' : 'text-mint-300'} />
                <span className="font-semibold text-slate-200">{it.kind === 'lesson' ? 'Lesson' : 'Run summary'}</span>
                {it.similarity != null && <span className="rounded bg-mint-500/15 px-1.5 text-[10px] text-mint-200">similarity {it.similarity}</span>}
                {!it.indexed && <span className="rounded bg-amber-500/15 px-1.5 text-[10px] text-amber-200">not indexed</span>}
              </div>
              <button onClick={() => remove(it.id)} aria-label="Delete memory" className="rounded p-1 text-slate-500 hover:bg-rose-500/10 hover:text-rose-300"><Trash2 size={13} /></button>
            </div>
            <div className="mt-2 line-clamp-2 text-xs text-slate-400">Task: {it.task}</div>
            <div className="mt-2 line-clamp-6 whitespace-pre-wrap text-xs text-slate-300">{it.content}</div>
            <div className="mt-2 text-[10px] text-slate-500">{new Date(it.created_at * 1000).toLocaleString()}{it.score != null ? ` · review score ${it.score}` : ''}</div>
          </Card>
        ))}
      </motion.div>
    </Page>
  )
}
