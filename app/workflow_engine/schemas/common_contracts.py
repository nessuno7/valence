from enum import Enum
from ..core.contract import NodeContract
from pydantic import BaseModel

class TriggerOutput(BaseModel):
    number: int
    name: str

v1_trigger_str_int_cntr = NodeContract(
    input_ports={},
    output_slots={"default": TriggerOutput},
)

class IntListData(BaseModel):
    items: list[int]

v1_trigger_int_list_cntr = NodeContract(
    input_ports={},
    output_slots={"default": IntListData},
)


# processor 1: str+int in -> str+int out
v1_processor_str_int_cntr = NodeContract(
    input_ports={"default": TriggerOutput}, #if there is only one input poert call it defualt as well
    output_slots={"default": TriggerOutput},
)

# processor 2: int list in -> int list out
v1_processor_int_list_cntr = NodeContract(
    input_ports={"default": IntListData},
    output_slots={"default": IntListData},
)

class IntGateCondition(BaseModel):
    condition: int

# gate: str+int in -> str+int out, two slots
v1_gate_cntr = NodeContract(
    input_ports={"default": TriggerOutput},
    output_slots={"geq": TriggerOutput, "les": TriggerOutput},
    config_schema=IntGateCondition
)

# merger: str+int + int list in -> str+int out
v1_merger_cntr = NodeContract(
    input_ports={"str_int": TriggerOutput, "int_list": IntListData},
    output_slots={"default": TriggerOutput},
)

# sink: last node of the chain, outputs data to terminal.
# A sink has no graph edges out, so output_slots is empty. Its terminal payload
# (what's shown to the user) travels out-of-band as a dict of named fields —
# see the sink nodes' execute() and the executor's is_sink branch.
v1_sink_cntr = NodeContract(
    input_ports={"default": TriggerOutput},
    output_slots={},
)

class IntLoopCondition(BaseModel):
    condition: int = 100 # defualt value at 100
    max_iters: int

# loop: two input slots two output ports
# ALL LOOPS MUST KEEP THE SAME PORT NAMES
v1_loop_cntr = NodeContract(
    input_ports={"start": IntListData, "loop": IntListData},
    output_slots={"break": IntListData, "continue": IntListData},
    config_schema=IntLoopCondition
)

# user input: can have input slots, must have a config schema, must have output schema
v1_user_input_trigger = NodeContract(
    input_ports={},
    output_slots={"default": TriggerOutput},
    config_schema=TriggerOutput
)

v1_user_input_multiplier = NodeContract(
    input_ports={"default": IntListData},
    output_slots={"default":IntListData},
    config_schema=IntGateCondition # in this cse the int is not a loop or gate condition, it is just a multiplier
)

class SingleString(BaseModel):
    sentence: str

# Single source of truth for the selectable LLM model *names*. Lives here (a
# sandbox-safe module) rather than in langfuse_client, which pulls in pydantic_ai/
# langfuse and must not load in the Temporal workflow sandbox. langfuse_client
# imports this enum and maps each name → its OpenRouter model id.
class ModelName(str, Enum):
    DEEPSEEK = "DeepSeek"
    QWEN = "Qwen"
    GEMINI = "Gemini"
    LLAMA = "Llama"

class LlmConfig(BaseModel):
    agent_name: ModelName = ModelName.DEEPSEEK  # user picks from the catalog dropdown

class LlmTestOutput(BaseModel):
    sentence: str
    name: str

v1_llm_cntr = NodeContract(
    input_ports={"prompt": SingleString, "input":SingleString},
    output_slots={"default":LlmTestOutput},
    config_schema=LlmConfig # the model the user picks
)

v1_sentence_user_input_cntr = NodeContract(
    input_ports={},
    output_slots={"default": SingleString},
    config_schema=SingleString # takes in a sentence from the user
)

v1_sentence_sink_cntr = NodeContract(
    input_ports={"default": LlmTestOutput},
    output_slots={}, 
)




