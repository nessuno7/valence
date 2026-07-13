# TODO: might delete file later
from ..schemas.registry import SCALARS, CONTAINERS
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
            container = spec["container"]
            contained_arg = spec["arg"]
        except (KeyError, TypeError):
            errors.append(f"invalid type spec {spec!r}: expected a scalar/model name or a container with 'container' and 'arg' keys")
            return False, ""
        if container not in CONTAINERS:
            errors.append(f"unknown container '{container}': expected one of {', '.join(sorted(CONTAINERS))}")
            return False, ""
        return self.is_base_model(contained_arg, errors)


    def populate_digraph(self, name=None):
        self.G = nx.DiGraph() # creating the digraph object

        spec_errors: dict[str, list[str]] = {}
        missing_ref_dict: dict[str, list[str]] = {} # schema_name -> list of field_name
        for schema_name, fields in self.schemas_dict.items():    # each value is a schema and schema name
            self.G.add_node(schema_name)                         # add the name which shoudl be unique (the name is what it used as other fields)
            for field in fields:    # all the other fields, some can be scalars
                local: list[str] = []

                is_model, field_name = self.is_base_model(fields[field], local) # this ensures is its is a lsit of basemodel, it return the inner model
                if is_model:            # dict contanis direct ref to othe models only — no recursion
                    if field_name not in self.schemas_dict:
                        if name is not None:
                            missing_ref_dict.setdefault(schema_name, []).append(field_name)
                        else:
                            local.append(f"schema '{schema_name}' references unknown type '{field_name}'")
                    else:
                        self.G.add_edge(field_name, schema_name)

                if local:
                    spec_errors.setdefault(schema_name, []).extend(local)

        errors = []
        
        if name is not None:
            ancestors = nx.ancestors(self.G, name) 
            for schema_name, fields_list in missing_ref_dict.items():
                if schema_name in ancestors:
                    errors.append(f"schema '{schema_name}' references unknown type(s): {', '.join(fields_list)}")

            for schema_name, msgs in spec_errors.items():
                if schema_name in ancestors:
                    errors.extend(msgs)
        else:
            for msgs in spec_errors.values():            # validate_schemas (whole-namespace) wants them all
                errors.extend(msgs)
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
        
        errors.extend(self.populate_digraph(name=name))

        rs = self.cycle_through(name)
        if rs is not None:
            errors.append(rs)

        if errors:
            return Err(errors=errors)
        else:
            return Ok()
        
    def get_correct_schemas(self) -> tuple[list[str], list[str]]:
        self.G = nx.DiGraph() # creating the digraph object

        broken_schemas: set[str] = set()

        # find all the brokne nodes
        for schema_name, fields in self.schemas_dict.items():    # each value is a schema and schema name
            self.G.add_node(schema_name)                         # add the name which shoudl be unique (the name is what it used as other fields)
            for field in fields:    # all the other fields, some can be scalars
                errors = []
                is_model, field_name = self.is_base_model(fields[field], errors) # this ensures is its is a lsit of basemodel, it return the inner model
                if errors:
                    broken_schemas.add(schema_name)
                if is_model:            # dict contanis direct ref to othe models only — no recursion
                    if field_name not in self.schemas_dict:
                        broken_schemas.add(schema_name)                        
                    else:
                        self.G.add_edge(field_name, schema_name)
        
        # remove all the children of broken nodes
        
        for schema_name in list(broken_schemas):
            broken_schemas |= nx.descendants(self.G, schema_name)


        # find all the nodes in cycles
        for schema_name in self.schemas_dict:
            if schema_name not in broken_schemas:
                if self.cycle_through(schema_name) is not None:
                    broken_schemas.add(schema_name)

        # return all schemas that are not broken
        valid = {k: v for k, v in self.schemas_dict.items() if k not in broken_schemas}
        return list(nx.topological_sort(self.G.subgraph(valid))), list(broken_schemas)


    def get_declaration_order(self) -> list[str]: # Raises NetworkXUnfeasible if the graph has cycles.
        return list(nx.topological_sort(self.G))

        

