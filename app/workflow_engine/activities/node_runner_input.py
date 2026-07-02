from pydantic import BaseModel
from ..core.node import NodeDef
from ..core.binding import ResourceRef

class RunnerInput(BaseModel):
    node_def: NodeDef
    input: dict
    extra_bindings: dict[str, ResourceRef] | None = None
    run_id: str
    loop_count: int | None= None
    user_id: str | None = None          # scopes binding resolution to the run's owner