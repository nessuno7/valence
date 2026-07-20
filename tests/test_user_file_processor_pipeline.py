"""End-to-end user file-processing pipeline, driven through the HTTP API.

Uploads a real .csv, runs it through a USER-DEFINED file processor that loads it as a
pandas DataFrame, filters rows, and emits a new file, then a USER-DEFINED sink that
reads the filtered file back as a DataFrame and surfaces its columns. Both file-aware
nodes are bound to the NON-default "MinIO — bucket B" store — and so is the graph
overall — so every read/write/intermediate lives in bucket B, never the default bucket.

Pipeline (file trigger -> file processor -> file sink):
  trg  (v1_file_trigger)              -> emits the uploaded FileRef (tfile1.csv)
  proc (user "File" node)             -> DataFrame in, keeps rows where number > 10,
                                         DataFrame out (a NEW derived file)          -> FileRef
  sink (user "sink" node, store bind) -> DataFrame in, prints the remaining columns  (terminal)

tfile1.csv carries number 6..15, so `> 10` keeps 11,12,13,14,15 (5 rows).

Also asserts intermediate cleanup: the processor's derived file is written under the
run's `runs/{workflow_id}/` prefix in bucket B, and the engine's end-of-run cleanup
(cleanup_run_files) must delete it. We verify nothing is left under that prefix after
completion. (Intermediates live only in the object store — derived files get no
cloud_files DB row — so this is the store-level analog of "deleted from the db".)

Runs against the live stack over HTTP: the upload goes through the presigned URL (the
browser-facing endpoint), so run it where that endpoint resolves — the host, via
`make venv-test` (localhost:9000), after `make seed-all` has registered the
"MinIO — bucket B" binding. Skips if the app is unreachable or that binding is absent.
"""
import uuid
from pathlib import Path

import httpx
import pytest

from tests import live
from app.core.config import settings
from app.workflow_engine.bindings.cloud_store import ObjectStore

pytestmark = live.skip_if_offline

BUCKET_B_NAME = "MinIO — bucket B"     # registered by scripts/seed_cloud_services.py (make seed-all)
CSV_PATH = Path(__file__).parent / "test-files" / "tfile1.csv"


@pytest.fixture(scope="module")
def c():
    client = httpx.Client(base_url=live.BASE_URL, timeout=30.0, follow_redirects=True)
    yield client
    client.close()


def _u(prefix: str) -> str:
    return f"test_{prefix}_{uuid.uuid4().hex[:8]}"


def _post(c, path: str, body: dict) -> dict:
    r = c.post(path, json=body)
    assert r.status_code == 201, r.text
    return r.json()


def _bucket_b(c) -> dict:
    """The seeded 'MinIO — bucket B' cloud binding (id + bucket name), or skip if it
    isn't there (i.e. `make seed-all` hasn't run)."""
    r = c.get("/resources/cloud-services")
    assert r.status_code == 200, r.text
    for s in r.json():
        if s["name"] == BUCKET_B_NAME:
            return s
    pytest.skip(f"cloud binding {BUCKET_B_NAME!r} not registered — run `make seed-all`")


def _store_for(bucket: str) -> ObjectStore:
    """A direct ObjectStore for `bucket`, built from S3_* settings against the
    browser-facing endpoint (localhost) so it works from the host test runner. Used
    only to verify intermediate cleanup — the run itself uses the graph binding."""
    return ObjectStore(
        endpoint_url=settings.s3_public_endpoint_url or settings.s3_endpoint_url,
        access_key_id=settings.s3_access_key,
        secret_access_key=settings.s3_secret_key,
        region_name=settings.s3_region,
        bucket=bucket,
    )


def _upload_csv(c, graph_id: str, node_id: str, path: Path, expected_bucket: str) -> None:
    """Real 3-step upload: presign (reserve pending row + key) -> PUT the bytes to the
    presigned URL (what the browser does) -> complete (server verifies + marks
    'uploaded'). Must resend the signed Content-Type or MinIO rejects the PUT."""
    data = path.read_bytes()
    body = {"filename": path.name, "content_type": "text/csv", "size_bytes": len(data)}
    r = c.post(f"/graphs/{graph_id}/nodes/{node_id}/files:presign", json=body)
    assert r.status_code == 201, r.text
    pres = r.json()
    assert pres["bucket"] == expected_bucket, pres     # upload lands in bucket B, not default
    put = httpx.put(pres["upload_url"], content=data, headers={"Content-Type": "text/csv"})
    assert put.status_code in (200, 204), put.text
    r = c.post(f"/graphs/{graph_id}/nodes/{node_id}/files/{pres['file_id']}:complete")
    assert r.status_code == 200, r.text


# ── node bodies (run inside the sandbox; file ports arrive as pandas DataFrames) ──
# processor: keep the rows whose `column` exceeds `threshold`; return a DataFrame,
# which the sandbox writes and turns into a new derived FileRef automatically.
PROC_CODE = (
    "def run(default, configs):\n"
    "    col = configs['column']\n"
    "    return {'default': default[default[col] > configs['threshold']]}\n"
)
# sink: terminal — surface the remaining columns and the numbers that survived.
SINK_CODE = (
    "def run(default, configs):\n"
    "    return {\n"
    "        'columns': list(default.columns),\n"
    "        'row_count': int(len(default)),\n"
    "        'numbers': [int(x) for x in default['number']],\n"
    "    }\n"
)


def test_user_file_processor_pipeline_runs_to_completion(c):
    svc = _bucket_b(c)
    store_ref = {"kind": "s3", "alias": "store", "id": svc["id"]}

    # ── contracts (FileRef / FileFilterConfig are built-in dev schemas) ──────────
    proc_c, sink_c = _u("FileProcC"), _u("FileSinkC")
    # processor: FileRef in -> FileRef out, config = {column, threshold}.
    assert _post(c, "/contracts/", {"name": proc_c, "input_ports": {"default": "FileRef"},
                                    "output_slots": {"default": "FileRef"},
                                    "config_schema": "FileFilterConfig"})["valid"]
    # sink: single FileRef port, no slots, no config.
    assert _post(c, "/contracts/", {"name": sink_c, "input_ports": {"default": "FileRef"},
                                    "output_slots": {}, "config_schema": None})["valid"]

    # ── nodes ────────────────────────────────────────────────────────────────────
    proc_n, sink_n = _u("row_filter"), _u("column_sink")
    # base type "File" already declares the {"store": "s3"} binding; the sink's base
    # type "sink" does not, so it must be given one explicitly at creation.
    assert _post(c, "/nodes/", {"name": proc_n, "type": "File", "contract": proc_c,
                                "bindings_kinds": {"store": "s3"}, "code_submission": PROC_CODE})["valid"]
    assert _post(c, "/nodes/", {"name": sink_n, "type": "sink", "contract": sink_c,
                                "bindings_kinds": {"store": "s3"}, "code_submission": SINK_CODE})["valid"]

    # ── graph: file trigger -> processor -> sink, whole graph bound to bucket B ───
    graph = {
        "name": _u("file_pipeline"),
        "nodes": {
            "trg":  {"id": "trg",  "type": "v1_file_trigger"},
            "proc": {"id": "proc", "type": proc_n, "config": {"column": "number", "threshold": 10}},
            "sink": {"id": "sink", "type": sink_n},
        },
        "edges": [
            {"from_node_id": "trg",  "from_slot": "default", "to_node_id": "proc", "to_port": "default"},
            {"from_node_id": "proc", "from_slot": "default", "to_node_id": "sink", "to_port": "default"},
        ],
        "resources": {"store": store_ref},   # graph store = bucket B (not the default)
    }
    created = _post(c, "/graphs/", graph)
    assert created["valid"] is True, created["validation_errors"]
    graph_id = created["id"]

    # ── upload the CSV to the file trigger, then run ─────────────────────────────
    _upload_csv(c, graph_id, "trg", CSV_PATH, expected_bucket=svc["bucket"])

    workflow_id = live.start_run(graph_id)
    status = live.poll_for_phase(workflow_id, "completed", timeout=live.LOOP_POLL_TIMEOUT)

    # filter kept number 11..15 → 5 rows; columns are unchanged by a row filter.
    sink_out = (status.get("result") or {}).get("sink", {})
    assert sink_out.get("row_count") == 5, status
    assert sorted(sink_out.get("numbers", [])) == [11, 12, 13, 14, 15], status
    assert sink_out.get("columns") == ["name", "number", "fun fact"], status

    # ── intermediates cleaned: nothing left under this run's prefix in bucket B ───
    # The processor wrote its derived file under runs/{workflow_id}/; end-of-run
    # cleanup_run_files must have deleted it. delete_prefix is idempotent and returns
    # the count it removed — 0 proves the engine already reaped every intermediate.
    store = _store_for(svc["bucket"])
    assert store.delete_prefix(f"runs/{workflow_id}/") == 0, "intermediate run files were not cleaned up"
