from .registry import binding_kind, binding_exists_check
from ..core.binding import ResourceRef, DEFAULT_LANGFUSE_ID

from sqlalchemy.orm import Session


@binding_kind("llm")
def resolve_langfuse(ref: ResourceRef, user_id: str, **kwargs):
    """ResourceRef -> a pydantic-ai Agent traced to the user's Langfuse project."""
    # Heavy deps imported locally: this module is imported for registration inside
    # the Temporal workflow sandbox, which must not load langfuse / pydantic_ai.
    from langfuse import Langfuse
    from pydantic_ai import Agent, InstrumentationSettings
    from pydantic_ai.capabilities.instrumentation import Instrumentation
    from pydantic_ai.models.openai import OpenAIChatModel
    from pydantic_ai.providers.openrouter import OpenRouterProvider

    from app.core.config import settings
    from app.db.session import SessionLocal
    from app.db.repositories.resources.langfuse_projects import (
        get_langproj_conn, get_connection_secret, get_open_router_key
    )

    if ref.id == DEFAULT_LANGFUSE_ID:
        lf_client = Langfuse(
            public_key=settings.langfuse_public_key,
            secret_key=settings.langfuse_secret_key,
            host=settings.langfuse_host,
        )
        model = OpenAIChatModel(
            kwargs["model_id"],
            provider=OpenRouterProvider(api_key=settings.openrouter_api_key),
        )
    else:
        with SessionLocal() as db:
            row = get_langproj_conn(db, id=ref.id, user_id=user_id)
            if row is None:
                raise KeyError(f"langfuse project '{ref.id}' not found for this user")
            secret = get_connection_secret(db, id=ref.id, user_id=user_id)
            lf_client = Langfuse(
                public_key=row.public_key,
                secret_key=secret,
                host=row.host,
            )
            model = OpenAIChatModel(
                kwargs["model_id"],
                provider=OpenRouterProvider(api_key=get_open_router_key(db, id=ref.id, user_id=user_id)),
            )
    
    # The LLM node passes its contract's output_slots dict ({slot: schema}); pydantic-ai
    # wants ONE output type, so collapse the slots into a single model whose fields ARE
    # the slots. The node reads result.output.<slot> back out per slot to emit them all.
    from pydantic import create_model
    slots = kwargs["output_type"]
    out_model = create_model("LlmOutput", **{s: (schema, ...) for s, schema in slots.items()})

    # Per-agent instrumentation is a *capability* in pydantic-ai 2.x (there is no
    # `instrument=` kwarg on Agent). Routing each agent to its own Langfuse project's
    # tracer_provider is what makes per-graph/per-node Langfuse projects work.
    return Agent(
        model,
        output_type=out_model,
        instructions=kwargs["prompt"],
        capabilities=[
            Instrumentation(
                settings=InstrumentationSettings(
                    tracer_provider=lf_client._resources.tracer_provider,
                )
            )
        ],
    )


@binding_exists_check("llm")
def langfuse_ref_exists(ref: ResourceRef, user_id: str, db: Session) -> bool:
    from app.db.repositories.resources.langfuse_projects import get_langproj_conn
    return get_langproj_conn(db, id=ref.id, user_id=user_id) is not None


