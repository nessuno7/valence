from pydantic import BaseModel

'''
Cntracts define what input and outputs are allowed for the nodes defined in workflow_engine/nodes

Pydantic models are used ad they allows well defined input types, and type-checking

class NodeContract:

input_ports: dict[str, type[BaseModel]] -> (e.g) str is thekey of the input port eg {"left", "right"}.
                                            for each dict key there is a Pydantic type (allows for different inputs)
                                            The NodeContract will require all input ports.

outputSchema: type[BaseModel] -> pydantic model, just one as outputs should be the same 

outputSlots: list[str] -> (e.g ["success", "failure"]) show the possible outcomes for the output in case there are different possible outputs.
                            for an action with only 1 output then is would look like this ["defualt"]
                            output to Json will be something like this  
                            {
                                "success": pydantic_model.to_json()
                            }

configSchema:  type[BaseModel] -> user input schema, set up later

'''

class NodeContract(BaseModel):
    input_ports: dict[str, type[BaseModel]]
    output_schema: type[BaseModel]
    output_slots: list[str] = ["default"]
    config_schema: type[BaseModel] | None = None # default is None



