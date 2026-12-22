import { CheckCircle2, FlaskConical, Loader2, Play, RefreshCw, XCircle } from 'lucide-react'
import { motion } from 'motion/react'
import { useCallback, useEffect, useState } from 'react'
import { api, fmtDuration, type Benchmark, type BenchmarkHeadline, type EvalSummary } from '../api'
import { PanelHeader, StatusBadge } from '../components/Panels'
import { Bar, Card, Counter, Page, PageTitle, rise } from '../components/ui'

const pct = (v: number | null | undefined) => (v == null ? '—' : `${Math.round(v * 100)}%`)
const ms = (v: number | null | undefined) => (v == null ? '—' : v >= 1000 ? `${(v / 1000).toFixed(1)}s` : `${Math.round(v)}ms`)

const fPct = (n: number) => `${Math.round(n * 100)}%`
const fDur = (n: number) => fmtDuration(n)
const fMs = (n: number) => (n >= 1000 ? `${(n / 1000).toFixed(1)}s` : `${Math.round(n)}ms`)
const fInt = (n: number) => String(Math.round(n))

/** Stat tile; the number counts up to the measured value (no value → em dash). */
function Stat({ label, n, fmt, sub }: { label: string; n: number | null | undefined; fmt: (n: number) => string; sub?: string }) {
  return (
    <Card className="px-4 py-3">
      <div className="font-display text-2xl font-semibold tabular-nums tracking-tight text-white"><Counter value={n} format={fmt} /></div>
      <div className="text-[11px] uppercase tracking-wide text-slate-500">{label}</div>
      {sub && <div className="mt-1 text-[11px] text-slate-400">{sub}</div>}
    </Card>
  )
}

/** Single-series horizontal bar: one hue, value label in text ink, hover tooltip. */
function BarRow({ label, value, max, text, tip }: { label: string; value: number; max: number; text: string; tip: string }) {
  return (
    <div className="group grid grid-cols-[90px_1fr_64px] items-center gap-2 py-1 text-xs" title={tip}>
      <span className="truncate text-slate-300">{label}</span>
      <Bar value={max ? Math.max(max * 0.02, value) : 0} max={max} />
      <span className="text-right tabular-nums text-slate-300">{text}</span>
    </div>
  )
}

export function Evaluation() {
  const [origin, setOrigin] = useState<'all' | 'user' | 'benchmark'>('all')
  const [data, setData] = useState<EvalSummary | null>(null)
  const [benches, setBenches] = useState<Benchmark[]>([])
  const [open, setOpen] = useState<Benchmark | null>(null)
  const [err, setErr] = useState('')
  const [starting, setStarting] = useState(false)
  const [suite, setSuite] = useState<'core' | 'holdout'>('core')
  const [benchModel, setBenchModel] = useState('qwen2.5:1.5b')
  const [models, setModels] = useState<string[]>([])
  useEffect(() => { api.health().then((h) => setModels(h.models)).catch(() => {}) }, [])

  const load = useCallback(() => {
    api.evalSummary(origin).then(setData).catch((e) => setErr(e.message))
    api.benchmarks().then((b) => {
      setBenches(b)
      const target = open ? b.find((x) => x.id === open.id) : b[0]
      if (target) api.benchmark(target.id).then(setOpen).catch(() => {})
    }).catch(() => {})
  }, [origin, open?.id]) // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    load()
    const running = benches.some((b) => b.status === 'running')
    const t = setInterval(load, running ? 4000 : 15000)
    return () => clearInterval(t)
  }, [load, benches.some((b) => b.status === 'running')]) // eslint-disable-line react-hooks/exhaustive-deps

  const start = async () => {
    setStarting(true)
    setErr('')
    try { const b = await api.startBenchmark({ suite, model: benchModel }); setOpen(b); load() } catch (e) { setErr((e as Error).message) } finally { setStarting(false) }
  }

  const maxLat = Math.max(0, ...(data?.agents ?? []).map((a) => a.p50_latency_ms ?? 0))
  const maxCat = 1
  const running = benches.find((b) => b.status === 'running')

  return (
    <Page className="space-y-4">
      <PageTitle title="Evaluation" subtitle={`Measured from recorded runs and LLM calls (last ${data?.window_days ?? 30} days). Nothing here is estimated.`} right={
        <div className="flex items-center gap-2">
          {(['all', 'user', 'benchmark'] as const).map((o) => (
            <button key={o} onClick={() => setOrigin(o)} className={`rounded-md px-2.5 py-1 text-xs ${origin === o ? 'bg-white/10 text-white' : 'text-slate-400 hover:bg-white/5'}`}>{o}</button>
          ))}
          <button onClick={load} aria-label="Refresh" className="rounded-lg border border-white/10 p-2 text-slate-400 hover:text-white"><RefreshCw size={14} /></button>
        </div>} />
      {err && <p className="text-xs text-rose-300">{err}</p>}

      <motion.div variants={{ show: { transition: { staggerChildren: 0.04 } } }} className="grid grid-cols-2 gap-3 md:grid-cols-4 xl:grid-cols-8">
        <Stat label="Benchmark success" n={data?.benchmark?.latest.pass_rate} fmt={fPct}
          sub={data?.benchmark ? `${data.benchmark.latest.passed}/${data.benchmark.latest.tasks} graded tasks · ${data.benchmark.latest.model}` : 'no benchmark yet'} />
        <Stat label="Reviewer approval" n={data?.runs.approval_rate} fmt={fPct} sub={`${data?.runs.approved ?? 0}/${data?.runs.reviewed ?? 0} reviewed runs (model + checks, not ground truth)`} />
        <Stat label="Reviewer agreement" n={data?.benchmark?.latest.reviewer_agreement} fmt={fPct} sub="reviewer verdict = grader verdict" />
        <Stat label="Completion rate" n={data?.runs.completion_rate} fmt={fPct} sub={`${data?.runs.completed ?? 0}/${data?.runs.finished ?? 0} finished runs`} />
        <Stat label="Run latency p50" n={data?.latency.run_p50_s} fmt={fDur} sub={`p90 ${data?.latency.run_p90_s != null ? fmtDuration(data.latency.run_p90_s) : '—'}`} />
        <Stat label="LLM call p50" n={data?.latency.llm_p50_ms} fmt={fMs} sub={`p90 ${ms(data?.latency.llm_p90_ms)}`} />
        <Stat label="Retry rate" n={data?.retries.rate} fmt={fPct} sub={`${data?.retries.total ?? 0} retries · ${data?.retries.failed_calls ?? 0} failed calls`} />
        <Stat label="LLM calls" n={data?.llm_calls ?? 0} fmt={fInt} sub={`${data?.runs.total ?? 0} runs`} />
      </motion.div>

      {(data?.benchmark?.by_model.length ?? 0) > 0 && <ModelComparison rows={data!.benchmark!.by_model} />}

      <motion.div variants={rise} className="grid gap-4 xl:grid-cols-2">
        <div className="panel">
          <PanelHeader icon={FlaskConical} title="Agent performance" right={<span className="text-[11px] text-slate-500">bar = median LLM latency</span>} />
          <div className="p-4">
            {(data?.agents ?? []).map((a) => (
              <BarRow key={a.agent} label={a.agent} value={a.p50_latency_ms ?? 0} max={maxLat} text={ms(a.p50_latency_ms)}
                tip={`${a.agent}: ${a.calls} calls, p90 ${ms(a.p90_latency_ms)}, first token ${ms(a.p50_ttft_ms)}, ${a.tokens_per_s ?? '—'} tok/s, ${a.retries} retries`} />
            ))}
            {!data?.agents.length && <p className="text-xs text-slate-500">No LLM calls recorded yet.</p>}
            {!!data?.agents.length && (
              <table className="mt-4 w-full text-left text-[11px]">
                <thead className="text-slate-500"><tr><th className="py-1">Agent</th><th>Calls</th><th>Retries</th><th>Failed</th><th>Avg step</th><th>Tok/s</th><th>Out tokens</th></tr></thead>
                <tbody className="text-slate-300">
                  {data.agents.map((a) => (
                    <tr key={a.agent} className="border-t border-white/5">
                      <td className="py-1">{a.agent}</td><td>{a.calls}</td><td>{a.retries} ({pct(a.retry_rate)})</td><td>{a.failed_calls}</td>
                      <td>{a.avg_step_s != null ? `${a.avg_step_s}s` : '—'}</td><td>{a.tokens_per_s ?? '—'}</td><td>{a.completion_tokens}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </div>

        <div className="panel">
          <PanelHeader icon={FlaskConical} title="Model usage" />
          <div className="p-4">
            <table className="w-full text-left text-[11px]">
              <thead className="text-slate-500"><tr><th className="py-1">Model</th><th>Calls</th><th>Share</th><th>Prompt tok</th><th>Output tok</th><th>p50</th></tr></thead>
              <tbody className="text-slate-300">
                {(data?.models ?? []).map((m) => (
                  <tr key={m.model} className="border-t border-white/5">
                    <td className="py-1">{m.model}</td><td>{m.calls}</td><td>{pct(m.share)}</td><td>{m.prompt_tokens}</td><td>{m.completion_tokens}</td><td>{ms(m.p50_latency_ms)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <div className="mt-4 text-[10px] uppercase tracking-wide text-slate-500">Recent runs (oldest → newest)</div>
            <div className="mt-2 flex flex-wrap gap-1">
              {(data?.recent ?? []).map((r) => (
                <span key={r.id} title={`${r.id}: ${r.status}${r.approved != null ? `, review ${r.approved ? 'approved' : 'not approved'}` : ''}, ${r.duration_s ?? '—'}s, ${r.llm_calls} calls`}
                  className="grid h-5 w-5 place-items-center rounded bg-ink-950/60">
                  {r.status === 'completed' && r.approved ? <CheckCircle2 size={12} className="text-emerald-400" />
                    : r.status === 'completed' ? <CheckCircle2 size={12} className="text-amber-300" />
                      : <XCircle size={12} className="text-rose-400" />}
                </span>
              ))}
            </div>
            <p className="mt-1 text-[10px] text-slate-500">✓ green: approved · ✓ amber: completed, not approved · ✗: failed/cancelled</p>
          </div>
        </div>
      </motion.div>

      <motion.div variants={rise} className="panel">
        <PanelHeader icon={FlaskConical} title="Benchmarks" right={
          <div className="flex flex-wrap items-center gap-2">
            <select aria-label="Benchmark suite" value={suite} onChange={(e) => setSuite(e.target.value as 'core' | 'holdout')} className="rounded-lg border border-white/10 bg-ink-950/60 px-2 py-1.5 text-xs text-slate-200 outline-none">
              <option value="core">Core suite</option><option value="holdout">Holdout (unseen) suite</option>
            </select>
            <select aria-label="Benchmark model" value={benchModel} onChange={(e) => setBenchModel(e.target.value)} className="rounded-lg border border-white/10 bg-ink-950/60 px-2 py-1.5 text-xs text-slate-200 outline-none">
              {(models.length ? models : [benchModel]).map((m) => <option key={m} value={m}>{m}</option>)}
            </select>
            <button onClick={start} disabled={starting || !!running} className="inline-flex items-center gap-1.5 rounded-lg btn-glow px-3 py-1.5 text-xs font-semibold text-white disabled:opacity-40">
              {starting || running ? <Loader2 size={12} className="animate-spin" /> : <Play size={12} />} {running ? 'Benchmark running…' : 'Run benchmark (8 tasks)'}
            </button>
          </div>
        } />
        {(data?.benchmark?.by_model.length ?? 0) > 0 && (
          <div className="scroll-thin overflow-x-auto border-b border-white/5 p-4">
            <div className="mb-2 text-[10px] uppercase tracking-wide text-slate-500">Latest benchmark per model and suite (graded deterministically)</div>
            <table className="w-full min-w-[640px] text-left text-[11px]">
              <thead className="text-slate-500"><tr><th className="py-1">Model</th><th>Suite</th><th>Pass rate</th><th>Check score</th><th>Avg latency</th><th>LLM calls</th><th>Reviewer agreement</th><th>Reviewer approval</th></tr></thead>
              <tbody className="text-slate-300">
                {data!.benchmark!.by_model.map((m) => (
                  <tr key={m.id} className="border-t border-white/5">
                    <td className="py-1">{m.model}</td><td>{m.suite ?? 'core'}</td><td>{pct(m.pass_rate)} ({m.passed}/{m.tasks})</td><td>{pct(m.avg_score)}</td>
                    <td>{m.avg_latency_s != null ? fmtDuration(m.avg_latency_s) : '—'}</td><td>{m.total_llm_calls}</td>
                    <td>{pct(m.reviewer_agreement)}</td><td>{pct(m.reviewer_approval_rate)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        <div className="grid gap-4 p-4 lg:grid-cols-[260px_1fr]">
          <div className="space-y-1">
            {!benches.length && <p className="text-xs text-slate-500">No benchmark runs yet. A full run takes several minutes on CPU.</p>}
            {benches.map((b) => (
              <button key={b.id} onClick={() => api.benchmark(b.id).then(setOpen)} className={`w-full rounded-lg border px-3 py-2 text-left text-xs ${open?.id === b.id ? 'border-mint-500/40 bg-mint-500/10' : 'border-white/5 hover:bg-white/5'}`}>
                <div className="flex items-center justify-between"><span className="font-medium text-slate-200">{b.model} <span className="text-slate-500">· {b.config?.suite ?? 'core'}</span></span><StatusBadge status={b.status} /></div>
                <div className="mt-1 text-slate-500">{new Date(b.created_at * 1000).toLocaleString()} · pass {pct(b.summary?.pass_rate)}</div>
              </button>
            ))}
          </div>
          {open && (
            <div className="min-w-0">
              <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
                <Stat label="Pass rate (graded)" n={open.summary?.pass_rate} fmt={fPct} sub={`${open.summary?.passed ?? 0}/${open.summary?.tasks ?? 0} tasks`} />
                <Stat label="Avg check score" n={open.summary?.avg_score} fmt={fPct} />
                <Stat label="Avg latency" n={open.summary?.avg_latency_s} fmt={fDur} />
                <Stat label="Reviewer agreement" n={open.summary?.reviewer_agreement} fmt={fPct}
                  sub={`${open.summary?.reviewer_false_approvals ?? 0} false approvals · ${open.summary?.reviewer_false_rejections ?? 0} false rejections`} />
              </div>
              <div className="mt-4">
                <div className="mb-1 text-[10px] uppercase tracking-wide text-slate-500">Pass rate by category</div>
                {Object.entries(open.summary?.categories ?? {}).map(([k, c]) => (
                  <BarRow key={k} label={k} value={c.pass_rate} max={maxCat} text={`${c.passed}/${c.tasks}`}
                    tip={`${k}: avg score ${pct(c.avg_score)}, avg latency ${c.avg_latency_s ?? '—'}s, ${c.llm_calls} LLM calls`} />
                ))}
              </div>
              <table className="mt-4 w-full text-left text-[11px]">
                <thead className="text-slate-500"><tr><th className="py-1">Task</th><th>Grader</th><th>Reviewer</th><th>Checks</th><th>Latency</th><th>Calls</th></tr></thead>
                <tbody className="text-slate-300">
                  {(open.items ?? []).map((it) => (
                    <tr key={it.id} className="border-t border-white/5 align-top">
                      <td className="py-1.5 pr-2"><div className="font-medium">{it.category}/{it.name}</div></td>
                      <td className="pr-2">{it.passed == null ? <StatusBadge status={it.status === 'pending' ? 'queued' : it.status} /> : it.passed
                        ? <span className="inline-flex items-center gap-1 text-emerald-300"><CheckCircle2 size={12} />pass</span>
                        : <span className="inline-flex items-center gap-1 text-rose-300"><XCircle size={12} />fail</span>}</td>
                      <td className="pr-2 text-slate-400">{it.reviewer_approved == null ? '—' : it.reviewer_approved ? 'approved' : 'rejected'}</td>
                      <td className="pr-2">{it.error ? <span className="text-rose-300">{it.error}</span> : it.checks.map((c) => (
                        <div key={c.check}>{c.passed ? '✓' : '✗'} {c.check} <span className="text-slate-500">— {c.detail}</span></div>
                      ))}</td>
                      <td>{it.latency_s != null ? `${it.latency_s.toFixed(0)}s` : '—'}</td><td>{it.llm_calls ?? '—'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </motion.div>
    </Page>
  )
}

const MODEL_COLORS = ['#46dfa8', '#38bdf8', '#a78bfa', '#f472b6']

/** Side-by-side comparison of the latest graded benchmark per model, one chart per measure (single axis each). */
function ModelComparison({ rows }: { rows: BenchmarkHeadline[] }) {
  const models = [...new Set(rows.map((r) => r.model))]
  const suites = [...new Set(rows.map((r) => r.suite ?? 'core'))]
  const color = (m: string) => MODEL_COLORS[models.indexOf(m) % MODEL_COLORS.length]
  const maxLat = Math.max(0, ...rows.map((r) => r.avg_latency_s ?? 0))
  const measures: { title: string; get: (r: BenchmarkHeadline) => number | null; max: number; fmt: (r: BenchmarkHeadline) => string }[] = [
    { title: 'Graded pass rate', get: (r) => r.pass_rate, max: 1, fmt: (r) => `${pct(r.pass_rate)} (${r.passed}/${r.tasks})` },
    { title: 'Avg check score', get: (r) => r.avg_score, max: 1, fmt: (r) => pct(r.avg_score) },
    { title: 'Avg time per task', get: (r) => r.avg_latency_s, max: maxLat, fmt: (r) => (r.avg_latency_s != null ? fmtDuration(r.avg_latency_s) : '—') },
  ]
  return (
    <motion.div variants={rise} className="panel">
      <PanelHeader icon={FlaskConical} title="Model comparison" right={
        <div className="flex flex-wrap items-center gap-3 text-[11px] text-slate-400">
          {models.map((m) => <span key={m} className="flex items-center gap-1.5"><span className="h-2 w-2 rounded-sm" style={{ background: color(m) }} />{m}</span>)}
          <span className="text-slate-500">latest benchmark per model and suite</span>
        </div>
      } />
      <div className="grid gap-4 p-4 md:grid-cols-3">
        {measures.map((ms_) => (
          <div key={ms_.title}>
            <div className="mb-2 text-[10px] uppercase tracking-wide text-slate-500">{ms_.title}</div>
            {suites.map((s) => (
              <div key={s} className="mb-2">
                <div className="mb-1 text-[11px] text-slate-400">{s === 'holdout' ? 'Holdout (unseen)' : 'Core'}</div>
                {rows.filter((r) => (r.suite ?? 'core') === s).map((r) => (
                  <div key={r.id} className="grid grid-cols-[92px_1fr_76px] items-center gap-2 py-0.5 text-[11px]"
                    title={`${r.model} · ${s}: pass ${pct(r.pass_rate)}, score ${pct(r.avg_score)}, ${r.avg_latency_s ?? '—'}s/task, ${r.total_llm_calls} LLM calls`}>
                    <span className="truncate text-slate-300">{r.model}</span>
                    <Bar value={ms_.get(r) ?? 0} max={ms_.max} color={color(r.model)} />
                    <span className="text-right tabular-nums text-slate-300">{ms_.fmt(r)}</span>
                  </div>
                ))}
              </div>
            ))}
          </div>
        ))}
      </div>
    </motion.div>
  )
}
