from pydantic import BaseModel
from resource_ref import ResourceRef

class DbRef(ResourceRef):
    kind = "db"
    id: str # id from the dbs table that contains all the info on how to connect tot he db
