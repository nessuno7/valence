import os
import uuid
import httpx
import pytest
from unittest.mock import AsyncMock, MagicMock, patch
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from temporalio.client import WorkflowExecutionStatus

from app.db.models import Base
from app.db.session import get_db
from app.main import app
from app.workflow_engine.engine.graph_executor import GraphExecutor
from tests import live


# ── live-stack HTTP client + shared user-node catalog ────────────────────────
# The integration test modules all drive the real API over one httpx client and
# used to each declare their own `c` fixture plus re-register an identical set of
# collection-map building blocks. `c` is now session-wide, and the catalog below
# registers those blocks ONCE per run; a test references them by name in its graph
# (see live.uid / live.post for the create helpers).
@pytest.fixture(scope="session")
def c():
    client = httpx.Client(base_url=live.BASE_URL, timeout=30.0, follow_redirects=True)
    yield client
    client.close()


# Row names kept in the DB across runs: the reusable building blocks the catalog and the
# stable-named per-module fixtures register. Everything else a run creates is ephemeral —
# per-run graphs, and the uuid-named rows the CRUD/validation API tests spin up and never
# wire into a runnable graph (their `track` fixture deletes nothing on purpose).
_KEEP_PREFIX = "shared_"


@pytest.fixture(scope="session", autouse=True)
def _reap_ephemeral_rows():
    """At the END of the whole session, delete every ephemeral row the run left behind,
    keeping only the reusable `shared_*` catalog. Graphs are all disposable run artifacts
    (deleted wholesale); schemas/contracts/nodes are deleted unless stably named. Runs
    only against the live stack — a no-op when the app is unreachable (unit-only runs).

    Set KEEP_TEST_ROWS=1 to skip the whole teardown and leave the run's graphs (and every
    other row it created) in the DB for inspection — `make test KEEP_TEST_ROWS=1`. The
    next run's DB reset clears them, so nothing accumulates across runs."""
    yield
    if os.getenv("KEEP_TEST_ROWS"):
        return
    if not live.app_reachable():
        return
    with httpx.Client(base_url=live.BASE_URL, timeout=30.0, follow_redirects=True) as client:
        # dependency order: graphs reference nodes → contracts → schemas.
        for path, keep in (("/graphs/", False), ("/nodes/", True),
                           ("/contracts/", True), ("/schemas/", True)):
            try:
                rows = client.get(path).json()
            except Exception:
                continue
            for r in rows:
                if keep and (r.get("name") or "").startswith(_KEEP_PREFIX):
                    continue
                try:
                    client.delete(f"{path}{r['id']}")
                except Exception:
                    pass  # best-effort teardown — never fail the run on cleanup


# ── shared node/contract/schema catalog ──────────────────────────────────────
# Every building block below has a STABLE name (no uuid). The create routers 409 on a
# duplicate name, so `live.ensure` creates each exactly once — the FIRST time any run
# needs it — and every later run and every test just references it by that fixed name.
# A node type is a template: one registered type backs a node in as many graphs as you
# like. So when two tests need the same shape (same ports/slots/config, same code), they
# share ONE catalog entry here instead of each POSTing its own uuid-named copy. Add a
# shape here the moment a second test needs it; keep a per-test uuid row ONLY when the
# test mutates/deletes it or deliberately creates it broken.
_PFX = "shared_"

# node bodies (run inside the sandbox)
_COLLECTION_TRIGGER_CODE = (
    "def run(configs):\n"
    "    return {'default': {'items': [{'value': 1}, {'value': 2}, {'value': 3}]}}\n"
)
_DOUBLE_CODE = "def run(default, configs):\n    return {'default': {'value': default['value'] * 2}}\n"
_COLLECTION_SINK_CODE = (
    "def run(default, configs):\n"
    "    vals = [box['value'] for box in default['items']]\n"
    "    return {'doubled': vals, 'total': sum(vals)}\n"
)
_INT_TRIGGER_CODE = "def run(configs):\n    return {'default': {'value': 5}}\n"
_COUNT_SINK_CODE = "def run(default, configs):\n    return {'count': default['value']}\n"
# decision (UserInput): count entries equal to the runtime-supplied `decision` flag.
_DECISION_CODE = (
    "def run(default, configs):\n"
    "    decision = configs['decision']\n"
    "    return {'default': {'value': sum(1 for b in default['numeri'] if b == decision)}}\n"
)


# ── schemas (built-in dev schemas like IntBox/SingleString/FileRef need NO row —
#    they are referenced straight by name; only these user shapes need creating) ──
@pytest.fixture(scope="session")
def bool_list_schema(c):
    """{numeri: list[bool]} — the bool-list payload a counting decision node consumes."""
    return live.ensure(c, "/schemas/", {"name": _PFX + "boollist",
                                        "fields": {"numeri": {"container": "list", "arg": "bool"}}})


@pytest.fixture(scope="session")
def decision_schema(c):
    """{decision: bool} — runtime config for the counting UserInput node."""
    return live.ensure(c, "/schemas/", {"name": _PFX + "truefalse", "fields": {"decision": "bool"}})


@pytest.fixture(scope="session")
def query_config_schema(c):
    """{query: str} — the single-field config every user Database node carries."""
    return live.ensure(c, "/schemas/", {"name": _PFX + "dbqcfg", "fields": {"query": "str"}})


# ── contracts ────────────────────────────────────────────────────────────────
@pytest.fixture(scope="session")
def map_trigger_contract(c):
    """Empty-input → Collection[IntBox] trigger contract."""
    return live.ensure(c, "/contracts/", {"name": _PFX + "MapTrigC", "input_ports": {},
                                          "output_slots": {"default": live.COLL_INTBOX},
                                          "config_schema": None})


@pytest.fixture(scope="session")
def intbox_proc_contract(c):
    """IntBox → IntBox processor contract (a single A→A per-element body)."""
    return live.ensure(c, "/contracts/", {"name": _PFX + "IntBoxProcC",
                                          "input_ports": {"default": "IntBox"},
                                          "output_slots": {"default": "IntBox"},
                                          "config_schema": None})


@pytest.fixture(scope="session")
def coll_sink_contract(c):
    """Collection[IntBox] → ∅ sink contract."""
    return live.ensure(c, "/contracts/", {"name": _PFX + "CollSinkC",
                                          "input_ports": {"default": live.COLL_INTBOX},
                                          "output_slots": {}, "config_schema": None})


@pytest.fixture(scope="session")
def intbox_trigger_contract(c):
    """Empty-input → IntBox trigger contract."""
    return live.ensure(c, "/contracts/", {"name": _PFX + "IntTrigC", "input_ports": {},
                                          "output_slots": {"default": "IntBox"},
                                          "config_schema": None})


@pytest.fixture(scope="session")
def intbox_sink_contract(c):
    """IntBox → ∅ sink contract."""
    return live.ensure(c, "/contracts/", {"name": _PFX + "IntSinkC",
                                          "input_ports": {"default": "IntBox"},
                                          "output_slots": {}, "config_schema": None})


@pytest.fixture(scope="session")
def singlestring_trigger_contract(c):
    """Empty-input → SingleString trigger contract."""
    return live.ensure(c, "/contracts/", {"name": _PFX + "StrTrigC", "input_ports": {},
                                          "output_slots": {"default": "SingleString"},
                                          "config_schema": None})


@pytest.fixture(scope="session")
def decision_contract(c, bool_list_schema, decision_schema):
    """bool-list in → IntBox out, runtime config {decision: bool} (UserInput shape)."""
    return live.ensure(c, "/contracts/", {"name": _PFX + "DecC",
                                          "input_ports": {"default": bool_list_schema},
                                          "output_slots": {"default": "IntBox"},
                                          "config_schema": decision_schema})


@pytest.fixture(scope="session")
def fileref_sink_contract(c):
    """FileRef → ∅ sink contract."""
    return live.ensure(c, "/contracts/", {"name": _PFX + "FileSinkC",
                                          "input_ports": {"default": "FileRef"},
                                          "output_slots": {}, "config_schema": None})


# ── nodes (each references a contract above by its stable name) ───────────────
@pytest.fixture(scope="session")
def coll_trigger(c, map_trigger_contract):
    """User Trigger emitting Collection[IntBox] [1,2,3]."""
    return live.ensure(c, "/nodes/", {"name": _PFX + "coll_trigger", "type": "Trigger",
                                      "contract": map_trigger_contract,
                                      "code_submission": _COLLECTION_TRIGGER_CODE})


@pytest.fixture(scope="session")
def intbox_doubler(c, intbox_proc_contract):
    """User Processor doubling an IntBox — the per-element map body."""
    return live.ensure(c, "/nodes/", {"name": _PFX + "intbox_doubler", "type": "Processor",
                                      "contract": intbox_proc_contract,
                                      "code_submission": _DOUBLE_CODE})


@pytest.fixture(scope="session")
def coll_sink(c, coll_sink_contract):
    """User sink surfacing {doubled, total} from a Collection[IntBox]."""
    return live.ensure(c, "/nodes/", {"name": _PFX + "coll_sink", "type": "Sink",
                                      "contract": coll_sink_contract,
                                      "code_submission": _COLLECTION_SINK_CODE})


@pytest.fixture(scope="session")
def intbox_trigger(c, intbox_trigger_contract):
    """User Trigger emitting IntBox {value: 5}."""
    return live.ensure(c, "/nodes/", {"name": _PFX + "intbox_trigger", "type": "Trigger",
                                      "contract": intbox_trigger_contract,
                                      "code_submission": _INT_TRIGGER_CODE})


@pytest.fixture(scope="session")
def count_sink(c, intbox_sink_contract):
    """User sink surfacing {count: value} from an IntBox."""
    return live.ensure(c, "/nodes/", {"name": _PFX + "count_sink", "type": "Sink",
                                      "contract": intbox_sink_contract,
                                      "code_submission": _COUNT_SINK_CODE})


@pytest.fixture(scope="session")
def count_decision(c, decision_contract):
    """UserInput node counting bool-list entries equal to the runtime `decision` flag."""
    return live.ensure(c, "/nodes/", {"name": _PFX + "count_decision", "type": "UserInput",
                                      "contract": decision_contract,
                                      "code_submission": _DECISION_CODE})


@pytest.fixture(autouse=True)
def _terminate_started_workflows():
    # Live integration tests append every run they start to live.started_workflows;
    # terminate them all in teardown so none is left RUNNING on Temporal (loop /
    # user-input runs park indefinitely). A no-op for unit tests (list stays empty).
    live.started_workflows.clear()
    yield
    for workflow_id in live.started_workflows:
        live.terminate_run(workflow_id)
    live.started_workflows.clear()


@pytest.fixture
def db_engine():
    # StaticPool keeps a single connection so create_all and the session share the same in-memory DB
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    yield engine
    Base.metadata.drop_all(engine)
    engine.dispose()


@pytest.fixture
def db(db_engine):
    Session = sessionmaker(bind=db_engine)
    session = Session()
    yield session
    session.close()


@pytest.fixture
def mock_temporal():
    async def _query(q, **kw):
        if q == GraphExecutor.status:
            # Mirror the new structured shape from executor.status()
            return {
                "phase": "running",
                "pending": 0,
                "completed": 0,
                "pending_nodes": [],
                "completed_nodes": [],
                "awaiting_input": {},
                "message": "RUNNING — 0 in flight, 0 completed",
            }
        return 0

    def _make_handle(handle_id: str):
        # Build a handle that satisfies the router's terminal-status detection:
        # describe() reports RUNNING (so the router falls through to query()),
        # while result()/terminate() are awaitable no-ops. Tests that need a
        # terminal state override describe.return_value.status per-test.
        h = MagicMock()
        h.id = handle_id
        h.signal = AsyncMock()
        h.cancel = AsyncMock()
        h.terminate = AsyncMock()
        h.result = AsyncMock(return_value=None)
        h.fetch_history = AsyncMock(return_value=MagicMock(events=[]))
        h.query = _query
        desc = MagicMock()
        desc.status = WorkflowExecutionStatus.RUNNING
        h.describe = AsyncMock(return_value=desc)
        return h

    mock_handle = _make_handle("test-workflow-id")

    async def _start_workflow(*args, **kwargs):
        return _make_handle(f"test-workflow-{uuid.uuid4()}")

    mock_client = MagicMock()
    mock_client.start_workflow = AsyncMock(side_effect=_start_workflow)
    mock_client.get_workflow_handle = MagicMock(return_value=mock_handle)
    mock_client.close = AsyncMock()  # lifespan awaits close() on shutdown

    mock_describe_resp = MagicMock()
    mock_describe_resp.pollers = [MagicMock()]
    mock_client.workflow_service = MagicMock()
    mock_client.workflow_service.describe_task_queue = AsyncMock(return_value=mock_describe_resp)

    return mock_client


@pytest.fixture
def client(db, mock_temporal):
    def override_get_db():
        yield db

    app.dependency_overrides[get_db] = override_get_db

    with patch("app.main.Client.connect", AsyncMock(return_value=mock_temporal)), \
         patch("app.main.create_tables"):
        with TestClient(app) as c:
            yield c

    app.dependency_overrides.clear()


# ── Custom test-status reporting ─────────────────────────────────────────────
# Many integration tests poll a live workflow and `pytest.fail("Timed out …")`
# when it never reaches the expected state — a *timeout*, not a logic failure.
# Re-categorise those so they stand out from real assertion failures:
#   • TIMEDOUT  → bold yellow  (pytest's palette has no true "orange")
#   • SKIPPED   → yellow       (e.g. the @skip_if_offline integration tests)
# Everything else keeps pytest's default red FAILED / green PASSED rendering.
_TIMEOUT_SIGNATURES = ("Timed out", "Timeout expired", "ReadTimeout", "ConnectTimeout")


def pytest_report_teststatus(report, config):
    if report.skipped:
        # category, short letter (compact mode), (verbose word, ANSI markup)
        return "skipped", "s", ("SKIPPED", {"yellow": True})

    if report.when == "call" and report.failed:
        longrepr = str(getattr(report, "longrepr", "") or "")
        if any(sig in longrepr for sig in _TIMEOUT_SIGNATURES):
            return "timedout", "T", ("TIMEDOUT", {"yellow": True, "bold": True})

    return None  # fall back to pytest's default handling
