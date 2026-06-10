import uuid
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
from app.workflow_engine.engine.executor import GrapExecutor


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
    mock_handle = MagicMock()
    mock_handle.id = "test-workflow-id"
    mock_handle.signal = AsyncMock()
    mock_handle.cancel = AsyncMock()
    mock_handle.fetch_history = AsyncMock(return_value=MagicMock(events=[]))

    async def _query(q, **kw):
        if q == GrapExecutor.status:
            # Mirror the new structured shape from executor.status()
            return {
                "phase": "running",
                "pending": 0,
                "completed": 0,
                "pending_nodes": [],
                "completed_nodes": [],
                "message": "RUNNING — 0 in flight, 0 completed",
            }
        return 0

    mock_handle.query = _query

    async def _start_workflow(*args, **kwargs):
        h = MagicMock()
        h.id = f"test-workflow-{uuid.uuid4()}"
        h.signal = AsyncMock()
        h.cancel = AsyncMock()
        h.fetch_history = AsyncMock(return_value=MagicMock(events=[]))
        h.query = _query
        return h

    mock_client = MagicMock()
    mock_client.start_workflow = AsyncMock(side_effect=_start_workflow)
    mock_client.get_workflow_handle = MagicMock(return_value=mock_handle)
    mock_client.close = AsyncMock()  # lifespan awaits close() on shutdown

    mock_describe_resp = MagicMock()
    mock_describe_resp.pollers = [MagicMock()]
    mock_client.service_client = MagicMock()
    mock_client.service_client.describe_task_queue = AsyncMock(return_value=mock_describe_resp)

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
