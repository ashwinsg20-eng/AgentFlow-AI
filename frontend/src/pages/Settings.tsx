import { Gauge, KeyRound, LogOut, Sparkles } from 'lucide-react'
import { motion } from 'motion/react'
import { useState } from 'react'
import { api, type Health, type User } from '../api'
import { PanelHeader } from '../components/Panels'
import { Card, Page, PageTitle, useConfirm, useToast } from '../components/ui'
import { useMotionPrefs, type MotionMode } from '../motion'

export const fieldCls = 'rounded-xl border border-white/10 bg-ink-950/60 px-3 py-2 text-xs text-slate-100 outline-none transition focus:border-mint-400/60'

const MODES: { id: MotionMode; label: string; text: string }[] = [
  { id: 'full', label: 'Full', text: 'Intro, flowing edges, particles, tilt and spring transitions.' },
  { id: 'reduced', label: 'Reduced', text: 'Short fades only. No particles, loops or intro.' },
  { id: 'off', label: 'Off', text: 'No animation at all. Status colours still update live.' },
]

export function Settings({ user, health, onSignedOut }: { user: User; health: Health | null; onSignedOut: () => void }) {
  const { mode, setMode } = useMotionPrefs()
  const [cur, setCur] = useState('')
  const [next, setNext] = useState('')
  const [msg, setMsg] = useState('')
  const toast = useToast()
  const confirm = useConfirm()

  const change = async (e: React.FormEvent) => {
    e.preventDefault()
    try {
      await api.changePassword(cur, next)
      setMsg('Password changed; other sessions were signed out.'); setCur(''); setNext('')
      toast({ tone: 'success', title: 'Password changed' })
    } catch (e) { setMsg((e as Error).message) }
  }
  const everywhere = async () => {
    if (!await confirm({ title: 'Sign out everywhere?', body: 'Every session of this account, on every device, is ended.', action: 'Sign out everywhere', danger: true })) return
    api.logoutAll().finally(onSignedOut)
  }

  return (
    <Page className="space-y-4">
      <PageTitle title="Settings" subtitle={`Signed in as ${user.username} (${user.role}).`} />
      <div className="grid gap-4 lg:grid-cols-2">
        <Card className="lg:row-span-2">
          <PanelHeader icon={Sparkles} title="Animation" right={<span className="text-[11px] text-slate-500">stored in this browser</span>} />
          <div className="space-y-2 p-4" role="radiogroup" aria-label="Animation level">
            {MODES.map((m) => (
              <button key={m.id} role="radio" aria-checked={mode === m.id} onClick={() => setMode(m.id)}
                className={`relative flex w-full items-start gap-3 rounded-xl border p-3 text-left transition ${mode === m.id ? 'border-mint-400/50 bg-mint-400/[0.06]' : 'border-white/5 hover:border-white/15'}`}>
                <span className={`mt-0.5 grid h-4 w-4 shrink-0 place-items-center rounded-full border ${mode === m.id ? 'border-mint-300' : 'border-slate-600'}`}>
                  {mode === m.id && <motion.span layoutId="motion-dot" className="h-2 w-2 rounded-full bg-mint-300" />}
                </span>
                <span>
                  <span className="block text-sm font-semibold text-slate-100">{m.label}</span>
                  <span className="block text-xs text-slate-400">{m.text}</span>
                </span>
              </button>
            ))}
            <p className="pt-2 text-[11px] text-slate-500">
              The default follows your system's reduce-motion setting. Looping animations pause automatically while this tab is hidden,
              and workflow edges only move while the backend reports a step as running.
            </p>
            <button onClick={() => { sessionStorage.removeItem('agentflow.intro'); toast({ tone: 'info', title: 'The intro plays again on next load' }) }}
              className="text-[11px] text-mint-300 hover:underline">Replay intro on next load</button>
          </div>
        </Card>

        <Card>
          <PanelHeader icon={KeyRound} title={`Account · ${user.username} (${user.role})`} />
          <form onSubmit={change} className="flex flex-col gap-2 p-4">
            <input className={fieldCls} type="password" placeholder="Current password" aria-label="Current password" value={cur} onChange={(e) => setCur(e.target.value)} autoComplete="current-password" required />
            <input className={fieldCls} type="password" placeholder="New password" aria-label="New password" value={next} onChange={(e) => setNext(e.target.value)} autoComplete="new-password" required />
            <button className="btn-glow self-start rounded-lg px-3 py-1.5 text-xs font-semibold">Change password</button>
            {msg && <p className="text-xs text-slate-300">{msg}</p>}
            <div className="mt-3 flex flex-wrap gap-2 border-t border-white/5 pt-3">
              <button type="button" onClick={() => api.logout().finally(onSignedOut)} className="inline-flex items-center gap-1.5 rounded-lg bg-white/5 px-3 py-1.5 text-xs text-slate-200 hover:bg-white/10"><LogOut size={12} />Sign out</button>
              <button type="button" onClick={everywhere} className="inline-flex items-center gap-1.5 rounded-lg bg-white/5 px-3 py-1.5 text-xs text-slate-200 hover:bg-white/10"><LogOut size={12} />Sign out everywhere</button>
            </div>
          </form>
        </Card>

        <Card>
          <PanelHeader icon={Gauge} title="System" />
          <dl className="grid grid-cols-2 gap-x-4 gap-y-2 p-4 text-xs">
            {[
              ['Ollama', health ? (health.ollama ? 'online' : 'offline') : '—'],
              ['Default model', health?.default_model ?? '—'],
              ['Presets', health?.presets?.map((p) => `${p.label}: ${p.model}${p.available ? '' : ' (missing)'}`).join(' · ') ?? '—'],
              ['Code sandbox', health ? (health.sandbox.available ? `isolated (${health.sandbox.mechanism})` : 'disabled') : '—'],
              ['Memory', health ? `${health.memory.count} · ${health.memory.qdrant ? 'Qdrant' : 'SQLite'}` : '—'],
              ['Parallel steps', health ? String(health.parallel.max_parallel_steps) : '—'],
            ].map(([k, v]) => (
              <div key={k} className="min-w-0"><dt className="text-slate-500">{k}</dt><dd className="break-words text-slate-200">{v}</dd></div>
            ))}
          </dl>
        </Card>
      </div>
    </Page>
  )
}
