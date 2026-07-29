from ....nodes.registry import register_node, register_type
from ....core.contract import NodeContract
from .trigger import BaseTriggerNode
from ...common_contracts import v1_webhook_trigger_cntr


class BaseExternalInputNode(BaseTriggerNode):
    """Trigger family whose config isn't fixed at build time — it's seeded from
    outside the graph right before a run starts (uploaded file, webhook payload,
    ...) and re-emitted as-is. seed_graph / start_run dispatch on this (and the
    BaseFile/BaseFolder subclasses) to decide what needs seeding.

    Subclassing BaseTriggerNode makes every external input a real trigger — dev
    nodes and user-created ones alike (user nodes are materialized as a single
    subclass of their base type, so they inherit trigger-ness here instead of via
    multiple inheritance on each dev leaf). check_structure leans on the trigger's
    "no input ports" rule through super().

    requires_code = False: execute is fixed below (re-emit whatever was seeded) — a
    node built on this family never needs a code_submission, same reasoning as the
    LLM family's requires_code=False.
    """
    validate_config_at_build = False
    requires_code = False
    code_instructions = ""             # no editor for this family → no guidance to show

    @classmethod
    def check_structure(cls, contract: NodeContract, binding_kinds: dict) -> list[str]:
        errors = super().check_structure(contract, binding_kinds)   # trigger: no input ports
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


@register_type("Webhook")
class BaseWebhookNode(BaseExternalInputNode):
    """User-facing webhook family: the seeded config is the JSON payload of the
    webhook call that starts the run. Registered here (not on the shared external-
    input base) so file/folder inputs aren't subclasses of the 'Webhook' type."""


@register_node("v1_webhook_trigger")
class v1WebhookTrigger(BaseWebhookNode):
    contract = v1_webhook_trigger_cntr
    label = "Webhook: input"
    description = "Emits the JSON payload seeded by a webhook call at run start."
