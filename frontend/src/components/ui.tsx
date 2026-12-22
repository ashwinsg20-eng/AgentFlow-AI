import { AlertTriangle, CheckCircle2, Info, X, XCircle } from 'lucide-react'
import { AnimatePresence, animate, motion, useInView, useMotionValue, useSpring, useTransform } from 'motion/react'
import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from 'react'
import { useMotionPrefs } from '../motion'

/* ---------------------------------------------------------------- stagger reveal */
export const stagger = {
  hidden: {},
  show: { transition: { staggerChildren: 0.05, delayChildren: 0.03 } },
}
export const rise = {
  hidden: { opacity: 0, y: 12 },
  show: { opacity: 1, y: 0, transition: { type: 'spring' as const, stiffness: 300, damping: 26 } },
}

/** Glass panel with cursor spotlight and an optional subtle 3D tilt on hover. */
export function Card({ children, className = '', tilt = false, ...rest }:
  { children: ReactNode; className?: string; tilt?: boolean } & React.HTMLAttributes<HTMLDivElement>) {
  const { mode } = useMotionPrefs()
  const rx = useSpring(0, { stiffness: 200, damping: 20 })
  const ry = useSpring(0, { stiffness: 200, damping: 20 })
  const onMove = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!tilt || mode !== 'full') return
    const r = e.currentTarget.getBoundingClientRect()
    ry.set(((e.clientX - r.left) / r.width - 0.5) * 6)
    rx.set(-((e.clientY - r.top) / r.height - 0.5) * 6)
  }
  const reset = () => { rx.set(0); ry.set(0) }
  return (
    <motion.div variants={rise} onPointerMove={onMove} onPointerLeave={reset}
      style={tilt ? { rotateX: rx, rotateY: ry, transformPerspective: 900 } : undefined}
      className={`panel spot ${className}`} {...(rest as object)}>
      {children}
    </motion.div>
  )
}

/** Number that counts up from its previous value when it changes or scrolls into view. */
export function Counter({ value, format = (n) => String(Math.round(n)) }: { value: number | null | undefined; format?: (n: number) => string }) {
  const ref = useRef<HTMLSpanElement>(null)
  const inView = useInView(ref, { once: true })
  const mv = useMotionValue(0)
  const text = useTransform(mv, (v) => format(v))
  const { mode } = useMotionPrefs()
  useEffect(() => {
    if (value == null || !inView) return
    if (mode !== 'full') { mv.set(value); return }
    const c = animate(mv, value, { duration: 0.9, ease: [0.16, 1, 0.3, 1] })
    return () => c.stop()
  }, [value, inView, mode, mv])
  if (value == null) return <span ref={ref}>—</span>
  return <motion.span ref={ref}>{text}</motion.span>
}

export function ProgressBar({ value, className = '' }: { value: number; className?: string }) {
  return (
    <div className={`h-2 overflow-hidden rounded-full bg-ink-700/70 ${className}`} role="progressbar" aria-valuenow={Math.round(value)} aria-valuemin={0} aria-valuemax={100}>
      <motion.div className="h-full rounded-full bg-gradient-to-r from-mint-400 via-teal-400 to-cyan-400"
        initial={false} animate={{ width: `${Math.max(0, Math.min(100, value))}%` }}
        transition={{ type: 'spring', stiffness: 120, damping: 22 }} />
    </div>
  )
}

/** Horizontal bar that grows into place (charts). */
export function Bar({ value, max, color = '#46dfa8' }: { value: number; max: number; color?: string }) {
  return (
    <div className="h-2 flex-1 overflow-hidden rounded-full bg-ink-700/60">
      <motion.div className="h-full rounded-full" style={{ background: color }}
        initial={{ width: 0 }} whileInView={{ width: `${max ? (value / max) * 100 : 0}%` }} viewport={{ once: true }}
        transition={{ type: 'spring', stiffness: 90, damping: 20 }} />
    </div>
  )
}

/* ---------------------------------------------------------------- toasts */
type Tone = 'success' | 'error' | 'info' | 'warning'
interface Toast { id: number; tone: Tone; title: string; body?: string }
const ToastCtx = createContext<(t: Omit<Toast, 'id'>) => void>(() => {})
export const useToast = () => useContext(ToastCtx)

export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<Toast[]>([])
  const push = useCallback((t: Omit<Toast, 'id'>) => {
    const id = Date.now() + Math.random()
    setItems((x) => [...x.slice(-3), { ...t, id }])
    setTimeout(() => setItems((x) => x.filter((i) => i.id !== id)), t.tone === 'error' ? 7000 : 4000)
  }, [])
  const icon = { success: CheckCircle2, error: XCircle, info: Info, warning: AlertTriangle }
  const tone = { success: 'text-mint-300', error: 'text-rose-300', info: 'text-cyan-300', warning: 'text-amber-300' }
  return (
    <ToastCtx.Provider value={push}>
      {children}
      <div className="pointer-events-none fixed bottom-4 right-4 z-[70] flex w-[min(360px,calc(100vw-2rem))] flex-col gap-2" aria-live="polite">
        <AnimatePresence initial={false}>
          {items.map((t) => {
            const I = icon[t.tone]
            return (
              <motion.div key={t.id} layout initial={{ opacity: 0, y: 16, scale: 0.96 }} animate={{ opacity: 1, y: 0, scale: 1 }}
                exit={{ opacity: 0, x: 40 }} className="panel pointer-events-auto flex items-start gap-2.5 p-3 shadow-2xl shadow-black/50" role="status">
                <I size={16} className={`mt-0.5 shrink-0 ${tone[t.tone]}`} />
                <div className="min-w-0 flex-1">
                  <div className="text-sm font-semibold text-slate-100">{t.title}</div>
                  {t.body && <div className="mt-0.5 break-words text-xs text-slate-400">{t.body}</div>}
                </div>
                <button aria-label="Dismiss" onClick={() => setItems((x) => x.filter((i) => i.id !== t.id))} className="text-slate-500 hover:text-slate-200"><X size={14} /></button>
              </motion.div>
            )
          })}
        </AnimatePresence>
      </div>
    </ToastCtx.Provider>
  )
}

/* ---------------------------------------------------------------- confirm dialog */
interface Confirm { title: string; body: string; action: string; danger?: boolean; resolve: (ok: boolean) => void }
const ConfirmCtx = createContext<(c: Omit<Confirm, 'resolve'>) => Promise<boolean>>(async () => false)
export const useConfirm = () => useContext(ConfirmCtx)

export function ConfirmProvider({ children }: { children: ReactNode }) {
  const [c, setC] = useState<Confirm | null>(null)
  const ask = useCallback((x: Omit<Confirm, 'resolve'>) => new Promise<boolean>((resolve) => setC({ ...x, resolve })), [])
  const close = (ok: boolean) => { c?.resolve(ok); setC(null) }
  useEffect(() => {
    if (!c) return
    const k = (e: KeyboardEvent) => { if (e.key === 'Escape') close(false) }
    window.addEventListener('keydown', k)
    return () => window.removeEventListener('keydown', k)
  })
  return (
    <ConfirmCtx.Provider value={ask}>
      {children}
      <AnimatePresence>
        {c && (
          <motion.div className="fixed inset-0 z-[80] grid place-items-center bg-black/60 p-4 backdrop-blur-sm"
            initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} onClick={() => close(false)}>
            <motion.div role="dialog" aria-modal="true" aria-labelledby="af-dialog-title" onClick={(e) => e.stopPropagation()}
              initial={{ opacity: 0, scale: 0.94, y: 12 }} animate={{ opacity: 1, scale: 1, y: 0 }} exit={{ opacity: 0, scale: 0.96 }}
              className="panel w-full max-w-sm p-5">
              <h2 id="af-dialog-title" className="font-display text-base font-semibold text-white">{c.title}</h2>
              <p className="mt-2 text-sm text-slate-400">{c.body}</p>
              <div className="mt-5 flex justify-end gap-2">
                <button autoFocus onClick={() => close(false)} className="rounded-lg bg-white/5 px-3 py-1.5 text-sm text-slate-200 hover:bg-white/10">Cancel</button>
                <button onClick={() => close(true)} className={`rounded-lg px-3 py-1.5 text-sm font-semibold ${c.danger ? 'bg-rose-500/90 text-white hover:bg-rose-500' : 'btn-glow'}`}>{c.action}</button>
              </div>
            </motion.div>
          </motion.div>
        )}
      </AnimatePresence>
    </ConfirmCtx.Provider>
  )
}

/** Page wrapper: route transition + staggered reveal of direct motion children. */
export function Page({ children, className = '' }: { children: ReactNode; className?: string }) {
  return (
    <motion.div variants={stagger} initial="hidden" animate="show" exit={{ opacity: 0, y: -6, transition: { duration: 0.15 } }} className={className}>
      {children}
    </motion.div>
  )
}

export function PageTitle({ title, subtitle, right }: { title: string; subtitle?: string; right?: ReactNode }) {
  return (
    <motion.div variants={rise} className="flex flex-wrap items-end justify-between gap-3">
      <div>
        <h2 className="font-display text-2xl font-semibold text-white">{title}</h2>
        {subtitle && <p className="mt-1 max-w-2xl text-sm text-slate-400">{subtitle}</p>}
      </div>
      {right}
    </motion.div>
  )
}
