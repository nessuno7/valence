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


# The three user-node bodies every map-pipeline test shares (run inside the sandbox):
# trigger emits a boxed-int collection [1,2,3]; the per-element processor doubles a
# boxed int; the sink surfaces the mapped values and their sum as named terminal fields.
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


@pytest.fixture(scope="session")
def map_trigger_contract(c):
    """Empty-input → Collection[IntBox] trigger contract."""
    name = live.uid("MapTrigC")
    assert live.post(c, "/contracts/", {"name": name, "input_ports": {},
                                        "output_slots": {"default": live.COLL_INTBOX},
                                        "config_schema": None})["valid"]
    return name


@pytest.fixture(scope="session")
def intbox_proc_contract(c):
    """IntBox → IntBox processor contract (a single A→A per-element body)."""
    name = live.uid("IntBoxProcC")
    assert live.post(c, "/contracts/", {"name": name, "input_ports": {"default": "IntBox"},
                                        "output_slots": {"default": "IntBox"},
                                        "config_schema": None})["valid"]
    return name


@pytest.fixture(scope="session")
def coll_sink_contract(c):
    """Collection[IntBox] → ∅ sink contract."""
    name = live.uid("CollSinkC")
    assert live.post(c, "/contracts/", {"name": name, "input_ports": {"default": live.COLL_INTBOX},
                                        "output_slots": {}, "config_schema": None})["valid"]
    return name


@pytest.fixture(scope="session")
def coll_trigger(c, map_trigger_contract):
    """User Trigger emitting Collection[IntBox] [1,2,3]."""
    name = live.uid("coll_trigger")
    assert live.post(c, "/nodes/", {"name": name, "type": "Trigger", "contract": map_trigger_contract,
                                    "code_submission": _COLLECTION_TRIGGER_CODE})["valid"]
    return name


@pytest.fixture(scope="session")
def intbox_doubler(c, intbox_proc_contract):
    """User Processor doubling an IntBox — the per-element map body."""
    name = live.uid("intbox_doubler")
    assert live.post(c, "/nodes/", {"name": name, "type": "Processor", "contract": intbox_proc_contract,
                                    "code_submission": _DOUBLE_CODE})["valid"]
    return name


@pytest.fixture(scope="session")
def coll_sink(c, coll_sink_contract):
    """User sink surfacing {doubled, total} from a Collection[IntBox]."""
    name = live.uid("coll_sink")
    assert live.post(c, "/nodes/", {"name": name, "type": "sink", "contract": coll_sink_contract,
                                    "code_submission": _COLLECTION_SINK_CODE})["valid"]
    return name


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
