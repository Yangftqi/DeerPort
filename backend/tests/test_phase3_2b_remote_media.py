"""Phase 3.2b unit tests: anti-SSRF fetcher, hard deadline, raster guard, and static PE/ICO icon extraction."""

from __future__ import annotations

import base64
import io
import socket
import struct
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
from PIL import Image

from deerport.domain.errors import SecurityBoundaryError, ValidationError
from deerport.services.remote_media import (
    MAX_REMOTE_IMAGE_BYTES,
    decode_base64_image,
    extract_static_icon_png,
    fetch_remote_image_bytes,
    is_public_global_ip,
    validate_and_resolve_remote_url,
    validate_raster_image_bytes,
)


def _make_png(size: tuple[int, int] = (48, 48), color: tuple[int, int, int] = (90, 140, 230)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


def _dns_returning(ips: list[str]):
    def _resolver(host: str, port: int, type: int = 0) -> list[Any]:
        out = []
        for ip in ips:
            fam = socket.AF_INET6 if ":" in ip else socket.AF_INET
            sockaddr = (ip, port, 0, 0) if fam == socket.AF_INET6 else (ip, port)
            out.append((fam, socket.SOCK_STREAM, 6, "", sockaddr))
        return out

    return _resolver


def _make_dib_icon_blob(width: int, height: int, bgra: tuple[int, int, int, int]) -> bytes:
    """Create a genuine Windows ICO DIB RT_ICON payload (NOT a PNG; requires RT_GROUP_ICON header)."""
    # BITMAPINFOHEADER (40 bytes): biHeight is 2*height (XOR color bitmap + AND mask)
    hdr = struct.pack(
        "<IiiHHIIiiII",
        40,
        width,
        height * 2,
        1,
        32,
        0,
        width * height * 4,
        0,
        0,
        0,
        0,
    )
    xor_pixels = bytes(bgra) * (width * height)
    and_stride = ((width + 31) // 32) * 4
    and_mask = b"\x00" * (and_stride * height)
    return hdr + xor_pixels + and_mask


def _build_multi_group_pe(
    small_blob: bytes,
    large_blob: bytes,
    *,
    extra_dummy_entries: int = 0,
) -> bytes:
    """Build a PE32 with Group #1 (32x32 -> icon 1) and Group #2 (0x0 == 256x256 -> icon 2).

    Optional `extra_dummy_entries` prepends >64 dummy entries in Group #2 to prove no fixed 64 truncation.
    """
    pe_off = 0x80
    opt_size = 224
    sec_rva = 0x1000
    sec_raw_ptr = 0x200

    grp1 = struct.pack("<HHH", 0, 1, 1) + struct.pack(
        "<BBBBHHIH", 32, 32, 0, 0, 1, 32, len(small_blob), 1
    )
    grp2_count = extra_dummy_entries + 1
    grp2_entries = bytearray()
    for _ in range(extra_dummy_entries):
        grp2_entries.extend(struct.pack("<BBBBHHIH", 16, 16, 0, 0, 1, 32, 0, 9999))
    grp2_entries.extend(struct.pack("<BBBBHHIH", 0, 0, 0, 0, 1, 32, len(large_blob), 2))
    grp2 = struct.pack("<HHH", 0, 1, grp2_count) + bytes(grp2_entries)

    grp1_off = 0x100
    grp2_off = grp1_off + len(grp1)
    small_off = grp2_off + len(grp2)
    large_off = small_off + len(small_blob)
    rsrc = bytearray(large_off + len(large_blob))

    struct.pack_into("<IIHHHH", rsrc, 0x000, 0, 0, 0, 0, 0, 2)
    struct.pack_into("<II", rsrc, 0x010, 3, 0x80000020)
    struct.pack_into("<II", rsrc, 0x018, 14, 0x80000040)

    struct.pack_into("<IIHHHH", rsrc, 0x020, 0, 0, 0, 0, 0, 2)
    struct.pack_into("<II", rsrc, 0x030, 1, 0x80000060)
    struct.pack_into("<II", rsrc, 0x038, 2, 0x80000078)

    struct.pack_into("<IIHHHH", rsrc, 0x040, 0, 0, 0, 0, 0, 2)
    struct.pack_into("<II", rsrc, 0x050, 1, 0x80000090)
    struct.pack_into("<II", rsrc, 0x058, 2, 0x800000A8)

    for lang_off, data_off in ((0x060, 0x0C0), (0x078, 0x0D0), (0x090, 0x0E0), (0x0A8, 0x0F0)):
        struct.pack_into("<IIHHHH", rsrc, lang_off, 0, 0, 0, 0, 0, 1)
        struct.pack_into("<II", rsrc, lang_off + 0x10, 1033, data_off)

    struct.pack_into("<IIII", rsrc, 0x0C0, sec_rva + small_off, len(small_blob), 0, 0)
    struct.pack_into("<IIII", rsrc, 0x0D0, sec_rva + large_off, len(large_blob), 0, 0)
    struct.pack_into("<IIII", rsrc, 0x0E0, sec_rva + grp1_off, len(grp1), 0, 0)
    struct.pack_into("<IIII", rsrc, 0x0F0, sec_rva + grp2_off, len(grp2), 0, 0)

    rsrc[grp1_off : grp1_off + len(grp1)] = grp1
    rsrc[grp2_off : grp2_off + len(grp2)] = grp2
    rsrc[small_off : small_off + len(small_blob)] = small_blob
    rsrc[large_off : large_off + len(large_blob)] = large_blob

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


def test_ssrf_ip_scheme_port_creds_and_redirect_defense() -> None:
    assert is_public_global_ip("93.184.216.34") is True
    assert is_public_global_ip("2606:2800:220:1:248:1893:25c8:1946") is True
    for bad_ip in (
        "127.0.0.1", "10.0.0.5", "172.16.0.1", "192.168.1.10",
        "169.254.169.254", "100.64.0.1", "::1", "fe80::1",
        "fc00::1", "::ffff:127.0.0.1", "::ffff:192.168.1.1", "0.0.0.0",
    ):
        assert is_public_global_ip(bad_ip) is False

    # Non-http(s), credentials, non-80/443 port, mixed private DNS
    for bad_url in ("file:///C:/Windows/win.ini", "ftp://example.com/a.png", "data:image/png;base64,AA=="):
        with pytest.raises(ValidationError):
            validate_and_resolve_remote_url(bad_url)

    with pytest.raises(SecurityBoundaryError):
        validate_and_resolve_remote_url("https://user:pass@example.com/img.png", resolver=_dns_returning(["93.184.216.34"]))
    with pytest.raises(SecurityBoundaryError):
        validate_and_resolve_remote_url("https://example.com:8443/img.png", resolver=_dns_returning(["93.184.216.34"]))
    with pytest.raises(SecurityBoundaryError):
        validate_and_resolve_remote_url("https://dual.example.com/img.png", resolver=_dns_returning(["93.184.216.34", "192.168.1.5"]))

    # IPv6 literal Host header preserves brackets
    _parsed, _ip, _port, host_hdr = validate_and_resolve_remote_url(
        "https://[2606:2800:220:1:248:1893:25c8:1946]/cover.png",
        resolver=_dns_returning(["2606:2800:220:1:248:1893:25c8:1946"]),
    )
    assert host_hdr == "[2606:2800:220:1:248:1893:25c8:1946]"

    # Redirect from public host to private IP blocked on hop 2
    def _redir_dns(host: str, port: int, type: int = 0):
        return _dns_returning(["93.184.216.34"] if host == "public.example.com" else ["127.0.0.1"])(host, port, type)

    def _redir_factory(*, timeout):
        return httpx.Client(
            transport=httpx.MockTransport(
                lambda req: httpx.Response(302, headers={"Location": "http://internal.local/secret.png"})
            ),
            timeout=timeout,
            follow_redirects=False,
        )

    with pytest.raises(SecurityBoundaryError) as exc_ssrf:
        fetch_remote_image_bytes(
            "https://public.example.com/cover.png",
            resolver=_redir_dns,
            client_factory=_redir_factory,
        )
    assert exc_ssrf.value.code == "SSRF_BLOCKED"


def test_raster_validation_streaming_limit_redirects_and_real_blocking_deadline() -> None:
    # Reject SVG, HTML, executable, oversize, and pixel bomb
    for bad in (b'<svg xmlns="http://www.w3.org/2000/svg"></svg>', b"<html></html>", b"MZ\x90\x00notanimage"):
        with pytest.raises(ValidationError) as exc:
            validate_raster_image_bytes(bad)
        assert exc.value.code == "INVALID_IMAGE_FORMAT"

    with pytest.raises(ValidationError) as exc_big:
        validate_raster_image_bytes(b"0" * (MAX_REMOTE_IMAGE_BYTES + 1))
    assert exc_big.value.code == "REMOTE_IMAGE_TOO_LARGE"

    with pytest.raises(ValidationError) as exc_bomb:
        validate_raster_image_bytes(_make_png((64, 64)), max_pixels=1000)
    assert exc_bomb.value.code == "IMAGE_BOMB_REJECTED"

    # Streaming response >10 MiB WITHOUT Content-Length
    class _OversizeStream(httpx.SyncByteStream):
        def __iter__(self):
            chunk = b"X" * (1024 * 1024)
            for _ in range(11):
                yield chunk

    with pytest.raises(ValidationError) as exc_stream:
        fetch_remote_image_bytes(
            "https://cdn.example.org/huge.png",
            resolver=_dns_returning(["93.184.216.34"]),
            client_factory=lambda *, timeout: httpx.Client(
                transport=httpx.MockTransport(lambda req: httpx.Response(200, stream=_OversizeStream())),
                timeout=timeout,
                follow_redirects=False,
            ),
        )
    assert exc_stream.value.code == "REMOTE_IMAGE_TOO_LARGE"

    # >3 redirects -> REMOTE_TOO_MANY_REDIRECTS
    with pytest.raises(ValidationError) as exc_redir:
        fetch_remote_image_bytes(
            "https://cdn.example.org/start",
            resolver=_dns_returning(["93.184.216.34"]),
            client_factory=lambda *, timeout: httpx.Client(
                transport=httpx.MockTransport(
                    lambda req: httpx.Response(302, headers={"Location": "https://cdn.example.org/next"})
                ),
                timeout=timeout,
                follow_redirects=False,
            ),
        )
    assert exc_redir.value.code == "REMOTE_TOO_MANY_REDIRECTS"

    # Real blocking response stream interrupted promptly at deadline (does NOT wait for 1.5s sleep!)
    class _BlockingStream(httpx.SyncByteStream):
        def __iter__(self):
            yield b"\x89PNG"
            time.sleep(1.5)
            yield b"\r\n\x1a\n"

    t0 = time.monotonic()
    with pytest.raises(ValidationError) as exc_block_body:
        fetch_remote_image_bytes(
            "https://cdn.example.org/hung-body.png",
            resolver=_dns_returning(["93.184.216.34"]),
            client_factory=lambda *, timeout: httpx.Client(
                transport=httpx.MockTransport(lambda req: httpx.Response(200, stream=_BlockingStream())),
                timeout=timeout,
                follow_redirects=False,
            ),
            deadline_seconds=0.15,
        )
    elapsed_body = time.monotonic() - t0
    assert exc_block_body.value.code == "REMOTE_FETCH_TIMEOUT"
    assert elapsed_body < 0.8

    # Real blocking DNS also aborts promptly at deadline
    def _hanging_dns(host: str, port: int, type: int = 0) -> list[Any]:
        time.sleep(1.0)
        return _dns_returning(["93.184.216.34"])(host, port, type)

    t1 = time.monotonic()
    with pytest.raises(ValidationError) as exc_block_dns:
        fetch_remote_image_bytes(
            "https://slow-dns.example.org/img.png",
            resolver=_hanging_dns,
            deadline_seconds=0.1,
        )
    elapsed_dns = time.monotonic() - t1
    assert exc_block_dns.value.code == "REMOTE_FETCH_TIMEOUT"
    assert elapsed_dns < 0.6


def test_decode_base64_image_validation_and_size_guards() -> None:
    valid_png = _make_png((24, 24), (40, 180, 90))
    decoded = decode_base64_image("data:image/png;base64," + base64.b64encode(valid_png).decode("ascii"))
    assert decoded == valid_png

    # Base64-encoded SVG/HTML/non-image rejected directly by decode_base64_image
    svg_b64 = base64.b64encode(b'<svg xmlns="http://www.w3.org/2000/svg"></svg>').decode("ascii")
    with pytest.raises(ValidationError) as exc_svg:
        decode_base64_image(svg_b64)
    assert exc_svg.value.code == "INVALID_IMAGE_FORMAT"

    # Empty data URI rejected
    with pytest.raises(ValidationError) as exc_empty:
        decode_base64_image("data:image/png;base64,")
    assert exc_empty.value.code == "INVALID_IMAGE_FORMAT"

    # Decoded payload exceeding 10 MiB rejected with REMOTE_IMAGE_TOO_LARGE
    over_b64 = base64.b64encode(b"A" * (MAX_REMOTE_IMAGE_BYTES + 16)).decode("ascii")
    with pytest.raises(ValidationError) as exc_over:
        decode_base64_image(over_b64)
    assert exc_over.value.code == "REMOTE_IMAGE_TOO_LARGE"


def test_multi_size_ico_and_multi_group_pe_pick_highest_resolution(tmp_path: Path) -> None:
    ico_buf = io.BytesIO()
    Image.new("RGBA", (64, 64), (30, 150, 220, 255)).save(
        ico_buf, format="ICO", sizes=[(16, 16), (64, 64)]
    )
    ico_path = tmp_path / "multi.ico"
    ico_path.write_bytes(ico_buf.getvalue())
    _png_ico, w_ico, h_ico = extract_static_icon_png(ico_path)
    assert (w_ico, h_ico) == (64, 64)

    # Multi-group PE with genuine DIB RT_ICON (cannot be parsed by PNG fallback!)
    # Group #1 = 32x32 blue DIB, Group #2 = 0x0 (256x256) orange DIB placed AFTER 70 dummy entries (>64)!
    small_dib = _make_dib_icon_blob(32, 32, (220, 40, 20, 255))  # BGRA -> RGB (20, 40, 220)
    large_dib = _make_dib_icon_blob(256, 256, (30, 120, 240, 255))  # BGRA -> RGB (240, 120, 30)
    pe_dib_path = tmp_path / "multi_group_dib.exe"
    pe_dib_path.write_bytes(_build_multi_group_pe(small_dib, large_dib, extra_dummy_entries=70))
    png_dib, w_pe, h_pe = extract_static_icon_png(pe_dib_path)
    assert (w_pe, h_pe) == (256, 256)
    with Image.open(io.BytesIO(png_dib)) as decoded_im:
        assert decoded_im.mode == "RGBA"
        assert decoded_im.getpixel((10, 10)) == (240, 120, 30, 255)

    # Direct PNG RT_ICON fallback test
    pe_png_path = tmp_path / "multi_group_png.exe"
    pe_png_path.write_bytes(
        _build_multi_group_pe(_make_png((32, 32), (10, 20, 30)), _make_png((128, 128), (15, 200, 90)))
    )
    _png_pe2, w2, h2 = extract_static_icon_png(pe_png_path)
    assert (w2, h2) == (128, 128)
