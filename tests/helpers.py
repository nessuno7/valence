from app.workflow_engine.builders.workflow_builder import GraphBuilder
from app.workflow_engine.core.graph_def import GraphDef


def no_subgraph_lookup(_subgraph_id):
    """Stub subgraph-def fetcher for GraphBuilder. These test graphs contain no
    subgraph nodes, so it is never actually called — it just satisfies the required
    `func` argument."""
    return None


def build_v1_simple_loop(condition: int = 1000, max_iters: int = 3) -> GraphDef:
    '''
    Single loop exercising one cycle. Defaults are tuned to break via max_iters
    (sum stays well below condition).

      t2 (items=[1,2,3]) ──► loop.start
      loop.continue ──► p2 (doubles items) ──► loop.loop          (cycle)
      loop.break ──► merger.int_list
      t1 (number=10, name="nicola") ──► merger.str_int
      merger ──► sink

    With defaults (max_iters=3, condition=1000):
      iter 1: items=[1,2,3], sum=6, continue → p2 → [2,4,6]
      iter 2: items=[2,4,6], sum=12, continue → p2 → [4,8,12]
      iter 3: items=[4,8,12], sum=24, continue → p2 → [8,16,24]
      iter 4: run_count=4 > max_iters=3 → break, items=[8,16,24]
      merger: number = 10 + 8 + 16 + 24 = 58, name="nicola number greater 20"
    '''
    return (
        GraphBuilder("v1_simple_loop", no_subgraph_lookup)

        .add_node("t1",   "v1_trigger_1")
        .add_node("t2",   "v1_trigger_2")
        .add_node("loop", "v1_loop", config={"condition": condition, "max_iters": max_iters})
        .add_node("p2",   "v1_proc_2")
        .add_node("m1",   "v1_merger")
        .add_node("sink", "v1_sink")

        .add_edge("t2",   "default",  "loop", "start")
        .add_edge("loop", "continue", "p2",   "default")
        .add_edge("p2",   "default",  "loop", "loop")
        .add_edge("loop", "break",    "m1",   "int_list")
        .add_edge("t1",   "default",  "m1",   "str_int")
        .add_edge("m1",   "default",  "sink", "default")

        .build()
    )


def build_v1_nested_loop(
    outer_max: int = 2,
    inner_max: int = 3,
    condition: int = 1000,
) -> GraphDef:
    '''
    Nested loop: inner cycle runs to its own max_iters per outer iteration.
    Tests that inner's run_count resets each time outer re-enters.

      t2 ──► outer.start
      outer.continue ──► inner.start
      inner.continue ──► p2 (doubles items) ──► inner.loop        (inner cycle)
      inner.break ──► outer.loop                                  (outer cycle)
      outer.break ──► merger.int_list
      t1 ──► merger.str_int
      merger ──► sink

    With defaults (outer_max=2, inner_max=3, condition=1000):
      outer iter 1 → inner runs 4 times (3 continues + 1 break), p2 runs 3 times
      outer iter 2 → inner counter resets, runs 4 more times, p2 runs 3 more
      outer iter 3 → run_count=3 > outer_max=2 → break
    '''
    return (
        GraphBuilder("v1_nested_loop", no_subgraph_lookup)

        .add_node("t1",    "v1_trigger_1")
        .add_node("t2",    "v1_trigger_2")
        .add_node("outer", "v1_loop", config={"condition": condition, "max_iters": outer_max})
        .add_node("inner", "v1_loop", config={"condition": condition, "max_iters": inner_max})
        .add_node("p2",    "v1_proc_2")
        .add_node("m1",    "v1_merger")
        .add_node("sink",  "v1_sink")

        .add_edge("t2",    "default",  "outer", "start")
        .add_edge("outer", "continue", "inner", "start")
        .add_edge("inner", "continue", "p2",    "default")
        .add_edge("p2",    "default",  "inner", "loop")
        .add_edge("inner", "break",    "outer", "loop")
        .add_edge("outer", "break",    "m1",    "int_list")
        .add_edge("t1",    "default",  "m1",    "str_int")
        .add_edge("m1",    "default",  "sink",  "default")

        .build()
    )


def build_v1_user_input() -> GraphDef:
    '''
    Minimal user-input graph: a v1_user_trigger (acts as a trigger, no upstream
    inputs; its config { number, name } is supplied at runtime via the /input
    signal) feeding a sink.

      u1 (user_trigger) ──► sink

    Used to exercise the awaiting-input flow end to end:
      - happy path: POST a schema-valid { number, name } → u1 runs → COMPLETED
      - failure path: POST an invalid value → _await_input exhausts MAX_ATTEMPTS
        → workflow FAILS with a UserInputInvalid ApplicationError
    '''
    return (
        GraphBuilder("v1_user_input", no_subgraph_lookup)

        .add_node("u1",   "v1_user_trigger")
        .add_node("sink", "v1_sink")

        .add_edge("u1", "default", "sink", "default")

        .build()
    )


def build_v1_folder_pipeline(column: str = "number", threshold: int = 5) -> GraphDef:
    '''
    Folder pipeline exercising the folder nodes end to end (structure only):

      ft (folder_trigger) ──► loop.start
      loop.continue ──► filt (file_filter) ──► loop.loop          (per-file cycle)
      loop.break ──► sink (folder_download_sink)

    The folder loop emits one FileRef at a time on `continue`, the body returns a
    processed FileRef on `loop`, and `break` emits the accumulated FolderRef which
    the download sink zips. ft's FolderRef config and sink's dest_prefix are
    server-seeded at run start, so neither is set here (and config validation skips
    BaseFileNode / BaseCloudSinkNode).
    '''
    return (
        GraphBuilder("v1_folder_pipeline", no_subgraph_lookup)

        .add_node("ft",   "v1_folder_trigger")
        .add_node("loop", "folder_loop")
        .add_node("filt", "v1_file_filter", config={"column": column, "threshold": threshold})
        .add_node("sink", "v1_folder_download_sink")

        .add_edge("ft",   "default",  "loop", "start")
        .add_edge("loop", "continue", "filt", "default")
        .add_edge("filt", "default",  "loop", "loop")
        .add_edge("loop", "break",    "sink", "default")

        .build()
    )


def build_v1_two_user_inputs() -> GraphDef:
    '''
    Two independent user-input triggers, each feeding its own sink. Both have no
    upstream inputs, so both park in awaiting_input at the same time — exercises
    multiple nodes awaiting user input concurrently.

      u1 (user_trigger) ──► s1 (sink)
      u2 (user_trigger) ──► s2 (sink)
    '''
    return (
        GraphBuilder("v1_two_user_inputs", no_subgraph_lookup)

        .add_node("u1", "v1_user_trigger")
        .add_node("u2", "v1_user_trigger")
        .add_node("s1", "v1_sink")
        .add_node("s2", "v1_sink")

        .add_edge("u1", "default", "s1", "default")
        .add_edge("u2", "default", "s2", "default")

        .build()
    )


def build_v1_loop_with_user_input(max_iters: int = 3, condition: int = 1000) -> GraphDef:
    '''
    A user-input node sitting inside a loop body, so it is asked once per
    iteration — exercises repeated user input within the same loop.

      t2 (items=[1,2,3]) ──► loop.start
      loop.continue ──► um (user_multiplier) ──► loop.loop          (cycle)
      loop.break ──► merger.int_list
      t1 ──► merger.str_int
      merger ──► sink

    `um` multiplies each item by its runtime-supplied multiplier (config.condition).
    With condition (sum threshold) high and a small max_iters, the loop breaks on
    the iteration count, and `um` parks awaiting input on each continue.
    '''
    return (
        GraphBuilder("v1_loop_with_user_input", no_subgraph_lookup)

        .add_node("t1",   "v1_trigger_1")
        .add_node("t2",   "v1_trigger_2")
        .add_node("loop", "v1_loop", config={"condition": condition, "max_iters": max_iters})
        .add_node("um",   "v1_user_multiplier")
        .add_node("m1",   "v1_merger")
        .add_node("sink", "v1_sink")

        .add_edge("t2",   "default",  "loop", "start")
        .add_edge("loop", "continue", "um",   "default")
        .add_edge("um",   "default",  "loop", "loop")
        .add_edge("loop", "break",    "m1",   "int_list")
        .add_edge("t1",   "default",  "m1",   "str_int")
        .add_edge("m1",   "default",  "sink", "default")

        .build()
    )


def build_v1_example() -> GraphDef:
    '''
    Example graph that exercises all v1 node types:

      t1 (trigger_1) ─────────────────────────────► merger (str_int port)
      t2 (trigger_2) ──► p2 (preproc_2, list x2) ──► merger (int_list port)
                                                           │
                                                           ▼
                                                      p1 (preproc_1, doubles + "Stagista: ")
                                                           │
                                                           ▼
                                                      gate (>20 → geq, else → les)
                                                      /           \\
                                                [geq]               [les]
                                                   ▼                  ▼
                                                sink               sink     (same node, only one branch fires)

    Hardcoded trace (takes the geq branch):
      t1  → number=10, name="nicola"
      t2  → items=[1,2,3]
      m1  → number=10+1+2+3=16, name="nicola number smaller 20"  (16 < 20)
      p1  → number=32, name="Stagista: nicola number smaller 20"
      g1  → 32 > 20 → fires "geq" slot
      sink→ prints number: 32, name: Stagista: nicola number smaller 20
    '''
    return (
        GraphBuilder("v1_example", no_subgraph_lookup)

        .add_node("t1",   "v1_trigger_1")
        .add_node("t2",   "v1_trigger_2")
        .add_node("p2",   "v1_proc_2")
        .add_node("m1",   "v1_merger")
        .add_node("p1",   "v1_proc_1")
        .add_node("g1",   "v1_gate", config={"condition": 20})
        .add_node("sink", "v1_sink")

        .add_edge("t2", "default", "p2", "default")
        .add_edge("t1", "default", "m1", "str_int")
        .add_edge("p2", "default", "m1", "int_list")
        .add_edge("m1", "default", "p1", "default")
        .add_edge("p1", "default", "g1", "default")
        .add_edge("g1", "geq", "sink", "default")
        .add_edge("g1", "les", "sink", "default")

        .build()
    )
