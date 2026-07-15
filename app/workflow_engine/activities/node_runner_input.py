from pydantic import BaseModel
from ..core.node import NodeDef
from ..core.binding import ResourceRef

class RunnerInput(BaseModel):
    node_def: NodeDef
    input: dict
    node: dict                    # this node's spec: {"type": <dev base>, "contract": <name>}
    contract: dict | None = None  # this node's contract def; None when `contract` resolves from the dev registry
    schemas: dict = {}            # schema closure for this node's contract only: {name: fields}
    extra_bindings: dict[str, ResourceRef] | None = None
    run_id: str
    loop_count: int | None= None
    user_id: str | None = None          # scopes binding resolution to the run's owner