import {
  BarChart3, Bot, Brain, ChevronDown, ChevronsLeft, ChevronsRight, Globe, History as HistoryIcon, Calculator, Code2, BookOpen,
  LayoutDashboard, Loader2, Menu, MemoryStick, Search, Settings as SettingsIcon, ShieldCheck, UserRound, Users as UsersIcon, X,
} from 'lucide-react'
import { AnimatePresence, motion } from 'motion/react'
import { useCallback, useEffect, useState } from 'react'
import { agentColor, api, type Agent, type AuthStatus, type Health, type User } from './api'
import { Intro, LogoMark } from './components/Intro'
import { Login } from './components/Login'
import { ConfirmProvider, ToastProvider } from './components/ui'
import { agentIcon } from './flow/AgentNode'
import { MotionProvider } from './motion'
import { Agents } from './pages/Agents'
import { Evaluation } from './pages/Evaluation'
import { History } from './pages/History'
import { Memory } from './pages/Memory'
import { Settings } from './pages/Settings'
import { Users } from './pages/Users'
import { Workspace } from './pages/Workspace'

type View = 'workspace' | 'agents' | 'history' | 'memory' | 'evaluation' | 'settings' | 'users'
const TITLES: Record<View, string> = {
  workspace: 'Workspace', agents: 'Agents', history: 'Task history', memory: 'Memory', evaluation: 'Evaluation', settings: 'Settings', users: 'Users',
}

export default function App() {
  return (
    <MotionProvider>
      <ToastProvider>
        <ConfirmProvider>
          <div className="af-backdrop" />
          <Root />
        </ConfirmProvider>
      </ToastProvider>
    </MotionProvider>
  )
}

function Root() {
  const [auth, setAuth] = useState<AuthStatus | null>(null)
  const [err, setErr] = useState(false)
  const [introDone, setIntroDone] = useState(false)
  const refresh = useCallback(() => {
    api.authStatus().then((a) => { setAuth(a); setErr(false) }).catch(() => setErr(true))
  }, [])
  useEffect(() => {
    refresh()
    const off = () => setAuth((a) => (a ? { ...a, user: null } : a))
    window.addEventListener('agentflow:signed-out', off)
    return () => window.removeEventListener('agentflow:signed-out', off)
  }, [refresh])

  let body
  if (!auth) body = (
    <div className="relative grid h-full place-items-center text-sm text-slate-400">
      {err ? <span>Backend unreachable on port 8788. <button className="text-cyan-300 underline" onClick={refresh}>Retry</button></span> : <Loader2 className="animate-spin" />}
    </div>
  )
  else if (!auth.user) body = <Login setup={auth.setup_required} minLength={auth.min_password_length} onDone={(u) => setAuth({ ...auth, setup_required: false, user: u })} />
  else body = <Shell key={auth.user.id} user={auth.user} onSignedOut={() => setAuth({ ...auth, user: null })} />
  return (
    <>
      {!introDone && <Intro onDone={() => setIntroDone(true)} />}
      {body}
    </>
  )
}

const TOOLS = [
  { id: 'run_python', label: 'Python sandbox', icon: Code2 },
  { id: 'web_search', label: 'Web search', icon: Globe },
  { id: 'wikipedia', label: 'Wikipedia', icon: BookOpen },
  { id: 'calculator', label: 'Calculator', icon: Calculator },
]

function Shell({ user, onSignedOut }: { user: User; onSignedOut: () => void }) {
  const runKey = `agentflow.run.${user.id}`
  const [view, setView] = useState<View>('workspace')
  const [agents, setAgents] = useState<Agent[]>([])
  const [health, setHealth] = useState<Health | null>(null)
  const [healthErr, setHealthErr] = useState(false)
  const [runId, setRunId] = useState<string | null>(() => localStorage.getItem(runKey))
  const [runsVersion, setRunsVersion] = useState(0)
  const [pending, setPending] = useState(0)
  const [navOpen, setNavOpen] = useState(false)
  const [collapsed, setCollapsed] = useState(() => localStorage.getItem('agentflow.sidebar') === 'collapsed')
  const [open, setOpen] = useState({ agents: true, tools: false })
  const [q, setQ] = useState('')
  const [selected, setSelected] = useState<string | null>('supervisor')
  const admin = user.role === 'admin'

  const loadAgents = useCallback(() => { api.agents().then(setAgents).catch(() => {}) }, [])
  useEffect(() => {
    loadAgents()
    const poll = () => {
      api.health().then((h) => { setHealth(h); setHealthErr(false) }).catch(() => setHealthErr(true))
      api.pendingApprovals().then((a) => setPending(a.length)).catch(() => {})
    }
    poll()
    const t = setInterval(() => { if (!document.hidden) poll() }, 5000)
    return () => clearInterval(t)
  }, [loadAgents])
  useEffect(() => { if (runId) localStorage.setItem(runKey, runId); else localStorage.removeItem(runKey) }, [runId, runKey])
  useEffect(() => { localStorage.setItem('agentflow.sidebar', collapsed ? 'collapsed' : 'open') }, [collapsed])

  const nav: { id: View; label: string; icon: typeof Bot; badge?: number }[] = [
    { id: 'workspace', label: 'Workspace', icon: LayoutDashboard, badge: pending },
    { id: 'agents', label: 'Agents', icon: Bot },
    { id: 'history', label: 'History', icon: HistoryIcon },
    { id: 'memory', label: 'Memory', icon: Brain },
    { id: 'evaluation', label: 'Evaluation', icon: BarChart3 },
    { id: 'settings', label: 'Settings', icon: SettingsIcon },
    ...(admin ? [{ id: 'users' as View, label: 'Users', icon: UsersIcon }] : []),
  ]
  const go = (v: View) => { setView(v); setNavOpen(false) }
  const needle = q.trim().toLowerCase()
  const navShown = nav.filter((n) => !needle || n.label.toLowerCase().includes(needle))
  const agentsShown = agents.filter((a) => !needle || a.name.toLowerCase().includes(needle) || a.id.includes(needle))
  const toolsShown = TOOLS.filter((t) => !needle || t.label.toLowerCase().includes(needle))
  const mini = collapsed && !navOpen
  const workers = agents.filter((a) => a.kind === 'worker' && a.enabled).length

  const section = (id: 'agents' | 'tools', title: string, children: React.ReactNode) => (
    <div className="px-3 pt-3">
      {!mini && (
        <button onClick={() => setOpen((o) => ({ ...o, [id]: !o[id] }))} aria-expanded={open[id] || !!needle}
          className="flex w-full items-center justify-between px-2 pb-1 text-[10px] font-semibold uppercase tracking-[0.14em] text-slate-500 hover:text-slate-300">
          {title}<ChevronDown size={12} className={`transition-transform ${open[id] || needle ? '' : '-rotate-90'}`} />
        </button>
      )}
      <AnimatePresence initial={false}>
        {(open[id] || !!needle || mini) && (
          <motion.div initial={{ height: 0, opacity: 0 }} animate={{ height: 'auto', opacity: 1 }} exit={{ height: 0, opacity: 0 }} className="overflow-hidden">
            {children}
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  )

  return (
    <div className="relative flex h-full">
      <AnimatePresence>
        {navOpen && <motion.div className="fixed inset-0 z-30 bg-black/60 backdrop-blur-sm md:hidden" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} onClick={() => setNavOpen(false)} />}
      </AnimatePresence>
      <aside className={`fixed inset-y-0 left-0 z-40 flex flex-col border-r border-white/5 bg-ink-900/85 backdrop-blur-xl transition-[transform,width] duration-300 md:static md:translate-x-0 ${navOpen ? 'translate-x-0' : '-translate-x-full'} ${mini ? 'w-64 md:w-[68px]' : 'w-64'}`}>
        <div className={`flex items-center gap-2.5 py-4 ${mini ? 'justify-center px-2' : 'px-4'}`}>
          <LogoMark size={34} />
          {!mini && (
            <div className="min-w-0">
              <div className="font-display text-[15px] font-semibold tracking-tight text-white">AgentFlow <span className="text-mint-300">AI</span></div>
              <div className="text-[10px] uppercase tracking-[0.2em] text-slate-500">Orchestration</div>
            </div>
          )}
          <button className="ml-auto text-slate-400 md:hidden" aria-label="Close menu" onClick={() => setNavOpen(false)}><X size={18} /></button>
        </div>
        {!mini && (
          <div className="px-3 pb-2">
            <label className="flex items-center gap-2 rounded-xl border border-white/5 bg-ink-950/60 px-2.5 py-1.5 text-xs text-slate-400 focus-within:border-mint-400/40">
              <Search size={13} /><input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search pages, agents, tools" aria-label="Search navigation"
                className="w-full bg-transparent text-slate-200 outline-none placeholder:text-slate-600" />
            </label>
          </div>
        )}
        <div className="scroll-thin min-h-0 flex-1 overflow-y-auto">
          <nav className="space-y-0.5 px-3">
            {navShown.map((n) => (
              <button key={n.id} onClick={() => go(n.id)} title={mini ? n.label : undefined} aria-label={mini ? n.label : undefined} aria-current={view === n.id ? 'page' : undefined}
                className={`relative flex w-full items-center gap-3 rounded-xl px-3 py-2 text-sm transition-colors ${mini ? 'justify-center' : ''} ${view === n.id ? 'text-white' : 'text-slate-400 hover:bg-white/[0.04] hover:text-slate-200'}`}>
                {view === n.id && <motion.span layoutId="nav-active" className="absolute inset-0 rounded-xl bg-gradient-to-r from-mint-400/20 to-teal-400/[0.04] shadow-[inset_2px_0_0_#46dfa8]" transition={{ type: 'spring', stiffness: 420, damping: 34 }} />}
                <n.icon size={16} className="relative shrink-0" />
                {!mini && <span className="relative">{n.label}</span>}
                {!!n.badge && <span className={`rounded-full bg-amber-400 px-1.5 text-[10px] font-bold text-ink-950 ${mini ? 'absolute right-1 top-1' : 'relative ml-auto'}`}>{n.badge}</span>}
              </button>
            ))}
          </nav>
          {section('agents', 'Agents', (
            <div className="space-y-0.5">
              {agentsShown.map((a) => {
                const Icon = agentIcon(a.id)
                return (
                  <button key={a.id} onClick={() => { setSelected(a.id); go('workspace') }} title={a.name}
                    className={`flex w-full items-center gap-2.5 rounded-lg px-2 py-1.5 text-xs transition hover:bg-white/[0.04] ${mini ? 'justify-center' : ''} ${a.enabled ? 'text-slate-300' : 'text-slate-600'}`}>
                    <span className="grid h-6 w-6 shrink-0 place-items-center rounded-md" style={{ background: `${agentColor(a.id)}1a`, color: agentColor(a.id) }}><Icon size={13} /></span>
                    {!mini && <span className="truncate">{a.name}</span>}
                    {!mini && !a.enabled && <span className="ml-auto text-[10px]">off</span>}
                  </button>
                )
              })}
            </div>
          ))}
          {section('tools', 'Tools', (
            <div className="space-y-0.5 pb-2">
              {toolsShown.map((t) => {
                const users = agents.filter((a) => a.tool === t.id && a.enabled).map((a) => a.name)
                const off = t.id === 'run_python' && health && !health.sandbox.available
                return (
                  <div key={t.id} title={`${t.label}${users.length ? ` · used by ${users.join(', ')}` : ' · not assigned'}${t.id === 'calculator' ? '' : ' · needs approval'}`}
                    className={`flex items-center gap-2.5 rounded-lg px-2 py-1.5 text-xs ${mini ? 'justify-center' : ''} ${users.length ? 'text-slate-300' : 'text-slate-600'}`}>
                    <t.icon size={14} className={off ? 'text-amber-300' : 'text-mint-300/80'} />
                    {!mini && <span className="truncate">{t.label}</span>}
                    {!mini && <span className="ml-auto text-[10px] text-slate-500">{off ? 'disabled' : users.length ? users.length : '—'}</span>}
                  </div>
                )
              })}
            </div>
          ))}
        </div>
        {!mini ? (
          <div className="m-3 space-y-1.5 rounded-xl border border-white/5 bg-ink-950/50 p-3 text-[11px]">
            <Row k="Ollama" v={<span className={`flex items-center gap-1.5 ${health?.ollama ? 'text-emerald-300' : 'text-rose-300'}`}>
              <span className={`h-1.5 w-1.5 rounded-full ${health?.ollama ? 'bg-emerald-400' : 'bg-rose-400'}`} />{healthErr ? 'backend down' : health?.ollama ? 'online' : 'offline'}</span>} />
            <Row k={<><MemoryStick size={11} />Free RAM</>} v={<span className={health?.free_ram_mb != null && health.free_ram_mb < health.min_free_ram_mb ? 'text-rose-300' : ''}>{health?.free_ram_mb != null ? `${(health.free_ram_mb / 1024).toFixed(1)} GB` : '—'}</span>} />
            <Row k={<><ShieldCheck size={11} />Code exec</>} v={<span className={health?.sandbox?.available ? 'text-emerald-300' : 'text-amber-300'}>{health?.sandbox?.available ? 'isolated' : 'disabled'}</span>} />
            <Row k={<><Brain size={11} />Memory</>} v={`${health?.memory?.count ?? 0} · ${health?.memory?.qdrant ? 'Qdrant' : 'SQLite'}`} />
            <Row k="Queue" v={`${health?.queue_depth ?? 0} · ${health?.max_concurrent_runs ?? 1} worker`} />
            <div className="flex items-center gap-2 border-t border-white/5 pt-2" data-testid="current-user">
              <span className="grid h-6 w-6 place-items-center rounded-full bg-mint-400/15 text-mint-200"><UserRound size={12} /></span>
              <span className="truncate text-slate-300">{user.username}{admin ? ' · admin' : ''}</span>
            </div>
          </div>
        ) : <div className="pb-2" />}
        <button onClick={() => setCollapsed((c) => !c)} aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
          className="mx-3 mb-3 hidden items-center justify-center gap-2 rounded-lg border border-white/5 py-1.5 text-[11px] text-slate-500 hover:text-slate-200 md:flex">
          {collapsed ? <ChevronsRight size={14} /> : <><ChevronsLeft size={14} /> Collapse</>}
        </button>
      </aside>

      <main className="scroll-thin relative min-w-0 flex-1 overflow-y-auto">
        <header className="sticky top-0 z-20 flex items-center gap-3 border-b border-white/5 bg-ink-950/60 px-4 py-3 backdrop-blur-xl md:px-6">
          <button className="text-slate-400 md:hidden" aria-label="Open menu" onClick={() => setNavOpen(true)}><Menu size={20} /></button>
          <AnimatePresence mode="wait" initial={false}>
            <motion.h1 key={view} initial={{ opacity: 0, y: 6 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -6 }} transition={{ duration: 0.15 }}
              className="font-display text-sm font-semibold text-slate-100">{TITLES[view]}</motion.h1>
          </AnimatePresence>
          <span className="ml-auto hidden text-[11px] text-slate-500 sm:block">Supervisor · {workers} workers · Reviewer</span>
        </header>
        <div className="mx-auto max-w-[1700px] p-3 md:p-5">
          <AnimatePresence mode="wait">
            <motion.div key={view} initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -8 }} transition={{ duration: 0.2, ease: 'easeOut' }}>
              {view === 'workspace' && <Workspace agents={agents} health={health} user={user} runId={runId} setRunId={setRunId}
                onRunsChanged={() => setRunsVersion((v) => v + 1)} selected={selected} setSelected={setSelected} reloadAgents={loadAgents} />}
              {view === 'agents' && <Agents agents={agents} health={health} reload={loadAgents} />}
              {view === 'history' && <History version={runsVersion} open={(id) => { setRunId(id); go('workspace') }} />}
              {view === 'memory' && <Memory health={health} />}
              {view === 'evaluation' && <Evaluation />}
              {view === 'settings' && <Settings user={user} health={health} onSignedOut={onSignedOut} />}
              {view === 'users' && admin && <Users user={user} />}
            </motion.div>
          </AnimatePresence>
        </div>
      </main>
    </div>
  )
}

function Row({ k, v }: { k: React.ReactNode; v: React.ReactNode }) {
  return <div className="flex items-center justify-between gap-2"><span className="flex items-center gap-1 text-slate-500">{k}</span><span className="truncate text-slate-300">{v}</span></div>
}
