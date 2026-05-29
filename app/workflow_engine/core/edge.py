from pydantic import BaseModel

'''
This class is used to build edge from the front end data

class EdgeDef:
from_node_id: str -> id of node edge comes out from
from_slot: str -> node output follows a weel defined Pydantci class/data structure,
                    from_slot is the key to one of the elements of that dict

to_node_id: str -> id of node edge comes towards
to_port: Pydantic class -> node input follow a Pydantic model, to_slot is the name of the input port key in the Pydantic model
'''

class EdgeDef(BaseModel):
    from_node_id: str
    from_slot: str
    to_node_id: str
    to_port: str
