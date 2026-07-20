"""User-node namespace + identifier rules, driven ONLY through the HTTP API.

Two create-time guards on POST /nodes/, both previously untested:

  1. NAMESPACE (create_node, user_nodes.py:81-82) — a user node's name shares one flat
     namespace with the developer node registry. Creating a node named after a dev type
     (e.g. `map_node`, `subgraph_reference`) collides → 409, raised BEFORE any structural
     check or DB write. (The same guard also rejects a name already taken by another user
     node, but that path is exercised elsewhere.)

  2. DOT-FREE (NodeDefinitionPayload._name_dot_free → reject_dot, user_nodes.py:30) — '.'
     is a reserved delimiter (subgraph boundary keys `{node_id}.{port}`, node-type
     `base_subgraph.{id}` resolution), so a node name containing '.' is rejected by the
     Pydantic field_validator → 422, before the endpoint body runs.

These hit only the app + DB (no worker/Temporal), but still skip if the app is unreachable.
"""
import uuid

import httpx
import pytest

from tests import live

pytestmark = live.skip_if_offline


@pytest.fixture(scope="module")
def c():
    client = httpx.Client(base_url=live.BASE_URL, timeout=30.0, follow_redirects=True)
    yield client
    client.close()


# Dev node types the create guard must protect (registry.developer_nodes_dict()). Both
# are real @register_node names; the graph engine resolves them, so a user node may not
# shadow one.
@pytest.mark.parametrize("dev_type", ["map_node", "subgraph_reference"])
def test_name_colliding_with_dev_node_type_is_rejected(c, dev_type):
    # type/contract are arbitrary here: the namespace check fires before any structural
    # validation, so the request never reaches _check_structure.
    r = c.post("/nodes/", json={"name": dev_type, "type": "Trigger", "contract": "irrelevant",
                                "code_submission": "def run(configs):\n    return {}\n"})
    assert r.status_code == 409, r.text
    assert dev_type in r.json()["detail"]


def test_name_containing_dot_is_rejected(c):
    # reject_dot raises in a Pydantic field_validator → FastAPI 422 (request-body invalid),
    # so a broken contract/type never even gets looked at.
    r = c.post("/nodes/", json={"name": f"bad.node_{uuid.uuid4().hex[:8]}", "type": "Trigger",
                                "contract": "irrelevant",
                                "code_submission": "def run(configs):\n    return {}\n"})
    assert r.status_code == 422, r.text
    assert "." in r.text  # the validator message names the reserved delimiter
