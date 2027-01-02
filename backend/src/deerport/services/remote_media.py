"""Anti-SSRF remote raster image fetcher, Base64 image validator, and pure-static PE/ICO icon extractor."""

from __future__ import annotations

import base64
import io
import ipaddress
import socket
import struct
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeoutError
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx
from PIL import Image

from deerport.domain.errors import SecurityBoundaryError, ValidationError
from deerport.plugins.manifest import validate_uri_syntax

MAX_REMOTE_IMAGE_BYTES = 10 * 1024 * 1024  # 10 MiB
MAX_REDIRECTS = 3
ALLOWED_REMOTE_PORTS = frozenset({80, 443})
MAX_IMAGE_PIXELS = 25_000_000
TOTAL_FETCH_DEADLINE_SECONDS = 20.0

# Enforce a process-wide Pillow pixel cap once at module initialization to avoid per-request races.
if Image.MAX_IMAGE_PIXELS is None or Image.MAX_IMAGE_PIXELS > MAX_IMAGE_PIXELS:
    Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS

_CGNAT_NET = ipaddress.ip_network("100.64.0.0/10")

ALLOWED_RASTER_FORMATS: dict[str, tuple[str, str]] = {
    "PNG": (".png", "image/png"),
    "JPEG": (".jpg", "image/jpeg"),
    "WEBP": (".webp", "image/webp"),
    "GIF": (".gif", "image/gif"),
    "ICO": (".ico", "image/x-icon"),
    "BMP": (".bmp", "image/bmp"),
}

_SVG_OR_HTML_SNIFF = (b"<svg", b"<!doctype", b"<html", b"<script", b"<?xml")


def is_public_global_ip(ip_str: str) -> bool:
    """Return True strictly for globally routable public IPv4/IPv6 addresses (blocking CGNAT & IPv4-mapped)."""
    try:
        addr = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    if isinstance(addr, ipaddress.IPv4Address) and addr in _CGNAT_NET:
        return False
    if (
        not addr.is_global
        or addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    ):
        return False
    return True


def validate_and_resolve_remote_url(
    url: str,
    *,
    resolver: Callable[..., list[Any]] = socket.getaddrinfo,
    resolve_timeout: float | None = None,
) -> tuple[Any, str, int, str]:
    """Validate remote HTTP(S) URL and resolve/verify ALL DNS IPv4/IPv6 records against SSRF."""
    ok, err, scheme = validate_uri_syntax(url)
    if not ok or scheme not in ("http", "https"):
        raise ValidationError(
            err or "Only valid http:// and https:// URLs are allowed",
            code="INVALID_REMOTE_URL",
        )
    parsed = urlsplit(url.strip())
    if parsed.username is not None or parsed.password is not None:
        raise SecurityBoundaryError(
            "URLs containing embedded user credentials are forbidden",
            code="SSRF_BLOCKED",
        )
    hostname = parsed.hostname
    if not hostname:
        raise ValidationError("Remote URL must include a hostname", code="INVALID_REMOTE_URL")

    port = parsed.port if parsed.port is not None else (443 if scheme == "https" else 80)
    if port not in ALLOWED_REMOTE_PORTS:
        raise SecurityBoundaryError(
            f"Remote port {port} is not allowed (only 80 and 443 are permitted)",
            code="SSRF_BLOCKED",
        )

    try:
        if resolve_timeout is not None:
            if resolve_timeout <= 0:
                raise ValidationError(
                    "Remote image fetch exceeded deadline during DNS resolution",
                    code="REMOTE_FETCH_TIMEOUT",
                )
            executor = ThreadPoolExecutor(max_workers=1)
            fut = executor.submit(resolver, hostname, port, type=socket.SOCK_STREAM)
            try:
                infos = fut.result(timeout=resolve_timeout)
            except FuturesTimeoutError as exc:
                raise ValidationError(
                    "Remote image DNS resolution exceeded deadline",
                    code="REMOTE_FETCH_TIMEOUT",
                ) from exc
            finally:
                executor.shutdown(wait=False, cancel_futures=True)
        else:
            infos = resolver(hostname, port, type=socket.SOCK_STREAM)
    except ValidationError:
        raise
    except OSError as exc:
        raise ValidationError(
            f"Failed to resolve remote host '{hostname}'",
            code="REMOTE_FETCH_FAILED",
        ) from exc

    resolved_ips: list[str] = []
    for info in infos:
        sockaddr = info[4]
        if not sockaddr:
            continue
        ip_str = str(sockaddr[0])
        if ip_str not in resolved_ips:
            resolved_ips.append(ip_str)

    if not resolved_ips:
        raise ValidationError(f"No IP addresses resolved for '{hostname}'", code="REMOTE_FETCH_FAILED")

    # ALL returned IPv4/IPv6 records MUST be globally routable public IPs
    for ip_str in resolved_ips:
        if not is_public_global_ip(ip_str):
            raise SecurityBoundaryError(
                "Remote URL resolves to a private, loopback, link-local, or non-global IP address",
                code="SSRF_BLOCKED",
            )

    default_port = 443 if scheme == "https" else 80
    authority_host = f"[{hostname}]" if ":" in hostname else hostname
    host_header = authority_host if port == default_port else f"{authority_host}:{port}"
    return parsed, resolved_ips[0], port, host_header


def validate_raster_image_bytes(
    raw: bytes, *, max_pixels: int = MAX_IMAGE_PIXELS
) -> tuple[str, str, int, int]:
    """Validate raster image bytes using Pillow (rejecting SVG, scripts, and decompression bombs).

    Returns (canonical_ext, canonical_mime, width, height).
    """
    if not raw:
        raise ValidationError("Image payload is empty", code="INVALID_IMAGE_FORMAT")
    if len(raw) > MAX_REMOTE_IMAGE_BYTES:
        raise ValidationError(
            f"Image exceeds maximum allowed size ({MAX_REMOTE_IMAGE_BYTES} bytes)",
            code="REMOTE_IMAGE_TOO_LARGE",
        )

    head = raw[:512].lstrip().lower()
    if any(head.startswith(sig) or b"<svg" in head for sig in _SVG_OR_HTML_SNIFF):
        raise ValidationError(
            "SVG, XML, and HTML payloads are forbidden; only raster images are permitted",
            code="INVALID_IMAGE_FORMAT",
        )

    try:
        with Image.open(io.BytesIO(raw)) as im:
            fmt = (im.format or "").upper()
            if fmt not in ALLOWED_RASTER_FORMATS:
                raise ValidationError(
                    f"Unsupported image format '{fmt or 'unknown'}'",
                    code="INVALID_IMAGE_FORMAT",
                )
            width, height = im.size
            if width <= 0 or height <= 0 or (width * height) > max_pixels:
                raise ValidationError(
                    "Image dimensions exceed maximum allowed pixel limit",
                    code="IMAGE_BOMB_REJECTED",
                )
            im.verify()
        # Re-open and fully decode pixel data to reject truncated/corrupt payloads
        with Image.open(io.BytesIO(raw)) as im2:
            im2.load()
    except ValidationError:
        raise
    except Image.DecompressionBombError as exc:
        raise ValidationError(
            "Image rejected by decompression bomb guard",
            code="IMAGE_BOMB_REJECTED",
        ) from exc
    except Exception as exc:
        raise ValidationError(
            "Payload is not a valid raster image",
            code="INVALID_IMAGE_FORMAT",
        ) from exc

    ext, mime = ALLOWED_RASTER_FORMATS[fmt]
    return ext, mime, int(width), int(height)


def decode_base64_image(image_base64: str) -> bytes:
    """Decode and validate a raw Base64 or data-URI Base64 raster image."""
    cleaned = image_base64.strip()
    if not cleaned:
        raise ValidationError("image_base64 must not be empty", code="INVALID_IMAGE_FORMAT")
    if cleaned.startswith("data:"):
        header, sep, b64_part = cleaned.partition(",")
        if not sep or ";base64" not in header.lower():
            raise ValidationError("Only base64-encoded image payloads are accepted", code="INVALID_IMAGE_FORMAT")
        cleaned = b64_part.strip()
        if not cleaned:
            raise ValidationError("Empty base64 image payload", code="INVALID_IMAGE_FORMAT")
    # Quick pre-check before allocating decoded buffer (~4/3 expansion)
    if len(cleaned) > int(MAX_REMOTE_IMAGE_BYTES * 1.4) + 64:
        raise ValidationError(
            f"Image exceeds maximum allowed size ({MAX_REMOTE_IMAGE_BYTES} bytes)",
            code="REMOTE_IMAGE_TOO_LARGE",
        )
    try:
        raw = base64.b64decode(cleaned, validate=True)
    except Exception as exc:
        raise ValidationError("Invalid Base64 image encoding", code="INVALID_IMAGE_FORMAT") from exc
    validate_raster_image_bytes(raw)
    return raw


def _fetch_remote_image_worker(
    url: str,
    *,
    resolver: Callable[..., list[Any]],
    client_factory: Callable[..., httpx.Client] | None,
    clock: Callable[[], float],
    deadline: float,
    deadline_seconds: float,
    abort_event: threading.Event,
    active_handles: dict[str, Any],
) -> dict[str, Any]:
    current_url = url.strip()

    def _remaining_or_raise() -> float:
        rem = deadline - clock()
        if abort_event.is_set() or rem <= 0:
            raise ValidationError(
                f"Remote image fetch exceeded {deadline_seconds:g}s total deadline",
                code="REMOTE_FETCH_TIMEOUT",
            )
        return rem

    for hop in range(MAX_REDIRECTS + 1):
        rem_dns = _remaining_or_raise()
        parsed, pinned_ip, port, host_header = validate_and_resolve_remote_url(
            current_url,
            resolver=resolver,
            resolve_timeout=min(5.0, rem_dns),
        )
        rem_req = _remaining_or_raise()
        timeout = httpx.Timeout(
            connect=min(5.0, rem_req),
            read=min(10.0, rem_req),
            write=min(10.0, rem_req),
            pool=min(5.0, rem_req),
        )

        scheme = parsed.scheme.lower()
        ip_host = f"[{pinned_ip}]" if ":" in pinned_ip else pinned_ip
        path_and_query = parsed.path or "/"
        if parsed.query:
            path_and_query = f"{path_and_query}?{parsed.query}"
        pinned_url = f"{scheme}://{ip_host}:{port}{path_and_query}"

        headers = {
            "Host": host_header,
            "User-Agent": "DeerPort/2.0 (Local-First Asset Importer)",
            "Accept": "image/png,image/jpeg,image/webp,image/gif,image/x-icon,image/bmp,*/*;q=0.1",
        }
        extensions: dict[str, Any] = {}
        if scheme == "https" and parsed.hostname:
            extensions["sni_hostname"] = parsed.hostname

        client = (
            client_factory(timeout=timeout)
            if client_factory is not None
            else httpx.Client(timeout=timeout, follow_redirects=False, trust_env=False)
        )
        active_handles["client"] = client
        active_handles["resp"] = None

        try:
            with client:
                req = client.build_request("GET", pinned_url, headers=headers, extensions=extensions)
                resp = client.send(req, stream=True)
                active_handles["resp"] = resp
                try:
                    _remaining_or_raise()
                    if resp.status_code in (301, 302, 303, 307, 308):
                        location = resp.headers.get("location", "").strip()
                        if not location:
                            raise ValidationError(
                                "Remote server returned redirect without Location header",
                                code="REMOTE_FETCH_FAILED",
                            )
                        if hop >= MAX_REDIRECTS:
                            raise ValidationError(
                                f"Remote image exceeded maximum redirects ({MAX_REDIRECTS})",
                                code="REMOTE_TOO_MANY_REDIRECTS",
                            )
                        current_url = urljoin(current_url, location)
                        continue

                    if resp.status_code != 200:
                        raise ValidationError(
                            f"Remote server returned HTTP {resp.status_code}",
                            code="REMOTE_FETCH_FAILED",
                        )

                    cl_header = resp.headers.get("content-length")
                    if cl_header:
                        try:
                            if int(cl_header) > MAX_REMOTE_IMAGE_BYTES:
                                raise ValidationError(
                                    f"Remote image exceeds maximum allowed size ({MAX_REMOTE_IMAGE_BYTES} bytes)",
                                    code="REMOTE_IMAGE_TOO_LARGE",
                                )
                        except ValueError:
                            pass

                    buf = bytearray()
                    for chunk in resp.iter_bytes(chunk_size=65536):
                        _remaining_or_raise()
                        buf.extend(chunk)
                        if len(buf) > MAX_REMOTE_IMAGE_BYTES:
                            raise ValidationError(
                                f"Remote image exceeds maximum allowed size ({MAX_REMOTE_IMAGE_BYTES} bytes)",
                                code="REMOTE_IMAGE_TOO_LARGE",
                            )

                    _remaining_or_raise()
                    raw = bytes(buf)
                    ext, mime, width, height = validate_raster_image_bytes(raw)
                    return {
                        "bytes": raw,
                        "ext": ext,
                        "mime_type": mime,
                        "width": width,
                        "height": height,
                        "final_url": current_url,
                        "pinned_ip": pinned_ip,
                    }
                finally:
                    active_handles["resp"] = None
                    resp.close()
        except (ValidationError, SecurityBoundaryError):
            raise
        except httpx.TimeoutException as exc:
            raise ValidationError("Remote image request timed out", code="REMOTE_FETCH_TIMEOUT") from exc
        except Exception as exc:
            if abort_event.is_set() or clock() >= deadline:
                raise ValidationError(
                    f"Remote image fetch exceeded {deadline_seconds:g}s total deadline",
                    code="REMOTE_FETCH_TIMEOUT",
                ) from exc
            if isinstance(exc, httpx.HTTPError):
                raise ValidationError(
                    f"Remote image HTTP request failed: {type(exc).__name__}",
                    code="REMOTE_FETCH_FAILED",
                ) from exc
            raise ValidationError(
                f"Remote image request failed: {type(exc).__name__}",
                code="REMOTE_FETCH_FAILED",
            ) from exc
        finally:
            active_handles["client"] = None

    raise ValidationError("Remote image fetch failed", code="REMOTE_FETCH_FAILED")


def fetch_remote_image_bytes(
    url: str,
    *,
    resolver: Callable[..., list[Any]] = socket.getaddrinfo,
    client_factory: Callable[..., httpx.Client] | None = None,
    clock: Callable[[], float] = time.monotonic,
    deadline_seconds: float = TOTAL_FETCH_DEADLINE_SECONDS,
) -> dict[str, Any]:
    """Fetch a remote raster image with anti-SSRF pinned-IP connection, manual redirects, and hard total deadline."""
    if deadline_seconds <= 0:
        raise ValidationError(
            "Remote image fetch exceeded total deadline",
            code="REMOTE_FETCH_TIMEOUT",
        )
    deadline = clock() + deadline_seconds
    abort_event = threading.Event()
    active_handles: dict[str, Any] = {"resp": None, "client": None}
    executor = ThreadPoolExecutor(max_workers=1)
    future = executor.submit(
        _fetch_remote_image_worker,
        url,
        resolver=resolver,
        client_factory=client_factory,
        clock=clock,
        deadline=deadline,
        deadline_seconds=deadline_seconds,
        abort_event=abort_event,
        active_handles=active_handles,
    )
    try:
        return future.result(timeout=deadline_seconds)
    except FuturesTimeoutError as exc:
        abort_event.set()
        handles_snapshot = (active_handles.get("resp"), active_handles.get("client"))

        def _bg_close(handles: tuple[Any, Any] = handles_snapshot) -> None:
            for handle in handles:
                if handle is not None:
                    try:
                        handle.close()
                    except Exception:
                        pass

        threading.Thread(target=_bg_close, daemon=True).start()
        raise ValidationError(
            f"Remote image fetch exceeded {deadline_seconds:g}s total deadline",
            code="REMOTE_FETCH_TIMEOUT",
        ) from exc
    finally:
        executor.shutdown(wait=False, cancel_futures=True)


# --- Pure-Static PE (.exe) & .ico Icon Extraction (Zero Code Execution) ---


def _rva_to_offset(rva: int, sections: list[tuple[int, int, int, int]]) -> int | None:
    for v_addr, v_size, raw_size, raw_ptr in sections:
        span = max(v_size, raw_size)
        if v_addr <= rva < v_addr + span:
            off = raw_ptr + (rva - v_addr)
            if off < raw_ptr + raw_size:
                return off
    return None


def _parse_pe_rsrc_entries(data: bytes, rsrc_base: int, dir_offset: int) -> list[tuple[int, bool, int]]:
    if dir_offset < 0 or dir_offset + 16 > len(data):
        return []
    num_named, num_id = struct.unpack_from("<HH", data, dir_offset + 12)
    cursor = dir_offset + 16
    max_fitting = (len(data) - cursor) // 8
    total = min(num_named + num_id, max_fitting)
    entries: list[tuple[int, bool, int]] = []
    for _ in range(total):
        name_or_id, data_or_subdir = struct.unpack_from("<II", data, cursor)
        cursor += 8
        is_dir = bool(data_or_subdir & 0x80000000)
        rel_off = data_or_subdir & 0x7FFFFFFF
        entries.append((name_or_id, is_dir, rsrc_base + rel_off))
    return entries


def _read_pe_data_entry(
    data: bytes, entry_offset: int, sections: list[tuple[int, int, int, int]]
) -> bytes | None:
    if entry_offset < 0 or entry_offset + 16 > len(data):
        return None
    data_rva, size, _cp, _res = struct.unpack_from("<IIII", data, entry_offset)
    if size == 0 or size > MAX_REMOTE_IMAGE_BYTES:
        return None
    file_off = _rva_to_offset(data_rva, sections)
    if file_off is None or file_off + size > len(data):
        return None
    return data[file_off : file_off + size]


def _build_single_frame_ico(
    b_w: int, b_h: int, b_cc: int, b_res: int, planes: int, bpp: int, icon_blob: bytes
) -> bytes:
    header = struct.pack("<HHH", 0, 1, 1)
    entry = struct.pack("<BBBBHHII", b_w, b_h, b_cc, b_res, planes, bpp, len(icon_blob), 22)
    return header + entry + icon_blob


def _extract_pe_icon_candidates(data: bytes) -> list[tuple[int, int, bytes]]:
    """Pure-static Windows PE RT_GROUP_ICON (14) + RT_ICON (3) parser returning all icon candidates.

    Each item is `(estimated_area, bpp, decodable_blob)` sorted descending by resolution and bit depth.
    """
    if len(data) < 0x40 or data[:2] != b"MZ":
        return []
    pe_off = struct.unpack_from("<I", data, 0x3C)[0]
    if pe_off + 24 > len(data) or data[pe_off : pe_off + 4] != b"PE\x00\x00":
        return []

    num_sections = struct.unpack_from("<H", data, pe_off + 6)[0]
    opt_size = struct.unpack_from("<H", data, pe_off + 20)[0]
    opt_off = pe_off + 24
    if opt_off + opt_size > len(data) or opt_size < 96:
        return []

    magic = struct.unpack_from("<H", data, opt_off)[0]
    if magic == 0x10B:  # PE32
        dd_off = opt_off + 96
    elif magic == 0x20B:  # PE32+
        dd_off = opt_off + 112
    else:
        return []

    if dd_off + 24 > opt_off + opt_size:
        return []
    # DataDirectory[2] = IMAGE_DIRECTORY_ENTRY_RESOURCE
    rsrc_rva, rsrc_size = struct.unpack_from("<II", data, dd_off + 16)
    if rsrc_rva == 0 or rsrc_size == 0:
        return []

    sec_off = opt_off + opt_size
    sections: list[tuple[int, int, int, int]] = []
    for i in range(min(num_sections, 96)):
        s = sec_off + i * 40
        if s + 40 > len(data):
            break
        v_size, v_addr, raw_size, raw_ptr = struct.unpack_from("<IIII", data, s + 8)
        sections.append((v_addr, v_size, raw_size, raw_ptr))

    rsrc_base = _rva_to_offset(rsrc_rva, sections)
    if rsrc_base is None:
        return []

    rt_icons: dict[int, bytes] = {}
    rt_groups: list[bytes] = []

    for type_id, is_dir, type_off in _parse_pe_rsrc_entries(data, rsrc_base, rsrc_base):
        if not is_dir or type_id not in (3, 14):
            continue
        for res_id, is_dir2, res_off in _parse_pe_rsrc_entries(data, rsrc_base, type_off):
            if not is_dir2:
                continue
            for _lang_id, is_dir3, leaf_off in _parse_pe_rsrc_entries(data, rsrc_base, res_off):
                if is_dir3:
                    continue
                blob = _read_pe_data_entry(data, leaf_off, sections)
                if not blob:
                    continue
                if type_id == 3:
                    rt_icons[res_id] = blob
                elif type_id == 14:
                    rt_groups.append(blob)
                break

    if not rt_icons:
        return []

    candidates: list[tuple[int, int, bytes]] = []
    seen_icon_ids: set[int] = set()

    # Collect EVERY candidate frame across ALL RT_GROUP_ICON groups (0 in ICO header == 256 px)
    for grp in rt_groups:
        if len(grp) < 6:
            continue
        _reserved, ico_type, count = struct.unpack_from("<HHH", grp, 0)
        if ico_type != 1 or count == 0:
            continue
        max_entries = (len(grp) - 6) // 14
        for idx in range(min(count, max_entries)):
            off = 6 + idx * 14
            b_w, b_h, b_cc, b_res, planes, bpp, _sz, icon_id = struct.unpack_from(
                "<BBBBHHIH", grp, off
            )
            icon_blob = rt_icons.get(icon_id)
            if not icon_blob:
                continue
            seen_icon_ids.add(icon_id)
            w = 256 if b_w == 0 else b_w
            h = 256 if b_h == 0 else b_h
            # If the raw RT_ICON payload is already a PNG, pass PNG directly so dimensions >256 also work
            if icon_blob.startswith(b"\x89PNG\r\n\x1a\n") and len(icon_blob) >= 24:
                pw, ph = struct.unpack_from(">II", icon_blob, 16)
                candidates.append((pw * ph, max(bpp, 32), icon_blob))
            else:
                ico_blob = _build_single_frame_ico(b_w, b_h, b_cc, b_res, planes, bpp, icon_blob)
                candidates.append((w * h, bpp, ico_blob))

    # Also evaluate any unreferenced direct-PNG RT_ICON blobs with the same highest-resolution rule
    for icon_id, blob in rt_icons.items():
        if icon_id in seen_icon_ids:
            continue
        if blob.startswith(b"\x89PNG\r\n\x1a\n") and len(blob) >= 24:
            pw, ph = struct.unpack_from(">II", blob, 16)
            candidates.append((pw * ph, 32, blob))

    candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return candidates


def _decode_best_rgba_from_blob(blob: bytes) -> Image.Image | None:
    """Decode an ICO or PNG blob into its highest-resolution RGBA frame."""
    try:
        with Image.open(io.BytesIO(blob)) as im:
            # Pillow's IcoImagePlugin exposes all embedded sizes via im.info["sizes"] and im.ico.getimage
            ico_container = getattr(im, "ico", None)
            sizes = im.info.get("sizes") if isinstance(im.info, dict) else None
            if ico_container is not None and sizes:
                best_rgba: Image.Image | None = None
                best_area = -1
                for sz in sorted(sizes, key=lambda s: s[0] * s[1], reverse=True):
                    try:
                        frame = ico_container.getimage(sz)
                        rgba = frame.convert("RGBA")
                        area = rgba.size[0] * rgba.size[1]
                        if area > best_area:
                            best_area = area
                            best_rgba = rgba
                            break
                    except Exception:
                        continue
                if best_rgba is not None:
                    return best_rgba

            best_img = im
            if hasattr(im, "n_frames") and im.n_frames > 1:
                best_area = im.size[0] * im.size[1]
                best_idx = 0
                for idx in range(im.n_frames):
                    im.seek(idx)
                    area = im.size[0] * im.size[1]
                    if area >= best_area:
                        best_area = area
                        best_idx = idx
                im.seek(best_idx)
                best_img = im
            return best_img.convert("RGBA")
    except Image.DecompressionBombError:
        raise
    except Exception:
        return None


def extract_static_icon_png(abs_path: Path) -> tuple[bytes, int, int]:
    """Pure-static icon extraction for .ico or Windows PE .exe (NEVER executes target binary)."""
    if not abs_path.exists() or not abs_path.is_file():
        raise ValidationError("Target file does not exist", code="ICON_EXTRACTION_UNAVAILABLE")

    suffix = abs_path.suffix.lower()
    if suffix not in (".ico", ".exe"):
        raise ValidationError(
            f"Static icon extraction only supports .ico and .exe files (got '{suffix}')",
            code="ICON_EXTRACTION_UNAVAILABLE",
        )

    try:
        raw = abs_path.read_bytes()
    except OSError as exc:
        raise ValidationError(
            "Unable to read local file for static icon extraction",
            code="ICON_EXTRACTION_UNAVAILABLE",
        ) from exc

    blobs = [raw] if suffix == ".ico" else [blob for _, _, blob in _extract_pe_icon_candidates(raw)]
    if not blobs:
        raise ValidationError(
            "No extractable icon resource found in target file",
            code="ICON_EXTRACTION_UNAVAILABLE",
        )

    best_rgba: Image.Image | None = None
    best_area = -1
    try:
        for blob in blobs:
            rgba = _decode_best_rgba_from_blob(blob)
            if rgba is None:
                continue
            w, h = rgba.size
            if w <= 0 or h <= 0 or (w * h) > MAX_IMAGE_PIXELS:
                raise ValidationError(
                    "Extracted icon exceeds pixel limit", code="IMAGE_BOMB_REJECTED"
                )
            if (w * h) > best_area:
                best_area = w * h
                best_rgba = rgba
    except ValidationError:
        raise
    except Image.DecompressionBombError as exc:
        raise ValidationError(
            "Extracted icon rejected by decompression bomb guard",
            code="IMAGE_BOMB_REJECTED",
        ) from exc

    if best_rgba is None:
        raise ValidationError(
            "Failed to decode extracted icon resource into PNG",
            code="ICON_EXTRACTION_UNAVAILABLE",
        )

    w, h = best_rgba.size
    buf = io.BytesIO()
    best_rgba.save(buf, format="PNG")
    return buf.getvalue(), w, h
