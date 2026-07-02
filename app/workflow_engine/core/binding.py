from pydantic import BaseModel

class ResourceRef(BaseModel):
    kind: str
    alias: str # must be a unique name, if not uniqu it gets overidden, alias = database.name given by user
    id: str