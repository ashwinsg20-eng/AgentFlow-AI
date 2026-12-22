import { MotionConfig } from 'motion/react'
import { createContext, useContext, useEffect, useMemo, useState, type ReactNode } from 'react'

/** Animation level chosen in Settings. Default follows the OS "reduce motion" preference. */
export type MotionMode = 'full' | 'reduced' | 'off'
const KEY = 'agentflow.motion'

interface MotionPrefs {
  mode: MotionMode
  setMode: (m: MotionMode) => void
  /** true when looping animations may run: mode is full and the tab is visible */
  live: boolean
}

const Ctx = createContext<MotionPrefs>({ mode: 'full', setMode: () => {}, live: true })
export const useMotionPrefs = () => useContext(Ctx)

function initialMode(): MotionMode {
  const saved = localStorage.getItem(KEY)
  if (saved === 'full' || saved === 'reduced' || saved === 'off') return saved
  return window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ? 'reduced' : 'full'
}

export function MotionProvider({ children }: { children: ReactNode }) {
  const [mode, setModeState] = useState<MotionMode>(initialMode)
  const [hidden, setHidden] = useState(document.hidden)

  useEffect(() => {
    const onVis = () => setHidden(document.hidden)
    document.addEventListener('visibilitychange', onVis)
    return () => document.removeEventListener('visibilitychange', onVis)
  }, [])
  useEffect(() => {
    const root = document.documentElement
    root.dataset.motion = mode
    if (hidden) root.dataset.paused = '1'
    else delete root.dataset.paused
  }, [mode, hidden])
  // one pointer listener drives the spotlight effect of every `.spot` element
  useEffect(() => {
    const move = (e: PointerEvent) => {
      const el = (e.target as Element | null)?.closest?.('.spot') as HTMLElement | null
      if (!el) return
      const r = el.getBoundingClientRect()
      el.style.setProperty('--mx', `${e.clientX - r.left}px`)
      el.style.setProperty('--my', `${e.clientY - r.top}px`)
    }
    window.addEventListener('pointermove', move, { passive: true })
    return () => window.removeEventListener('pointermove', move)
  }, [])

  const value = useMemo<MotionPrefs>(() => ({
    mode,
    setMode: (m) => { localStorage.setItem(KEY, m); setModeState(m) },
    live: mode === 'full' && !hidden,
  }), [mode, hidden])

  return (
    <Ctx.Provider value={value}>
      <MotionConfig reducedMotion={mode === 'full' ? 'never' : 'always'}
        transition={mode === 'off' ? { duration: 0 } : { type: 'spring', stiffness: 260, damping: 28 }}>
        {children}
      </MotionConfig>
    </Ctx.Provider>
  )
}
