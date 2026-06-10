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

    # def validate_inputs(self, raw_inputs) -> bool: not neede going directly wit parse_inputs and error handling 
    
    def get_input_ports(self) -> list[str]:
        return self.contract.input_ports.keys()
    
    def get_output_slots(self) -> list[str]:
        return self.contract.output_slots
    
    def get_input_schema(self, port) -> type[BaseModel]:
        return self.contract.input_ports[port]
    
    def get_output_schema(self) -> type[BaseModel]:
        return self.contract.output_schema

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
    
    @abstractmethod
    async def execute(self, inputs: dict, configs: dict | None) -> dict:
        # check that output follows the structure of output schema 
        ...
        




