from ..base import BaseNode
from ....nodes.registry import register_node, register_type
from ....core.contract import NodeContract
from .trigger import BaseTriggerNode
from ...common_contracts import v1_webhook_trigger_cntr


@register_type("ExternalInput")
class BaseExternalInputNode(BaseNode):
    """Marker family: config isn't fixed at build time, it's seeded from outside the
    graph right before a run starts (uploaded file, webhook payload, ...). seed_graph
    dispatches on this (and the BaseFile/BaseFolder subclasses) to decide what needs
    seeding.

    Dev nodes additionally combine BaseTriggerNode via multiple inheritance (e.g.
    v1WebhookTrigger below), but user-created nodes are materialized as a single
    subclass of whatever base type they pick (materialize.py: `type(name,
    (resolve_type(type_),), ns)` — no multiple inheritance), so this class can't lean
    on BaseTriggerNode.check_structure for the "no input ports" rule. It has to be
    self-sufficient here.

    requires_code = False: execute is fixed below (re-emit whatever was seeded) — a
    node built on this family never needs a code_submission, same reasoning as the
    LLM family's requires_code=False.
    """
    validate_config_at_build = False
    requires_code = False

    @classmethod
    def check_structure(cls, contract: NodeContract, binding_kinds: dict) -> list[str]:
        errors = super().check_structure(contract, binding_kinds)
        if contract.input_ports:
            errors.append(
                f"External input node must have no input ports, got {sorted(contract.input_ports)}"
            )
        if set(contract.output_slots) != {"default"}:
            errors.append(
                f"External input node must have exactly one output slot named 'default', "
                f"got {sorted(contract.output_slots)}"
            )
        elif contract.config_schema is not contract.output_slots["default"]:
            errors.append(
                "External input node's config_schema must be the same schema as its "
                "'default' output slot — the seeded value is re-emitted as-is"
            )
        return errors

    async def execute(self, inputs: dict | None = None, configs: dict | None = None) -> dict:
        # `configs` is whatever was seeded into node config at run start.
        return self.emit("default", self.parse_config(configs))


@register_node("v1_webhook_trigger")
class v1WebhookTrigger(BaseExternalInputNode, BaseTriggerNode):
    contract = v1_webhook_trigger_cntr
    label = "Webhook: input"
    description = "Emits the JSON payload seeded by a webhook call at run start."