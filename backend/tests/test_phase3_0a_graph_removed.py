"""Phase 3.0a tests: Graph view endpoint removed while bidirectional links & wiki-links remain intact."""

from __future__ import annotations

from fastapi.testclient import TestClient


def test_graph_endpoint_removed_and_bidirectional_links_preserved(
    owner_client: TestClient,
) -> None:
    # 1. GET /api/v1/graph must return 404 after Phase 3.0a removal
    resp = owner_client.get("/api/v1/graph")
    assert resp.status_code == 404

    # 2. Bidirectional node_links and [[wiki-link]] auto-sync remain fully functional
    target = owner_client.post(
        "/api/v1/nodes",
        json={"type_key": "item", "title": "RimWorld", "summary": "Colony sim"},
    ).json()
    source = owner_client.post(
        "/api/v1/nodes",
        json={
            "type_key": "note",
            "title": "Modding Notes",
            "markdown_body": "See [[RimWorld]] for load order notes.",
        },
    ).json()

    source_detail = owner_client.get(f"/api/v1/nodes/{source['id']}").json()
    target_detail = owner_client.get(f"/api/v1/nodes/{target['id']}").json()
    assert any(lk["target_node_id"] == target["id"] for lk in source_detail["outgoing_links"])
    assert any(lk["source_node_id"] == source["id"] for lk in target_detail["incoming_links"])

    # Explicit manual link creation still works
    extra = owner_client.post(
        "/api/v1/nodes",
        json={"type_key": "item", "title": "RimSort", "summary": "Mod manager"},
    ).json()
    link_resp = owner_client.post(
        "/api/v1/links",
        json={
            "source_node_id": extra["id"],
            "target_node_id": target["id"],
            "relation_type": "companion_tool",
        },
    )
    assert link_resp.status_code == 201
    target_after = owner_client.get(f"/api/v1/nodes/{target['id']}").json()
    assert any(
        lk["source_node_id"] == extra["id"] and lk["relation_type"] == "companion_tool"
        for lk in target_after["incoming_links"]
    )
