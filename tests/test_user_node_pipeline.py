"""End-to-end user-node pipeline, driven ONLY through the HTTP API.

Builds a full user-defined stack via the API — schemas, contracts, and nodes (each
carrying its own `code_submission`) — wires them into a graph, runs it on the live
stack, and asserts the run completes with the expected terminal value. Every node's
code runs in the REAL Docker sandbox on the worker, so this exercises the whole
user-node path end to end: create -> validate -> instantiate -> sandbox-execute ->
route -> sink.

Pipeline (trigger -> processor -> gate -> sink):
  trigger   ()                    -> {numeri: [1,4,5,6,8,9]}     (procintinput, list[int])
  processor (numeri, condition)   -> {numeri: [n > condition]}   (procoutinput, list[bool])
  gate      (numeri: list[bool])  -> routes yes/no, value=#True  (IntBox, {value:int})
  sink      (value: int)          -> terminal message string

Schemas: procintinput {numeri: list[int]}, procoutinput {numeri: list[bool]},
cond_schema {condition: int} (shared by processor AND gate config), and the built-in
dev schema IntBox {value:int} for the gate's output slots and the sink's input.

The gate needs >=2 slots, so it has `yes`/`no` (both IntBox); both are wired to the
sink so neither is left unconnected. Data is chosen so the run deterministically takes
`yes`: numeri=[1,4,5,6,8,9], processor condition=4 -> [F,F,T,T,T,T] -> 4 True; gate
condition=2 -> 4 > 2 -> routes `yes` with value=4 -> sink prints the message.

Needs the full stack up (`make up`, sandbox image built): app + worker + temporal +
minio. Skips if the app is unreachable.
"""
import json
import time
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


# ── the four node bodies (run inside the sandbox) ─────────────────────────────
# trigger: no input ports, no config → just emits the number list on its default slot.
TRIGGER_CODE = "def run(configs):\n    return {'default': {'numeri': [1, 4, 5, 6, 8, 9]}}\n"
# processor: each number > condition becomes True, else False.
PROCESSOR_CODE = (
    "def run(default, configs):\n"
    "    condition = configs['condition']\n"
    "    return {'default': {'numeri': [n > condition for n in default['numeri']]}}\n"
)
# gate: count the Trues; if that count > condition route it to `yes`, else `no`.
GATE_CODE = (
    "def run(default, configs):\n"
    "    count = sum(1 for b in default['numeri'] if b)\n"
    "    slot = 'yes' if count > configs['condition'] else 'no'\n"
    "    return {slot: {'value': count}}\n"
)
# sink: terminal — return the message string with the incoming count.
SINK_CODE = (
    "def run(default, configs):\n"
    "    return {'message': f\"Nicola ahs seen these many Trues: {default['value']}\"}\n"
)


def test_user_node_pipeline_runs_to_completion(c):
    # ── schemas ───────────────────────────────────────────────────────────────
    procintinput, procoutinput, cond_schema = _u("procintinput"), _u("procoutinput"), _u("cond_schema")
    assert _post(c, "/schemas/", {"name": procintinput,
                                  "fields": {"numeri": {"container": "list", "arg": "int"}}})["valid"]
    assert _post(c, "/schemas/", {"name": procoutinput,
                                  "fields": {"numeri": {"container": "list", "arg": "bool"}}})["valid"]
    assert _post(c, "/schemas/", {"name": cond_schema, "fields": {"condition": "int"}})["valid"]

    # ── contracts (IntBox is a built-in dev schema {value:int}) ───────────────
    trg_c, proc_c, gate_c, sink_c = _u("TrigCnt"), _u("ProcCnt"), _u("GateCnt"), _u("SinkCnt")
    # trigger: no input, no config, default slot = procintinput (list[int]).
    assert _post(c, "/contracts/", {"name": trg_c, "input_ports": {},
                                    "output_slots": {"default": procintinput}, "config_schema": None})["valid"]
    # processor: default port procintinput -> default slot procoutinput, config cond_schema.
    assert _post(c, "/contracts/", {"name": proc_c, "input_ports": {"default": procintinput},
                                    "output_slots": {"default": procoutinput}, "config_schema": cond_schema})["valid"]
    # gate: default port procoutinput -> yes/no slots (both IntBox), config cond_schema.
    assert _post(c, "/contracts/", {"name": gate_c, "input_ports": {"default": procoutinput},
                                    "output_slots": {"yes": "IntBox", "no": "IntBox"}, "config_schema": cond_schema})["valid"]
    # sink: single default port IntBox, no slots, no config.
    assert _post(c, "/contracts/", {"name": sink_c, "input_ports": {"default": "IntBox"},
                                    "output_slots": {}, "config_schema": None})["valid"]

    # ── nodes (each carries its own sandbox code) ─────────────────────────────
    trg_n, proc_n, gate_n, sink_n = _u("trigger"), _u("num_to_boll_node"), _u("bool_list_gate"), _u("user_sink_code")
    assert _post(c, "/nodes/", {"name": trg_n,  "type": "Trigger",   "contract": trg_c,  "code_submission": TRIGGER_CODE})["valid"]
    assert _post(c, "/nodes/", {"name": proc_n, "type": "Processor", "contract": proc_c, "code_submission": PROCESSOR_CODE})["valid"]
    assert _post(c, "/nodes/", {"name": gate_n, "type": "Gate",      "contract": gate_c, "code_submission": GATE_CODE})["valid"]
    assert _post(c, "/nodes/", {"name": sink_n, "type": "sink",      "contract": sink_c, "code_submission": SINK_CODE})["valid"]

    # ── graph: trigger -> processor -> gate -> sink ───────────────────────────
    graph = {
        "name": _u("pipeline"),
        "nodes": {
            "trg":  {"id": "trg",  "type": trg_n},
            "proc": {"id": "proc", "type": proc_n, "config": {"condition": 4}},
            "gate": {"id": "gate", "type": gate_n, "config": {"condition": 2}},
            "sink": {"id": "sink", "type": sink_n},
        },
        "edges": [
            {"from_node_id": "trg",  "from_slot": "default", "to_node_id": "proc", "to_port": "default"},
            {"from_node_id": "proc", "from_slot": "default", "to_node_id": "gate", "to_port": "default"},
            {"from_node_id": "gate", "from_slot": "yes",     "to_node_id": "sink", "to_port": "default"},
            {"from_node_id": "gate", "from_slot": "no",      "to_node_id": "sink", "to_port": "default"},
        ],
    }
    created = _post(c, "/graphs/", graph)
    assert created["valid"] is True, created["validation_errors"]

    # ── run it and wait for completion ────────────────────────────────────────
    workflow_id = live.start_run(created["id"])
    status = live.poll_for_phase(workflow_id, "completed", timeout=live.LOOP_POLL_TIMEOUT)

    # 4 of the 6 numbers exceed condition=4 → gate routes "yes" (4 > 2) → sink message.
    assert "Nicola ahs seen these many Trues: 4" in json.dumps(status.get("result")), status


# ──────────────────────────────────────────────────────────────────────────────
# Second pipeline: a user LLM node fans out into TWO branches.
#
#   trg (Trigger, SingleString)                          -> emits a fixed sentence
#     ─► llm (Llm node)                                  branches into 2 slots:
#          ├─ words   (multiplesentences {items:list[str]})
#          └─ letters (multiplesentences {items:list[str]})
#   words   ─► pw (Processor: str->bool, len>3)  ─► dw (UserInput) ─► sw (sink)
#   letters ─► pl (same Processor)               ─► dl (UserInput) ─► sl (sink)
#
# The "decision" node is the plan's user-input node (base type UserInput): input
# procoutinput (list[bool]), output IntBox {value:int}, config truefalse {decision:bool}.
# Its config is NOT fixed at build time — the run PARKS awaiting input, and the test
# supplies {decision: True} to dw and {decision: False} to dl over the /input signal.
# It counts Trues when decision=True and Falses when decision=False. Reused across both
# branches, as is the str->bool processor.
#
# Reused built-in dev schemas by name: SingleString (LLM input), IntBox (decision
# output + sink input), LlmModelConfig ({model, prompt} — satisfies the Llm family's
# config check). The LLM output is non-deterministic, so we assert the run COMPLETES
# and both sinks surfaced an integer count, not the exact numbers.
# ──────────────────────────────────────────────────────────────────────────────

# trigger: no input, no config → emit a fixed sentence for the LLM to split.
LLM_TRIGGER_CODE = "def run(configs):\n    return {'default': {'sentence': 'Ada loves the quick brown fox'}}\n"
# str→bool processor: each incoming string longer than 3 chars becomes True.
LEN_GT3_CODE = (
    "def run(default, configs):\n"
    "    return {'default': {'numeri': [len(s) > 3 for s in default['items']]}}\n"
)
# decision (the user-input node): count Trues or Falses per the config `decision`.
DECISION_CODE = (
    "def run(default, configs):\n"
    "    decision = configs['decision']\n"
    "    return {'default': {'value': sum(1 for b in default['numeri'] if b == decision)}}\n"
)
# sink: terminal — surface the count.
COUNT_SINK_CODE = "def run(default, configs):\n    return {'count': default['value']}\n"


def _build_branch_stack(c) -> tuple[str, str, str, str, str]:
    """Create the user schemas, contracts and nodes for the LLM-branch pipeline and
    return the five graph-level node type names (trigger, llm, conv, decision, sink).
    Shared by the flat-graph and the subgraph-wrapped variants below."""
    # ── schemas (procoutinput/truefalse/multiplesentences are user-defined; the rest
    #    are built-in dev schemas referenced by name) ──────────────────────────────
    procoutinput, truefalse, multiplesentences = _u("procoutinput"), _u("truefalse"), _u("multiplesentences")
    assert _post(c, "/schemas/", {"name": procoutinput,
                                  "fields": {"numeri": {"container": "list", "arg": "bool"}}})["valid"]
    assert _post(c, "/schemas/", {"name": truefalse, "fields": {"decision": "bool"}})["valid"]
    assert _post(c, "/schemas/", {"name": multiplesentences,
                                  "fields": {"items": {"container": "list", "arg": "str"}}})["valid"]

    # ── contracts ─────────────────────────────────────────────────────────────
    trg_c, llm_c, conv_c, dec_c, sink_c = _u("TrigC"), _u("LlmC"), _u("ConvC"), _u("DecC"), _u("SinkC")
    # trigger: no input/config, emits a SingleString.
    assert _post(c, "/contracts/", {"name": trg_c, "input_ports": {},
                                    "output_slots": {"default": "SingleString"}, "config_schema": None})["valid"]
    # llm: SingleString in -> two multiplesentences slots (the branch), config = model+prompt.
    assert _post(c, "/contracts/", {"name": llm_c, "input_ports": {"input": "SingleString"},
                                    "output_slots": {"words": multiplesentences, "letters": multiplesentences},
                                    "config_schema": "LlmModelConfig"})["valid"]
    # str->bool processor: multiplesentences in -> procoutinput out, no config.
    assert _post(c, "/contracts/", {"name": conv_c, "input_ports": {"default": multiplesentences},
                                    "output_slots": {"default": procoutinput}, "config_schema": None})["valid"]
    # decision counter (user-input): procoutinput in -> IntBox out, runtime config = truefalse.
    assert _post(c, "/contracts/", {"name": dec_c, "input_ports": {"default": procoutinput},
                                    "output_slots": {"default": "IntBox"}, "config_schema": truefalse})["valid"]
    # sink: single IntBox port, no slots, no config.
    assert _post(c, "/contracts/", {"name": sink_c, "input_ports": {"default": "IntBox"},
                                    "output_slots": {}, "config_schema": None})["valid"]

    # ── nodes ─────────────────────────────────────────────────────────────────
    trg_n, llm_n, conv_n, dec_n, sink_n = _u("str_trigger"), _u("word_letter_llm"), _u("len_gt3"), _u("count_decision"), _u("count_sink")
    assert _post(c, "/nodes/", {"name": trg_n,  "type": "Trigger",   "contract": trg_c,  "code_submission": LLM_TRIGGER_CODE})["valid"]
    # LLM family takes no code; it needs an "llm" binding to reach a provider.
    assert _post(c, "/nodes/", {"name": llm_n,  "type": "Llm",       "contract": llm_c,  "binding_kinds": {"llm": "llm"}})["valid"]
    assert _post(c, "/nodes/", {"name": conv_n, "type": "Processor", "contract": conv_c, "code_submission": LEN_GT3_CODE})["valid"]
    assert _post(c, "/nodes/", {"name": dec_n,  "type": "UserInput", "contract": dec_c,  "code_submission": DECISION_CODE})["valid"]
    assert _post(c, "/nodes/", {"name": sink_n, "type": "sink",      "contract": sink_c, "code_submission": COUNT_SINK_CODE})["valid"]
    return trg_n, llm_n, conv_n, dec_n, sink_n


def _branch_nodes_edges(types: tuple[str, str, str, str, str]) -> tuple[dict, list]:
    # trigger -> llm ─┬─ words   -> conv(pw) -> decision(dw, UserInput) -> sink(sw)
    #                 └─ letters -> conv(pl) -> decision(dl, UserInput) -> sink(sl)
    # dw/dl carry NO config — each parks awaiting input and is fed at run time.
    trg_n, llm_n, conv_n, dec_n, sink_n = types
    nodes = {
        "trg": {"id": "trg", "type": trg_n},
        "llm": {"id": "llm", "type": llm_n, "config": {
            "model": "deepseek/deepseek-v4-flash",
            "prompt": "Split the input sentence. Put the whole words into 'words' and the "
                      "individual letters (characters, excluding spaces) into 'letters'.",
        }},
        "pw": {"id": "pw", "type": conv_n},
        "pl": {"id": "pl", "type": conv_n},
        "dw": {"id": "dw", "type": dec_n},
        "dl": {"id": "dl", "type": dec_n},
        "sw": {"id": "sw", "type": sink_n},
        "sl": {"id": "sl", "type": sink_n},
    }
    edges = [
        {"from_node_id": "trg", "from_slot": "default", "to_node_id": "llm", "to_port": "input"},
        {"from_node_id": "llm", "from_slot": "words",   "to_node_id": "pw",  "to_port": "default"},
        {"from_node_id": "llm", "from_slot": "letters", "to_node_id": "pl",  "to_port": "default"},
        {"from_node_id": "pw",  "from_slot": "default", "to_node_id": "dw",  "to_port": "default"},
        {"from_node_id": "pl",  "from_slot": "default", "to_node_id": "dl",  "to_port": "default"},
        {"from_node_id": "dw",  "from_slot": "default", "to_node_id": "sw",  "to_port": "default"},
        {"from_node_id": "dl",  "from_slot": "default", "to_node_id": "sl",  "to_port": "default"},
    ]
    return nodes, edges


def test_user_llm_branch_pipeline_runs_to_completion(c):
    nodes, edges = _branch_nodes_edges(_build_branch_stack(c))
    created = _post(c, "/graphs/", {"name": _u("llm_branch_pipeline"), "nodes": nodes, "edges": edges})
    assert created["valid"] is True, created["validation_errors"]

    # ── run it, feed each user-input node, wait for completion ─────────────────
    workflow_id = live.start_run(created["id"])

    # After the LLM splits and each branch's str->bool processor runs, dw and dl park
    # awaiting input. Feed the words branch decision=True (count Trues) and the letters
    # branch decision=False (count Falses). Generous timeout — the real model call runs
    # before either node can ask.
    live.poll_for_awaiting(workflow_id, "dw", timeout=live.LOOP_POLL_TIMEOUT)
    assert live.provide_input(workflow_id, "dw", {"decision": True}).status_code == 200
    live.poll_for_awaiting(workflow_id, "dl", timeout=live.LOOP_POLL_TIMEOUT)
    assert live.provide_input(workflow_id, "dl", {"decision": False}).status_code == 200

    status = live.poll_for_phase(workflow_id, "completed", timeout=live.LOOP_POLL_TIMEOUT)

    # Both branches ran to their sink; the exact counts depend on the model's split,
    # so we only assert each terminal surfaced an integer count.
    result = status.get("result") or {}
    assert "sw" in result and "sl" in result, result
    assert isinstance(result["sw"].get("count"), int), result["sw"]
    assert isinstance(result["sl"].get("count"), int), result["sl"]


def test_user_llm_branch_subgraph_runs_to_completion(c):
    # SAME branching pipeline, this time wrapped as a SUBGRAPH and run from a parent
    # graph whose only node references it. This is the user-input-inside-a-subgraph
    # path: dw/dl live in the child workflow and relay their input requests up to the
    # root, which validates them via _await_subgraph_input (the fix in graph_executor).
    nodes, edges = _branch_nodes_edges(_build_branch_stack(c))
    sub = _post(c, "/subgraphs/", {"name": _u("llm_branch_sg"), "nodes": nodes, "edges": edges})
    assert sub["valid"] is True, sub
    sub_id = sub["id"]

    # parent: a single self-contained subgraph node (trigger + sinks live inside).
    parent = {
        "name": _u("parent_llm_branch"),
        "nodes": {"sg": {"id": "sg", "type": f"base_subgraph.{sub_id}", "config": {"subgraph_id": sub_id}}},
        "edges": [],
    }
    workflow_id = live.start_run(live.create_graph_payload(parent))

    # Every user-input node inside the subgraph relays up under the SAME root key — the
    # parent subgraph node id "sg" — and the root serves them FIFO. We can't target
    # which branch is at the front, so both get decision=True (both count Trues); the
    # point here is the subgraph relay + centralised validation, not the tallies. Feed
    # once per distinct awaiting request (incoming changes as the queue advances).
    deadline = time.time() + live.LOOP_POLL_TIMEOUT
    provided, last_incoming = 0, None
    while time.time() < deadline and provided < 2:
        status = live.get_status(workflow_id)
        if status.get("phase") in live.TERMINAL_PHASES:  # completed OR failed/cancelled/… → stop feeding, don't spin to the deadline
            break
        env = (status.get("awaiting_input") or {}).get("sg")
        if env is not None and env.get("incoming") != last_incoming:
            last_incoming = env["incoming"]
            if live.provide_input(workflow_id, "sg", {"decision": True}).status_code == 200:
                provided += 1
        time.sleep(live.POLL_INTERVAL)

    assert provided == 2, f"expected both subgraph user-input nodes to ask, got {provided}"

    status = live.poll_for_phase(workflow_id, "completed", timeout=live.LOOP_POLL_TIMEOUT)

    # Internal sink outputs are surfaced under "<subgraph node>.<sink node>".
    result = status.get("result") or {}
    assert "sg.sw" in result and "sg.sl" in result, result
    assert isinstance(result["sg.sw"].get("count"), int), result["sg.sw"]
    assert isinstance(result["sg.sl"].get("count"), int), result["sg.sl"]
