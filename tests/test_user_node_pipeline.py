"""End-to-end user-node pipeline, driven ONLY through the HTTP API.

Builds a full user-defined stack via the API — schemas, contracts, and nodes (each
carrying its own `code_submission`) — wires them into a graph, runs it on the live
stack, and asserts the run completes with the expected terminal value. Every node's
code runs in the REAL Docker sandbox on the worker, so this exercises the whole
user-node path end to end: create -> validate -> instantiate -> sandbox-execute ->
route -> sink.

Pipeline (trigger -> processor -> gate -> sink):
  trigger   ()                    -> {numeri: [1,4,5,6,8,9]}     (procintinput, list[int])
  processor (numeri, condition)   -> {numeri: [n > condition]}   (bool-list, list[bool])
  gate      (numeri: list[bool])  -> routes yes/no, value=#True  (IntBox, {value:int})
  sink      (value: int)          -> {count: value}              (shared count_sink)

Schemas: procintinput {numeri: list[int]}, the shared catalog bool-list schema
{numeri: list[bool]}, cond_schema {condition: int} (shared by processor AND gate
config), and the built-in dev schema IntBox {value:int} for the gate's output slots
and the sink's input.

The gate needs >=2 slots, so it has `yes`/`no` (both IntBox); both are wired to the
sink so neither is left unconnected. Data is chosen so the run deterministically takes
`yes`: numeri=[1,4,5,6,8,9], processor condition=4 -> [F,F,T,T,T,T] -> 4 True; gate
condition=2 -> 4 > 2 -> routes `yes` with value=4 -> sink surfaces the count.

Needs the full stack up (`make up`, sandbox image built): app + worker + temporal +
minio. Skips if the app is unreachable.
"""
import time

import pytest

from tests import live
from tests.live import uid as _u, post as _post

pytestmark = live.skip_if_offline


# ── the node bodies (run inside the sandbox) ──────────────────────────────────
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


def test_user_node_pipeline_runs_to_completion(c, bool_list_schema, count_sink):
    # Stable names (no uuid) so this stack is created once and reused every run; the
    # list[bool] schema and the count sink come from the shared catalog.
    # ── schemas (IntBox is a built-in dev schema {value:int}) ─────────────────
    procintinput = live.ensure(c, "/schemas/", {"name": "shared_int_list",
                                                "fields": {"numeri": {"container": "list", "arg": "int"}}})
    cond_schema = live.ensure(c, "/schemas/", {"name": "shared_condition", "fields": {"condition": "int"}})

    # ── contracts ─────────────────────────────────────────────────────────────
    # trigger: no input, no config, default slot = int-list.
    trg_c = live.ensure(c, "/contracts/", {"name": "shared_IntListTrigC", "input_ports": {},
                                           "output_slots": {"default": procintinput}, "config_schema": None})
    # processor: int-list in -> bool-list out, config {condition}.
    proc_c = live.ensure(c, "/contracts/", {"name": "shared_IntListToBoolC",
                                            "input_ports": {"default": procintinput},
                                            "output_slots": {"default": bool_list_schema},
                                            "config_schema": cond_schema})
    # gate: bool-list in -> yes/no slots (both IntBox), config {condition}.
    gate_c = live.ensure(c, "/contracts/", {"name": "shared_BoolListGateC",
                                            "input_ports": {"default": bool_list_schema},
                                            "output_slots": {"yes": "IntBox", "no": "IntBox"},
                                            "config_schema": cond_schema})

    # ── nodes (each carries its own sandbox code; the sink is the shared one) ──
    trg_n = live.ensure(c, "/nodes/", {"name": "shared_int_list_trigger", "type": "Trigger",   "contract": trg_c,  "code_submission": TRIGGER_CODE})
    proc_n = live.ensure(c, "/nodes/", {"name": "shared_num_to_bool_node", "type": "Processor", "contract": proc_c, "code_submission": PROCESSOR_CODE})
    gate_n = live.ensure(c, "/nodes/", {"name": "shared_bool_list_gate",  "type": "Gate",      "contract": gate_c, "code_submission": GATE_CODE})

    # ── graph: trigger -> processor -> gate -> sink ───────────────────────────
    graph = {
        "name": _u("pipeline"),
        "nodes": {
            "trg":  {"id": "trg",  "type": trg_n},
            "proc": {"id": "proc", "type": proc_n, "config": {"condition": 4}},
            "gate": {"id": "gate", "type": gate_n, "config": {"condition": 2}},
            "sink": {"id": "sink", "type": count_sink},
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

    # 4 of the 6 numbers exceed condition=4 → gate routes "yes" (4 > 2) → sink count.
    assert (status.get("result") or {}).get("sink", {}).get("count") == 4, status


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
# The "decision" node is the shared catalog count_decision (base type UserInput):
# input bool-list, output IntBox {value:int}, config {decision: bool}. Its config is
# NOT fixed at build time — the run PARKS awaiting input, and the test supplies
# {decision: True} to dw and {decision: False} to dl over the /input signal. It counts
# Trues when decision=True and Falses when decision=False. Reused across both
# branches, as is the str->bool processor and the shared count_sink.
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


@pytest.fixture(scope="module")
def branch_stack(c, singlestring_trigger_contract, bool_list_schema,
                 count_decision, count_sink) -> tuple[str, str, str, str, str]:
    """The user schema, contracts and nodes for the LLM-branch pipeline, registered
    ONCE for the module: both the flat-graph and the subgraph-wrapped tests reference
    the same five node types. Trigger contract, decision node and sink come from the
    shared catalog; only the LLM/converter pieces are this module's own."""
    multiplesentences = live.ensure(c, "/schemas/", {"name": "shared_str_list",
                                                     "fields": {"items": {"container": "list", "arg": "str"}}})

    # ── contracts ─────────────────────────────────────────────────────────────
    # llm: SingleString in -> two str-list slots (the branch), config = model+prompt.
    llm_c = live.ensure(c, "/contracts/", {"name": "shared_LlmBranchC",
                                           "input_ports": {"input": "SingleString"},
                                           "output_slots": {"words": multiplesentences, "letters": multiplesentences},
                                           "config_schema": "LlmModelConfig"})
    # str->bool processor: str-list in -> shared bool-list out, no config.
    conv_c = live.ensure(c, "/contracts/", {"name": "shared_StrListToBoolC",
                                            "input_ports": {"default": multiplesentences},
                                            "output_slots": {"default": bool_list_schema}, "config_schema": None})

    # ── nodes ─────────────────────────────────────────────────────────────────
    trg_n = live.ensure(c, "/nodes/", {"name": "shared_sentence_trigger", "type": "Trigger",
                                       "contract": singlestring_trigger_contract,
                                       "code_submission": LLM_TRIGGER_CODE})
    # LLM family takes no code; it needs an "llm" binding to reach a provider.
    llm_n = live.ensure(c, "/nodes/", {"name": "shared_word_letter_llm", "type": "Llm", "contract": llm_c, "binding_kinds": {"llm": "llm"}})
    conv_n = live.ensure(c, "/nodes/", {"name": "shared_len_gt3", "type": "Processor", "contract": conv_c, "code_submission": LEN_GT3_CODE})
    return trg_n, llm_n, conv_n, count_decision, count_sink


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


def test_user_llm_branch_pipeline_runs_to_completion(c, branch_stack):
    nodes, edges = _branch_nodes_edges(branch_stack)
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


def test_user_llm_branch_subgraph_runs_to_completion(c, branch_stack):
    # SAME branching pipeline, this time wrapped as a SUBGRAPH and run from a parent
    # graph whose only node references it. This is the user-input-inside-a-subgraph
    # path: dw/dl live in the child workflow and relay their input requests up to the
    # root, which validates them via _await_subgraph_input (the fix in graph_executor).
    nodes, edges = _branch_nodes_edges(branch_stack)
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
