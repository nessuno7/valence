from .registry import binding_kind
from ..core.binding import ResourceRef

@binding_kind("llm")
def resolve_llm(ref: ResourceRef, user_id: str):     # -> configured LLM client (+ pydantic output type)
    ...