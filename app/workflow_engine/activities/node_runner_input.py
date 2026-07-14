from pydantic import BaseModel
from ..core.node import NodeDef
from ..core.binding import ResourceRef
from ..dev.nodes.base import BaseNode

class RunnerInput(BaseModel):
    node_def: NodeDef
    input: dict
    class_type: type[BaseNode]
    extra_bindings: dict[str, ResourceRef] | None = None
    run_id: str
    loop_count: int | None= None
    user_id: str | None = None          # scopes binding resolution to the run's owner