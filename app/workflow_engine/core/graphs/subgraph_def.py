from pydantic import BaseModel, ConfigDict, Field
from dataclasses import dataclass, field
from .graph_def import GraphDef

class SubgraphNotFoundError(Exception):
    """A node references a subgraph id that does not exist."""
    def __init__(self, subgraph_id: str):
        self.subgraph_id = subgraph_id
        super().__init__(f"subgraph '{subgraph_id}' not found")


class SubgraphMappingNotSavedError(Exception):
    """A nested subgraph exists but has no saved internal mapping (it was saved invalid)."""

class SubgraphCycleError(Exception):
    """A subgraph transitively contains itself. `cycle` is the ordered loop of subgraph ids."""
    def __init__(self, cycle: list[str]):
        self.cycle = cycle
        super().__init__("subgraph cycle: " + " -> ".join(cycle))

class InputKey(BaseModel):
    model_config = ConfigDict(frozen=True)
    node_id: str
    port: str

class OutputKey(BaseModel):
    model_config = ConfigDict(frozen=True)
    node_id: str
    slot: str

@dataclass
class SubgraphSchema:
    external_input_ports: dict[str, type[BaseModel]] = field(default_factory=dict) # {f"node_id.port" : input_schema}
    external_output_slots: dict[str, type[BaseModel]] = field(default_factory=dict) # {f"node_id.slot" : output_schema}

class InternalMapping(BaseModel): # this will be saved to db
    internal_input_mapping: dict[str, InputKey] = {} # {f"node_id.port" : InputKey}
    internal_output_mapping: dict[str, OutputKey] = {} # {f"node_id.slot" : OutputKey}

class SubgraphDef(GraphDef):
    sub_schema: SubgraphSchema | None = Field(default=None, exclude=True) # builder-only cache (holds live model classes); never serialize into the Temporal payload
    mapping: InternalMapping | None = None # none by deafult, saved to db
    frontend_fields: dict = {}
    
    

