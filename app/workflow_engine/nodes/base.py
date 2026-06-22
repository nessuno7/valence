from pydantic import BaseModel
from abc import ABC, abstractmethod
from ..core.contract import NodeContract


'''
abstract class node

class Node(ABC):
    id -> uuid()
    NodeContract -> NodeContract

    abstract methods: 
    return input ports
    return outpout slots
    return output shcema
    return all input schema

    parse_input (input: dict) -> bool this will receive all the inputs in dict format, where the first rank key is the dict key
    async def execute() -> dict
'''

class BaseNode(ABC):
    contract: NodeContract

    # ── UI catalog metadata (surfaced as JSON via GET /node-types) ──
    # The frontend palette is built from these — no hand-maintained mirror.
    # `category` is normally set once on the Base*Node; concrete nodes set the
    # rest. Defaults keep introspection safe for nodes that omit them.
    category: str = "other"            # palette grouping (e.g. "trigger")
    label: str = ""                    # human title; falls back to type string
    description: str = ""              # one-line summary
    config_labels: dict[str, str] = {} # config field name -> nicer label

    # def validate_inputs(self, raw_inputs) -> bool: not neede going directly wit parse_inputs and error handling
    
    def get_input_ports(self) -> list[str]:
        return self.contract.input_ports.keys()
    
    def get_output_slots(self) -> list[str]:
        return list(self.contract.output_slots.keys())

    def get_input_schema(self, port) -> type[BaseModel]:
        return self.contract.input_ports[port]

    def get_output_schema(self, slot) -> type[BaseModel]:
        return self.contract.output_slots[slot]
    
    def get_config_schema(self) -> type[BaseModel]:
        return self.contract.config_schema

    def parse_inputs(self, raw_inputs: dict) -> dict:
        return {
            port: schema.model_validate(raw_inputs[port])
            for port, schema in self.contract.input_ports.items()
        }
    
    def parse_config(self, raw_config: dict | None) -> dict:
        if raw_config is not None:
            return self.contract.config_schema.model_validate(raw_config)
        else:
            return {}
    
    def file_keygen(self, filename): # only call once per activity
        from temporalio import activity
        from uuid import uuid4
        # Scope every intermediate to the ROOT run (set by node_runner), not the
        # immediate workflow — otherwise a file produced inside a subgraph child
        # is deleted when that child finishes, before a parent node can read it.
        # All nested workflows share runs/{root_id}/, cleaned once by the root.
        run_id = getattr(self, "_run_id", None) or activity.info().workflow_id
        return f"runs/{run_id}/{uuid4().hex}/{filename}"
    
    @abstractmethod
    async def execute(self, inputs: dict, configs: dict | None) -> dict:
        # check that output follows the structure of output schema 
        ...
        




