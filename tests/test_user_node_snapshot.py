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

Pipeline (all IntBox {value:int}): trg (shared intbox_trigger, {value: 5}) -> p
(Processor, doubles — the ONLY per-test node row, since it's the one we mutate/delete
while paused) -> s (shared count_sink).

Frozen `p` doubles → count 10. If a mid-run edit to `p` (×100) or a mid-run DELETE of
`p` leaked into the run, we'd see 500 / a failure instead.

Needs the full stack up (`make up`, sandbox image built): app + worker + temporal +
minio. Skips if the app is unreachable.
"""


from tests import live
from tests.live import uid as _u, post as _post

pytestmark = live.skip_if_offline


# The row we mutate: the FROZEN body doubles.
DOUBLE_CODE = "def run(default, configs):\n    return {'default': {'value': default['value'] * 2}}\n"
# What we try (and must fail) to sneak in mid-run: ×100.
HUNDRED_CODE = "def run(default, configs):\n    return {'default': {'value': default['value'] * 100}}\n"


def _build_stack(c, intbox_trigger, intbox_proc_contract, count_sink) -> tuple[str, dict]:
    """Create the per-test doubler node + graph for the pin pipeline. Returns
    (graph_id, meta) where meta carries the doubler's DB id + name + contract so a test
    can PUT/DELETE it. Trigger, sink, and the doubler's contract are shared catalog
    types — the doubler itself must be a fresh row because the test mutates it."""
    proc_n = _u("pin_doubler")
    proc = _post(c, "/nodes/", {"name": proc_n, "type": "Processor",
                                "contract": intbox_proc_contract, "code_submission": DOUBLE_CODE})
    assert proc["valid"]

    graph = {
        "name": _u("pin_pipeline"),
        "nodes": {
            "trg": {"id": "trg", "type": intbox_trigger},
            "p":   {"id": "p",   "type": proc_n},
            "s":   {"id": "s",   "type": count_sink},
        },
        "edges": [
            {"from_node_id": "trg", "from_slot": "default", "to_node_id": "p", "to_port": "default"},
            {"from_node_id": "p",   "from_slot": "default", "to_node_id": "s", "to_port": "default"},
        ],
    }
    created = _post(c, "/graphs/", graph)
    assert created["valid"] is True, created["validation_errors"]
    return created["id"], {"proc": proc_n, "proc_id": proc["id"], "proc_contract": intbox_proc_contract}


def _start_paused_before_doubler(c, graph_id: str) -> str:
    """Start the run, soft-pause it, and return the workflow id once it's holding with
    the doubler NOT yet run — the window in which a DB mutation must not leak in."""
    workflow_id = live.start_run(graph_id)
    live.pause_run(workflow_id)  # sandbox nodes take seconds — the signal lands mid-run
    status = live.poll_for_phase(workflow_id, "soft_paused", timeout=live.LOOP_POLL_TIMEOUT)
    # Guard the race: if the doubler already ran, the mutation below would prove nothing.
    assert "p" not in status.get("completed_nodes", []), status
    return workflow_id


def test_mid_run_edit_of_node_does_not_leak_into_running_graph(c, intbox_trigger, intbox_proc_contract, count_sink):
    graph_id, meta = _build_stack(c, intbox_trigger, intbox_proc_contract, count_sink)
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
    assert (status.get("result") or {}).get("s", {}).get("count") == 10, status


def test_mid_run_delete_of_node_does_not_break_running_graph(c, intbox_trigger, intbox_proc_contract, count_sink):
    graph_id, meta = _build_stack(c, intbox_trigger, intbox_proc_contract, count_sink)
    workflow_id = _start_paused_before_doubler(c, graph_id)

    # Delete the doubler entirely while paused. node_runner never touches the DB, so the
    # frozen closure still rebuilds it — the run must complete unchanged.
    assert c.delete(f"/nodes/{meta['proc_id']}").status_code == 204
    assert c.get(f"/nodes/{meta['proc_id']}").status_code == 404  # gone from the DB

    live.resume_run(workflow_id)
    status = live.poll_for_phase(workflow_id, "completed", timeout=live.LOOP_POLL_TIMEOUT)
    assert (status.get("result") or {}).get("s", {}).get("count") == 10, status
