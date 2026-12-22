import { CheckCircle2, Cpu, Loader2, LogIn, Network, ShieldCheck, Quote } from 'lucide-react'
import { AnimatePresence, motion } from 'motion/react'
import { useState } from 'react'
import { api, type User } from '../api'
import { useMotionPrefs } from '../motion'
import { LogoMark } from './Intro'

const FEATURES = [
  { icon: Cpu, text: 'Runs on your local Ollama models' },
  { icon: ShieldCheck, text: 'Every web search and code run needs your approval' },
  { icon: Quote, text: 'Answers cite and verify their sources' },
  { icon: Network, text: 'Live LangGraph workflow you can watch' },
]

/** Decorative agent network: nodes pulse and data dashes flow towards the output. */
function NetworkArt() {
  const { live } = useMotionPrefs()
  const nodes = [
    { x: 40, y: 110, c: '#46dfa8' }, { x: 150, y: 40, c: '#38bdf8' }, { x: 150, y: 110, c: '#a78bfa' },
    { x: 150, y: 180, c: '#f472b6' }, { x: 260, y: 110, c: '#e879f9' }, { x: 340, y: 110, c: '#7cedc4' },
  ]
  const links = [[0, 1], [0, 2], [0, 3], [1, 4], [2, 4], [3, 4], [4, 5]]
  return (
    <svg viewBox="0 0 380 220" className="w-full max-w-md" aria-hidden="true">
      {links.map(([a, b], i) => {
        const A = nodes[a], B = nodes[b]
        const d = `M${A.x},${A.y} C${(A.x + B.x) / 2},${A.y} ${(A.x + B.x) / 2},${B.y} ${B.x},${B.y}`
        return (
          <g key={i}>
            <motion.path d={d} fill="none" stroke="#1d4a41" strokeWidth="2" initial={{ pathLength: 0 }} animate={{ pathLength: 1 }} transition={{ delay: 0.2 + i * 0.08, duration: 0.7 }} />
            <path d={d} fill="none" stroke={B.c} strokeWidth="2" strokeDasharray="6 10" className="af-edge-dash" opacity="0.8" />
            {live && <circle r="2.6" fill={B.c}><animateMotion dur={`${1.6 + (i % 3) * 0.3}s`} repeatCount="indefinite" path={d} /></circle>}
          </g>
        )
      })}
      {nodes.map((n, i) => (
        <motion.g key={i} initial={{ scale: 0, opacity: 0 }} animate={{ scale: 1, opacity: 1 }} transition={{ delay: 0.15 + i * 0.07, type: 'spring', stiffness: 260, damping: 16 }} style={{ transformOrigin: `${n.x}px ${n.y}px` }}>
          <circle cx={n.x} cy={n.y} r="15" fill="#061714" stroke={n.c} strokeWidth="2" />
          <circle cx={n.x} cy={n.y} r="5" fill={n.c} />
        </motion.g>
      ))}
    </svg>
  )
}

export function Login({ setup, minLength, onDone }: { setup: boolean; minLength: number; onDone: (u: User) => void }) {
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [confirm, setConfirm] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  const [welcome, setWelcome] = useState<User | null>(null)
  const { mode } = useMotionPrefs()

  const submit = async (e: React.FormEvent) => {
    e.preventDefault()
    setErr('')
    if (setup && password !== confirm) { setErr('Passwords do not match'); return }
    setBusy(true)
    try {
      const r = setup ? await api.setup(username, password) : await api.login(username, password)
      setPassword(''); setConfirm('')
      setWelcome(r.user)  // short animated welcome, then the workspace
      setTimeout(() => onDone(r.user), mode === 'off' ? 0 : 900)
    } catch (e) {
      setErr((e as Error).message)
    } finally {
      setBusy(false)
    }
  }
  const input = 'w-full rounded-xl border border-white/10 bg-ink-950/70 px-3.5 py-2.5 text-sm text-slate-100 outline-none transition focus:border-mint-400/60 focus:ring-2 focus:ring-mint-400/15'

  return (
    <div className="relative grid min-h-full overflow-hidden lg:grid-cols-[1.1fr_1fr]">
      <div className="af-backdrop" />
      {/* welcome hero */}
      <section className="relative hidden flex-col justify-center gap-8 px-12 py-10 lg:flex">
        <motion.div initial="hidden" animate="show" variants={{ show: { transition: { staggerChildren: 0.08 } } }} className="space-y-5">
          <motion.div variants={{ hidden: { opacity: 0, y: 10 }, show: { opacity: 1, y: 0 } }} className="flex items-center gap-3">
            <LogoMark size={44} />
            <span className="font-display text-xl font-semibold text-white">AgentFlow <span className="text-mint-300">AI</span></span>
          </motion.div>
          <motion.h1 variants={{ hidden: { opacity: 0, y: 16 }, show: { opacity: 1, y: 0 } }} className="font-display max-w-lg text-5xl font-semibold leading-[1.05] text-white">
            Orchestrate local AI agents, <span className="bg-gradient-to-r from-mint-300 via-teal-300 to-cyan-300 bg-clip-text text-transparent">visibly.</span>
          </motion.h1>
          <motion.p variants={{ hidden: { opacity: 0 }, show: { opacity: 1 } }} className="max-w-md text-slate-400">
            A supervisor plans, specialists work in parallel, a reviewer checks the evidence, and you approve anything that leaves the machine.
          </motion.p>
          <motion.ul variants={{ show: { transition: { staggerChildren: 0.06, delayChildren: 0.3 } } }} className="grid max-w-lg grid-cols-2 gap-2">
            {FEATURES.map((f) => (
              <motion.li key={f.text} variants={{ hidden: { opacity: 0, x: -8 }, show: { opacity: 1, x: 0 } }}
                className="flex items-start gap-2 rounded-xl border border-white/5 bg-white/[0.02] p-2.5 text-xs text-slate-300">
                <f.icon size={14} className="mt-0.5 shrink-0 text-mint-300" /> {f.text}
              </motion.li>
            ))}
          </motion.ul>
        </motion.div>
        <NetworkArt />
      </section>

      {/* form */}
      <section className="relative grid place-items-center p-4 sm:p-8">
        <AnimatePresence mode="wait">
          {welcome ? (
            <motion.div key="welcome" initial={{ opacity: 0, scale: 0.9 }} animate={{ opacity: 1, scale: 1 }} className="text-center" role="status">
              <motion.div initial={{ scale: 0 }} animate={{ scale: 1 }} transition={{ type: 'spring', stiffness: 260, damping: 14 }} className="mx-auto mb-4 grid h-16 w-16 place-items-center rounded-full bg-mint-400/15 text-mint-300 ring-1 ring-mint-400/40">
                <CheckCircle2 size={30} />
              </motion.div>
              <div className="font-display text-2xl font-semibold text-white">Welcome{setup ? '' : ' back'}, {welcome.username}</div>
              <div className="mt-1 text-sm text-slate-400">Opening your workspace…</div>
            </motion.div>
          ) : (
            <motion.form key="form" onSubmit={submit} initial={{ opacity: 0, y: 16 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -10 }}
              className="panel spot w-full max-w-sm p-6 sm:p-7">
              <div className="mb-6 flex items-center gap-3 lg:hidden">
                <LogoMark size={38} />
                <span className="font-display text-lg font-semibold text-white">AgentFlow <span className="text-mint-300">AI</span></span>
              </div>
              <h2 className="font-display text-xl font-semibold text-white">{setup ? 'Create the administrator' : 'Welcome back'}</h2>
              <p className="mt-1 text-xs text-slate-400">{setup ? 'First-run setup: create the administrator' : 'Sign in to continue'}</p>
              {setup && (
                <p className="mt-4 rounded-xl border border-mint-500/20 bg-mint-500/5 p-2.5 text-[11px] text-slate-300">
                  <ShieldCheck size={12} className="mr-1 inline text-mint-300" />
                  This account becomes the administrator and keeps all existing runs, memories and benchmarks. Other users are created by the administrator and only see their own data.
                </p>
              )}
              <label htmlFor="af-user" className="mb-1.5 mt-5 block text-[11px] font-medium uppercase tracking-wide text-slate-500">Username</label>
              <input id="af-user" name="username" className={input} value={username} onChange={(e) => setUsername(e.target.value)} autoComplete="username" autoFocus required minLength={3} maxLength={32} />
              <label htmlFor="af-pass" className="mb-1.5 mt-3.5 block text-[11px] font-medium uppercase tracking-wide text-slate-500">Password</label>
              <input id="af-pass" name="password" className={input} type="password" value={password} onChange={(e) => setPassword(e.target.value)}
                autoComplete={setup ? 'new-password' : 'current-password'} required minLength={setup ? minLength : 1} maxLength={256} />
              {setup && (
                <>
                  <label htmlFor="af-pass2" className="mb-1.5 mt-3.5 block text-[11px] font-medium uppercase tracking-wide text-slate-500">Confirm password</label>
                  <input id="af-pass2" className={input} type="password" value={confirm} onChange={(e) => setConfirm(e.target.value)} autoComplete="new-password" required minLength={minLength} />
                  <p className="mt-1 text-[10px] text-slate-500">At least {minLength} characters.</p>
                </>
              )}
              <AnimatePresence>
                {err && <motion.p role="alert" initial={{ opacity: 0, x: -6 }} animate={{ opacity: 1, x: [6, -4, 2, 0] }} exit={{ opacity: 0 }} className="mt-3 text-xs text-rose-300">{err}</motion.p>}
              </AnimatePresence>
              <button disabled={busy} className="btn-glow mt-6 inline-flex w-full items-center justify-center gap-2 rounded-xl px-4 py-2.5 text-sm font-semibold disabled:opacity-50">
                {busy ? <Loader2 size={14} className="animate-spin" /> : <LogIn size={14} />} {setup ? 'Create administrator' : 'Sign in'}
              </button>
            </motion.form>
          )}
        </AnimatePresence>
      </section>
    </div>
  )
}
