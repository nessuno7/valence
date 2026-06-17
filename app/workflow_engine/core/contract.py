from pydantic import BaseModel

'''
Cntracts define what input and outputs are allowed for the nodes defined in workflow_engine/nodes

Pydantic models are used ad they allows well defined input types, and type-checking

class NodeContract:

input_ports: dict[str, type[BaseModel]] -> (e.g) str is thekey of the input port eg {"left", "right"}.
                                            for each dict key there is a Pydantic type (allows for different inputs)
                                            The NodeContract will require all input ports.

output_slots: dict[str, type[BaseModel]] -> maps each named output slot to its own Pydantic schema,
                            so different outcomes can carry different shapes
                            (e.g {"success": SuccessModel, "failure": ErrorModel}).
                            A node with a single output uses {"default": pydantic_model}.
                            output to Json will be something like this
                            {
                                "success": pydantic_model.to_json()
                            }

config_schema:  type[BaseModel] | None -> user input schema, set up later

'''

class NodeContract(BaseModel):
    input_ports: dict[str, type[BaseModel]]
    output_slots: dict[str, type[BaseModel]]
    config_schema: type[BaseModel] | None = None # default is None



