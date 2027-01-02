"""Phase 2.4 tests: GET /api/v1/graph filtering, local BFS focus (depth 1 & 2), max_nodes cap, and 404 guard."""

from __future__ import annotations

from fastapi.testclient import TestClient


def test_graph_endpoint_filters_local_focus_and_bounds(owner_client: TestClient):
    n1 = owner_client.post(
        "/api/v1/nodes",
        json={"type_key": "item", "title": "RimWorld", "tags": ["scifi"]},
    ).json()
    n2 = owner_client.post(
        "/api/v1/nodes",
        json={"type_key": "item", "title": "Stellaris", "tags": ["scifi"]},
    ).json()
    n3 = owner_client.post(
        "/api/v1/nodes",
        json={"type_key": "note", "title": "Strategy Review", "tags": ["review"]},
    ).json()
    n4 = owner_client.post(
        "/api/v1/nodes",
        json={"type_key": "item", "title": "Unrelated Book", "tags": ["lit"]},
    ).json()

    owner_client.put(
        f"/api/v1/nodes/{n1['id']}/tags",
        json={"name": "scifi", "rating": 9},
    )

    # Chain n1 -> n2 -> n3; n4 isolated
    owner_client.post(
        "/api/v1/links",
        json={"source_node_id": n1["id"], "target_node_id": n2["id"], "relation_type": "related"},
    )
    owner_client.post(
        "/api/v1/links",
        json={"source_node_id": n2["id"], "target_node_id": n3["id"], "relation_type": "review_of"},
    )

    # Full graph returns all 4 nodes and 2 edges
    g_all = owner_client.get("/api/v1/graph").json()
    assert len(g_all["nodes"]) == 4
    assert len(g_all["edges"]) == 2
    assert g_all["truncated"] is False
    n1_node = next(n for n in g_all["nodes"] if n["id"] == n1["id"])
    assert n1_node["average_tag_rating"] == 9.0
    assert n1_node["degree"] == 1

    # Local focus depth=1 around n1 -> returns {n1, n2} and 1 edge
    g_d1 = owner_client.get(f"/api/v1/graph?center_node_id={n1['id']}&depth=1").json()
    assert {n["id"] for n in g_d1["nodes"]} == {n1["id"], n2["id"]}
    assert len(g_d1["edges"]) == 1

    # Local focus depth=2 around n1 -> returns {n1, n2, n3} and 2 edges (n4 excluded)
    g_d2 = owner_client.get(f"/api/v1/graph?center_node_id={n1['id']}&depth=2").json()
    assert {n["id"] for n in g_d2["nodes"]} == {n1["id"], n2["id"], n3["id"]}
    assert len(g_d2["edges"]) == 2

    # Tag filter applies cleanly and bounds edges to returned nodes
    g_tag = owner_client.get("/api/v1/graph?tag=scifi").json()
    assert {n["id"] for n in g_tag["nodes"]} == {n1["id"], n2["id"]}
    assert len(g_tag["edges"]) == 1

    # max_nodes truncation flag works
    g_cap = owner_client.get("/api/v1/graph?max_nodes=2").json()
    assert len(g_cap["nodes"]) == 2
    assert g_cap["truncated"] is True
    assert g_cap["total_matched"] == 4

    # max_nodes truncation preserves 1-hop neighbor (n2) ahead of newer 2-hop neighbor (n3)
    owner_client.patch(f"/api/v1/nodes/{n3['id']}", json={"summary": "Updated most recently"})
    g_local_cap = owner_client.get(
        f"/api/v1/graph?center_node_id={n1['id']}&depth=2&max_nodes=2"
    ).json()
    assert {n["id"] for n in g_local_cap["nodes"]} == {n1["id"], n2["id"]}
    assert len(g_local_cap["edges"]) == 1
    assert g_local_cap["truncated"] is True

    # Unknown center node -> 404
    assert owner_client.get("/api/v1/graph?center_node_id=nonexistent").status_code == 404
    assert n4["id"] not in {n["id"] for n in g_d2["nodes"]}
