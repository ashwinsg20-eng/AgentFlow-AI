import os
import tempfile
from pathlib import Path

# Isolated database, checkpoints and Qdrant instance for tests; set before app modules are imported.
_tmp = Path(tempfile.mkdtemp(prefix="agentflow_test_"))
os.environ["AGENTFLOW_DB"] = str(_tmp / "test.db")
os.environ["AGENTFLOW_CHECKPOINT_DB"] = str(_tmp / "checkpoints.db")
os.environ["AGENTFLOW_QDRANT_URL"] = "http://127.0.0.1:6353"
os.environ["AGENTFLOW_QDRANT_STORAGE"] = str(_tmp / "qdrant")
os.environ["AGENTFLOW_QDRANT_COLLECTION"] = "agentflow_test"
os.environ.setdefault("AGENTFLOW_MAX_PLAN_STEPS", "3")  # keep real-LLM tests short
os.environ.setdefault("AGENTFLOW_MAX_REVISIONS", "0")
os.environ.setdefault("AGENTFLOW_NUM_PREDICT", "500")
TMP_DIR = _tmp
TEST_PASSWORD = "correct-horse-battery-1"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402


@pytest.fixture(scope="session")
def client():
    from app import isolation, memory
    from app.main import app
    with TestClient(app) as c:
        isolation.self_test()          # make sure the sandbox state is known before tests use it
        memory.start_qdrant()
        r = c.post("/api/auth/setup", json={"username": "tester", "password": TEST_PASSWORD})
        assert r.status_code == 200, r.text
        yield c
    memory.stop_qdrant()


def http_session(base: str):
    """Signed-in httpx client for a backend started as a separate process (setup on first use)."""
    import httpx
    c = httpx.Client(base_url=base, timeout=30)
    st = c.get("/api/auth/status").json()
    r = c.post("/api/auth/setup" if st["setup_required"] else "/api/auth/login",
               json={"username": "tester", "password": TEST_PASSWORD})
    r.raise_for_status()
    return c
