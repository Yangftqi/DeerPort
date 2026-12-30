"""Safe filesystem operations: Library Roots whitelist, Vault storage, hashing, safe trash."""

from __future__ import annotations

import ctypes
import datetime as dt
import hashlib
import mimetypes
import os
import shutil
import subprocess
import sys
from pathlib import Path

from deerport.domain.errors import NotFoundError, SecurityBoundaryError, ValidationError

CHUNK_SIZE = 1024 * 1024  # 1 MiB


def resolve_safe_path_under_root(root_abs_path: Path, rel_path: str) -> tuple[Path, str]:
    """Resolve `rel_path` strictly inside `root_abs_path`, blocking traversal and symlink escape."""
    root_real = root_abs_path.expanduser().resolve()
    if not root_real.exists() or not root_real.is_dir():
        raise NotFoundError(f"Library root directory is unavailable: {root_real.name}")

    cleaned_rel = rel_path.replace("\\", "/").lstrip("/")
    if not cleaned_rel or cleaned_rel == ".":
        return root_real, ""

    candidate = (root_real / cleaned_rel).resolve()
    if not candidate.is_relative_to(root_real):
        raise SecurityBoundaryError(
            "Requested path escapes the configured Library Root whitelist",
            code="PATH_TRAVERSAL_BLOCKED",
        )

    normalized_rel = candidate.relative_to(root_real).as_posix()
    return candidate, normalized_rel


def compute_sha256_file(path: Path) -> str:
    """Compute SHA-256 hex digest using 1 MiB streaming chunks."""
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(CHUNK_SIZE)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def guess_mime_type(path_or_name: str | Path) -> str:
    mime, _ = mimetypes.guess_type(str(path_or_name))
    return mime or "application/octet-stream"


def store_bytes_in_vault(
    vault_dir: Path,
    file_stream,
    original_filename: str,
    *,
    max_bytes: int,
) -> tuple[str, str, int, Path]:
    """Stream upload into content-addressed Vault path with SHA-256 deduplication.

    Returns (sha256_hex, normalized_rel_path, size_bytes, final_abs_path).
    """
    vault_dir.mkdir(parents=True, exist_ok=True)
    tmp_path = vault_dir / f".upload_{os.urandom(8).hex()}.tmp"
    digest = hashlib.sha256()
    total_size = 0

    try:
        with tmp_path.open("wb") as out:
            while True:
                chunk = file_stream.read(CHUNK_SIZE)
                if not chunk:
                    break
                total_size += len(chunk)
                if total_size > max_bytes:
                    raise ValidationError(
                        f"Upload exceeds maximum allowed size ({max_bytes} bytes)",
                        code="UPLOAD_TOO_LARGE",
                    )
                digest.update(chunk)
                out.write(chunk)

        sha_hex = digest.hexdigest()
        ext = Path(original_filename).suffix.lower()
        if len(ext) > 16 or not ext.replace(".", "").isalnum():
            ext = ""
        rel_path = f"{sha_hex[:2]}/{sha_hex[2:4]}/{sha_hex}{ext}"
        final_path = (vault_dir / rel_path).resolve()
        if not final_path.is_relative_to(vault_dir.resolve()):
            raise SecurityBoundaryError("Vault target path validation failed")

        final_path.parent.mkdir(parents=True, exist_ok=True)
        if final_path.exists():
            # Content deduplication: keep existing physical file
            tmp_path.unlink(missing_ok=True)
        else:
            shutil.move(str(tmp_path), str(final_path))

        return sha_hex, rel_path, total_size, final_path
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def move_to_safe_trash(target: Path, app_trash_dir: Path, *, prefer_os_recycle: bool = False) -> str:
    """Safely move a file into app trash directory (or Windows Recycle Bin if requested).

    Never permanently unlinks user data silently. Returns destination description.
    """
    resolved = target.resolve()
    if not resolved.exists():
        raise NotFoundError("Physical file does not exist on disk")

    if prefer_os_recycle and sys.platform == "win32":
        if _windows_recycle_bin(resolved):
            return "os_recycle_bin"

    app_trash_dir.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now(dt.UTC).strftime("%Y%m%dT%H%M%SZ")
    safe_name = f"{stamp}_{os.urandom(4).hex()}_{resolved.name}"
    dest = (app_trash_dir / safe_name).resolve()
    if not dest.is_relative_to(app_trash_dir.resolve()):
        raise SecurityBoundaryError("Trash destination validation failed")
    shutil.move(str(resolved), str(dest))
    return f"trash/{safe_name}"


def _windows_recycle_bin(path: Path) -> bool:
    """Attempt moving file to Windows Recycle Bin via SHFileOperationW + FOF_ALLOWUNDO."""
    try:

        class SHFILEOPSTRUCTW(ctypes.Structure):
            _fields_ = [
                ("hwnd", ctypes.c_void_p),
                ("wFunc", ctypes.c_uint),
                ("pFrom", ctypes.c_wchar_p),
                ("pTo", ctypes.c_wchar_p),
                ("fFlags", ctypes.c_ushort),
                ("fAnyOperationsAborted", ctypes.c_int),
                ("hNameMappings", ctypes.c_void_p),
                ("lpszProgressTitle", ctypes.c_wchar_p),
            ]

        FO_DELETE = 3
        FOF_SILENT = 0x0004
        FOF_NOCONFIRMATION = 0x0010
        FOF_ALLOWUNDO = 0x0040
        FOF_NOERRORUI = 0x0400

        op = SHFILEOPSTRUCTW()
        op.wFunc = FO_DELETE
        op.pFrom = f"{str(path)}\0\0"
        op.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI
        result = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
        return result == 0 and not op.fAnyOperationsAborted
    except Exception:
        return False


def open_path_on_host(path: Path, *, reveal_in_folder: bool = False) -> None:
    """Open or reveal a validated resource path on the local host OS."""
    resolved = path.resolve()
    if not resolved.exists():
        raise NotFoundError("Target file does not exist on host disk")

    if sys.platform == "win32":
        if reveal_in_folder:
            subprocess.Popen(["explorer", "/select,", str(resolved)])
        else:
            os.startfile(str(resolved))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        cmd = ["open", "-R", str(resolved)] if reveal_in_folder else ["open", str(resolved)]
        subprocess.Popen(cmd)
    else:
        target = str(resolved.parent if reveal_in_folder else resolved)
        subprocess.Popen(["xdg-open", target])
