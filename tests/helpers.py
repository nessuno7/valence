from app.workflow_engine.builders.workflow_builder import GraphBuilder
from app.workflow_engine.core.graph import GraphDef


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
        GraphBuilder("v1_example")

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
