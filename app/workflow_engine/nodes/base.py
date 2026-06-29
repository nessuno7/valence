from pydantic import BaseModel
from abc import ABC, abstractmethod
from uuid import uuid4
from ..core.contract import NodeContract


class BaseNode(ABC):
    contract: NodeContract

    # ── UI catalog metadata (surfaced as JSON via GET /node-types) ──
    # The frontend palette is built from these — no hand-maintained mirror.
    # `category` is normally set once on the Base*Node; concrete nodes set the
    # rest. Defaults keep introspection safe for nodes that omit them.
    category: str = "other"            # palette grouping (e.g. "trigger")
    color: str | None = None           # palette/border color; None ⇒ frontend default
    label: str = ""                    # human title; falls back to type string
    description: str = ""              # one-line summary
    config_labels: dict[str, str] = {} # config field name -> nicer label

    # Whether the builder validates this node's `config` against its contract at
    # build/validate time. False ⇒ config is provided at runtime (user node),
    # server-seeded (file / cloud sink), or there's no contract to check
    # (subgraph). Lets the builder skip those generically — no issubclass ladder.
    validate_config_at_build: bool = True

    @classmethod
    def catalog_extra(cls) -> dict:
        """Family-specific catalog spec fields, merged over the default spec by
        the catalog builder (nodes/catalog.py). Base nodes add nothing; families
        that need a different palette shape (file upload, server-seeded sinks)
        override this. Return plain JSON-able data only — widget/field generation
        stays in catalog.py, so nodes never import the catalog (no import cycle)."""
        return {}

    def get_input_ports(self) -> list[str]:
        return list(self.contract.input_ports.keys())
    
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

    def emit(self, slot: str, payload) -> dict:
        """Validate `payload` against this node's output-slot schema and return the
        single-slot output dict the engine expects. `payload` may be a dict or an
        already-built model instance (both are revalidated)."""
        return {slot: self.contract.output_slots[slot].model_validate(payload).model_dump()}
    
    def file_keygen(self, filename): # only call once per activity
        from temporalio import activity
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
        




