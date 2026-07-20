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

    @staticmethod
    def is_base_model(spec, errors) -> tuple[bool, str]:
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
        if container == "Collection" and isinstance(contained_arg, str) and contained_arg in SCALARS:
            errors.append(f"Collection cannot wrap scalar '{contained_arg}': its 'arg' must be a schema name")
            return False, ""
        return SchemaBuilder.is_base_model(contained_arg, errors)


    def populate_digraph(self, name=None):
        self.G = nx.DiGraph() # creating the digraph object

        spec_errors: dict[str, list[str]] = {}
        missing_ref_dict: dict[str, list[str]] = {} # schema_name -> list of field_name
        for schema_name, fields in self.schemas_dict.items():    # each value is a schema and schema name
            self.G.add_node(schema_name)                         # add the name which shoudl be unique (the name is what it used as other fields)
            for field in fields:    # all the other fields, some can be scalars
                local: list[str] = []

                is_model, field_name = SchemaBuilder.is_base_model(fields[field], local) # this ensures is its is a lsit of basemodel, it return the inner model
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
            is_model, field_name = SchemaBuilder.is_base_model(field, errors)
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
        
    def collect_broken(self) -> dict[str, list[str]]:
        """One graph walk that flags every schema in the namespace that doesn't
        build, mapping each to its errors: a bad spec or unknown ref in its own
        fields, a (transitive) dependency on such a schema, or membership in a
        reference cycle. A schema absent from the result builds cleanly. Populates
        self.G (edges point dependency → dependent). This is the single source of
        truth for schema validity — get_correct_schemas and GET /schemas/validate
        both derive from it, so there's one walk instead of one-per-schema."""
        self.G = nx.DiGraph()
        broken: dict[str, list[str]] = {}

        # 1 — own spec / unknown-ref errors, building dependency edges as we go.
        for schema_name, fields in self.schemas_dict.items():
            self.G.add_node(schema_name)
            errs: list[str] = []
            for spec in fields.values():
                is_model, field_name = SchemaBuilder.is_base_model(spec, errs)
                if is_model and field_name not in self.schemas_dict:
                    errs.append(f"schema '{schema_name}' references unknown type '{field_name}'")
                elif is_model:
                    self.G.add_edge(field_name, schema_name)
            if errs:
                broken[schema_name] = errs

        # 2 — cascade: anything (transitively) depending on a self-broken schema
        #     can't build either. (Cycles are handled next and don't cascade —
        #     matching validate_single_schema, which flags only cycle members.)
        for name in set(broken):
            for dep in nx.descendants(self.G, name):
                broken.setdefault(dep, []).append(f"depends on invalid schema '{name}'")

        # 3 — cycles: reuse cycle_through (SCC-based) to flag each cycle member.
        for name in self.schemas_dict:
            if name not in broken:
                msg = self.cycle_through(name)
                if msg is not None:
                    broken[name] = [msg]

        return broken

    def get_correct_schemas(self) -> tuple[list[str], list[str]]:
        # Valid schemas in dependency order (for materialization), plus the broken
        # names. Derived from the single collect_broken walk (populates self.G).
        broken = self.collect_broken()
        valid = {k for k in self.schemas_dict if k not in broken}
        return list(nx.topological_sort(self.G.subgraph(valid))), list(broken)


    def get_declaration_order(self) -> list[str]: # Raises NetworkXUnfeasible if the graph has cycles.
        return list(nx.topological_sort(self.G))
        

