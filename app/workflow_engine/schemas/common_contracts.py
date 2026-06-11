from ..core.contract import NodeContract
from pydantic import BaseModel

class TriggerOutput(BaseModel):
    number: int
    name: str

v1_trigger_str_int_cntr = NodeContract(
    input_ports={},
    output_schema= TriggerOutput # output_slots is ["defualt"] by default
)

class IntListData(BaseModel):
    items: list[int]

v1_trigger_int_list_cntr = NodeContract(
    input_ports={},
    output_schema= IntListData # output_slots is ["default"] by default
)


# processor 1: str+int in -> str+int out
v1_processor_str_int_cntr = NodeContract(
    input_ports={"default": TriggerOutput}, #if there is only one input poert call it defualt as well
    output_schema=TriggerOutput,
)

# processor 2: int list in -> int list out
v1_processor_int_list_cntr = NodeContract(
    input_ports={"default": IntListData},
    output_schema=IntListData,
)

class IntGateCondition(BaseModel):
    condition: int

# gate: str+int in -> str+int out, two slots
v1_gate_cntr = NodeContract(
    input_ports={"default": TriggerOutput},
    output_schema=TriggerOutput,
    output_slots=["geq", "les"],
    config_schema=IntGateCondition
)

# merger: str+int + int list in -> str+int out
v1_merger_cntr = NodeContract(
    input_ports={"str_int": TriggerOutput, "int_list": IntListData},
    output_schema=TriggerOutput,
)

class SinkOutput(BaseModel):
    pass

# sink: last node of the chain, outputs data to terminal
v1_sink_cntr = NodeContract(
    input_ports={"default": TriggerOutput},
    output_schema=SinkOutput,
    output_slots=[],
)

class IntLoopCondition(BaseModel):
    condition: int = 100 # defualt value at 100
    max_iters: int

# loop: two input slots two output ports
# ALL LOOPS MUST KEEP THE SAME PORT NAMES
v1_loop_cntr = NodeContract(
    input_ports={"start": IntListData, "loop": IntListData},
    output_schema=IntListData,
    output_slots=["break", "continue"],
    config_schema=IntLoopCondition
)

# user input: can have input slots, must have a config schema, must have output schema
v1_user_input_trigger = NodeContract(
    input_ports={},
    output_schema=TriggerOutput,
    output_slots=["default"],
    config_schema=TriggerOutput
)

v1_user_input_multiplier = NodeContract(
    input_ports={"default": IntListData},
    output_schema=IntListData,
    output_slots=["default"],
    config_schema=IntGateCondition # in this cse the int is not a loop or gate condition, it is just a multiplier
)




