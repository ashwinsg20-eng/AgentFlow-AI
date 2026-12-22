export type RunStatus =
  | 'queued' | 'running' | 'awaiting_approval' | 'completed' | 'failed' | 'cancelled' | 'interrupted'

export const TERMINAL: RunStatus[] = ['completed', 'failed', 'cancelled', 'interrupted']

export interface PlanStep {
  index: number
  agent: string
  instruction: string
  status: 'pending' | 'running' | 'awaiting_approval' | 'done'
  revision?: boolean
  depends_on?: number[]
  success_criteria?: string
}

export interface ToolRecord {
  name: string
  status: 'awaiting_approval' | 'executed' | 'rejected' | 'blocked' | 'error'
  payload?: { code?: string; query?: string }
  result?: {
    ok: boolean
    stdout?: string
    stderr?: string
    exit_code?: number | null
    query?: string
    pages?: { title: string; extract: string; url: string }[]
  }
  error?: string
  reason?: string
}

export interface StepResult {
  step: number
  agent: string
  instruction: string
  summary: string
  content: string
  code?: string
  tool: ToolRecord | null
  started_at: number
  finished_at: number
}

export interface ReviewCheck { name: string; passed: boolean; detail: string; advisory?: boolean }
export interface ReviewCriterion { criterion: string; claimed_met: boolean; evidence: string; verified: boolean }
export interface Review {
  approved: boolean; model_approved?: boolean; decision_basis?: string; score: number | null; feedback: string; revision: number
  checks?: ReviewCheck[]; criteria?: ReviewCriterion[]
}

export interface Run {
  id: string
  task: string
  status: RunStatus
  model: string
  options: { enable_tools?: boolean; use_memory?: boolean; max_parallel?: number; origin?: string; preset?: string | null }
  plan: PlanStep[]
  results: StepResult[]
  review: Review | null
  final_output: string | null
  error: string | null
  llm_calls: number
  created_at: number
  started_at: number | null
  finished_at: number | null
}

export interface RunSummary {
  id: string; task: string; status: RunStatus; model: string; llm_calls: number
  created_at: number; started_at: number | null; finished_at: number | null
  error: string | null; preview: string | null
}

export interface RunEvent {
  id: number
  run_id: string
  ts: number
  type: string
  agent: string | null
  message: string
  data: Record<string, unknown>
}

export interface ApprovalAction {
  approval_id: string
  tool: 'run_python' | 'wikipedia' | 'web_search'
  payload: { code?: string; query?: string; tests?: string }
  agent: string
  step: number
  label: string
  external: boolean
}

export interface Agent {
  id: string
  name: string
  kind: 'supervisor' | 'worker' | 'reviewer'
  description: string
  system_prompt: string
  model: string | null
  temperature: number
  enabled: boolean
  tool: 'run_python' | 'web_search' | 'wikipedia' | 'calculator' | null
  builtin: boolean
  position: number
}

export interface Health {
  status: string
  ollama: boolean
  models: string[]
  default_model: string | null
  free_ram_mb: number | null
  min_free_ram_mb: number
  queue_depth: number
  max_concurrent_runs: number
  limits: Record<string, number>
  sandbox: { available: boolean; reason: string; mechanism: string | null; probes: Record<string, string> }
  memory: { enabled: boolean; qdrant: boolean; count: number; embed_model: string; error: string | null }
  parallel: { max_parallel_steps: number; ram_per_step_mb: number; ram_reserve_mb: number }
  presets: Preset[]
}

export interface Preset { id: 'fast' | 'quality'; model: string; label: string; description: string; available: boolean }
export interface User { id: string; username: string; role: 'admin' | 'user'; created_at: number; disabled: number }
export interface AuthStatus { setup_required: boolean; user: User | null; min_password_length: number }

export interface Memory {
  id: string; kind: string; agent: string | null; task: string; content: string; score: number | null
  run_id: string | null; created_at: number; indexed: number; similarity?: number
}

export interface AgentMetric {
  agent: string; calls: number; failed_calls: number; retries: number; retry_rate: number
  p50_latency_ms: number | null; p90_latency_ms: number | null; p50_ttft_ms: number | null
  completion_tokens: number; prompt_tokens: number; tokens_per_s: number | null; steps: number; avg_step_s: number | null
}

export interface BenchmarkHeadline {
  id: string; model: string; suite?: string; created_at: number; tasks: number; passed: number; pass_rate: number; avg_score: number
  avg_latency_s: number | null; total_llm_calls: number; reviewer_agreement: number | null; reviewer_approval_rate: number | null
}
export interface EvalSummary {
  window_days: number
  benchmark: { latest: BenchmarkHeadline; by_model: BenchmarkHeadline[] } | null
  runs: { total: number; finished: number; completed: number; failed: number; cancelled: number; reviewed: number
    approved: number; completion_rate: number | null; approval_rate: number | null }
  latency: { run_p50_s: number | null; run_p90_s: number | null; llm_p50_ms: number | null; llm_p90_ms: number | null }
  retries: { total: number; rate: number; failed_calls: number }
  llm_calls: number
  agents: AgentMetric[]
  models: { model: string; calls: number; prompt_tokens: number; completion_tokens: number; p50_latency_ms: number | null; share: number }[]
  recent: { id: string; status: string; created_at: number; duration_s: number | null; approved: boolean | null; llm_calls: number }[]
}

export interface BenchmarkItem {
  id: number; category: string; name: string; task: string; run_id: string | null; status: string
  passed: number | null; score: number | null; checks: { check: string; passed: boolean; detail: string }[]
  latency_s: number | null; llm_calls: number | null; error: string | null; reviewer_approved?: number | null; model?: string | null
}
export interface BenchmarkSummary {
  tasks: number; passed: number; pass_rate: number; avg_score: number; avg_latency_s: number | null; total_llm_calls: number
  reviewer_approval_rate?: number | null; reviewer_agreement?: number | null
  reviewer_false_approvals?: number; reviewer_false_rejections?: number
  categories: Record<string, { tasks: number; passed: number; pass_rate: number; avg_score: number; avg_latency_s: number | null; llm_calls: number }>
}
export interface Benchmark {
  id: string; status: string; model: string; config: { max_parallel?: number | null; sandbox?: boolean; tasks?: number; suite?: string }
  summary: BenchmarkSummary; created_at: number; finished_at: number | null; items?: BenchmarkItem[]
}

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    ...init,
    headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
  })
  if (!res.ok) {
    let detail = res.statusText
    try {
      const j = await res.json()
      detail = typeof j.detail === 'string' ? j.detail : JSON.stringify(j.detail)
    } catch { /* ignore */ }
    if (res.status === 401 && !path.startsWith('/api/auth/')) window.dispatchEvent(new Event('agentflow:signed-out'))
    throw new Error(detail)
  }
  return res.status === 204 ? (undefined as T) : res.json()
}

export const api = {
  authStatus: () => req<AuthStatus>('/api/auth/status'),
  setup: (username: string, password: string) =>
    req<{ user: User }>('/api/auth/setup', { method: 'POST', body: JSON.stringify({ username, password }) }),
  login: (username: string, password: string) =>
    req<{ user: User }>('/api/auth/login', { method: 'POST', body: JSON.stringify({ username, password }) }),
  logout: () => req('/api/auth/logout', { method: 'POST' }),
  logoutAll: () => req('/api/auth/logout-all', { method: 'POST' }),
  changePassword: (current_password: string, new_password: string) =>
    req<{ user: User }>('/api/auth/password', { method: 'POST', body: JSON.stringify({ current_password, new_password }) }),
  users: () => req<User[]>('/api/users'),
  createUser: (username: string, password: string, role: 'user' | 'admin') =>
    req<User>('/api/users', { method: 'POST', body: JSON.stringify({ username, password, role }) }),
  disableUser: (id: string) => req(`/api/users/${id}/disable`, { method: 'POST' }),
  health: () => req<Health>('/api/health'),
  agents: () => req<Agent[]>('/api/agents'),
  updateAgent: (id: string, body: Partial<Agent> & { tool?: string | null }) =>
    req<Agent>(`/api/agents/${id}`, { method: 'PUT', body: JSON.stringify(body) }),
  createAgent: (body: { name: string; description: string; system_prompt: string; tool: string }) =>
    req<Agent>('/api/agents', { method: 'POST', body: JSON.stringify(body) }),
  deleteAgent: (id: string) => req<void>(`/api/agents/${id}`, { method: 'DELETE' }),
  runs: (q = '') => req<RunSummary[]>(`/api/runs?limit=100${q ? `&q=${encodeURIComponent(q)}` : ''}`),
  createRun: (task: string, model: string | null, enable_tools: boolean, use_memory = true, preset: string | null = null) =>
    req<Run>('/api/runs', { method: 'POST', body: JSON.stringify({ task, model, enable_tools, use_memory, preset }) }),
  evalSummary: (origin: 'all' | 'user' | 'benchmark' = 'all') => req<EvalSummary>(`/api/eval/summary?origin=${origin}`),
  benchmarks: () => req<Benchmark[]>('/api/benchmarks'),
  benchmark: (id: string) => req<Benchmark>(`/api/benchmarks/${id}`),
  startBenchmark: (body: { categories?: string[]; max_parallel?: number; suite?: 'core' | 'holdout'; model?: string }) =>
    req<Benchmark>('/api/benchmarks', { method: 'POST', body: JSON.stringify(body) }),
  memories: (q = '') => req<{ backend: string; items: Memory[] }>(`/api/memories${q ? `?q=${encodeURIComponent(q)}` : ''}`),
  deleteMemory: (id: string) => req<void>(`/api/memories/${id}`, { method: 'DELETE' }),
  cancelRun: (id: string) => req<Run>(`/api/runs/${id}/cancel`, { method: 'POST' }),
  deleteRun: (id: string) => req<void>(`/api/runs/${id}`, { method: 'DELETE' }),
  decide: (approvalId: string, approved: boolean, reason = '') =>
    req(`/api/approvals/${approvalId}`, { method: 'POST', body: JSON.stringify({ approved, reason }) }),
  pendingApprovals: () => req<{ id: string; run_id: string }[]>('/api/approvals?status=pending'),
}

export const AGENT_COLORS: Record<string, string> = {
  supervisor: '#46dfa8',
  research: '#38bdf8',
  coding: '#a78bfa',
  analysis: '#f472b6',
  writing: '#60a5fa',
  reviewer: '#e879f9',
  task: '#7cedc4',
  output: '#7cedc4',
}
export const agentColor = (id: string | null | undefined) => (id && AGENT_COLORS[id]) || '#94b8ae'

export function fmtDuration(seconds: number): string {
  if (!isFinite(seconds) || seconds < 0) return '—'
  const s = Math.round(seconds)
  return s < 60 ? `${s}s` : `${Math.floor(s / 60)}m ${s % 60}s`
}

export const fmtTime = (ts: number) =>
  new Date(ts * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' })
