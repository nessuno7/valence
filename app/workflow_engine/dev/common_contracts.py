from ..core.contract import NodeContract
from pydantic import BaseModel
from .map_schemas import Collection
from .http_schemas import HttpRequestInput, HttpRequestOutput
from ..schemas.registry import register_schema
from ..contracts.registry import register_contract

@register_schema("TriggerOutput")
class TriggerOutput(BaseModel):
    number: int
    name: str

v1_trigger_str_int_cntr = register_contract("v1_trigger_str_int_cntr", NodeContract(
    input_ports={},
    output_slots={"default": TriggerOutput},
))

# element model for int collections — Collection[IntBox] replaces the old
# bespoke Collection[IntBox]{items: list[int]}. The map node needs every collection
# element to be a BaseModel (it becomes a subgraph port type), so ints are boxed.
@register_schema("IntBox")
class IntBox(BaseModel):
    value: int

v1_trigger_int_list_cntr = register_contract("v1_trigger_int_list_cntr", NodeContract(
    input_ports={},
    output_slots={"default": Collection[IntBox]},
))


# processor 1: str+int in -> str+int out
v1_processor_str_int_cntr = register_contract("v1_processor_str_int_cntr", NodeContract(
    input_ports={"default": TriggerOutput}, #if there is only one input poert call it defualt as well
    output_slots={"default": TriggerOutput},
))

# processor 2: int list in -> int list out
v1_processor_int_list_cntr = register_contract("v1_processor_int_list_cntr", NodeContract(
    input_ports={"default": Collection[IntBox]},
    output_slots={"default": Collection[IntBox]},
))

@register_schema("IntGateCondition")
class IntGateCondition(BaseModel):
    condition: int

# gate: str+int in -> str+int out, two slots
v1_gate_cntr = register_contract("v1_gate_cntr", NodeContract(
    input_ports={"default": TriggerOutput},
    output_slots={"geq": TriggerOutput, "les": TriggerOutput},
    config_schema=IntGateCondition
))

# merger: str+int + int list in -> str+int out
v1_merger_cntr = register_contract("v1_merger_cntr", NodeContract(
    input_ports={"str_int": TriggerOutput, "int_list": Collection[IntBox]},
    output_slots={"default": TriggerOutput},
))

# sink: last node of the chain, outputs data to terminal.
# A sink has no graph edges out, so output_slots is empty. Its terminal payload
# (what's shown to the user) travels out-of-band as a dict of named fields —
# see the sink nodes' execute() and the executor's is_sink branch.
v1_sink_cntr = register_contract("v1_sink_cntr", NodeContract(
    input_ports={"default": TriggerOutput},
    output_slots={},
))

@register_schema("IntLoopCondition")
class IntLoopCondition(BaseModel):
    condition: int = 100 # defualt value at 100
    max_iters: int

# loop: two input slots two output ports
# ALL LOOPS MUST KEEP THE SAME PORT NAMES
v1_loop_cntr = register_contract("v1_loop_cntr", NodeContract(
    input_ports={"start": Collection[IntBox], "loop": Collection[IntBox]},
    output_slots={"break": Collection[IntBox], "continue": Collection[IntBox]},
    config_schema=IntLoopCondition
))

# user input: can have input slots, must have a config schema, must have output schema
v1_user_input_trigger = register_contract("v1_user_input_trigger", NodeContract(
    input_ports={},
    output_slots={"default": TriggerOutput},
    config_schema=TriggerOutput
))

v1_user_input_multiplier = register_contract("v1_user_input_multiplier", NodeContract(
    input_ports={"default": Collection[IntBox]},
    output_slots={"default":Collection[IntBox]},
    config_schema=IntGateCondition # in this cse the int is not a loop or gate condition, it is just a multiplier
))

@register_schema("SingleString")
class SingleString(BaseModel):
    sentence: str

# Config-driven string trigger (core/trigger.py) + single-int sink (core/sink.py).
# The trigger's string is set in config at build time; the sink just prints one int.
v1_string_trigger_cntr = register_contract("v1_string_trigger_cntr", NodeContract(
    input_ports={},
    output_slots={"default": SingleString},
    config_schema=SingleString,          # the string is supplied in the node's config
))

v1_int_sink_cntr = register_contract("v1_int_sink_cntr", NodeContract(
    input_ports={"default": IntBox},     # a single boxed int
    output_slots={},
))

@register_schema("WebhookPayload")
class WebhookPayload(BaseModel):
    payload: dict   # arbitrary JSON object delivered by the webhook call

# Webhook trigger (core/external_input.py): config carries whatever JSON payload a
# webhook call seeded for this node at run start; same schema on config and output,
# same convention as v1_file_trigger_cntr (the seeded value is just re-emitted).
v1_webhook_trigger_cntr = register_contract("v1_webhook_trigger_cntr", NodeContract(
    input_ports={},
    output_slots={"default": WebhookPayload},
    config_schema=WebhookPayload,
))



@register_schema("LlmTestOutput")
class LlmTestOutput(BaseModel):
    sentence: str
    name: str

@register_schema("LlmModelConfig")
class LlmModelConfig(BaseModel):
    model: str
    prompt: str   # the instructions (system prompt), set in config — not an input port

v1_llm_cntr = register_contract("v1_llm_cntr", NodeContract(
    input_ports={"input": SingleString},
    output_slots={"default":LlmTestOutput},
    config_schema=LlmModelConfig # the model the user picks + the prompt
))

v1_sentence_user_input_cntr = register_contract("v1_sentence_user_input_cntr", NodeContract(
    input_ports={},
    output_slots={"default": SingleString},
    config_schema=SingleString # takes in a sentence from the user
))

v1_sentence_sink_cntr = register_contract("v1_sentence_sink_cntr", NodeContract(
    input_ports={"default": LlmTestOutput},
    output_slots={},
))

# IntBox -> IntBox element processor: the per-element body wrapped in a subgraph
# and applied by a map node over a Collection[IntBox].
int_double_cntr = register_contract("int_double_cntr", NodeContract(
    input_ports={"default": IntBox},
    output_slots={"default": IntBox},
))

# sink accepting a whole Collection[IntBox] — the tail of a map pipeline.
int_collection_sink_cntr = register_contract("int_collection_sink_cntr", NodeContract(
    input_ports={"default": Collection[IntBox]},
    output_slots={},
))

# HTTP node: a fully described request in -> the response out. Both shapes are fixed
# (special/nodes/special/http.py), so the node is not user-configured — it reads the
# request off the "default" input port and emits HttpRequestOutput.
v1_http_cntr = register_contract("v1_http_cntr", NodeContract(
    input_ports={"default": HttpRequestInput},
    output_slots={"default": HttpRequestOutput},
))
