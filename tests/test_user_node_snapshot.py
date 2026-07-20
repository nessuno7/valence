"""Snapshot-pinning for user nodes, driven ONLY through the HTTP API.

A user node's run is pinned to its START-TIME snapshot: node_runner rebuilds the node
from the frozen per-node spec shipped in the payload (built once at run start by
base_executor._node_slice from self.nodes/self.contracts/self.schemas), NEVER the DB.
So mutating — or deleting — the node's DB row mid-run must not change what an
already-started, not-yet-executed node does.

We open the mutation window with a SOFT PAUSE: the executor lets in-flight tasks finish
and then holds before dispatching the next ready batch (base_executor's main loop). That
pauses any graph without needing an extra gate node. To keep the race rigorous we assert
the doubler has NOT completed at pause time before editing/deleting it — so a lost race
fails loudly instead of passing vacuously.

Pipeline (all IntBox {value:int}, no user schemas needed):
  trg (Trigger)    -> {value: 5}
    ─► p.default
  p   (Processor)  doubles: {value: value*2}   ← the row we mutate while paused
    ─► s.default
  s   (sink)       -> terminal field {result: value}

Frozen `p` doubles → result 10. If a mid-run edit to `p` (×100) or a mid-run DELETE of
`p` leaked into the run, we'd see 500 / a failure instead.

Needs the full stack up (`make up`, sandbox image built): app + worker + temporal +
minio. Skips if the app is unreachable.
"""
import uuid

import httpx
import pytest

from tests import live

pytestmark = live.skip_if_offline


@pytest.fixture(scope="module")
def c():
    client = httpx.Client(base_url=live.BASE_URL, timeout=30.0, follow_redirects=True)
    yield client
    client.close()


def _u(prefix: str) -> str:
    # unique per call so reruns / leftover rows never collide on the name key
    return f"test_{prefix}_{uuid.uuid4().hex[:8]}"


def _post(c, path: str, body: dict) -> dict:
    r = c.post(path, json=body)
    assert r.status_code == 201, r.text
    return r.json()


# ── node bodies (run inside the sandbox) ──────────────────────────────────────
TRIGGER_CODE = "def run(configs):\n    return {'default': {'value': 5}}\n"
# The row we mutate: the FROZEN body doubles.
DOUBLE_CODE = "def run(default, configs):\n    return {'default': {'value': default['value'] * 2}}\n"
# What we try (and must fail) to sneak in mid-run: ×100.
HUNDRED_CODE = "def run(default, configs):\n    return {'default': {'value': default['value'] * 100}}\n"
SINK_CODE = "def run(default, configs):\n    return {'result': default['value']}\n"


def _build_stack(c) -> tuple[str, dict]:
    """Create contracts + nodes + graph for the pin pipeline. Returns (graph_id, meta)
    where meta carries the doubler's DB id + name + contract so a test can PUT/DELETE it."""
    trg_c, proc_c, sink_c = _u("PinTrgC"), _u("PinProcC"), _u("PinSinkC")
    assert _post(c, "/contracts/", {"name": trg_c, "input_ports": {},
                                    "output_slots": {"default": "IntBox"}, "config_schema": None})["valid"]
    assert _post(c, "/contracts/", {"name": proc_c, "input_ports": {"default": "IntBox"},
                                    "output_slots": {"default": "IntBox"}, "config_schema": None})["valid"]
    assert _post(c, "/contracts/", {"name": sink_c, "input_ports": {"default": "IntBox"},
                                    "output_slots": {}, "config_schema": None})["valid"]

    trg_n, proc_n, sink_n = _u("pin_trigger"), _u("pin_doubler"), _u("pin_sink")
    assert _post(c, "/nodes/", {"name": trg_n,  "type": "Trigger",   "contract": trg_c,  "code_submission": TRIGGER_CODE})["valid"]
    proc = _post(c, "/nodes/", {"name": proc_n, "type": "Processor", "contract": proc_c, "code_submission": DOUBLE_CODE})
    assert proc["valid"]
    assert _post(c, "/nodes/", {"name": sink_n, "type": "sink",      "contract": sink_c, "code_submission": SINK_CODE})["valid"]

    graph = {
        "name": _u("pin_pipeline"),
        "nodes": {
            "trg": {"id": "trg", "type": trg_n},
            "p":   {"id": "p",   "type": proc_n},
            "s":   {"id": "s",   "type": sink_n},
        },
        "edges": [
            {"from_node_id": "trg", "from_slot": "default", "to_node_id": "p", "to_port": "default"},
            {"from_node_id": "p",   "from_slot": "default", "to_node_id": "s", "to_port": "default"},
        ],
    }
    created = _post(c, "/graphs/", graph)
    assert created["valid"] is True, created["validation_errors"]
    return created["id"], {"proc": proc_n, "proc_id": proc["id"], "proc_contract": proc_c}


def _start_paused_before_doubler(c, graph_id: str) -> str:
    """Start the run, soft-pause it, and return the workflow id once it's holding with
    the doubler NOT yet run — the window in which a DB mutation must not leak in."""
    workflow_id = live.start_run(graph_id)
    live.pause_run(workflow_id)  # sandbox nodes take seconds — the signal lands mid-run
    status = live.poll_for_phase(workflow_id, "soft_paused", timeout=live.LOOP_POLL_TIMEOUT)
    # Guard the race: if the doubler already ran, the mutation below would prove nothing.
    assert "p" not in status.get("completed_nodes", []), status
    return workflow_id


def test_mid_run_edit_of_node_does_not_leak_into_running_graph(c):
    graph_id, meta = _build_stack(c)
    workflow_id = _start_paused_before_doubler(c, graph_id)

    # Edit the doubler's DB row to ×100 while paused. The in-flight run must ignore this —
    # it runs off the start-time snapshot, not the DB.
    r = c.put(f"/nodes/{meta['proc_id']}", json={
        "name": meta["proc"], "type": "Processor", "contract": meta["proc_contract"],
        "code_submission": HUNDRED_CODE,
    })
    assert r.status_code == 200, r.text
    assert r.json()["valid"] is True

    live.resume_run(workflow_id)  # doubler now runs: frozen body doubles 5 -> 10 (NOT 500)
    status = live.poll_for_phase(workflow_id, "completed", timeout=live.LOOP_POLL_TIMEOUT)
    assert (status.get("result") or {}).get("s", {}).get("result") == 10, status


def test_mid_run_delete_of_node_does_not_break_running_graph(c):
    graph_id, meta = _build_stack(c)
    workflow_id = _start_paused_before_doubler(c, graph_id)

    # Delete the doubler entirely while paused. node_runner never touches the DB, so the
    # frozen closure still rebuilds it — the run must complete unchanged.
    assert c.delete(f"/nodes/{meta['proc_id']}").status_code == 204
    assert c.get(f"/nodes/{meta['proc_id']}").status_code == 404  # gone from the DB

    live.resume_run(workflow_id)
    status = live.poll_for_phase(workflow_id, "completed", timeout=live.LOOP_POLL_TIMEOUT)
    assert (status.get("result") or {}).get("s", {}).get("result") == 10, status
