from .registry import binding_kind
from ..core.binding import ResourceRef

@binding_kind("s3")
def resolve_store(ref: ResourceRef, user_id: str):   # -> boto3 client / ObjectStore
    ...