import { AnimatePresence, motion } from 'motion/react'
import { useEffect, useMemo, useState } from 'react'
import { useMotionPrefs } from '../motion'

const SEEN = 'agentflow.intro'
const DURATION_MS = 3200

/** AgentFlow mark: three agents feeding one output, inside a ring. */
export function LogoMark({ size = 36, glow = true }: { size?: number; glow?: boolean }) {
  return (
    <svg width={size} height={size} viewBox="0 0 64 64" aria-hidden="true" style={glow ? { filter: 'drop-shadow(0 0 10px rgba(70,223,168,0.55))' } : undefined}>
      <defs>
        <linearGradient id="af-logo-g" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stopColor="#7cedc4" /><stop offset="0.6" stopColor="#2dd4bf" /><stop offset="1" stopColor="#38bdf8" />
        </linearGradient>
      </defs>
      <circle cx="32" cy="32" r="29" fill="#04100e" stroke="url(#af-logo-g)" strokeWidth="2.5" />
      <path d="M17 20 C 27 20, 29 32, 43 32 M17 32 L43 32 M17 44 C 27 44, 29 32, 43 32" fill="none" stroke="url(#af-logo-g)" strokeWidth="2.6" strokeLinecap="round" />
      <circle cx="17" cy="20" r="3.6" fill="#38bdf8" /><circle cx="17" cy="32" r="3.6" fill="#a78bfa" /><circle cx="17" cy="44" r="3.6" fill="#f472b6" />
      <circle cx="45" cy="32" r="6" fill="url(#af-logo-g)" />
    </svg>
  )
}

/** Deterministic pseudo-random numbers so the particle field is stable between renders. */
function rng(seed: number) {
  return () => { seed = (seed * 16807) % 2147483647; return seed / 2147483647 }
}

/** Cinematic opening: particles converge into an agent network around a round logo that ripples outwards,
 *  then the wordmark resolves letter by letter. Plays once per browser session; skippable. */
export function Intro({ onDone }: { onDone: () => void }) {
  const { mode } = useMotionPrefs()
  const [show, setShow] = useState(() => mode === 'full' && !sessionStorage.getItem(SEEN))

  useEffect(() => {
    sessionStorage.setItem(SEEN, '1')
    if (!show) { onDone(); return }
    const t = setTimeout(() => setShow(false), DURATION_MS)
    const key = (e: KeyboardEvent) => { if (['Escape', 'Enter', ' '].includes(e.key)) setShow(false) }
    window.addEventListener('keydown', key)
    return () => { clearTimeout(t); window.removeEventListener('keydown', key) }
  }, []) // eslint-disable-line react-hooks/exhaustive-deps

  const { particles, nodes } = useMemo(() => {
    const r = rng(7)
    const nodes = Array.from({ length: 8 }, (_, i) => {
      const a = (i / 8) * Math.PI * 2 - Math.PI / 2
      const rad = 150 + (i % 2) * 40
      return { x: Math.cos(a) * rad, y: Math.sin(a) * rad, c: ['#38bdf8', '#a78bfa', '#f472b6', '#60a5fa', '#e879f9', '#46dfa8'][i % 6] }
    })
    const particles = Array.from({ length: 26 }, (_, i) => {
      const n = nodes[i % 8]
      return { fx: (r() - 0.5) * 1400, fy: (r() - 0.5) * 900, tx: n.x * (0.35 + r() * 0.6), ty: n.y * (0.35 + r() * 0.6), d: r() * 0.5, s: 2 + r() * 3 }
    })
    return { particles, nodes }
  }, [])
  const word = 'AgentFlow'

  return (
    <AnimatePresence onExitComplete={onDone}>
      {show && (
        <motion.div key="intro" data-testid="intro" className="fixed inset-0 z-[100] grid cursor-pointer place-items-center overflow-hidden bg-ink-950"
          onClick={() => setShow(false)} exit={{ opacity: 0, scale: 1.06, filter: 'blur(6px)', transition: { duration: 0.55, ease: [0.4, 0, 0.2, 1] } }}>
          {/* moving gradients */}
          <motion.div className="absolute h-[70vmax] w-[70vmax] rounded-full opacity-40 blur-3xl"
            style={{ background: 'radial-gradient(circle, rgba(31,196,143,0.5), transparent 60%)' }}
            initial={{ x: '-30%', y: '-20%', scale: 0.6 }} animate={{ x: '10%', y: '5%', scale: 1 }} transition={{ duration: 3.2, ease: 'easeOut' }} />
          <motion.div className="absolute h-[55vmax] w-[55vmax] rounded-full opacity-30 blur-3xl"
            style={{ background: 'radial-gradient(circle, rgba(56,189,248,0.45), transparent 60%)' }}
            initial={{ x: '35%', y: '30%' }} animate={{ x: '-5%', y: '-10%' }} transition={{ duration: 3.2, ease: 'easeOut' }} />

          <div className="relative h-0 w-0">
            {/* network formation */}
            <svg className="absolute -left-[260px] -top-[260px]" width="520" height="520" viewBox="-260 -260 520 520" aria-hidden="true">
              {nodes.map((n, i) => (
                <motion.line key={`l${i}`} x1="0" y1="0" x2={n.x} y2={n.y} stroke={n.c} strokeWidth="1.2" strokeOpacity="0.55"
                  initial={{ pathLength: 0 }} animate={{ pathLength: 1 }} transition={{ delay: 0.45 + i * 0.06, duration: 0.6, ease: 'easeOut' }} />
              ))}
              {nodes.map((n, i) => (
                <motion.line key={`r${i}`} x1={n.x} y1={n.y} x2={nodes[(i + 1) % 8].x} y2={nodes[(i + 1) % 8].y} stroke="#7cedc4" strokeWidth="0.8" strokeOpacity="0.25"
                  initial={{ pathLength: 0 }} animate={{ pathLength: 1 }} transition={{ delay: 0.9 + i * 0.05, duration: 0.5 }} />
              ))}
              {nodes.map((n, i) => (
                <motion.circle key={`n${i}`} cx={n.x} cy={n.y} r="6" fill={n.c} style={{ filter: `drop-shadow(0 0 8px ${n.c})` }}
                  initial={{ scale: 0, opacity: 0 }} animate={{ scale: 1, opacity: 1 }} transition={{ delay: 0.6 + i * 0.06, type: 'spring', stiffness: 300, damping: 14 }} />
              ))}
            </svg>
            {/* glowing particles converging */}
            {particles.map((p, i) => (
              <motion.span key={i} className="absolute rounded-full bg-mint-300"
                style={{ width: p.s, height: p.s, boxShadow: '0 0 10px #7cedc4' }}
                initial={{ x: p.fx, y: p.fy, opacity: 0 }} animate={{ x: p.tx, y: p.ty, opacity: [0, 1, 0.6] }}
                transition={{ delay: p.d, duration: 1.3, ease: [0.16, 1, 0.3, 1] }} />
            ))}
            {/* ripple rings */}
            {[0, 1, 2].map((i) => (
              <motion.span key={`ring${i}`} className="absolute -left-[60px] -top-[60px] h-[120px] w-[120px] rounded-full border border-mint-300/60"
                initial={{ scale: 0.6, opacity: 0 }} animate={{ scale: 3.2, opacity: [0, 0.7, 0] }}
                transition={{ delay: 0.75 + i * 0.28, duration: 1.6, ease: 'easeOut' }} />
            ))}
            {/* logo reveal */}
            <motion.div className="absolute -left-[56px] -top-[56px]" initial={{ scale: 0.2, opacity: 0, rotate: -90 }}
              animate={{ scale: 1, opacity: 1, rotate: 0 }} transition={{ delay: 0.55, type: 'spring', stiffness: 160, damping: 14 }}>
              <LogoMark size={112} />
            </motion.div>
          </div>

          {/* staggered wordmark */}
          <div className="absolute left-0 right-0 top-[calc(50%+150px)] text-center sm:top-[calc(50%+210px)]">
            <div className="font-display text-4xl font-semibold text-white sm:text-5xl" aria-label="AgentFlow AI">
              {word.split('').map((ch, i) => (
                <motion.span key={i} className="inline-block" initial={{ y: 24, opacity: 0, filter: 'blur(6px)' }}
                  animate={{ y: 0, opacity: 1, filter: 'blur(0px)' }} transition={{ delay: 1.25 + i * 0.045, type: 'spring', stiffness: 260, damping: 20 }}>
                  {ch}
                </motion.span>
              ))}
              <motion.span className="ml-2 inline-block bg-gradient-to-r from-mint-300 to-cyan-300 bg-clip-text text-transparent"
                initial={{ opacity: 0, x: -8 }} animate={{ opacity: 1, x: 0 }} transition={{ delay: 1.75 }}>AI</motion.span>
            </div>
            <motion.p className="mt-3 text-sm tracking-[0.25em] text-mint-200/70 uppercase" initial={{ opacity: 0 }} animate={{ opacity: 1 }} transition={{ delay: 2.0 }}>
              Local agents · orchestrated
            </motion.p>
          </div>

          <button onClick={(e) => { e.stopPropagation(); setShow(false) }}
            className="absolute bottom-6 right-6 rounded-full border border-white/10 bg-white/5 px-4 py-1.5 text-xs text-slate-300 backdrop-blur hover:bg-white/10">
            Skip intro
          </button>
        </motion.div>
      )}
    </AnimatePresence>
  )
}
