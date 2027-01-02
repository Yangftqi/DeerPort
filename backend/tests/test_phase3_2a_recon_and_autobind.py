"""Phase 3.2a tests: read_local_text_preview security/encoding/redaction and single-step auto_bind_visual."""

from __future__ import annotations

import codecs
import io
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from mcp.server.mcpserver.exceptions import ToolError
from PIL import Image

from deerport.domain.errors import ForbiddenError, SecurityBoundaryError, ValidationError
from deerport.mcp.server import build_mcp_server
from deerport.services.auth_service import Principal


def _make_png_bytes(color: tuple[int, int, int] = (80, 120, 220)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), color).save(buf, format="PNG")
    return buf.getvalue()


def _agent_principal(*scopes: str) -> Principal:
    return Principal(
        actor_type="token",
        actor_id="agent-test",
        scopes=frozenset(scopes),
        token_name="agent-test",
    )


def test_read_local_text_preview_bounds_encoding_json_redaction_and_errors(
    owner_client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    container = owner_client.app.state.container  # type: ignore[attr-defined]
    lib = tmp_path / "doujin_lib"
    lib.mkdir()

    # 1. Shift-JIS Japanese DLsite clue file + short 2-byte truncation test (S2-R1-3)
    jp_text = "作品番号: RJ01234567\r\n日本語のゲーム説明書です。ひらがなとカタカナ。\r\n"
    (lib / "readme_jp.txt").write_bytes(jp_text.encode("cp932"))
    (lib / "short_jp.txt").write_bytes("あい".encode("cp932"))

    # 2. GB18030 Chinese clue file + genuinely ambiguous cp932/gb18030 CJK bytes
    zh_text = "游戏说明：这是一个简体中文测试文档，包含启动器说明。\n"
    (lib / "readme_zh.txt").write_bytes(zh_text.encode("gb18030"))
    (lib / "short_cjk.txt").write_bytes("漢字".encode("cp932"))

    # 3. UTF-8 BOM, UTF-16 LE BOM (with non-BMP emoji surrogate pair), UTF-16 BE BOM (S2-R1-3)
    (lib / "utf8_bom.txt").write_bytes(codecs.BOM_UTF8 + "UTF8 BOM 测试".encode())
    # "A" (2 bytes) + "\U0001F600" (4-byte surrogate pair in UTF-16 LE) -> BOM(2) + 2 + 2 = 6 bytes splits surrogate pair!
    (lib / "u16le_surrogate.txt").write_bytes(
        codecs.BOM_UTF16_LE + "A\U0001F600B".encode("utf-16-le")
    )
    (lib / "u16be.txt").write_bytes(codecs.BOM_UTF16_BE + "UTF16BE 标题".encode("utf-16-be"))

    # 4. Ordinary settings.ini + settings.json containing quoted credentials & Bearer token (S2-R1-1)
    ini_body = (
        f"[Paths]\n"
        f"InstallDir={lib}\\GameFolder\n"
        f"OtherWin=C:\\Users\\Alice\\Desktop\\secret_game\n"
        f"LinuxPath=/home/alice/games/run.sh\n"
        f"[Auth]\n"
        f"api_key=super_secret_live_key_12345\n"
        f"password=MyPass!999\n"
        f"Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.payload.sig\n"
        f"[Store]\n"
        f"URL=https://www.dlsite.com/maniax/work/=/product_id/RJ01234567.html\n"
    )
    (lib / "settings.ini").write_text(ini_body, encoding="utf-8")

    json_cfg = {
        "title": "MyGame",
        "password": "JsonPassword!888",
        "api_key": "sk-json-secret-999999",
        "access_token": "tok_live_abcdef123456",
        "Authorization": "Bearer json_bearer_token_987654",
    }
    (lib / "settings.json").write_text(json.dumps(json_cfg), encoding="utf-8")

    # 5. Oversized UTF-8 file to test exact 16384 cap & mid-multibyte truncation safety
    (lib / "big_utf8.md").write_bytes(("中文测试" * 3000).encode())

    # 6. Binary file disguised with .txt extension + sensitive files
    (lib / "binary.txt").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")
    (lib / ".env").write_text("SECRET=123", encoding="utf-8")
    (lib / "app_secret.json").write_text('{"k":"v"}', encoding="utf-8")
    (lib / "normal_doc.txt").write_text("normal content", encoding="utf-8")
    (lib / "game.exe").write_bytes(b"MZ-binary")

    root = owner_client.post(
        "/api/v1/roots", json={"name": "DoujinRoot", "abs_path": str(lib)}
    ).json()
    p_read = _agent_principal("read:resources")
    p_no_read = _agent_principal("read:nodes")
    reg = container.tool_registry

    # Missing read:resources scope rejected
    with pytest.raises(ForbiddenError):
        reg.read_local_text_preview(p_no_read, root_id=root["id"], rel_path="normal_doc.txt")

    # D-R1-4: max_bytes lower/upper bounds strictly enforced at service layer
    for bad_max in (-1, 0, 16385, True):
        with pytest.raises(ValidationError) as exc_info:
            reg.read_local_text_preview(
                p_read, root_id=root["id"], rel_path="settings.ini", max_bytes=bad_max  # type: ignore[arg-type]
            )
        assert exc_info.value.code == "INVALID_MAX_BYTES"

    # S2-R1-2: Strict MCP parameter schema rejects bool, numeric string, and float for max_bytes
    mcp_server = build_mcp_server(reg)
    for bad_mcp_val in (True, "10", 10.0, 0, -1, 16385):
        with pytest.raises(ToolError):
            import asyncio

            asyncio.run(
                mcp_server.call_tool(
                    "read_local_text_preview",
                    {"root_id": root["id"], "rel_path": "normal_doc.txt", "max_bytes": bad_mcp_val},
                )
            )

    # S2-R1-3: Short 2-byte cp932 truncation does NOT get swallowed as empty UTF-8!
    short_jp = reg.read_local_text_preview(
        p_read, root_id=root["id"], rel_path="short_jp.txt", max_bytes=2
    )
    assert short_jp["truncated"] is True
    assert short_jp["detected_encoding"] == "cp932"
    assert short_jp["content"] == "あ"

    # Short ambiguous CJK returns encoding_uncertain=True and supports explicit retry
    short_cjk = reg.read_local_text_preview(p_read, root_id=root["id"], rel_path="short_cjk.txt")
    assert short_cjk["encoding_uncertain"] is True
    explicit_jp = reg.read_local_text_preview(
        p_read, root_id=root["id"], rel_path="short_cjk.txt", encoding="cp932"
    )
    assert explicit_jp["content"] == "漢字"
    assert explicit_jp["encoding_uncertain"] is False

    # S2-R2-1: Explicit utf-16 on BOM-less text (full and truncated) raises clean ValidationError
    for mb in (16384, 4):
        with pytest.raises(ValidationError) as exc_u16:
            reg.read_local_text_preview(
                p_read,
                root_id=root["id"],
                rel_path="normal_doc.txt",
                max_bytes=mb,
                encoding="utf-16",
            )
        assert exc_u16.value.code == "ENCODING_BOM_REQUIRED"

    # UTF-8 BOM, UTF-16 BE BOM, and UTF-16 LE surrogate-pair mid-cut (no U+FFFD replacement char!)
    u8_bom = reg.read_local_text_preview(p_read, root_id=root["id"], rel_path="utf8_bom.txt")
    assert u8_bom["detected_encoding"] == "utf-8-sig"
    assert "UTF8 BOM 测试" in u8_bom["content"]

    u16_be = reg.read_local_text_preview(p_read, root_id=root["id"], rel_path="u16be.txt")
    assert u16_be["detected_encoding"] == "utf-16-be"
    assert "UTF16BE 标题" in u16_be["content"]

    u16_sur = reg.read_local_text_preview(
        p_read, root_id=root["id"], rel_path="u16le_surrogate.txt", max_bytes=6
    )
    assert u16_sur["truncated"] is True
    assert u16_sur["detected_encoding"] == "utf-16-le"
    assert u16_sur["content"] == "A"
    assert "\ufffd" not in u16_sur["content"]

    # Exact 16384 bytes + mid-multibyte UTF-8 truncation succeeds cleanly
    big_res = reg.read_local_text_preview(
        p_read, root_id=root["id"], rel_path="big_utf8.md", max_bytes=16384
    )
    assert big_res["truncated"] is True
    assert big_res["read_bytes"] == 16384
    assert big_res["detected_encoding"] == "utf-8"

    # Full Shift-JIS & GB18030 files
    jp_res = reg.read_local_text_preview(p_read, root_id=root["id"], rel_path="readme_jp.txt")
    assert jp_res["detected_encoding"] == "cp932"
    assert "RJ01234567" in jp_res["content"]
    zh_res = reg.read_local_text_preview(p_read, root_id=root["id"], rel_path="readme_zh.txt")
    assert zh_res["detected_encoding"] == "gb18030"
    assert "简体中文" in zh_res["content"]

    # S2-R1-1: INI & JSON credentials (full AND mid-secret truncated) are fully redacted
    ini_res = reg.read_local_text_preview(p_read, root_id=root["id"], rel_path="settings.ini")
    assert ini_res["redacted"] is True
    assert str(lib) not in ini_res["content"]
    assert "Alice" not in ini_res["content"]
    assert "super_secret_live_key_12345" not in ini_res["content"]
    assert "MyPass!999" not in ini_res["content"]
    assert "eyJhbGciOiJIUzI1NiJ9" not in ini_res["content"]
    assert "https://www.dlsite.com/maniax/work/=/product_id/RJ01234567.html" in ini_res["content"]

    json_res = reg.read_local_text_preview(p_read, root_id=root["id"], rel_path="settings.json")
    assert json_res["redacted"] is True
    for leaked in (
        "JsonPassword!888",
        "sk-json-secret-999999",
        "tok_live_abcdef123456",
        "json_bearer_token_987654",
    ):
        assert leaked not in json_res["content"]
    assert "MyGame" in json_res["content"]

    # Mid-value truncation inside settings.json still redacts the partial secret prefix
    json_trunc = reg.read_local_text_preview(
        p_read, root_id=root["id"], rel_path="settings.json", max_bytes=42
    )
    assert "JsonPass" not in json_trunc["content"]

    # Sensitive filenames, binary files, non-text extensions, and path traversal are blocked
    for bad_name in (".env", "app_secret.json"):
        with pytest.raises(ForbiddenError) as exc_info:
            reg.read_local_text_preview(p_read, root_id=root["id"], rel_path=bad_name)
        assert exc_info.value.code == "SENSITIVE_FILE_BLOCKED"

    with pytest.raises(ValidationError) as exc_bin:
        reg.read_local_text_preview(p_read, root_id=root["id"], rel_path="binary.txt")
    assert exc_bin.value.code == "BINARY_FILE_NOT_SUPPORTED"

    with pytest.raises(ValidationError) as exc_ext:
        reg.read_local_text_preview(p_read, root_id=root["id"], rel_path="game.exe")
    assert exc_ext.value.code == "UNSUPPORTED_TEXT_EXTENSION"

    with pytest.raises(SecurityBoundaryError):
        reg.read_local_text_preview(p_read, root_id=root["id"], rel_path="../outside.txt")

    # S2-R1-6: Bidirectional intra-root symlink checks (skip gracefully only if OS denies symlink creation)
    try:
        link_to_env = lib / "innocent_alias.txt"
        link_to_env.symlink_to(lib / ".env")
        sensitive_link = lib / "my_secret_alias.txt"
        sensitive_link.symlink_to(lib / "normal_doc.txt")
        symlink_supported = True
    except OSError:
        symlink_supported = False

    if symlink_supported:
        with pytest.raises(ForbiddenError) as exc_s1:
            reg.read_local_text_preview(p_read, root_id=root["id"], rel_path="innocent_alias.txt")
        assert exc_s1.value.code == "SENSITIVE_FILE_BLOCKED"
        with pytest.raises(ForbiddenError) as exc_s2:
            reg.read_local_text_preview(p_read, root_id=root["id"], rel_path="my_secret_alias.txt")
        assert exc_s2.value.code == "SENSITIVE_FILE_BLOCKED"

    # S2-R1-5: Path resolution OSError with raw host path maps to clean ValidationError without host path
    import deerport.services.text_preview as tp_mod

    def _boom_resolve(*_args, **_kwargs):
        raise OSError(f"Disk I/O failure at {lib}\\secret_mount")

    monkeypatch.setattr(tp_mod, "resolve_safe_path_under_root", _boom_resolve)
    with pytest.raises(ValidationError) as exc_io:
        reg.read_local_text_preview(p_read, root_id=root["id"], rel_path="normal_doc.txt")
    assert exc_io.value.code == "FILE_READ_FAILED"
    assert str(lib) not in exc_io.value.message


def test_single_step_auto_bind_visual_overwrite_and_rollback_integrity(
    owner_client: TestClient, tmp_path: Path
) -> None:
    container = owner_client.app.state.container  # type: ignore[attr-defined]
    lib = tmp_path / "art"
    lib.mkdir()
    land_path = lib / "cover_land.png"
    land_alt_path = lib / "cover_land_alt.png"
    port_path = lib / "cover_port.png"
    land_path.write_bytes(_make_png_bytes((20, 60, 180)))
    land_alt_path.write_bytes(_make_png_bytes((180, 60, 20)))
    port_path.write_bytes(_make_png_bytes((40, 160, 80)))

    root = owner_client.post(
        "/api/v1/roots", json={"name": "ArtRoot", "abs_path": str(lib)}
    ).json()
    node = owner_client.post(
        "/api/v1/nodes", json={"type_key": "item", "title": "AutoBind Game"}
    ).json()

    p_prop = _agent_principal("read:nodes", "read:resources", "write:proposals")
    p_direct = _agent_principal("read:nodes", "read:resources", "write:direct")
    reg = container.tool_registry

    # 1. auto_bind_visual=False attaches resource without populating visual slot
    r_no_bind = owner_client.post(
        "/api/v1/resources/link",
        json={
            "root_id": root["id"],
            "rel_path": "cover_port.png",
            "node_id": node["id"],
            "role": "cover_portrait",
            "auto_bind_visual": False,
        },
    )
    assert r_no_bind.status_code == 201
    assert r_no_bind.json()["bound_visual_slot"] is None
    assert owner_client.get(f"/api/v1/nodes/{node['id']}").json()["cover_portrait_resource_id"] is None

    # 2. Single-step attach_resource proposal with auto_bind_visual=True binds cover_resource_id atomically
    staged = reg.link_local_file(
        p_prop,
        root_id=root["id"],
        rel_path="cover_land.png",
        node_id=node["id"],
        role="cover_landscape",
        auto_bind_visual=True,
        rationale="Attach and auto-bind landscape cover",
    )
    prop_id = staged["proposal"]["id"]
    appr = owner_client.post(f"/api/v1/proposals/{prop_id}/approve")
    assert appr.status_code == 200
    first_cover_id = appr.json()["applied_result"]["id"]
    assert appr.json()["applied_result"]["bound_visual_slot"] == "cover_landscape"
    assert owner_client.get(f"/api/v1/nodes/{node['id']}").json()["cover_resource_id"] == first_cover_id

    # 3. Second attach as role=attachment with auto_bind_visual=True does not bind visual slot
    r_keep = owner_client.post(
        "/api/v1/resources/link",
        json={
            "root_id": root["id"],
            "rel_path": "cover_land_alt.png",
            "node_id": node["id"],
            "role": "attachment",
            "auto_bind_visual": True,
            "overwrite_visual": False,
        },
    )
    assert r_keep.status_code == 201
    alt_res_id = r_keep.json()["id"]
    assert r_keep.json()["bound_visual_slot"] is None
    assert owner_client.get(f"/api/v1/nodes/{node['id']}").json()["cover_resource_id"] == first_cover_id

    # 4. S2-R1-4 & S2-R2-2: Direct-write re-attach of ALREADY attached cover_land_alt.png (role=attachment -> cover_landscape)
    # with overwrite_visual=True overwrites cover_resource_id, and rollback restores prior cover AND prior_role="attachment"!
    reattach = reg.link_local_file(
        p_direct,
        root_id=root["id"],
        rel_path="cover_land_alt.png",
        node_id=node["id"],
        role="cover_landscape",
        auto_bind_visual=True,
        overwrite_visual=True,
        direct_write=True,
    )
    assert reattach["mode"] == "direct_write"
    assert reattach["resource"]["bound_visual_slot"] == "cover_landscape"
    assert owner_client.get(f"/api/v1/nodes/{node['id']}").json()["cover_resource_id"] == alt_res_id

    audits = owner_client.get("/api/v1/audit-logs?limit=20").json()["items"]
    direct_audit = next(
        a
        for a in audits
        if a["action"] == "resource.attach"
        and a["after_snapshot"].get("resource_id") == alt_res_id
    )
    rb_direct = owner_client.post(f"/api/v1/audit-logs/{direct_audit['id']}/rollback")
    assert rb_direct.status_code == 200
    assert rb_direct.json()["detached"] is False
    assert rb_direct.json()["restored_role"] == "attachment"
    assert "cover_resource_id" in rb_direct.json()["reverted_visuals"]
    detail_restored = owner_client.get(f"/api/v1/nodes/{node['id']}").json()
    assert detail_restored["cover_resource_id"] == first_cover_id
    alt_entry = next(r for r in detail_restored["resources"] if r["id"] == alt_res_id)
    assert alt_entry["role"] == "attachment"
    assert land_alt_path.exists()

    # 5. Rollback of initial proposal attach detaches newly attached resource, clears cover, and keeps disk file intact
    prop_audit = next(
        a for a in audits if a["action"] == "resource.attach" and a["proposal_id"] == prop_id
    )
    rb_prop = owner_client.post(f"/api/v1/audit-logs/{prop_audit['id']}/rollback")
    assert rb_prop.status_code == 200
    assert rb_prop.json()["detached"] is True
    detail_final = owner_client.get(f"/api/v1/nodes/{node['id']}").json()
    assert detail_final["cover_resource_id"] is None
    assert all(r["id"] != first_cover_id for r in detail_final["resources"])
    assert land_path.exists()
