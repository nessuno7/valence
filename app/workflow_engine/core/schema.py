from pydantic import BaseModel


class SchemaDef(BaseModel):
    id: str
    name: str
    structure:  dict # json dict containing the whole structure of the schema

# TODO: it is not neede, will delete later