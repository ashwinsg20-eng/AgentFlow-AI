"""Central configuration. Every value can be overridden with an environment variable."""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, default))
    except ValueError:
        return default


DB_PATH = Path(os.getenv("AGENTFLOW_DB", str(BASE_DIR / "data" / "agentflow.db")))
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
DEFAULT_MODEL = os.getenv("AGENTFLOW_MODEL", "qwen2.5:1.5b")

# Execution limits
MAX_PLAN_STEPS = _int("AGENTFLOW_MAX_PLAN_STEPS", 4)
MAX_REVISIONS = _int("AGENTFLOW_MAX_REVISIONS", 1)
MAX_LLM_RETRIES = _int("AGENTFLOW_MAX_LLM_RETRIES", 2)  # retries after the first attempt
MAX_LLM_CALLS = _int("AGENTFLOW_MAX_LLM_CALLS", 14)
LLM_CALL_TIMEOUT_S = _int("AGENTFLOW_LLM_TIMEOUT", 240)
MAX_RUN_SECONDS = _int("AGENTFLOW_MAX_RUN_SECONDS", 1200)
APPROVAL_TIMEOUT_S = _int("AGENTFLOW_APPROVAL_TIMEOUT", 900)
RECURSION_LIMIT = 60

# Ollama generation options (kept small for low-RAM machines)
NUM_CTX = _int("AGENTFLOW_NUM_CTX", 4096)
NUM_PREDICT = _int("AGENTFLOW_NUM_PREDICT", 900)
KEEP_ALIVE = os.getenv("AGENTFLOW_KEEP_ALIVE", "10m")

# Scheduling: sequential by default
MAX_CONCURRENT_RUNS = max(1, _int("AGENTFLOW_MAX_CONCURRENT_RUNS", 1))
MIN_FREE_RAM_MB = _int("AGENTFLOW_MIN_FREE_RAM_MB", 1000)

PORT = _int("AGENTFLOW_PORT", 8788)
CHECKPOINT_DB = Path(os.getenv("AGENTFLOW_CHECKPOINT_DB", str(DB_PATH.parent / "checkpoints.db")))

# Dependency-aware parallel steps inside one run, limited by free RAM
MAX_PARALLEL_STEPS = max(1, _int("AGENTFLOW_MAX_PARALLEL_STEPS", 2))
RAM_PER_PARALLEL_STEP_MB = _int("AGENTFLOW_RAM_PER_STEP_MB", 700)
RAM_RESERVE_MB = _int("AGENTFLOW_RAM_RESERVE_MB", 1500)

# Long-term memory
MEMORY_ENABLED = os.getenv("AGENTFLOW_MEMORY", "1") != "0"
EMBED_MODEL = os.getenv("AGENTFLOW_EMBED_MODEL", "nomic-embed-text:latest")
QDRANT_URL = os.getenv("AGENTFLOW_QDRANT_URL", "http://127.0.0.1:6343").rstrip("/")
QDRANT_COLLECTION = os.getenv("AGENTFLOW_QDRANT_COLLECTION", "agentflow_memory")
# AgentFlow's own Qdrant install (scripts/install_qdrant.ps1); override with AGENTFLOW_QDRANT_BIN.
QDRANT_BIN = os.getenv("AGENTFLOW_QDRANT_BIN", str(BASE_DIR / "vendor" / "qdrant" / "qdrant.exe"))
QDRANT_STORAGE = Path(os.getenv("AGENTFLOW_QDRANT_STORAGE", str(DB_PATH.parent / "qdrant")))
QDRANT_AUTOSTART = os.getenv("AGENTFLOW_QDRANT_AUTOSTART", "1") != "0"
MEMORY_TOP_K = _int("AGENTFLOW_MEMORY_TOP_K", 3)
MEMORY_MIN_SCORE = float(os.getenv("AGENTFLOW_MEMORY_MIN_SCORE", "0.62"))

# Web research (DuckDuckGo HTML endpoint: free, no API key; every search needs human approval)
WEB_SEARCH_URL = os.getenv("AGENTFLOW_WEB_SEARCH_URL", "https://html.duckduckgo.com/html/")
WEB_MAX_RESULTS = _int("AGENTFLOW_WEB_MAX_RESULTS", 4)
WEB_FETCH_PAGES = _int("AGENTFLOW_WEB_FETCH_PAGES", 3)
WEB_BLOCKLIST = os.getenv("AGENTFLOW_WEB_BLOCKLIST", "").split(",")

# Model presets (both models must already be installed; nothing is downloaded)
PRESETS = {
    "fast": {"model": os.getenv("AGENTFLOW_FAST_MODEL", "qwen2.5:1.5b"), "label": "Fast",
             "description": "qwen2.5:1.5b - lowest latency"},
    "quality": {"model": os.getenv("AGENTFLOW_QUALITY_MODEL", "qwen2.5:3b"), "label": "Quality",
                "description": "qwen2.5:3b - better accuracy, ~30% slower"},
}

# Authentication
SESSION_TTL_S = _int("AGENTFLOW_SESSION_TTL", 7 * 86400)
SESSION_IDLE_S = _int("AGENTFLOW_SESSION_IDLE", 24 * 3600)
LOGIN_MAX_FAILURES = _int("AGENTFLOW_LOGIN_MAX_FAILURES", 5)
LOGIN_LOCK_S = _int("AGENTFLOW_LOGIN_LOCK", 900)
MIN_PASSWORD_LEN = _int("AGENTFLOW_MIN_PASSWORD_LEN", 10)
COOKIE_SECURE = os.getenv("AGENTFLOW_COOKIE_SECURE", "0") == "1"  # set to 1 behind HTTPS

# Tools
CODE_EXECUTION_ENABLED = os.getenv("AGENTFLOW_CODE_EXECUTION", "1") != "0"
SANDBOX_MEMORY_MB = _int("AGENTFLOW_SANDBOX_MEMORY_MB", 256)
PYTHON_TOOL_TIMEOUT_S = _int("AGENTFLOW_PY_TIMEOUT", 10)
TOOL_OUTPUT_LIMIT = 6000
CORS_ORIGINS = os.getenv(
    "AGENTFLOW_CORS", "http://localhost:5176,http://127.0.0.1:5176"
).split(",")
