from ...map_schemas import subgraph_ref_cntr
from ..base import BaseNode
from ....nodes.registry import register_node

@register_node("subgraph_reference")
class SubgraphReferenceNode(BaseNode):
    # A reference node is MEANT to carry no bindings (binding_kinds is empty; it only
    # emits a subgraph_id) — but this is a FRONTEND-ONLY convention, not enforced here.
    # If a NodeDef for this type DOES carry bindings, they leak: build_subgraph layers
    # `own_resources | ref_node.bindings` at validation time, while _start_map_node layers
    # `global | sub_def.resources | MAP_node.bindings` at runtime — the ref's bindings are
    # in the validation pool but NO runtime layer, so a graph validates green then runs with
    # the wrong/default store (or a missing required 'db' binding fails outright). See the
    # (currently failing) test_reference_node_bindings_do_not_affect_validation. To close
    # the gap, strip/reject bindings on this node type at the API or in build_subgraph.
    contract=subgraph_ref_cntr
    color: str = "#ff00d4"           # palette/border color; None ⇒ frontend default
    label: str = "Subgraph Reference Node"                    # human title; falls back to type string
    description: str = "References a subgraph"              # one-line summary

    async def execute(self, inputs=None, configs=None): # he config input is the subgraph id
        config = self.parse_config(configs)
        value = config.subgraph_id
        return self.emit("default", {"subgraph_id": value})



