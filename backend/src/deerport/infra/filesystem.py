"""Safe filesystem operations: Library Roots whitelist, Vault storage, hashing, safe trash."""

from __future__ import annotations

import ctypes
import datetime as dt
import hashlib
import mimetypes
import os
import shutil
import stat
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


def stream_upload_to_temp(
    vault_dir: Path,
    file_stream,
    *,
    max_bytes: int,
) -> tuple[Path, str, int]:
    """Stream uploaded bytes into a temporary file inside vault_dir while computing SHA-256.

    Returns (tmp_path, sha256_hex, size_bytes). Caller is responsible for moving or deleting tmp_path.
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
        return tmp_path, digest.hexdigest(), total_size
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def commit_temp_to_vault_cas(
    vault_dir: Path, tmp_path: Path, sha_hex: str
) -> tuple[str, Path, bool]:
    """Commit a temporary upload file into extensionless SHA-256 content-addressed Vault storage.

    Returns (rel_path, final_path, created_new) where created_new is True only if this call
    physically created the target blob on disk.
    """
    rel_path = f"{sha_hex[:2]}/{sha_hex[2:4]}/{sha_hex}"
    final_path = (vault_dir / rel_path).resolve()
    if not final_path.is_relative_to(vault_dir.resolve()):
        tmp_path.unlink(missing_ok=True)
        raise SecurityBoundaryError("Vault target path validation failed")

    final_path.parent.mkdir(parents=True, exist_ok=True)
    if final_path.exists():
        tmp_path.unlink(missing_ok=True)
        return rel_path, final_path, False

    shutil.move(str(tmp_path), str(final_path))
    return rel_path, final_path, True


def store_bytes_in_vault(
    vault_dir: Path,
    file_stream,
    original_filename: str,
    *,
    max_bytes: int,
) -> tuple[str, str, int, Path]:
    """Stream upload into extensionless SHA-256 content-addressed Vault path with deduplication.

    Returns (sha256_hex, normalized_rel_path, size_bytes, final_abs_path).
    """
    _ = original_filename
    tmp_path, sha_hex, total_size = stream_upload_to_temp(
        vault_dir, file_stream, max_bytes=max_bytes
    )
    try:
        rel_path, final_path, _created = commit_temp_to_vault_cas(vault_dir, tmp_path, sha_hex)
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


_HOST_OPEN_SUBDIR = ".deerport_host_open_v1"
_HOST_OPEN_PREFIX = "dp_preview_"


def _is_reparse_or_symlink(path: Path) -> bool:
    """Detect symlinks and Windows directory junctions/reparse points without following links."""
    try:
        if path.is_symlink():
            return True
        is_junction = getattr(path, "is_junction", None)
        if callable(is_junction) and is_junction():
            return True
        st = os.lstat(path)
        reparse_attr = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400)
        file_attrs = getattr(st, "st_file_attributes", 0)
        if file_attrs and (file_attrs & reparse_attr):
            return True
        return stat.S_ISLNK(st.st_mode)
    except FileNotFoundError:
        return False
    except OSError:
        return True


def _is_readonly_file(path: Path) -> bool:
    """Return True if path is a regular non-writable (read-only) file."""
    try:
        st = os.lstat(path)
        if not stat.S_ISREG(st.st_mode):
            return False
        ro_attr = getattr(stat, "FILE_ATTRIBUTE_READONLY", 0x0001)
        file_attrs = getattr(st, "st_file_attributes", 0)
        if file_attrs and (file_attrs & ro_attr):
            return True
        return (st.st_mode & (stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH)) == 0
    except OSError:
        return False


def _write_readonly_preview_exclusive(source_path: Path, target_dir: Path, filename: str) -> Path:
    """Write a read-only preview copy exclusively with current mtime; clean up on error."""
    tmp_name = f".tmp_{os.urandom(8).hex()}"
    tmp_path = target_dir / tmp_name
    final_path = target_dir / filename
    try:
        fd = os.open(str(tmp_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "wb") as out_fh, source_path.open("rb") as in_fh:
            shutil.copyfileobj(in_fh, out_fh, length=CHUNK_SIZE)
        # Ensure fresh current timestamp (do not inherit ancient Vault source mtime)
        now = dt.datetime.now(dt.UTC).timestamp()
        os.utime(tmp_path, (now, now))
        # Read-only enforcement is mandatory before publishing the preview copy
        tmp_path.chmod(0o444)
        if not _is_readonly_file(tmp_path):
            raise OSError("Unable to verify read-only attribute on preview copy")
        os.replace(str(tmp_path), str(final_path))
        return final_path
    except Exception:
        try:
            if tmp_path.exists():
                tmp_path.chmod(0o666)
                tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def prepare_host_open_preview_copy(
    source_path: Path,
    cache_dir: Path,
    *,
    resource_id: str,
    display_name: str,
    max_cache_entries: int = 32,
    max_age_seconds: int = 86400,
) -> Path:
    """Create or reuse a bounded, read-only preview copy with original safe extension.

    - Strictly isolates preview copies inside a non-reparse DeerPort-owned subdirectory.
    - Reuses an intact existing read-only copy instead of overwriting a file locked by Windows apps.
    - Uses preview creation/access time (not source Vault mtime) and enforces max_cache_entries
      after creation while protecting the active preview copy.
    """
    cache_root = cache_dir.expanduser().resolve()
    raw_managed_dir = cache_root / _HOST_OPEN_SUBDIR

    if raw_managed_dir.exists() or _is_reparse_or_symlink(raw_managed_dir):
        if _is_reparse_or_symlink(raw_managed_dir) or not raw_managed_dir.is_dir():
            raise SecurityBoundaryError(
                "Host-open cache subdirectory must be a real non-reparse directory",
                code="HOST_OPEN_CACHE_UNSAFE",
            )
    else:
        raw_managed_dir.mkdir(parents=True, exist_ok=True)

    # Confirm resolved directory strictly equals the dedicated child directory under cache_root
    if raw_managed_dir.resolve() != (cache_root / _HOST_OPEN_SUBDIR):
        raise SecurityBoundaryError(
            "Host-open cache subdirectory escaped expected location",
            code="HOST_OPEN_CACHE_UNSAFE",
        )

    safe_base = Path(display_name or "file").name
    ext = Path(safe_base).suffix.lower()
    if len(ext) > 16 or not ext.replace(".", "").isalnum():
        ext = ""
    stem = "".join(
        ch if (ch.isalnum() or ch in ("-", "_")) else "_" for ch in Path(safe_base).stem
    )[:64]
    stem = stem.strip("_") or "asset"
    target_name = f"{_HOST_OPEN_PREFIX}{resource_id[:12]}_{stem}{ext}"
    raw_dest = raw_managed_dir / target_name

    if _is_reparse_or_symlink(raw_dest):
        raise SecurityBoundaryError(
            "Refusing symlink or reparse target inside host-open cache",
            code="HOST_OPEN_CACHE_UNSAFE",
        )

    source_size = source_path.stat().st_size
    final_dest: Path

    if (
        raw_dest.exists()
        and raw_dest.is_file()
        and raw_dest.stat().st_size == source_size
        and _is_readonly_file(raw_dest)
    ):
        # Reuse existing intact read-only copy without overwriting (safe under Windows file locks)
        final_dest = raw_dest
        try:
            now = dt.datetime.now(dt.UTC).timestamp()
            os.utime(final_dest, (now, now))
        except OSError:
            pass
    else:
        try:
            if raw_dest.exists():
                # Avoid modifying a possibly locked file in place: write to a fresh unique preview name
                unique_name = (
                    f"{_HOST_OPEN_PREFIX}{resource_id[:12]}_{os.urandom(4).hex()}_{stem}{ext}"
                )
                final_dest = _write_readonly_preview_exclusive(
                    source_path, raw_managed_dir, unique_name
                )
            else:
                final_dest = _write_readonly_preview_exclusive(
                    source_path, raw_managed_dir, target_name
                )
        except OSError as exc:
            raise ValidationError(
                f"Failed to prepare host-open preview copy: {exc}",
                code="HOST_OPEN_PREVIEW_FAILED",
            ) from exc

    # Prune strictly DeerPort-owned regular non-reparse files AFTER creating/selecting final_dest,
    # keeping final_dest protected and enforcing total count <= max_cache_entries.
    now = dt.datetime.now(dt.UTC).timestamp()
    try:
        owned_files = [
            p
            for p in raw_managed_dir.iterdir()
            if not _is_reparse_or_symlink(p)
            and p.is_file()
            and p.name.startswith(_HOST_OPEN_PREFIX)
        ]
        # Keep active preview first so it is never evicted
        others = [p for p in owned_files if p.name != final_dest.name]
        others.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        keep_budget = max(max_cache_entries - 1, 0)
        for idx, cached in enumerate(others):
            age = now - cached.stat().st_mtime
            if idx >= keep_budget or age > max_age_seconds:
                made_writable = False
                try:
                    cached.chmod(0o666)
                    made_writable = True
                    cached.unlink(missing_ok=True)
                except OSError:
                    if made_writable and cached.exists():
                        try:
                            cached.chmod(0o444)
                        except OSError:
                            pass
    except OSError:
        pass

    return final_dest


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
