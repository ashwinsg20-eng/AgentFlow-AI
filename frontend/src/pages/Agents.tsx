import { Loader2, Plus, Save, Trash2 } from 'lucide-react'
import { motion } from 'motion/react'
import { useState } from 'react'
import { agentColor, api, type Agent, type Health } from '../api'
import { Card, Page, PageTitle, rise, useConfirm, useToast } from '../components/ui'
import { agentIcon } from '../flow/AgentNode'

export function Agents({ agents, health, reload }: { agents: Agent[]; health: Health | null; reload: () => void }) {
  const [creating, setCreating] = useState(false)
  return (
    <Page className="space-y-4">
      <PageTitle title="Agent Management" subtitle="Configure prompts, models and tools. Changes apply to new runs." right={
        <button onClick={() => setCreating((v) => !v)} className="inline-flex items-center gap-1.5 rounded-lg btn-glow px-3 py-2 text-xs font-semibold text-white">
          <Plus size={14} /> Custom agent
        </button>} />
      {creating && <CreateAgent onDone={() => { setCreating(false); reload() }} />}
      <motion.div variants={{ show: { transition: { staggerChildren: 0.05 } } }} className="grid gap-4 lg:grid-cols-2">
        {agents.map((a) => <AgentCard key={a.id} agent={a} models={health?.models ?? []} reload={reload} />)}
      </motion.div>
    </Page>
  )
}

export function AgentCard({ agent, models, reload, compact = false }: { agent: Agent; models: string[]; reload: () => void; compact?: boolean }) {
  const confirm = useConfirm()
  const toast = useToast()
  const Icon = agentIcon(agent.id)
  const [draft, setDraft] = useState(agent)
  const [saving, setSaving] = useState(false)
  const [msg, setMsg] = useState('')
  const dirty = JSON.stringify(draft) !== JSON.stringify(agent)
  const color = agentColor(agent.id)
  const save = async (patch?: Partial<Agent>) => {
    setSaving(true)
    setMsg('')
    try {
      const body = patch ?? {
        name: draft.name, description: draft.description, system_prompt: draft.system_prompt,
        model: draft.model ?? '', temperature: draft.temperature,
        ...(agent.kind === 'worker' ? { tool: draft.tool ?? 'none' } : {}),
      }
      const updated = await api.updateAgent(agent.id, body as Partial<Agent>)
      setDraft(updated)
      setMsg('Saved')
      toast({ tone: 'success', title: `${updated.name} saved` })
      reload()
    } catch (e) {
      setMsg((e as Error).message)
    } finally {
      setSaving(false)
    }
  }
  const remove = async () => {
    if (!await confirm({ title: `Delete ${agent.name}?`, body: 'The agent is removed for new runs. Past runs keep their results.', action: 'Delete', danger: true })) return
    try { await api.deleteAgent(agent.id); toast({ tone: 'info', title: `${agent.name} deleted` }); reload() } catch (e) { setMsg((e as Error).message) }
  }
  return (
    <Card tilt={!compact} className={`p-4 transition-opacity ${agent.enabled ? '' : 'opacity-60'} ${compact ? '!bg-ink-950/40' : ''}`}>
      <div className="flex items-start justify-between gap-3">
        <div className="flex items-center gap-3">
          <div className="grid h-10 w-10 shrink-0 place-items-center rounded-xl" style={{ background: `${color}1f`, color, boxShadow: `inset 0 0 0 1px ${color}40` }}><Icon size={18} /></div>
          <div>
            <input value={draft.name} onChange={(e) => setDraft({ ...draft, name: e.target.value })} className="bg-transparent text-sm font-semibold text-white outline-none" />
            <div className="text-[11px] uppercase tracking-wide text-slate-500">{agent.kind}{agent.builtin ? ' · built-in' : ' · custom'}</div>
          </div>
        </div>
        <div className="flex items-center gap-2">
          {!agent.builtin && <button onClick={remove} className="rounded-md p-1.5 text-slate-500 hover:bg-rose-500/10 hover:text-rose-300"><Trash2 size={14} /></button>}
          {agent.kind !== 'supervisor' && (
            <button onClick={() => save({ enabled: !agent.enabled })} className={`relative h-5 w-9 rounded-full transition ${agent.enabled ? 'bg-mint-500' : 'bg-slate-600'}`} title="Enable / disable">
              <span className={`absolute top-0.5 h-4 w-4 rounded-full bg-white transition-all ${agent.enabled ? 'left-[18px]' : 'left-0.5'}`} />
            </button>
          )}
        </div>
      </div>
      <input value={draft.description} onChange={(e) => setDraft({ ...draft, description: e.target.value })} placeholder="Description (shown to the supervisor)"
        aria-label="Description" className="mt-3 w-full rounded-lg border border-white/5 bg-ink-950/50 px-3 py-2 text-xs text-slate-300 outline-none focus:border-mint-500/50" />
      <textarea value={draft.system_prompt} onChange={(e) => setDraft({ ...draft, system_prompt: e.target.value })} rows={compact ? 7 : 4} aria-label="System prompt"
        className="scroll-thin mt-2 w-full resize-y rounded-lg border border-white/5 bg-ink-950/50 px-3 py-2 font-mono text-[11px] text-slate-300 outline-none focus:border-mint-500/50" />
      <div className={`mt-2 grid gap-2 ${compact ? 'grid-cols-2' : 'grid-cols-1 sm:grid-cols-3'}`}>
        <label className="text-[10px] uppercase tracking-wide text-slate-500">Model
          <select value={draft.model ?? ''} onChange={(e) => setDraft({ ...draft, model: e.target.value || null })} className="mt-1 w-full rounded-md border border-white/5 bg-ink-950/50 px-2 py-1.5 text-xs normal-case text-slate-200 outline-none">
            <option value="">Run default</option>
            {models.map((m) => <option key={m} value={m}>{m}</option>)}
          </select>
        </label>
        <label className="text-[10px] uppercase tracking-wide text-slate-500">Temperature {draft.temperature.toFixed(1)}
          <input type="range" min={0} max={1.5} step={0.1} value={draft.temperature} onChange={(e) => setDraft({ ...draft, temperature: Number(e.target.value) })} className="mt-2.5 w-full accent-mint-500" />
        </label>
        <label className="text-[10px] uppercase tracking-wide text-slate-500">Tool
          <select disabled={agent.kind !== 'worker'} value={draft.tool ?? 'none'} onChange={(e) => setDraft({ ...draft, tool: e.target.value === 'none' ? null : (e.target.value as Agent['tool']) })} className="mt-1 w-full rounded-md border border-white/5 bg-ink-950/50 px-2 py-1.5 text-xs normal-case text-slate-200 outline-none disabled:opacity-40">
            <option value="none">None</option>
            <option value="run_python">Python sandbox</option>
            <option value="web_search">Web search + citations</option>
            <option value="wikipedia">Wikipedia lookup</option>
            <option value="calculator">Calculator (no approval)</option>
          </select>
        </label>
      </div>
      <div className="mt-3 flex items-center justify-end gap-3">
        {msg && <span className={`text-xs ${msg === 'Saved' ? 'text-emerald-300' : 'text-rose-300'}`}>{msg}</span>}
        <button disabled={!dirty || saving} onClick={() => save()} className="inline-flex items-center gap-1.5 rounded-lg bg-white/5 px-3 py-1.5 text-xs font-semibold text-slate-200 hover:bg-white/10 disabled:opacity-40">
          {saving ? <Loader2 size={12} className="animate-spin" /> : <Save size={12} />} Save
        </button>
      </div>
    </Card>
  )
}

function CreateAgent({ onDone }: { onDone: () => void }) {
  const [f, setF] = useState({ name: '', description: '', system_prompt: '', tool: 'none' })
  const [err, setErr] = useState('')
  const submit = async () => {
    try { await api.createAgent(f); onDone() } catch (e) { setErr((e as Error).message) }
  }
  const cls = 'w-full rounded-lg border border-white/5 bg-ink-950/50 px-3 py-2 text-xs text-slate-200 outline-none focus:border-mint-500/50'
  return (
    <motion.div variants={rise} className="panel space-y-2 p-4">
      <div className="text-sm font-semibold text-white">New worker agent</div>
      <input className={cls} placeholder="Name (e.g. Translator)" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} />
      <input className={cls} placeholder="Description — tells the supervisor when to delegate to it" value={f.description} onChange={(e) => setF({ ...f, description: e.target.value })} />
      <textarea className={`${cls} font-mono`} rows={3} placeholder="System prompt" value={f.system_prompt} onChange={(e) => setF({ ...f, system_prompt: e.target.value })} />
      <div className="flex items-center gap-2">
        <select className={`${cls} w-48`} value={f.tool} onChange={(e) => setF({ ...f, tool: e.target.value })}>
          <option value="none">No tool</option><option value="run_python">Python sandbox</option><option value="web_search">Web search + citations</option><option value="wikipedia">Wikipedia lookup</option><option value="calculator">Calculator</option>
        </select>
        <button onClick={submit} className="rounded-lg btn-glow px-3 py-2 text-xs font-semibold">Create</button>
        {err && <span className="text-xs text-rose-300">{err}</span>}
      </div>
    </motion.div>
  )
}
