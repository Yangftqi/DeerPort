"""Phase 3.2b integration tests: MCP remote/base64/icon tools, attach_vault_resource, and AuditLog rollback."""

from __future__ import annotations

import base64
import io
import socket
import struct
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from deerport.mcp import tool_registry as tool_registry_mod
from deerport.services.auth_service import Principal


def _make_png(size: tuple[int, int] = (48, 48), color: tuple[int, int, int] = (90, 140, 230)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


def _make_ico(size: tuple[int, int] = (32, 32)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGBA", size, (220, 100, 50, 255)).save(buf, format="ICO", sizes=[size])
    return buf.getvalue()


def _build_minimal_pe_with_png_icon(png_bytes: bytes) -> bytes:
    pe_off = 0x80
    opt_size = 224
    sec_rva = 0x1000
    sec_raw_ptr = 0x200
    rsrc = bytearray(0x100 + len(png_bytes))
    struct.pack_into("<IIHHHH", rsrc, 0x000, 0, 0, 0, 0, 0, 2)
    struct.pack_into("<II", rsrc, 0x010, 3, 0x80000020)
    struct.pack_into("<II", rsrc, 0x018, 14, 0x80000038)
    struct.pack_into("<IIHHHH", rsrc, 0x020, 0, 0, 0, 0, 0, 1)
    struct.pack_into("<II", rsrc, 0x030, 1, 0x80000050)
    struct.pack_into("<IIHHHH", rsrc, 0x038, 0, 0, 0, 0, 0, 1)
    struct.pack_into("<II", rsrc, 0x048, 1, 0x80000068)
    struct.pack_into("<IIHHHH", rsrc, 0x050, 0, 0, 0, 0, 0, 1)
    struct.pack_into("<II", rsrc, 0x060, 1033, 0x00000080)
    struct.pack_into("<IIHHHH", rsrc, 0x068, 0, 0, 0, 0, 0, 1)
    struct.pack_into("<II", rsrc, 0x078, 1033, 0x00000090)
    struct.pack_into("<IIII", rsrc, 0x080, sec_rva + 0x100, len(png_bytes), 0, 0)
    struct.pack_into("<IIII", rsrc, 0x090, sec_rva + 0x0C0, 20, 0, 0)
    struct.pack_into("<HHH", rsrc, 0x0C0, 0, 1, 1)
    struct.pack_into("<BBBBHHIH", rsrc, 0x0C6, 48, 48, 0, 0, 1, 32, len(png_bytes), 1)
    rsrc[0x100 : 0x100 + len(png_bytes)] = png_bytes

    pe = bytearray(sec_raw_ptr + len(rsrc))
    pe[0:2] = b"MZ"
    struct.pack_into("<I", pe, 0x3C, pe_off)
    pe[pe_off : pe_off + 4] = b"PE\x00\x00"
    struct.pack_into("<HHIIIHH", pe, pe_off + 4, 0x014C, 1, 0, 0, 0, opt_size, 0x0102)
    opt_off = pe_off + 24
    struct.pack_into("<H", pe, opt_off, 0x10B)
    struct.pack_into("<II", pe, opt_off + 112, sec_rva, len(rsrc))
    sec_hdr = opt_off + opt_size
    pe[sec_hdr : sec_hdr + 8] = b".rsrc\x00\x00\x00"
    struct.pack_into("<IIII", pe, sec_hdr + 8, len(rsrc), sec_rva, len(rsrc), sec_raw_ptr)
    pe[sec_raw_ptr : sec_raw_ptr + len(rsrc)] = rsrc
    return bytes(pe)


def _agent(*scopes: str) -> Principal:
    return Principal(
        actor_type="token",
        actor_id="agent-32b",
        scopes=frozenset(scopes),
        token_name="agent-32b",
    )


def _dns_returning(ips: list[str]):
    def _resolver(host: str, port: int, type: int = 0) -> list[Any]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port)) for ip in ips]

    return _resolver


def test_import_remote_image_pinned_ip_vault_dedupe_and_single_step_proposal(
    owner_client: TestClient,
) -> None:
    container = owner_client.app.state.container  # type: ignore[attr-defined]
    reg = container.tool_registry
    png_bytes = _make_png((64, 36), (40, 180, 120))
    seen_requests: list[tuple[str, str, str | None]] = []

    def _client_factory(*, timeout):
        def _handler(request: httpx.Request) -> httpx.Response:
            seen_requests.append(
                (str(request.url), request.headers.get("host", ""), request.extensions.get("sni_hostname"))
            )
            return httpx.Response(200, content=png_bytes, headers={"content-type": "application/octet-stream"})

        return httpx.Client(transport=httpx.MockTransport(_handler), timeout=timeout, follow_redirects=False)

    active_node = owner_client.post("/api/v1/nodes", json={"type_key": "item", "title": "DLsite Work"}).json()

    res1 = reg.import_remote_image(
        _agent("write:proposals"),
        url="https://img.example.org/work/RJ123456.jpg",
        node_id=active_node["id"],
        visual_slot="cover_landscape",
        display_name="rj123456_cover",
        rationale="Official cover from store",
        resolver=_dns_returning(["93.184.216.34"]),
        client_factory=_client_factory,
    )
    assert res1["mode"] == "proposal_staged"
    assert seen_requests[0][0].startswith("https://93.184.216.34/work/RJ123456.jpg")
    assert seen_requests[0][1] == "img.example.org"
    assert seen_requests[0][2] == "img.example.org"
    assert res1["resource"]["mime_type"] == "image/png"
    assert res1["resource"]["display_name"].endswith(".png")
    assert res1["proposal"]["action_type"] == "attach_vault_resource"
    assert res1["proposal"]["diff_preview"]["attach_vault_resource"]["preview_resource_id"] == res1["resource"]["id"]

    appr = owner_client.post(f"/api/v1/proposals/{res1['proposal']['id']}/approve")
    assert appr.status_code == 200
    assert appr.json()["applied_result"]["bound_visual_slot"] == "cover_landscape"
    assert owner_client.get(f"/api/v1/nodes/{active_node['id']}").json()["cover_resource_id"] == res1["resource"]["id"]

    # Identical image via upload_managed_image hits Vault SHA-256 deduplication
    b64 = base64.b64encode(png_bytes).decode("ascii")
    res_b64 = reg.upload_managed_image(
        _agent("write:direct"),
        image_base64=f"data:image/png;base64,{b64}",
        filename="dup_portrait.png",
        node_id=active_node["id"],
        visual_slot="cover_portrait",
        direct_write=True,
    )
    assert res_b64["mode"] == "direct_write"
    assert res_b64["resource"]["deduplicated"] is True
    assert res_b64["resource"]["id"] == res1["resource"]["id"]
    assert res_b64["bound_visual_slot"] == "cover_portrait"


def test_attach_vault_resource_audit_rollback_new_and_preexisting(
    owner_client: TestClient,
) -> None:
    container = owner_client.app.state.container  # type: ignore[attr-defined]
    reg = container.tool_registry

    node = owner_client.post("/api/v1/nodes", json={"type_key": "item", "title": "Rollback Game"}).json()
    img1 = base64.b64encode(_make_png((40, 20), (20, 40, 200))).decode("ascii")
    img2 = base64.b64encode(_make_png((20, 40), (200, 40, 20))).decode("ascii")

    # Case A: Brand-new attachment via proposal -> approve -> AuditLog rollback removes NodeResource & clears slot
    p1 = reg.upload_managed_image(
        _agent("write:proposals"),
        image_base64=img1,
        filename="cover1.png",
        node_id=node["id"],
        visual_slot="cover_landscape",
        direct_write=False,
    )
    res1_id = p1["resource"]["id"]
    assert owner_client.post(f"/api/v1/proposals/{p1['proposal']['id']}/approve").status_code == 200

    audits = owner_client.get("/api/v1/audit-logs").json()["items"]
    audit_a = next(a for a in audits if a["proposal_id"] == p1["proposal"]["id"])
    assert owner_client.post(f"/api/v1/audit-logs/{audit_a['id']}/rollback").status_code == 200

    detail_rb_a = owner_client.get(f"/api/v1/nodes/{node['id']}").json()
    assert detail_rb_a["cover_resource_id"] is None
    assert detail_rb_a["cover_portrait_resource_id"] is None
    assert detail_rb_a["icon_resource_id"] is None
    assert all(r["id"] != res1_id for r in detail_rb_a["resources"])

    # Case B: Pre-existing NodeResource with role="gallery" -> overwrite cover via proposal -> rollback restores BOTH role & visuals
    seed_cover = reg.upload_managed_image(
        _agent("write:direct"),
        image_base64=img1,
        filename="seed_cover.png",
        node_id=node["id"],
        visual_slot="cover_landscape",
        direct_write=True,
    )["resource"]["id"]
    seed_gallery = reg.upload_managed_image(
        _agent("write:direct"),
        image_base64=img2,
        filename="gallery_item.png",
        node_id=node["id"],
        visual_slot="gallery",
        auto_bind_visual=False,
        direct_write=True,
    )["resource"]["id"]

    p2 = reg.upload_managed_image(
        _agent("write:proposals"),
        image_base64=img2,
        filename="overwrite_cover.png",
        node_id=node["id"],
        visual_slot="cover_landscape",
        overwrite_visual=True,
        direct_write=False,
    )
    assert owner_client.post(f"/api/v1/proposals/{p2['proposal']['id']}/approve").status_code == 200
    assert owner_client.get(f"/api/v1/nodes/{node['id']}").json()["cover_resource_id"] == seed_gallery

    audits_b = owner_client.get("/api/v1/audit-logs").json()["items"]
    audit_b = next(a for a in audits_b if a["proposal_id"] == p2["proposal"]["id"])
    assert owner_client.post(f"/api/v1/audit-logs/{audit_b['id']}/rollback").status_code == 200

    detail_rb_b = owner_client.get(f"/api/v1/nodes/{node['id']}").json()
    assert detail_rb_b["cover_resource_id"] == seed_cover
    assert detail_rb_b["cover_portrait_resource_id"] is None
    assert detail_rb_b["icon_resource_id"] is None
    assert next(r["role"] for r in detail_rb_b["resources"] if r["id"] == seed_gallery) == "gallery"


def test_static_icon_extraction_mcp_web_and_local_first_zero_remote_calls(
    owner_client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    container = owner_client.app.state.container  # type: ignore[attr-defined]
    reg = container.tool_registry

    lib = tmp_path / "apps"
    lib.mkdir()
    (lib / "app.ico").write_bytes(_make_ico((32, 32)))
    (lib / "cover.png").write_bytes(_make_png((80, 45), (50, 120, 200)))
    (lib / "synth_game.exe").write_bytes(_build_minimal_pe_with_png_icon(_make_png((48, 48), (120, 80, 200))))

    root = owner_client.post("/api/v1/roots", json={"name": "AppsRoot", "abs_path": str(lib)}).json()
    node_ico = owner_client.post("/api/v1/nodes", json={"type_key": "item", "title": "Local-First App"}).json()
    node_exe = owner_client.post("/api/v1/nodes", json={"type_key": "item", "title": "PE App"}).json()

    # Local-First E2E: intercept remote fetch entrypoint & outbound httpx.Client.send to prove ZERO remote calls
    remote_calls = 0

    def _spy_remote(*args: Any, **kwargs: Any) -> Any:
        nonlocal remote_calls
        remote_calls += 1
        raise AssertionError("Unexpected remote image fetch during Local-First workflow")

    monkeypatch.setattr(tool_registry_mod, "fetch_remote_image_bytes", _spy_remote)

    listing = reg.browse_library_root(_agent("read:resources"), root_id=root["id"])
    local_names = {entry["name"] for entry in listing["entries"]}
    assert "cover.png" in local_names and "app.ico" in local_names
    reg.link_local_file(
        _agent("read:resources", "write:direct"),
        root_id=root["id"],
        rel_path="cover.png",
        node_id=node_ico["id"],
        role="cover_landscape",
        direct_write=True,
    )
    r_ico = reg.extract_local_executable_icon(
        _agent("read:resources", "write:direct"),
        root_id=root["id"],
        rel_path="app.ico",
        node_id=node_ico["id"],
        direct_write=True,
    )
    assert remote_calls == 0
    assert r_ico["bound_visual_slot"] == "icon"
    ico_detail = owner_client.get(f"/api/v1/nodes/{node_ico['id']}").json()
    assert ico_detail["cover_resource_id"] is not None
    assert ico_detail["icon_resource_id"] == r_ico["resource"]["id"]

    # Web endpoint POST /api/v1/resources/{id}/extract-icon requires interactive owner session (rejects API tokens)
    linked_exe = owner_client.post(
        "/api/v1/resources/link",
        json={"root_id": root["id"], "rel_path": "synth_game.exe", "node_id": node_exe["id"], "role": "primary"},
    ).json()
    tok = owner_client.post(
        "/api/v1/auth/tokens",
        json={"name": "non-owner-direct", "scopes": ["read:resources", "write:direct"]},
    ).json()["raw_token"]
    r_tok_denied = owner_client.post(
        f"/api/v1/resources/{linked_exe['id']}/extract-icon",
        headers={"Authorization": f"Bearer {tok}"},
        json={"node_id": node_exe["id"], "auto_bind_visual": True},
    )
    assert r_tok_denied.status_code == 403
    assert r_tok_denied.json()["code"] == "OWNER_SESSION_REQUIRED"

    # Owner session succeeds on Web endpoint
    r_exe = owner_client.post(
        f"/api/v1/resources/{linked_exe['id']}/extract-icon",
        json={"node_id": node_exe["id"], "auto_bind_visual": True},
    )
    assert r_exe.status_code == 201
    assert r_exe.json()["resource"]["mime_type"] == "image/png"
    assert r_exe.json()["bound_visual_slot"] == "icon"
    assert owner_client.get(f"/api/v1/nodes/{node_exe['id']}").json()["icon_resource_id"] == r_exe.json()["resource"]["id"]
