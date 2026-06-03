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
                                                  /           \
                                            [geq]               [les]
                                               ▼                  ▼
                                            sink               sink     (same node, only one branch fires)

Hardcoded trace (takes the geq branch):
  t1  → number=10, name="nicola"
  t2  → items=[1,2,3]
  p2  → items=[1,2,3]  (loop bug: reassigns local var, list unchanged)
  m1  → number=10+1+2+3=16, name="nicola number smaller 20"  (16 < 20)
  p1  → number=32, name="Stagista: nicola number smaller 20"
  g1  → 32 > 20 → fires "geq" slot
  sink→ prints number: 32, name: Stagista: nicola number smaller 20
'''

from .workflow_builder import GraphBuilder

def build_v1_example() -> None:
    graph = (
        GraphBuilder("v1_example")

        .add_node("t1",   "v1_trigger_1")
        .add_node("t2",   "v1_trigger_2")
        .add_node("p2",   "v1_proc_2")
        .add_node("m1",   "v1_merger")
        .add_node("p1",   "v1_proc_1")
        .add_node("g1",   "v1_gate")
        .add_node("sink", "v1_sink")

        # t2 → p2 (list doubling)
        .add_edge("t2", "default", "p2", "default")

        # t1 → merger str_int port
        .add_edge("t1", "default", "m1", "str_int")

        # p2 → merger int_list port
        .add_edge("p2", "default", "m1", "int_list")

        # merger → preproc_1
        .add_edge("m1", "default", "p1", "default")

        # preproc_1 → gate
        .add_edge("p1", "default", "g1", "default")

        # gate → sink (both branches map to same "default" port, only one fires at runtime)
        .add_edge("g1", "geq", "sink", "default")
        .add_edge("g1", "les", "sink", "default")

        .build()
    )

    return graph
