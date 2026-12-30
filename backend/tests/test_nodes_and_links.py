"""Tests for dynamic NodeTypeSchemas, Nodes CRUD, FTS5 search, and [[wiki-link]] bidirectional sync."""

from __future__ import annotations

from fastapi.testclient import TestClient


def test_custom_schema_validation_and_fts_search(owner_client: TestClient):
    # Built-in schemas seeded
    schemas = owner_client.get("/api/v1/schemas").json()["items"]
    keys = {s["type_key"] for s in schemas}
    assert {"item", "media", "note"}.issubset(keys)

    # Register custom schema `anime`
    up = owner_client.put(
        "/api/v1/schemas",
        json={
            "type_key": "anime",
            "display_name": "动画番剧",
            "icon": "tv",
            "fields_schema": {
                "episodes": {"type": "number", "min": 1},
                "rating": {"type": "rating", "min": 1, "max": 10},
                "scores": {"type": "multi_rating", "min": 1, "max": 10},
                "bangumi": {"type": "external_id"},
            },
        },
    )
    assert up.status_code == 200

    # Invalid rating (>10) rejected with 422
    bad = owner_client.post(
        "/api/v1/nodes",
        json={
            "type_key": "anime",
            "title": "Frieren",
            "properties": {"rating": 15},
        },
    )
    assert bad.status_code == 422
    assert bad.json()["code"] == "SCHEMA_VALIDATION_FAILED"

    # Unknown property rejected
    unknown = owner_client.post(
        "/api/v1/nodes",
        json={
            "type_key": "anime",
            "title": "Frieren",
            "properties": {"not_in_schema": "oops"},
        },
    )
    assert unknown.status_code == 422

    # Valid node creation
    ok = owner_client.post(
        "/api/v1/nodes",
        json={
            "type_key": "anime",
            "title": "葬送的芙莉莲",
            "summary": "温柔而悠长的奇幻冒险旅程",
            "markdown_body": "配乐由 Evan Call 创作，极具史诗感。",
            "properties": {
                "episodes": 28,
                "rating": 9.5,
                "scores": {"剧情": 9.5, "音乐": 10},
                "bangumi": {"platform": "bangumi", "id": "400602"},
            },
            "tags": ["奇幻", "治愈"],
        },
    )
    assert ok.status_code == 201
    node_id = ok.json()["id"]

    # FTS5 & CJK search across body and properties
    res_body = owner_client.get("/api/v1/nodes", params={"q": "Evan Call"}).json()
    assert res_body["total"] == 1
    assert res_body["items"][0]["id"] == node_id

    res_cjk = owner_client.get("/api/v1/nodes", params={"q": "芙莉莲", "tag": "奇幻"}).json()
    assert res_cjk["total"] == 1

    res_prop = owner_client.get("/api/v1/nodes", params={"q": "400602"}).json()
    assert res_prop["total"] == 1


def test_wikilink_sync_and_bidirectional_backlinks(owner_client: TestClient):
    game = owner_client.post(
        "/api/v1/nodes",
        json={"type_key": "item", "title": "Hollow Knight"},
    ).json()
    ost = owner_client.post(
        "/api/v1/nodes",
        json={
            "type_key": "media",
            "title": "Hollow Knight OST",
            "markdown_body": (
                "Composed by Christopher Larkin for [[Hollow Knight|ost_of]].\n"
                "```md\nIgnore code block [[Hollow Knight|ignored]]\n```"
            ),
        },
    ).json()

    # Outgoing wiki-link synced automatically
    assert len(ost["outgoing_links"]) == 1
    assert ost["outgoing_links"][0]["target_node_id"] == game["id"]
    assert ost["outgoing_links"][0]["relation_type"] == "ost_of"
    assert ost["outgoing_links"][0]["origin"] == "wiki_link"

    # Incoming backlink visible on target node
    game_detail = owner_client.get(f"/api/v1/nodes/{game['id']}").json()
    assert len(game_detail["incoming_links"]) == 1
    assert game_detail["incoming_links"][0]["source_node_id"] == ost["id"]

    # Add a manual link, then remove wiki-link from markdown: manual link must survive!
    manual = owner_client.post(
        "/api/v1/links",
        json={
            "source_node_id": ost["id"],
            "target_node_id": game["id"],
            "relation_type": "companion_of",
        },
    )
    assert manual.status_code == 201

    updated_ost = owner_client.patch(
        f"/api/v1/nodes/{ost['id']}",
        json={"markdown_body": "No more wiki links here."},
    ).json()
    assert len(updated_ost["outgoing_links"]) == 1
    assert updated_ost["outgoing_links"][0]["origin"] == "manual"
    assert updated_ost["outgoing_links"][0]["relation_type"] == "companion_of"


def test_per_tag_rating_categories_filtering_sorting_and_rollback(owner_client: TestClient):
    cat = owner_client.post(
        "/api/v1/tags/categories",
        json={"name": "视听维度", "color": "#f59e0b"},
    ).json()

    n1 = owner_client.post(
        "/api/v1/nodes",
        json={
            "type_key": "item",
            "title": "Nier Automata",
            "tag_ratings": [
                {"name": "音乐", "rating": 10, "category_id": cat["id"]},
                {"name": "剧情", "rating": 9},
            ],
        },
    ).json()
    assert n1["average_tag_rating"] == 9.5
    assert n1["rated_tag_count"] == 2
    music_tag = next(t for t in n1["tags"] if t["name"] == "音乐")
    assert music_tag["rating"] == 10
    assert music_tag["category_name"] == "视听维度"
    assert music_tag["category_color"] == "#f59e0b"

    n2 = owner_client.post(
        "/api/v1/nodes",
        json={
            "type_key": "item",
            "title": "Average Game",
            "tag_ratings": [{"name": "音乐", "rating": 6}],
        },
    ).json()
    assert n2["average_tag_rating"] == 6.0

    n3 = owner_client.post(
        "/api/v1/nodes",
        json={"type_key": "item", "title": "Unrated Node", "tags": ["待玩"]},
    ).json()
    assert n3["average_tag_rating"] is None

    # Invalid range rating_min > rating_max rejected
    bad_range = owner_client.get(
        "/api/v1/nodes", params={"rating_min": 9, "rating_max": 5}
    )
    assert bad_range.status_code == 422
    assert bad_range.json()["code"] == "RATING_RANGE_INVALID"

    # Filter rating_min=8 -> only Nier Automata matches
    high = owner_client.get("/api/v1/nodes", params={"rating_min": 8}).json()
    assert [it["id"] for it in high["items"]] == [n1["id"]]

    # Sort by rating_desc -> n1 (9.5), n2 (6.0), n3 (None last)
    sorted_nodes = owner_client.get(
        "/api/v1/nodes", params={"sort": "rating_desc"}
    ).json()["items"]
    assert [it["id"] for it in sorted_nodes] == [n1["id"], n2["id"], n3["id"]]

    # Live upsert per-tag rating and verify AuditLog rollback restores prior rating
    up = owner_client.put(
        f"/api/v1/nodes/{n2['id']}/tags",
        json={"name": "音乐", "rating": 8},
    ).json()
    assert up["average_tag_rating"] == 8.0

    logs = owner_client.get(
        "/api/v1/audit-logs", params={"entity_id": n2["id"]}
    ).json()["items"]
    latest_update = next(lg for lg in logs if lg["action"] == "node.update")
    rb = owner_client.post(f"/api/v1/audit-logs/{latest_update['id']}/rollback")
    assert rb.status_code == 200
    restored = owner_client.get(f"/api/v1/nodes/{n2['id']}").json()
    assert restored["average_tag_rating"] == 6.0

