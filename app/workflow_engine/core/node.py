from pydantic import BaseModel
from .binding import ResourceRef 
'''
this is class is used to communicate wth frontend, it contain the data necessary to build the correct nodes in the graphj

class NodeDef:
    id: str -> unique id identifier for the node instance
    type: str-> node type, must be present in node registry (e.g v1_proc_1)
    config: dict -> this is the user input with the schema of the node contract
'''

class NodeDef(BaseModel):
    id: str
    type: str
    config: dict = {} # user configurations, deafult to {}
    bindings: dict[str, ResourceRef]= {} # dict[alias, ResourceRef] by default they are None, each dict must be validated by its kind (use alg similar to resolve) 

    # config also contains a field config["subgraph_id"] = subgraph if the node is a subgraph node

    def update_config(self, new_config):
        self.config = new_config