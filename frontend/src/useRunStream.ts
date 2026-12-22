import { useEffect, useState } from 'react'
import type { Run, RunEvent } from './api'

/** key = "agent#step" -> text streamed so far (several when steps run in parallel) */
export interface LiveOutput { streams: Record<string, string> }

/** Subscribes to the backend's server-sent event stream for one run (replays history, then live). */
export function useRunStream(runId: string | null) {
  const [run, setRun] = useState<Run | null>(null)
  const [events, setEvents] = useState<RunEvent[]>([])
  const [live, setLive] = useState<LiveOutput>({ streams: {} })
  const [connected, setConnected] = useState(false)

  useEffect(() => {
    setRun(null)
    setEvents([])
    setLive({ streams: {} })
    if (!runId) return
    let es: EventSource | null = null
    let lastId = 0
    let done = false
    let retry: ReturnType<typeof setTimeout> | undefined
    let delay = 1000
    let lastSeen = Date.now()
    const seen = () => { lastSeen = Date.now() }
    const reopen = () => {
      if (done) return
      es?.close()
      setConnected(false)
      retry = setTimeout(open, delay)
      delay = Math.min(delay * 2, 10000)
    }
    // a proxy can keep a dead upstream connection open forever: no heartbeat for 20 s => reconnect
    const watchdog = setInterval(() => { if (!done && Date.now() - lastSeen > 20000) { seen(); reopen() } }, 5000)
    const open = () => {
      seen()
      // resume after the last event we saw, so a reconnect never duplicates or skips log lines
      es = new EventSource(`/api/runs/${runId}/stream${lastId ? `?after=${lastId}` : ''}`)
      es.onopen = () => { setConnected(true); delay = 1000; seen() }
      es.onerror = () => {
        setConnected(false)
        // a proxy 502 during a backend restart closes EventSource for good: reopen it ourselves
        if (es?.readyState === EventSource.CLOSED) reopen()
      }
      es.addEventListener('ping', seen)
      es.addEventListener('run', (e) => { seen(); setRun(JSON.parse((e as MessageEvent).data)) })
      es.addEventListener('log', (e) => {
        seen()
        const ev: RunEvent = JSON.parse((e as MessageEvent).data)
        lastId = Math.max(lastId, ev.id)
        setEvents((prev) => (prev.length && prev[prev.length - 1].id >= ev.id ? prev : [...prev, ev]))
      })
      es.addEventListener('live', (e) => setLive({ streams: JSON.parse((e as MessageEvent).data).streams ?? {} }))
      es.addEventListener('end', () => {
        done = true
        setConnected(false)
        setLive({ streams: {} })
        es?.close()
      })
    }
    open()
    return () => { done = true; clearTimeout(retry); clearInterval(watchdog); es?.close() }
  }, [runId])

  return { run, events, live, connected }
}
