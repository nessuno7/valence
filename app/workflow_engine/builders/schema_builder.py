# TODO: might delete file later
from ..schemas.catalog.registry import SCALARS
import networkx as nx
from .graphs.base_builder import Ok, Err


class SchemaValidationError(Exception):
    """Raised when a single schema fails validation. Carries every message so the
    API can return them all to the client and skip the DB write."""
    def __init__(self, errors: list[str]):
        self.errors = errors
        super().__init__("; ".join(errors))


class SchemaBuilder():
    def __init__(self, schemas_dict: dict[str, dict]):
        self.schemas_dict = schemas_dict
        self.G: nx.DiGraph

    def is_base_model(self, spec, errors) -> tuple[bool, str]:
        if isinstance(spec, str):
            if spec in SCALARS:
                return False, ""
            return True, spec
        # not a str → a container spec like {"container": "list", "arg": <spec>}
        try:
            contained_arg = spec["arg"]
        except (KeyError, TypeError):
            errors.append(f"invalid type spec {spec!r}: expected a scalar/model name or a container with an 'arg' key")
            return False, ""
        return self.is_base_model(contained_arg, errors)


    def populate_digraph(self, name=None):
        self.G = nx.DiGraph() # creating the digraph object

        errors = []
        missing_ref_dict: dict[str, list[str]] = {} # schema_name -> list of field_name
        for schema_name, fields in self.schemas_dict.items():    # each value is a schema and schema name
            self.G.add_node(schema_name)                         # add the name which shoudl be unique (the name is what it used as other fields)
            for field in fields:    # all the other fields, some can be scalars
                is_model, field_name = self.is_base_model(fields[field], errors) # this ensures is its is a lsit of basemodel, it return the inner model
                if is_model:            # dict contanis direct ref to othe models only — no recursion
                    if field_name not in self.schemas_dict:
                        if name is not None:
                            missing_ref_dict.setdefault(schema_name, []).append(field_name)
                        else:
                            errors.append(f"schema '{schema_name}' references unknown type '{field_name}'")
                    else:
                        self.G.add_edge(field_name, schema_name)

        if name is not None:
            for schema_name, fields_list in missing_ref_dict.items():
                if nx.has_path(self.G, schema_name, name):
                    errors.append(f"schema '{schema_name}' references unknown type(s): {', '.join(fields_list)}")

        return errors

    def validate_schemas(self):
        errors = self.populate_digraph()
        cycles = [list(c) for c in nx.simple_cycles(self.G)] # expontential soonly sue whenuser wants to check ALL errors
        
        if not cycles:
            if errors:
                return Err(errors=errors)
            else:
                return Ok()
        else:
            errors.extend(f"circular reference: {' → '.join(cycle + cycle[:1])}" for cycle in cycles)
            return Err(errors=errors)
        
    def cycle_through(self, name) -> str | None:
        if self.G.has_edge(name, name):           # self-reference
            return f"schema '{name}' references itself"
        for comp in nx.strongly_connected_components(self.G):   # O(V + E)
            if name in comp and len(comp) > 1:
                cycle = nx.find_cycle(self.G.subgraph(comp))     # ordered [(u, v), ...]
                path = [u for u, _ in cycle] + [cycle[0][0]]
                return f"circular reference: {' → '.join(path)}"
        return None

    def validate_single_schema(self, name):
        errors = []
        fields_not_present = []
        for field in self.schemas_dict[name].values():
            is_model, field_name = self.is_base_model(field, errors)
            if is_model:
                if field_name not in self.schemas_dict:
                    fields_not_present.append(field_name)
                    
        if fields_not_present:
            raise SchemaValidationError(
                [f"schema '{name}' references unknown type '{fn}'" for fn in fields_not_present]
            )
        
        # TODO: Raise an error to stop it from being uploaded
        errors.extend(self.populate_digraph(name=name))

        rs = self.cycle_through(name)
        if rs is not None:
            errors.append(rs)

        if errors:
            return Err(errors=errors)
        else:
            return Ok()


    def get_declaration_order(self) -> list[str]: # Raises NetworkXUnfeasible if the graph has cycles.
        return list(nx.topological_sort(self.G))

        

