"""Cloud-store (kind="s3") binding coverage — the S3 analog of test_bindings.py,
plus the parent↔subgraph object-store conflict matrix.

  1. credential store   — repo stores ciphertext only; the secret getter decrypts
                          for the owner alone
  2. /resources/cloud-services — create/list/delete never leak the secret key
  3. resolver           — s3 existence check (owned / bad id / other user), and
                          get_graph_store picking default vs a chosen ref (raw dict
                          or parsed ResourceRef)
  4. builder warnings   — a subgraph binding a DIFFERENT store than the parent warns
                          (blocking? no — it's a non-blocking finding); binding the
                          SAME store, or inheriting silently, does NOT warn; a nested
                          subgraph's conflict propagates up to the top-level builder

Deterministic: no live MinIO, no boto3 client — get_graph_store's resolver is
monkeypatched so only the ref-selection logic is exercised.

Fixtures (`db`, `client`) come from tests/conftest.py; a valid
CREDENTIALS_ENCRYPTION_KEY must be in the environment (the test target sets one).
"""
from app.core.security import decrypt
from app.db.repositories.resources import cloud_services as repo
from app.workflow_engine.bindings import cloud_store          # imported → registers the s3 checks
from app.workflow_engine.bindings.registry import ref_exists
from app.workflow_engine.builders.graphs.base_builder import Err
from app.workflow_engine.builders.graphs.graph_builder import GraphBuilder, OkGraph
from app.workflow_engine.nodes.registry import registry
from app.workflow_engine.core.binding import (
    DEFAULT_S3_ID,
    DEFAULT_S3_REF,
    ResourceRef,
    default_binding_pool,
)
from app.workflow_engine.core.edge import EdgeDef
from app.workflow_engine.core.graphs.subgraph_def import SubgraphDef
from app.workflow_engine.core.node import NodeDef
from tests.helpers import all_refs_valid, no_subgraph_lookup

USER = "user_dev_001"      # == MOCK_USER_ID
OTHER = "user_other"

_CLOUD = {
    "name": "My AWS",
    "aws_access_key_id": "AKIAEXAMPLE",
    "aws_secret_access_key": "topsecret",
    "bucket": "my-bucket",
    "endpoint_url": None,
    "region_name": "us-east-1",
}


def _save_cloud(db, **over):
    kw = dict(user_id=USER, **_CLOUD)
    kw.update(over)
    return repo.save_cloud_service(db, **kw)


# ─────────────────────────────────────────────────────────────────────────────
# 1. credential store — ciphertext + owner-scoped secret getter
# ─────────────────────────────────────────────────────────────────────────────

def test_cloud_repo_stores_ciphertext_not_plaintext(db):
    row = _save_cloud(db, aws_secret_access_key="pw-xyz")
    assert row.aws_secret_access_key_encrypted != "pw-xyz"        # stored value is ciphertext
    assert decrypt(row.aws_secret_access_key_encrypted) == "pw-xyz"


def test_cloud_secret_getter_decrypts_for_owner_only(db):
    row = _save_cloud(db, aws_secret_access_key="pw-xyz")
    assert repo.get_cloud_secret(db, id=row.id, user_id=USER) == "pw-xyz"
    assert repo.get_cloud_secret(db, id=row.id, user_id=OTHER) is None     # user-scoped
    assert repo.get_cloud_service(db, id=row.id, user_id=OTHER) is None


# ─────────────────────────────────────────────────────────────────────────────
# 2. /resources/cloud-services — the secret never leaves the server
# ─────────────────────────────────────────────────────────────────────────────

def test_router_cloud_create_and_list_never_expose_secret(client):
    r = client.post("/resources/cloud-services", json=_CLOUD)
    assert r.status_code == 200, r.text
    created = r.json()
    assert "aws_secret_access_key" not in created
    assert "aws_secret_access_key_encrypted" not in created
    assert created["bucket"] == "my-bucket"

    listed = client.get("/resources/cloud-services").json()
    assert listed and all(
        "aws_secret_access_key" not in c and "aws_secret_access_key_encrypted" not in c
        for c in listed
    )


def test_router_cloud_delete_round_trip(client):
    cid = client.post("/resources/cloud-services", json=_CLOUD).json()["id"]
    assert client.delete(f"/resources/cloud-services/{cid}").status_code == 200
    assert client.get("/resources/cloud-services").json() == []
    assert client.delete(f"/resources/cloud-services/{cid}").status_code == 404   # gone


# ─────────────────────────────────────────────────────────────────────────────
# 3. resolver — s3 existence check + graph-store ref selection
# ─────────────────────────────────────────────────────────────────────────────

def test_s3_ref_exists_true_for_owned_false_otherwise(db):
    row = _save_cloud(db)
    assert ref_exists(ResourceRef(kind="s3", alias="store", id=row.id), USER, db) is True
    assert ref_exists(ResourceRef(kind="s3", alias="store", id="nope"), USER, db) is False
    assert ref_exists(ResourceRef(kind="s3", alias="store", id=row.id), OTHER, db) is False


def test_get_graph_store_defaults_when_no_store_ref(monkeypatch):
    # Empty pool → the platform default sentinel is resolved, not a DB row.
    monkeypatch.setattr(cloud_store, "get_cloud_store", lambda cid, uid: (cid, uid))
    assert cloud_store.get_graph_store({}, USER) == (DEFAULT_S3_ID, USER)


def test_get_graph_store_uses_picked_ref_raw_or_parsed(monkeypatch):
    # get_graph_store accepts both the raw (JSON dict) and parsed (ResourceRef) pool
    # shapes; either way it resolves the chosen id.
    monkeypatch.setattr(cloud_store, "get_cloud_store", lambda cid, uid: cid)
    parsed = ResourceRef(kind="s3", alias="store", id="abc")
    assert cloud_store.get_graph_store({"store": parsed}, USER) == "abc"
    assert cloud_store.get_graph_store({"store": {"id": "xyz"}}, USER) == "xyz"


# ─────────────────────────────────────────────────────────────────────────────
# 4. builder — parent↔subgraph store conflict warnings
#    (warnings are non-blocking findings collected on b._warnings)
# ─────────────────────────────────────────────────────────────────────────────

_BUCKET_A = ResourceRef(kind="s3", alias="store", id="bucket-a")
_BUCKET_B = ResourceRef(kind="s3", alias="store", id="bucket-b")


def _proc_subgraph(resources=None) -> SubgraphDef:
    """A one-node subgraph (a plain processor with an unconnected in/out, so it has
    a real external boundary). `resources` seeds its graph-level pool."""
    return SubgraphDef(
        nodes={"c": NodeDef(id="c", type="v1_proc_1")},
        edges=[],
        resources=resources or {},
    )


def _parent_warnings(child, *, parent_bindings, node_bindings=None, sid="child-id") -> list[str]:
    """Validate a parent graph that contains a single subgraph node pointing at
    `child`, and return the warnings the builder collected."""
    lookup = lambda s: child if s == sid else None                       # noqa: E731
    b = GraphBuilder(lookup, all_refs_valid, registry).add_node(
        "sg", "base_subgraph", config={"subgraph_id": sid}
    )
    if node_bindings:
        b._nodes["sg"].bindings = node_bindings
    b._bindings = parent_bindings
    b.validate_with_errors()          # warnings are gathered regardless of errors
    return b._warnings


def test_subgraph_overriding_store_via_resources_warns():
    # Child's own resources bind a DIFFERENT s3 store than the parent default → warn.
    warnings = _parent_warnings(
        _proc_subgraph({"store": _BUCKET_A}),
        parent_bindings=default_binding_pool({}),
    )
    assert any("overrides inherited 'store'" in w for w in warnings), warnings


def test_subgraph_overriding_store_via_node_binding_warns():
    # The override can also come from the subgraph NODE's own bindings (not the
    # child's resources) — same conflict, same warning.
    warnings = _parent_warnings(
        _proc_subgraph(),
        parent_bindings=default_binding_pool({}),
        node_bindings={"store": _BUCKET_A},
    )
    assert any("overrides inherited 'store'" in w for w in warnings), warnings


def test_subgraph_same_store_as_parent_does_not_warn():
    # Child binds the SAME store the parent uses (both the platform default) → the
    # refs are equal, so there is nothing to warn about.
    warnings = _parent_warnings(
        _proc_subgraph({"store": DEFAULT_S3_REF}),
        parent_bindings=default_binding_pool({}),
    )
    assert not any("overrides inherited 'store'" in w for w in warnings), warnings


def test_subgraph_inheriting_custom_parent_store_does_not_warn():
    # Parent uses a custom store; child sets nothing of its own → it silently
    # inherits the parent's store. No divergence, no warning.
    warnings = _parent_warnings(
        _proc_subgraph(),
        parent_bindings=default_binding_pool({"store": _BUCKET_A}),
    )
    assert not any("overrides inherited 'store'" in w for w in warnings), warnings


def test_two_subgraph_nodes_reusing_one_subgraph_keep_independent_bindings(client, db):
    # Two base_subgraph nodes (SAME node type) reuse the SAME subgraph, each NODE
    # binding a DIFFERENT store. Each node's binding must be honoured independently.
    # Driven through the real /subgraphs + /graphs API; the observable per-binding
    # signal is the builder's "overrides inherited 'store'" warning — one per node,
    # each naming that node's own bucket.
    #
    # Currently broken: the subgraph-def cache is keyed by subgraph_id, not node id
    # (subgraph_builder.py define_internal_mapping), so the second node is skipped —
    # its schema is never set (KeyError at base_builder.py:364) and its binding is
    # dropped. This test asserts the intended, fixed behaviour.
    bucket_a = _save_cloud(db, name="A", bucket="bucket-a").id
    bucket_b = _save_cloud(db, name="B", bucket="bucket-b").id

    sid = client.post(
        "/subgraphs/",
        json={"name": "leaf", "nodes": {"p1": {"id": "p1", "type": "v1_proc_1"}}, "edges": []},
    ).json()["id"]

    def _sg_node(node_id: str, store_id: str) -> dict:
        return {
            "id": node_id,
            "type": "base_subgraph",
            "config": {"subgraph_id": sid},
            "bindings": {"store": {"kind": "s3", "alias": "store", "id": store_id}},
        }

    r = client.post(
        "/graphs/",
        json={
            "name": "two-instances",
            "nodes": {"sg_a": _sg_node("sg_a", bucket_a), "sg_b": _sg_node("sg_b", bucket_b)},
            "edges": [],
        },
    )
    assert r.status_code == 201, r.text
    warnings = " ".join(r.json()["warnings"])
    assert bucket_a in warnings, warnings   # sg_a's binding honoured
    assert bucket_b in warnings, warnings   # sg_b's binding honoured — the one currently dropped


# ── two nodes, one subgraph, a REQUIRED (non-defaulted) binding ──────────────
# The tests above prove per-node bindings surface as warnings. These prove the
# harder case: a binding the inner node *requires*. 'db' has no graph default
# (unlike 's3'/'llm'), so a subgraph instance that fails to supply it is a hard
# validation ERROR — and each of the two nodes reusing the subgraph must be
# checked against ITS OWN bindings. The first node fully validates + caches the
# subgraph def; the second hits the cached else-branch, where the schema is
# reused but validate_recursive_node_bindings re-checks bindings per instance.

_DB_SALES_A = ResourceRef(kind="db", alias="sales", id="db-a")
_DB_SALES_B = ResourceRef(kind="db", alias="sales", id="db-b")


def _db_subgraph() -> SubgraphDef:
    """Self-contained trigger→sink subgraph (no external boundary, so a base_subgraph
    node reusing it is both trigger and sink) whose trigger REQUIRES a 'db' binding
    (alias 'sales', declared by trigger_db_query)."""
    return SubgraphDef(
        nodes={
            "q": NodeDef(id="q", type="trigger_db_query", config={"query": "SELECT 1"}),
            "s": NodeDef(id="s", type="v1_sink"),
        },
        edges=[EdgeDef(from_node_id="q", from_slot="default", to_node_id="s", to_port="default")],
        resources={},
    )


def _two_db_nodes_result(bindings_a, bindings_b, *, sid="leaf-db"):
    """Validate a parent graph with two base_subgraph nodes pointing at the SAME
    db subgraph, each carrying its own bindings. Returns the builder result."""
    child = _db_subgraph()
    lookup = lambda s: child if s == sid else None                       # noqa: E731
    b = GraphBuilder(lookup, all_refs_valid, registry)
    b.add_node("sg_a", "base_subgraph", config={"subgraph_id": sid})
    b.add_node("sg_b", "base_subgraph", config={"subgraph_id": sid})
    b._nodes["sg_a"].bindings = bindings_a
    b._nodes["sg_b"].bindings = bindings_b
    b._bindings = default_binding_pool({})
    return b.validate_with_errors()


def test_two_subgraph_nodes_each_supply_required_db_binding_validates():
    # Both nodes supply their own (different) 'db' binding → both instances satisfy
    # the inner node's requirement → the graph validates.
    result = _two_db_nodes_result(
        bindings_a={"sales": _DB_SALES_A},
        bindings_b={"sales": _DB_SALES_B},
    )
    assert isinstance(result, OkGraph), result


def test_second_subgraph_node_missing_required_db_binding_fails():
    # sg_a supplies the binding (validates + caches the subgraph); sg_b supplies
    # NOTHING. Per-node isolation: the subgraph def caches only its OWN resources
    # (build_subgraph returns them alongside the builder), so sg_a's 'sales' does
    # not leak to sg_b — sg_b's cached-else-branch binding check finds the inner
    # node's 'sales' requirement unsatisfied and errors.
    result = _two_db_nodes_result(
        bindings_a={"sales": _DB_SALES_A},
        bindings_b={},
    )
    assert isinstance(result, Err), result
    assert any("missing required binding for slot 'sales'" in e for e in result.errors), result.errors


def test_nested_subgraph_store_conflict_propagates_to_top():
    # parent (default store) → child (inherits) → grandchild (binds a different
    # store). The conflict is detected while building the child and must bubble up
    # to the top-level builder's warnings.
    grandchild = _proc_subgraph({"store": _BUCKET_B})
    child = SubgraphDef(
        nodes={"gsg": NodeDef(id="gsg", type="base_subgraph", config={"subgraph_id": "grandchild-id"})},
        edges=[],
        resources={},
    )
    lookup = lambda s: {"child-id": child, "grandchild-id": grandchild}.get(s)   # noqa: E731

    b = GraphBuilder(lookup, all_refs_valid, registry).add_node(
        "sg", "base_subgraph", config={"subgraph_id": "child-id"}
    )
    b._bindings = default_binding_pool({})
    b.validate_with_errors()
    assert any("overrides inherited 'store'" in w for w in b._warnings), b._warnings


# ─────────────────────────────────────────────────────────────────────────────
# 5. builder — a plain NODE (not a subgraph) binding a different store than the
#    graph pool. A file trigger → file sink graph; the sink declares {"store":"s3"}.
# ─────────────────────────────────────────────────────────────────────────────

def _file_graph_warnings(*, graph_bindings, sink_bindings=None) -> list[str]:
    b = GraphBuilder(no_subgraph_lookup, all_refs_valid, registry)
    b._nodes = {
        "t": NodeDef(id="t", type="v1_file_trigger"),
        "sink": NodeDef(id="sink", type="v1_file_head_sink", bindings=sink_bindings or {}),
    }
    b._edges = [EdgeDef(from_node_id="t", from_slot="default", to_node_id="sink", to_port="default")]
    b._bindings = graph_bindings
    b.validate_with_errors()
    return b._warnings


def test_node_overriding_graph_store_warns():
    # Graph store = bucket A; the sink node overrides it with bucket B → warn (the
    # sink would read from a bucket nothing upstream wrote to).
    warnings = _file_graph_warnings(
        graph_bindings=default_binding_pool({"store": _BUCKET_A}),
        sink_bindings={"store": _BUCKET_B},
    )
    assert any("overrides the graph 'store'" in w for w in warnings), warnings


def test_node_overriding_default_graph_store_warns():
    # Even when the graph uses the platform default, a node pinning a custom bucket
    # diverges from the rest of the graph → warn.
    warnings = _file_graph_warnings(
        graph_bindings=default_binding_pool({}),
        sink_bindings={"store": _BUCKET_B},
    )
    assert any("overrides the graph 'store'" in w for w in warnings), warnings


def test_node_matching_graph_store_does_not_warn():
    # Sink binds the SAME store the graph uses → no divergence, no warning.
    warnings = _file_graph_warnings(
        graph_bindings=default_binding_pool({"store": _BUCKET_A}),
        sink_bindings={"store": _BUCKET_A},
    )
    assert not any("overrides the graph 'store'" in w for w in warnings), warnings


def test_node_inheriting_graph_store_does_not_warn():
    # Sink sets nothing of its own → it uses the graph store. No warning.
    warnings = _file_graph_warnings(
        graph_bindings=default_binding_pool({"store": _BUCKET_A}),
    )
    assert not any("overrides the graph 'store'" in w for w in warnings), warnings


# ─────────────────────────────────────────────────────────────────────────────
# 6. subgraph_reference nodes carry NO bindings — the map path relies on this
#    (see SubgraphReferenceNode's class note). A base_subgraph node binding a
#    divergent store warns ('overrides inherited store'); a subgraph_reference
#    node given the SAME divergent store must NOT warn, because its NodeDef.bindings
#    is not part of any binding layer. If it DID warn, its bindings would be honoured
#    at validation time but dropped at runtime (_start_map_node layers the MAP node's
#    bindings, never the ref's) — the exact validate-vs-runtime gap the note rules out.
#    Driven through the real /subgraphs API; the observable is the response warnings.
# ─────────────────────────────────────────────────────────────────────────────

def test_reference_node_bindings_do_not_affect_validation(client, db):
    bucket = _save_cloud(db, name="RefBucket", bucket="ref-bucket").id

    # INNER: lone IntBox->IntBox doubler — the per-element body of a map.
    inner = client.post("/subgraphs/", json={
        "name": "ref-inner",
        "nodes": {"d": {"id": "d", "type": "v1_int_double"}},
        "edges": [],
    }).json()
    assert inner["valid"] is True, inner

    # OUTER: Collection[IntBox] passthrough ─► map ◄─ subgraph_reference(INNER).
    # The reference node pins a store binding at a NON-default bucket.
    r = client.post("/subgraphs/", json={
        "name": "ref-outer",
        "nodes": {
            "idn": {"id": "idn", "type": "v1_proc_2"},
            "sr":  {"id": "sr", "type": "subgraph_reference",
                    "config": {"subgraph_id": inner["id"]},
                    "bindings": {"store": {"kind": "s3", "alias": "store", "id": bucket}}},
            "m":   {"id": "m", "type": "map_node"},
        },
        "edges": [
            {"from_node_id": "idn", "from_slot": "default", "to_node_id": "m", "to_port": "collection"},
            {"from_node_id": "sr",  "from_slot": "default", "to_node_id": "m", "to_port": "subgraph"},
        ],
    })
    assert r.status_code == 201, r.text
    outer = r.json()
    assert outer["valid"] is True, outer

    # A base_subgraph node with this same binding would warn (proven above); the
    # reference node must not — its bindings never enter the validation binding pool.
    warnings = " ".join(outer.get("warnings", []))
    assert bucket not in warnings, f"reference-node bindings leaked into validation: {warnings}"
    assert "'sr'" not in warnings, warnings
