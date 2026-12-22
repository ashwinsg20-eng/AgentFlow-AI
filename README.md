# AgentFlow AI

AgentFlow AI is a local, multi-user, multi-agent orchestration app. A **Supervisor** plans each task as a
dependency graph and hands the steps to **Research, Coding, Analysis and Writing** agents. Independent steps run
in parallel, limited by free RAM. An evidence-based **Reviewer** checks the deliverable with measurable tests
before it is accepted.

Everything runs on your own machine: the models come from a local Ollama, the vector index is a local Qdrant,
and there are no paid APIs. Web search and code execution never happen without a human approving them first.

| Part | Stack | Port |
| --- | --- | --- |
| Frontend | React 19, TypeScript, Tailwind CSS 4, React Flow 13, Motion for React 15, Vite 8 | **5176** |
| Backend | FastAPI, LangGraph 1.3 + SQLite checkpoints, SQLite, httpx | **8788** |
| Models | Ollama: `qwen2.5:1.5b` (Fast), `qwen2.5:3b` (Quality), `nomic-embed-text` (memory) | 11434 |
| Memory index | Qdrant 1.20 (AgentFlow's own binary and storage) | 6343 |

![AgentFlow workspace: sidebar, live workflow canvas and agent inspector](docs/screenshots/1440_workspace.png)

| Opening | Sign-in | Evaluation | Phone |
| --- | --- | --- | --- |
| ![intro](docs/screenshots/intro.png) | ![login](docs/screenshots/1440_login.png) | ![evaluation](docs/screenshots/1440_evaluation.png) | ![mobile workspace](docs/screenshots/390_workspace.png) |

---

## Interface

- **Opening:** a 3-second animated logo reveal (ripple rings, particles forming the agent network, staggered
  wordmark). It plays once per browser tab session and can be skipped with the button, Esc, Enter or a click.
  It never plays with *reduce motion* on.
- **Workspace:** three panels.
  - **Left:** collapsible navigation, search, and the Agents and Tools sections.
  - **Centre:** the React Flow canvas: draggable agent nodes, zoom and pan, a minimap, and reset or fit to
    view.
  - **Right:** the inspector, with tabs:
    - *Agent*: settings and per-step status.
    - *Run*: progress and streaming logs.
    - *Output*: the answer, citations and step outputs.
    - Approval cards appear above the tabs.
- **Connections** are custom SVG edges whose state comes only from the run's real plan-step status and event
  stream:
  - *idle*: still.
  - *planned*: dashed.
  - *running*: flowing gradient dashes, particles and a travelling arrowhead.
  - *approval*: amber pulse.
  - *done*: green.
  - *failed*: red.
  - Dependency edges show sequential steps; parallel steps fan out from the supervisor. A reviewer-requested
    revision is drawn as a dashed loop back to the revised agent.
- **Animation level** (*Settings*):
  - The options are *Full*, *Reduced* and *Off*. The default follows the operating system's
    reduce-motion setting.
  - Looping animations pause while the tab is hidden.
  - The canvas uses no WebGL, video or GIFs, only CSS, SVG and Motion.
- **Pages:**
  - Workspace, Agents, History, Memory and Evaluation (with a model comparison from the real benchmarks).
  - Settings: animation, password, sign-out and system status.
  - Users (administrator only).
  - Deletions and disabling a user ask for confirmation, and results are shown as toasts.

---

## Architecture

### Components

```mermaid
flowchart LR
  subgraph Browser
    UI[React UI<br/>dashboard · graph · logs · approvals]
  end
  subgraph "Vite preview :5176"
    P[static build + /api proxy]
  end
  subgraph "FastAPI :8788"
    A[auth · sessions · per-user scoping]
    R[RunManager<br/>queue · approvals · recovery]
    G[LangGraph StateGraph]
    T[tools: calculator · web_search · wikipedia · run_python]
    V[validators · citation verifier · formula checks]
  end
  UI -- "HTTP + SSE (cookie)" --> P --> A --> R --> G
  G --> T
  G --> V
  G -- chat / embeddings --> O[(Ollama :11434)]
  R -- runs, events, users, memories --> S[(SQLite<br/>agentflow.db)]
  G -- checkpoints --> C[(SQLite<br/>checkpoints.db)]
  R -- vectors --> Q[(Qdrant :6343)]
  T -- "approved only" --> W{{public https web}}
  T -- "approved only" --> X[[AppContainer + Job Object sandbox]]
```

### Orchestration graph

```mermaid
flowchart LR
  START((start)) --> SUP[supervisor<br/>DAG plan + repairs]
  SUP --> SCH{scheduler}
  SCH -- "ready steps (Send, RAM-limited)" --> WRK[worker × N<br/>calculator phase · draft · citations]
  WRK --> SCH
  SCH -- "tool request" --> APR[approval<br/>interrupt → human]
  APR --> SCH
  SCH -- "all steps done" --> REV[reviewer<br/>measurable checks]
  REV -- "rejected, 1 revision" --> SCH
  REV --> FIN[finalize<br/>sources · code]
  SCH -- "no reviewer" --> FIN
  FIN --> END((end))
```

LangGraph saves the state after every super-step, so a run survives a backend crash or restart. It resumes
from its last checkpoint and is never re-planned.

### Approved tool call (web research)

```mermaid
sequenceDiagram
  participant W as research worker
  participant G as graph (approval node)
  participant U as user (browser)
  participant DB as SQLite
  participant Web as public web
  W->>G: search_query (pending action)
  G->>DB: approval row (pending), run paused, clock paused
  G-->>U: SSE approval_required
  U->>DB: POST /api/approvals/{id} (owner only)
  DB-->>G: resume
  G->>DB: verify row approved + matches step/tool/payload, tool still allowed, payload re-validated
  G->>DB: at-most-once ledger claim
  G->>Web: DuckDuckGo HTML → fetch top pages (SSRF-safe, https only)
  Web-->>G: page text (instruction-like text removed, fenced as untrusted)
  G->>W: answer from sources with [n] citations
  G->>G: verify every cited sentence against its source
```

---

## Setup

**Requirements:**
- Windows 10 or 11. The code sandbox uses Windows AppContainer; on other systems code execution stays
  disabled.
- 16 GB RAM is recommended.
- Python 3.12+ (tested on 3.14).
- Node.js 20+ (tested on 24).
- [Ollama](https://ollama.com).

```powershell
# 1. Models (skip any you already have)
ollama pull qwen2.5:1.5b        # Fast preset (≈1 GB)
ollama pull qwen2.5:3b          # Quality preset (≈2 GB, optional)
ollama pull nomic-embed-text    # long-term memory embeddings

# 2. Backend
cd backend
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt        # requirements-dev.txt for tests
cd ..

# 3. Qdrant (official release into backend\vendor\qdrant; memory falls back to SQLite without it)
.\scripts\install_qdrant.ps1

# 4. Frontend
cd frontend; npm install; cd ..

# 5. Start (checks RAM, Ollama and ports, builds the UI, starts backend + Qdrant + UI)
.\start.ps1
```

Open **http://127.0.0.1:5176**:
- **First start:** create the administrator account. It takes ownership of any data created before
  accounts existed.
- **More users:** the administrator adds them under *Users*. Each user sees only their own runs,
  logs, approvals, memories and benchmarks.
- **Model preset:** choose *Fast* or *Quality* in the Workspace command bar. *Allow tool requests* lets agents ask for
  web search or code execution, and every such request waits for your approval.

Settings are in `backend/app/config.py`. Each one can be overridden with an `AGENTFLOW_*` environment
variable, for example `AGENTFLOW_COOKIE_SECURE=1` behind HTTPS, or `AGENTFLOW_CORS` for a different UI
origin.

---

## Tests

```powershell
cd backend
.\.venv\Scripts\python -m pytest tests -q          # 71 tests: unit, integration, real model, live web
.\.venv\Scripts\python -m pip install -r requirements-dev.txt
.\.venv\Scripts\python -m pytest tests_e2e -q      # 12 browser end-to-end tests (installed Edge/Chrome)
```

- **`tests/`** covers the sandbox escape probes, the code and calculator policies, plan repair, parallel
  scheduling, checkpoint restart recovery (by killing a real process), the at-most-once tool ledger,
  deadlines, memory persistence across restarts, and authentication: lockout, session revocation,
  cross-account 404s and the Origin check. It also covers unsafe URLs and redirects, prompt-injection
  neutralisation, approval integrity (4 tampering cases), research and final-answer citation verification,
  formula validation, presets, and a live approved web-research run on the real model.
- **`tests_e2e/`** drives the production UI in a real browser against an isolated stack: a temporary
  database and Qdrant, with the backend on 8797 and the UI on 5187. Your data and ports are untouched.
  The tests cover:
  - first-run setup, sign-out, wrong password and sign-in
  - preset list
  - a Quality-preset run whose memory then shows up and can be searched
  - web research, approved from the approval card, with verified final-answer citations
  - cancellation
  - two-browser account isolation
  - killing and restarting the backend mid-run while the open page recovers on its own
  - horizontal-overflow checks at 390, 820 and 1440 px on every page, including:
    - the mobile drawer
    - the canvas fitting the whole graph
    - the minimap only on wide canvases
  - the animations following real state:
    - an amber edge and an awaiting node during a real approval
    - particles only on edges whose step is actually running
    - everything still after completion
    - nothing moving when the animation level is *Off*
  - the intro playing once per session, being skippable and ending on its own
  - reduce-motion: no intro, looping animations paused, pause on a hidden tab

---

## Benchmark

```powershell
cd backend   # the AgentFlow server must be stopped for the CLI (or use Evaluation → Run benchmark)
.\.venv\Scripts\python scripts\run_benchmark.py --suite core holdout --model qwen2.5:1.5b qwen2.5:3b
```

The benchmark has two suites of 8 tasks each, two per category (research, coding, analysis, writing).
Grading is fully deterministic: string and number checks, word, line and bullet limits, and the extracted
function run against unit tests in the sandbox. Benchmark runs disable tools and memory, so research
answers come from the model's own knowledge and no approvals are needed.

- **core:** the original suite. The formula-reference checks and several validators were built while
  looking at these tasks, so core scores are optimistic.
- **holdout:** written afterwards and never used to tune prompts, checks or formulas, so it measures
  generalisation. Its question shapes differ from core: unit-price scaling, harmonic average speed, exact
  line counts, bullet limits, and two new functions.

<!-- BENCH:START -->
**Results** (22 Dec 2026; this release; same code for all four runs; CPU only; tools and memory off):

| Model | Suite | Passed | Check score | Avg time / task | LLM calls | Reviewer agreement with grader |
| --- | --- | --- | --- | --- | --- | --- |
| qwen2.5:1.5b (Fast) | core | **7/8** (88%) | 0.96 | 90 s | 65 | 0.75 |
| qwen2.5:1.5b (Fast) | holdout | **5/8** (63%) | 0.63 | 63 s | 55 | 0.63 |
| qwen2.5:3b (Quality) | core | **5/8** (63%) | 0.77 | 119 s | 36 | 0.75 |
| qwen2.5:3b (Quality) | holdout | **6/8** (75%) | 0.81 | 126 s | 44 | 0.38 |

Every failure was checked by hand. All of them are real model errors, not grader errors:

| Model | Failed tasks |
| --- | --- |
| 1.5B, core | apology email had 179 words (limit 150) |
| 1.5B, holdout | `second_largest([7,7,7])` returned 7 instead of None; average speed given as 60 km/h instead of 48 (divided by 4 h, not 5 h); exercise benefits written as a paragraph, not bullets |
| 3B, core | omitted the 1927 parliament year; `is_palindrome` imported `unicodedata`, which the sandbox allow-list refuses; Subject line placed inside a Markdown table |
| 3B, holdout | *Pride and Prejudice* dated 1796 instead of 1813; 18 pens priced at $23.94 instead of $24 (rounded the unit price first) |

How to read this:
- **Generalisation:** the formula checks did not help on the holdout analysis tasks. On average speed,
  the 1.5B model's calculator step computed only the total distance. On pen pricing, the 3B model
  rounded too early. Their question shapes have no reference formula, so only the grounding check
  applied.
- **Holdout is the honest figure:** core pass rates are inflated by the tuning described above. Holdout is
  the better estimate of how the app does on new tasks: 63–75% with 8 tasks per suite.
- **Fast vs Quality:** with 8 tasks per suite, one task is 12.5 points, and the earlier core runs on
  previous code gave 1.5B 5/8 and 3B 6/8. The two models are therefore **not separable** on these
  sample sizes: over all 16 tasks, Fast passed 12 and Quality 11.
- **Speed:** Fast is consistently about 1.6× faster per task.
- **Reviewer agreement:** with tools off, factual mistakes are invisible to the reviewer's deterministic
  checks, so it approved some wrong answers. On the 3B holdout run, its verdict matched the grader on
  only 3 of 8 tasks. Reviewer approval is therefore not a measure of correctness; the Evaluation page
  shows both figures separately.
<!-- BENCH:END -->

---

## How it works

- **Planning:** each step has `depends_on` and `success_criteria`. The plan is validated, then repaired
  deterministically:
  - invalid or forward dependencies are dropped
  - duplicates are removed
  - a coding step is added for code tasks
  - the final step is made to depend on every branch
- **Parallelism:** independent steps are fanned out with LangGraph `Send`, up to
  `min(MAX_PARALLEL_STEPS=2, (free RAM − 1500 MB) / 700 MB)`, recalculated at every dispatch. Runs
  themselves execute one at a time.
- **Calculator and formula validation:** the analysis agent lists the arithmetic it needs, and a restricted
  AST calculator computes it. Formulas are then checked against the question:
  - operands must come from the question, a standard constant, or a simple combination of those
  - for recognised question shapes, a reference formula and its assumption (such as the percentage base)
    are computed deterministically
  - on a mismatch the agent retries once; if it is still wrong, the reference value becomes
    authoritative, and the answer must state the assumption
- **Web research and citations:** the research agent's `web_search` tool needs approval. It searches
  DuckDuckGo's HTML endpoint (free, no key), then fetches the top pages over a client that:
  - allows https on port 443 only, with no credentials in the URL
  - rejects IP-literal hosts and `localhost`, `.local` and `.internal` names
  - requires every DNS answer to be a public address
  - re-validates every redirect target (at most 3)
  - limits size and time and accepts text content types only

  Sites that refuse automated clients are skipped, never bypassed. The agent rewrites its answer from the
  fetched text with `[n]` citations. **Every cited sentence, in the research step and in the final
  answer**, must be supported by its source: at least 50% of its content words, and every number it
  states. Supported sentences the model forgot to cite get their source attached by the verifier;
  unsupported cited sentences are marked *(unverified)*. The reviewer's `final_answer_citations` check is
  measurable and blocks approval. Wikipedia remains available as an alternative tool.
- **Reviewer:**
  - *Deterministic checks:* non-empty, not a plan, Python syntax, sandbox exit code and agent-written unit
    tests, the task's word, paragraph, phrase, format and first-line constraints, recomputed `a op b = c`
    equations, calculator values present, `formula_matches_question`, and citations.
  - *Criteria:* the model must quote evidence for each criterion, and a quote counts only if it really
    appears in the deliverable or the sources.
  - *Decision:* any failed measurable check rejects. Static checks alone never approve.
- **Memory:** completed runs become an outcome summary, plus a "lesson" when the reviewer found problems.
  They are embedded locally, stored in SQLite, and indexed in Qdrant with an owner filter. Recall
  re-checks the owner against SQLite, and falls back to SQLite cosine similarity if Qdrant is down.
- **Code execution:** runs only after approval, and only when a startup self-test proves every escape
  probe is blocked. It runs inside a Windows **AppContainer** with no network capability, plus a **Job
  Object** (256 MB, CPU-time cap, one process, no UI, child processes blocked), under an AST allow-list.
- **Reliability:**
  - wall-clock deadlines survive restarts
  - approval waits pause the clock
  - an at-most-once ledger prevents duplicate tool actions after a crash
  - the UI's event stream sends heartbeats and reconnects on its own after a backend restart
  - Windows is kept awake while runs execute
- **Security model:**
  - passwords are hashed with scrypt (N=2^14, per-user salt); the minimum length is 10 and the password
    can't contain the username
  - session tokens are random and live in an HttpOnly, SameSite=Strict cookie; only their SHA-256 is stored
  - sessions expire after 7 days, or after 24 hours idle
  - there is sign-out and sign-out-everywhere, and changing the password revokes all other sessions
  - five failed logins lock the account for 15 minutes, and there is a per-address limit
  - state-changing requests from a foreign `Origin` are refused
  - every object is scoped to its owner, and another user's object returns 404
  - agents, users and the sandbox self-test are admin-only
  - untrusted text (web pages, memories, other agents' output) has instruction-like passages removed and
    is fenced as data; it can never trigger a tool, because every tool run needs a matching approval row
  - rendered links are https-only, and raw HTML is never rendered

---

## Known limitations

<!-- LIMITS:START -->
- **Accuracy:**
  - The small local models still get roughly 1 in 4 unseen tasks wrong: wrong facts and dates,
    arithmetic reasoning errors, and ignored format instructions.
  - Without web search, the reviewer can't detect factual errors.
  - Formula reference checks exist only for a few question shapes (series change, monthly vs yearly
    pricing, change from A to B). Other word problems only get the grounding check.
- **Citation verification is lexical:**
  - It checks word overlap and numbers, not meaning. A sentence whose subject is only "it", or that
    reverses a relation, can pass if the source uses the same words.
  - Sentences in the final answer that carry no citation and match no source are not flagged.
  - At least one verified citation is required, which can make answers that mix sourced and non-sourced
    content fail review.
- **Web research:**
  - Search depends on DuckDuckGo's HTML endpoint, and its page layout can change.
  - Sites that block automated clients (for example Britannica) are skipped, so some results go unused.
  - The research step uses at most 3 fetched pages, of about 4,000 characters each.
- **Prompt-injection filtering is pattern-based:** a novel phrasing can get through. That text still
  cannot run tools without your approval, but it could still bias the answer's wording.
- **Benchmark:** 8 tasks per suite give wide confidence intervals; differences of one or two tasks are
  noise. Benchmark runs disable tools, so web research and code execution are covered by the test suites
  instead.
- **Accounts:**
  - There is no email-based password reset, because the app is local-only. An administrator can disable
    users and create new ones; a lost administrator password has to be reset in the database.
  - Agent configuration is shared by all users.
  - The Secure cookie flag is off by default, for plain-HTTP localhost.
- **Platform and capacity:**
  - The code sandbox is Windows-only. On other systems code execution stays disabled.
  - Runs execute one at a time, and a run takes 1–2 minutes on CPU, so other users' runs wait in the
    queue.
- **UI:**
  - The run view streams live and reconnects after a backend restart. The sidebar's status and
    pending-approval badge refresh by polling every 5 seconds, and not while the tab is hidden.
  - On phones the workflow graph is fitted small; it can be zoomed and panned.
  - Node positions you drag are kept only until the page is reloaded.
  - The JavaScript bundle is about 720 kB (about 230 kB gzipped), because React Flow and Motion are in
    one chunk.
<!-- LIMITS:END -->
