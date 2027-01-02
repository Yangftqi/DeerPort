"""Standard .dpplugin archive inspection, staging, path containment, export, scaffold, and CSS token validation."""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import stat
import uuid
import zipfile
from pathlib import Path
from typing import Any

from deerport.domain.errors import NotFoundError, SecurityBoundaryError, ValidationError
from deerport.plugins.manifest import PluginCategory, PluginManifest

MAX_ARCHIVE_COMPRESSED_BYTES = 10 * 1024 * 1024  # 10 MiB
MAX_ARCHIVE_EXTRACTED_BYTES = 20 * 1024 * 1024  # 20 MiB
MAX_ARCHIVE_FILES = 200

BUILTIN_ID_PREFIX = "deerport.builtin."
_STAGING_ID_RE = re.compile(r"^[0-9a-f]{32}$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_PLUGIN_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{2,120}$")
_DRIVE_PREFIX_RE = re.compile(r"^[A-Za-z]:")

FORBIDDEN_DECLARATIVE_EXTS = frozenset(
    {
        ".py",
        ".pyc",
        ".pyo",
        ".pyd",
        ".so",
        ".dll",
        ".exe",
        ".js",
        ".mjs",
        ".cjs",
        ".html",
        ".htm",
        ".sh",
        ".bat",
        ".cmd",
        ".ps1",
    }
)
IGNORED_DIR_NAMES = frozenset({"__pycache__"})
IGNORED_FILE_NAMES = frozenset({".DS_Store", "Thumbs.db", "checksums.json"})
IGNORED_FILE_SUFFIXES = frozenset({".pyc", ".pyo"})

ALLOWED_APPEARANCE_TOKENS = frozenset(
    {
        "--dp-bg",
        "--dp-surface",
        "--dp-surface-muted",
        "--dp-text",
        "--dp-text-muted",
        "--dp-border",
        "--dp-accent",
        "--dp-accent-hover",
        "--dp-radius",
        "--dp-shadow",
        "--dp-font-sans",
        "--dp-font-mono",
        "--dp-card-bg",
        "--dp-sidebar-bg",
    }
)

_FORBIDDEN_CSS_FRAGMENTS = (
    "url(",
    "expression(",
    "@import",
    "javascript:",
    "vbscript:",
    "data:",
    "behavior:",
    "-moz-binding",
)
_SAFE_CSS_VALUE_RE = re.compile(r"^[A-Za-z0-9#(),.%\"'_\-\s/]+$")

VALID_CATEGORIES: tuple[PluginCategory, ...] = (
    "appearance",
    "external_library",
    "launch_provider",
    "media_adapter",
    "metadata_scraper",
    "automation_hook",
)


def is_symlink_or_reparse_point(path: Path) -> bool:
    """Return True if path is a POSIX symlink or Windows junction/reparse point."""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(st.st_mode):
        return True
    file_attrs = getattr(st, "st_file_attributes", 0)
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400)
    return bool(file_attrs & reparse_flag)


def normalize_package_rel_path(raw_path: str) -> str:
    """Normalize and validate an intra-package POSIX relative path (anti-Zip-Slip)."""
    if not raw_path or "\x00" in raw_path:
        raise SecurityBoundaryError("Package path is empty or contains NUL bytes", code="INVALID_PLUGIN_PATH")
    cleaned = raw_path.replace("\\", "/")
    if cleaned.startswith("/") or _DRIVE_PREFIX_RE.match(cleaned):
        raise SecurityBoundaryError(
            f"Absolute or drive-prefixed package path '{raw_path}' is forbidden",
            code="PLUGIN_PATH_ESCAPE",
        )
    segments = [seg for seg in cleaned.split("/") if seg != ""]
    if not segments:
        raise SecurityBoundaryError("Package path resolves to empty path", code="INVALID_PLUGIN_PATH")
    for seg in segments:
        if seg in (".", "..") or ":" in seg:
            raise SecurityBoundaryError(
                f"Illegal path traversal segment in package path '{raw_path}'",
                code="PLUGIN_PATH_ESCAPE",
            )
    return "/".join(segments)


def resolve_safe_package_path(root_dir: Path, rel_path: str) -> Path:
    """Unified intra-package/root path containment resolver rejecting traversal, symlinks, and junctions."""
    root_real = root_dir.resolve()
    if is_symlink_or_reparse_point(root_dir):
        raise SecurityBoundaryError("Plugin root directory must not be a symlink or junction", code="PLUGIN_PATH_ESCAPE")
    norm = normalize_package_rel_path(rel_path)
    cur = root_real
    for seg in norm.split("/"):
        cur = cur / seg
        if cur.exists() and is_symlink_or_reparse_point(cur):
            raise SecurityBoundaryError(
                f"Symlink or junction detected inside plugin root at '{norm}'",
                code="PLUGIN_PATH_ESCAPE",
            )
    resolved = cur.resolve()
    if not resolved.is_relative_to(root_real):
        raise SecurityBoundaryError(
            f"Resolved path escapes plugin root: '{rel_path}'",
            code="PLUGIN_PATH_ESCAPE",
        )
    return resolved


def validate_css_tokens(tokens: dict[str, Any]) -> dict[str, str]:
    """Validate declarative --dp-* CSS Custom Properties against strict allowlist and anti-injection rules."""
    if not isinstance(tokens, dict):
        raise ValidationError("Appearance tokens must be a JSON object", code="INVALID_APPEARANCE_TOKENS")
    cleaned: dict[str, str] = {}
    for raw_key, raw_val in tokens.items():
        if not isinstance(raw_key, str) or raw_key not in ALLOWED_APPEARANCE_TOKENS:
            raise ValidationError(
                f"Unsupported appearance CSS token '{raw_key}'",
                code="INVALID_APPEARANCE_TOKENS",
                details={"allowed_tokens": sorted(ALLOWED_APPEARANCE_TOKENS)},
            )
        if not isinstance(raw_val, str):
            raise ValidationError(
                f"Appearance token '{raw_key}' value must be a string",
                code="INVALID_APPEARANCE_TOKENS",
            )
        val = raw_val.strip()
        if not val or len(val) > 160:
            raise ValidationError(
                f"Appearance token '{raw_key}' value is empty or too long",
                code="INVALID_APPEARANCE_TOKENS",
            )
        low = val.lower()
        if any(bad in low for bad in _FORBIDDEN_CSS_FRAGMENTS):
            raise SecurityBoundaryError(
                f"Forbidden CSS construct detected in token '{raw_key}'",
                code="UNSAFE_CSS_VALUE",
            )
        if any(ch in val for ch in ";{}<>\\\r\n"):
            raise SecurityBoundaryError(
                f"Forbidden CSS delimiter detected in token '{raw_key}'",
                code="UNSAFE_CSS_VALUE",
            )
        if not _SAFE_CSS_VALUE_RE.match(val):
            raise ValidationError(
                f"Appearance token '{raw_key}' contains disallowed characters",
                code="INVALID_APPEARANCE_TOKENS",
            )
        cleaned[raw_key] = val
    return cleaned


def _compute_canonical_content_digest(file_hashes: dict[str, str]) -> str:
    """Compute canonical SHA-256 digest over verified non-cache package files sorted by POSIX rel_path."""
    h = hashlib.sha256()
    for rel_path in sorted(file_hashes):
        parts = rel_path.split("/")
        name = parts[-1]
        if any(p in IGNORED_DIR_NAMES for p in parts[:-1]):
            continue
        if name in IGNORED_FILE_NAMES or Path(name).suffix.lower() in IGNORED_FILE_SUFFIXES:
            continue
        h.update(f"{rel_path}\0{file_hashes[rel_path]}\n".encode())
    return h.hexdigest()


def compute_directory_content_sha256(plugin_dir: Path) -> str:
    """Walk an installed plugin directory (rejecting symlinks/junctions) and compute canonical content SHA-256."""
    root_real = plugin_dir.resolve()
    if not root_real.exists() or not root_real.is_dir():
        raise NotFoundError("Plugin directory does not exist")
    if is_symlink_or_reparse_point(plugin_dir):
        raise SecurityBoundaryError("Plugin directory must not be a symlink or junction", code="PLUGIN_PATH_ESCAPE")

    file_hashes: dict[str, str] = {}
    stack: list[Path] = [root_real]
    while stack:
        current = stack.pop()
        for entry in sorted(current.iterdir()):
            if is_symlink_or_reparse_point(entry):
                raise SecurityBoundaryError(
                    f"Symlink or junction found inside plugin directory: '{entry.name}'",
                    code="PLUGIN_PATH_ESCAPE",
                )
            resolved = entry.resolve()
            if not resolved.is_relative_to(root_real):
                raise SecurityBoundaryError("Entry escapes plugin directory", code="PLUGIN_PATH_ESCAPE")
            if entry.is_dir():
                if entry.name in IGNORED_DIR_NAMES:
                    continue
                stack.append(entry)
            elif entry.is_file():
                if entry.name in IGNORED_FILE_NAMES or entry.suffix.lower() in IGNORED_FILE_SUFFIXES:
                    continue
                rel = resolved.relative_to(root_real).as_posix()
                file_hashes[rel] = hashlib.sha256(entry.read_bytes()).hexdigest()
    return _compute_canonical_content_digest(file_hashes)


def _validate_entrypoint_rel_path(entrypoint: str) -> str:
    module_part, _, func_name = entrypoint.partition(":")
    module_part = module_part.strip()
    if not module_part or "/" in module_part or "\\" in module_part:
        raise ValidationError(
            "Invalid python_inproc entrypoint format; expected '<module_or_pkg>:<callable>'",
            code="INVALID_PLUGIN_MANIFEST",
        )
    if func_name and not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", func_name.strip()):
        raise ValidationError("Invalid entrypoint callable identifier", code="INVALID_PLUGIN_MANIFEST")
    segments = module_part.split(".")
    if any(not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", s) for s in segments):
        raise ValidationError("Invalid entrypoint module path", code="INVALID_PLUGIN_MANIFEST")
    return "/".join(segments) + ".py"


def inspect_dpplugin_bytes(
    archive_bytes: bytes,
    *,
    builtin_ids: set[str] | None = None,
    allow_builtin_namespace: bool = False,
) -> dict[str, Any]:
    """Statically inspect & verify a .dpplugin/.zip archive WITHOUT ever importing or executing Python code."""
    if not archive_bytes:
        raise ValidationError("Plugin package archive is empty", code="INVALID_PLUGIN_PACKAGE")
    if len(archive_bytes) > MAX_ARCHIVE_COMPRESSED_BYTES:
        raise ValidationError(
            f"Plugin archive exceeds maximum compressed size ({MAX_ARCHIVE_COMPRESSED_BYTES} bytes)",
            code="PLUGIN_PACKAGE_TOO_LARGE",
        )

    package_sha256 = hashlib.sha256(archive_bytes).hexdigest()
    files_data: dict[str, bytes] = {}
    files_sha256: dict[str, str] = {}
    seen_lower: set[str] = set()
    total_extracted = 0

    try:
        zf = zipfile.ZipFile(io.BytesIO(archive_bytes), "r")
    except zipfile.BadZipFile as exc:
        raise ValidationError("Uploaded file is not a valid .dpplugin ZIP archive", code="INVALID_PLUGIN_PACKAGE") from exc

    with zf:
        for info in zf.infolist():
            mode = info.external_attr >> 16
            if stat.S_ISLNK(mode):
                raise SecurityBoundaryError(
                    f"Archive contains forbidden symbolic link '{info.filename}'",
                    code="PLUGIN_SYMLINK_FORBIDDEN",
                )
            if info.is_dir():
                # Still validate directory path against Zip Slip
                if info.filename.rstrip("/\\"):
                    normalize_package_rel_path(info.filename.rstrip("/\\"))
                continue

            norm = normalize_package_rel_path(info.filename)
            low_key = norm.lower()
            if low_key in seen_lower:
                raise ValidationError(
                    f"Duplicate or case-colliding archive entry '{norm}'",
                    code="INVALID_PLUGIN_PACKAGE",
                )
            seen_lower.add(low_key)

            if len(files_data) >= MAX_ARCHIVE_FILES:
                raise ValidationError(
                    f"Plugin archive exceeds maximum file count ({MAX_ARCHIVE_FILES})",
                    code="PLUGIN_PACKAGE_TOO_LARGE",
                )

            # Stream-read entry to enforce exact 20 MiB decompressed cap against Zip Bombs
            buf = bytearray()
            with zf.open(info, "r") as member:
                while True:
                    chunk = member.read(65536)
                    if not chunk:
                        break
                    total_extracted += len(chunk)
                    if total_extracted > MAX_ARCHIVE_EXTRACTED_BYTES:
                        raise ValidationError(
                            f"Plugin archive exceeds maximum extracted size ({MAX_ARCHIVE_EXTRACTED_BYTES} bytes)",
                            code="PLUGIN_PACKAGE_TOO_LARGE",
                        )
                    buf.extend(chunk)
            raw = bytes(buf)
            files_data[norm] = raw
            files_sha256[norm] = hashlib.sha256(raw).hexdigest()

    if "manifest.json" not in files_data:
        raise ValidationError("Plugin archive is missing required manifest.json", code="INVALID_PLUGIN_PACKAGE")
    if "checksums.json" not in files_data:
        raise ValidationError(
            "Plugin archive is missing required checksums.json integrity manifest",
            code="PLUGIN_CHECKSUMS_MISSING",
        )

    # Parse and strictly enforce checksums.json exact key-set equality (excluding checksums.json itself)
    try:
        raw_checksums = json.loads(files_data["checksums.json"].decode("utf-8"))
    except Exception as exc:
        raise ValidationError("checksums.json is not valid UTF-8 JSON", code="PLUGIN_CHECKSUMS_INVALID") from exc
    if not isinstance(raw_checksums, dict):
        raise ValidationError("checksums.json must be a JSON object mapping rel_path -> sha256", code="PLUGIN_CHECKSUMS_INVALID")

    normalized_checksums: dict[str, str] = {}
    for k, v in raw_checksums.items():
        if not isinstance(k, str) or not isinstance(v, str):
            raise ValidationError("checksums.json keys and values must be strings", code="PLUGIN_CHECKSUMS_INVALID")
        nk = normalize_package_rel_path(k)
        if nk == "checksums.json":
            raise ValidationError("checksums.json must not list itself", code="PLUGIN_CHECKSUMS_INVALID")
        if nk in normalized_checksums:
            raise ValidationError(f"Duplicate normalized key '{nk}' in checksums.json", code="PLUGIN_CHECKSUMS_INVALID")
        hv = v.strip().lower()
        if not _SHA256_RE.match(hv):
            raise ValidationError(f"Invalid SHA-256 hex digest for '{nk}' in checksums.json", code="PLUGIN_CHECKSUMS_INVALID")
        normalized_checksums[nk] = hv

    expected_files = {p for p in files_sha256 if p != "checksums.json"}
    recorded_files = set(normalized_checksums.keys())
    if expected_files != recorded_files:
        missing = sorted(expected_files - recorded_files)
        extra = sorted(recorded_files - expected_files)
        raise ValidationError(
            "checksums.json file list does not match archive contents",
            code="PLUGIN_CHECKSUMS_MISMATCH",
            details={"unrecorded_files": missing, "missing_files": extra},
        )
    for rel_path, expected_hash in normalized_checksums.items():
        if files_sha256[rel_path] != expected_hash:
            raise ValidationError(
                f"SHA-256 checksum mismatch for '{rel_path}'",
                code="PLUGIN_CHECKSUMS_MISMATCH",
                details={"file": rel_path},
            )

    # Validate manifest.json via Pydantic
    try:
        raw_manifest = json.loads(files_data["manifest.json"].decode("utf-8"))
        manifest = PluginManifest.model_validate(raw_manifest)
    except Exception as exc:
        raise ValidationError(f"Invalid plugin manifest.json: {exc}", code="INVALID_PLUGIN_MANIFEST") from exc

    # Anti builtin-ID hijacking
    if not allow_builtin_namespace and (
        manifest.plugin_id.startswith(BUILTIN_ID_PREFIX)
        or (builtin_ids and manifest.plugin_id in builtin_ids)
    ):
        raise SecurityBoundaryError(
            f"Plugin ID '{manifest.plugin_id}' conflicts with reserved built-in namespace",
            code="BUILTIN_PLUGIN_CONFLICT",
        )

    executable_files: list[dict[str, Any]] = []
    if manifest.runtime == "declarative":
        for rel_path in sorted(expected_files):
            ext = Path(rel_path).suffix.lower()
            if ext in FORBIDDEN_DECLARATIVE_EXTS:
                raise SecurityBoundaryError(
                    f"Declarative plugin must not contain executable or script file '{rel_path}'",
                    code="DECLARATIVE_EXECUTABLE_FORBIDDEN",
                )
    elif manifest.runtime == "python_inproc":
        entry_rel = _validate_entrypoint_rel_path(manifest.entrypoint or "")
        pkg_init = entry_rel[:-3] + "/__init__.py"
        if entry_rel not in expected_files and pkg_init not in expected_files:
            raise ValidationError(
                f"python_inproc entrypoint '{manifest.entrypoint}' not found inside archive",
                code="PLUGIN_ENTRYPOINT_MISSING",
            )
        for rel_path in sorted(expected_files):
            if Path(rel_path).suffix.lower() == ".py":
                executable_files.append(
                    {
                        "rel_path": rel_path,
                        "sha256": files_sha256[rel_path],
                        "size_bytes": len(files_data[rel_path]),
                    }
                )

    # Validate appearance_spec tokens & theme_file containment if declared
    appearance_tokens: dict[str, str] = {}
    if manifest.appearance_spec is not None:
        if manifest.appearance_spec.tokens:
            appearance_tokens.update(validate_css_tokens(manifest.appearance_spec.tokens))
        if manifest.appearance_spec.theme_file:
            theme_rel = normalize_package_rel_path(manifest.appearance_spec.theme_file)
            if theme_rel not in expected_files:
                raise ValidationError(
                    f"Declared theme_file '{theme_rel}' not found in archive",
                    code="INVALID_PLUGIN_MANIFEST",
                )
            try:
                theme_raw = json.loads(files_data[theme_rel].decode("utf-8"))
            except Exception as exc:
                raise ValidationError("theme_file is not valid UTF-8 JSON", code="INVALID_APPEARANCE_TOKENS") from exc
            tokens_obj = theme_raw.get("tokens", theme_raw) if isinstance(theme_raw, dict) else None
            if not isinstance(tokens_obj, dict):
                raise ValidationError("theme_file must contain a token object", code="INVALID_APPEARANCE_TOKENS")
            appearance_tokens.update(validate_css_tokens(tokens_obj))

    content_sha256 = _compute_canonical_content_digest(files_sha256)
    file_entries = [
        {"rel_path": p, "size_bytes": len(files_data[p]), "sha256": files_sha256[p]}
        for p in sorted(expected_files)
    ]

    return {
        "plugin_id": manifest.plugin_id,
        "name": manifest.name,
        "version": manifest.version,
        "min_deerport_version": manifest.min_deerport_version,
        "description": manifest.description,
        "categories": list(manifest.categories),
        "runtime": manifest.runtime,
        "permissions": list(manifest.permissions),
        "package_sha256": package_sha256,
        "content_sha256": content_sha256,
        "compressed_bytes": len(archive_bytes),
        "extracted_bytes": total_extracted,
        "file_count": len(expected_files),
        "files": file_entries,
        "executable_files": executable_files,
        "contains_executable_code": manifest.runtime == "python_inproc" or bool(executable_files),
        "host_privilege_warning": (
            "This plugin runs inside the DeerPort host Python process with full host privileges. "
            "Only install and enable packages from sources you explicitly trust."
            if manifest.runtime == "python_inproc"
            else None
        ),
        "appearance_tokens": appearance_tokens,
        "manifest": manifest.model_dump(),
        "_files_data": files_data,
    }


def stage_dpplugin_bytes(
    staging_dir: Path,
    archive_bytes: bytes,
    *,
    builtin_ids: set[str] | None = None,
) -> dict[str, Any]:
    """Validate and persist an immutable host-managed staged copy of a .dpplugin archive."""
    info = inspect_dpplugin_bytes(archive_bytes, builtin_ids=builtin_ids)
    staging_dir.mkdir(parents=True, exist_ok=True)
    staging_id = uuid.uuid4().hex
    pkg_path = staging_dir / f"{staging_id}.dpplugin"
    meta_path = staging_dir / f"{staging_id}.meta.json"
    pkg_path.write_bytes(archive_bytes)
    public_info = {k: v for k, v in info.items() if k != "_files_data"}
    public_info["staging_id"] = staging_id
    meta_path.write_text(json.dumps(public_info, ensure_ascii=False, indent=2), encoding="utf-8")
    return public_info


def read_staged_dpplugin_bytes(
    staging_dir: Path, staging_id: str, expected_package_sha256: str | None = None
) -> bytes:
    """Read an immutable staged .dpplugin archive and verify its SHA-256."""
    if not _STAGING_ID_RE.match(staging_id):
        raise ValidationError("Invalid staging_id format", code="INVALID_STAGING_ID")
    pkg_path = resolve_safe_package_path(staging_dir, f"{staging_id}.dpplugin")
    if not pkg_path.exists() or not pkg_path.is_file():
        raise NotFoundError(f"Staged plugin package '{staging_id}' not found")
    raw = pkg_path.read_bytes()
    actual_sha = hashlib.sha256(raw).hexdigest()
    if expected_package_sha256 and actual_sha != expected_package_sha256.lower():
        raise SecurityBoundaryError(
            "Staged plugin package SHA-256 does not match approved digest",
            code="STAGING_HASH_MISMATCH",
        )
    return raw


def extract_staged_package_to_dir(
    staging_dir: Path,
    staging_id: str,
    expected_package_sha256: str,
    dest_dir: Path,
    *,
    builtin_ids: set[str] | None = None,
) -> dict[str, Any]:
    """Re-verify an immutable staged archive and safely extract all files to dest_dir."""
    raw = read_staged_dpplugin_bytes(staging_dir, staging_id, expected_package_sha256)
    info = inspect_dpplugin_bytes(raw, builtin_ids=builtin_ids)
    dest_dir.mkdir(parents=True, exist_ok=True)
    for rel_path, content in info["_files_data"].items():
        target = resolve_safe_package_path(dest_dir, rel_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    return {k: v for k, v in info.items() if k != "_files_data"}


def export_directory_to_dpplugin(
    source_dir: Path, *, allow_builtin_namespace: bool = False
) -> tuple[bytes, dict[str, Any]]:
    """Package a plugin directory into a standard .dpplugin with freshly generated checksums.json."""
    root_real = source_dir.resolve()
    if not root_real.exists() or not root_real.is_dir():
        raise NotFoundError("Source plugin directory does not exist")
    if is_symlink_or_reparse_point(source_dir):
        raise SecurityBoundaryError("Source directory must not be a symlink or junction", code="PLUGIN_PATH_ESCAPE")

    files_data: dict[str, bytes] = {}
    checksums: dict[str, str] = {}
    total_size = 0

    stack: list[Path] = [root_real]
    while stack:
        current = stack.pop()
        for entry in sorted(current.iterdir()):
            if is_symlink_or_reparse_point(entry):
                raise SecurityBoundaryError(
                    f"Symlink or junction refused during plugin export: '{entry.name}'",
                    code="PLUGIN_PATH_ESCAPE",
                )
            resolved = entry.resolve()
            if not resolved.is_relative_to(root_real):
                raise SecurityBoundaryError("Source entry escapes plugin directory", code="PLUGIN_PATH_ESCAPE")
            if entry.is_dir():
                if entry.name in IGNORED_DIR_NAMES:
                    continue
                stack.append(entry)
            elif entry.is_file():
                if entry.name in IGNORED_FILE_NAMES or entry.suffix.lower() in IGNORED_FILE_SUFFIXES:
                    continue
                if len(files_data) >= MAX_ARCHIVE_FILES - 1:
                    raise ValidationError(
                        f"Source plugin exceeds maximum file count ({MAX_ARCHIVE_FILES})",
                        code="PLUGIN_PACKAGE_TOO_LARGE",
                    )
                rel = normalize_package_rel_path(resolved.relative_to(root_real).as_posix())
                data = entry.read_bytes()
                total_size += len(data)
                if total_size > MAX_ARCHIVE_EXTRACTED_BYTES:
                    raise ValidationError(
                        f"Source plugin exceeds maximum extracted size ({MAX_ARCHIVE_EXTRACTED_BYTES} bytes)",
                        code="PLUGIN_PACKAGE_TOO_LARGE",
                    )
                files_data[rel] = data
                checksums[rel] = hashlib.sha256(data).hexdigest()

    if "manifest.json" not in files_data:
        raise ValidationError("Source plugin directory is missing manifest.json", code="INVALID_PLUGIN_MANIFEST")

    checksums_bytes = json.dumps(dict(sorted(checksums.items())), ensure_ascii=False, indent=2).encode("utf-8")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel in sorted(files_data):
            zf.writestr(rel, files_data[rel])
        zf.writestr("checksums.json", checksums_bytes)

    archive_bytes = buf.getvalue()
    # Self-verify final exported archive with the exact same importer validation pipeline
    inspected = inspect_dpplugin_bytes(
        archive_bytes, allow_builtin_namespace=allow_builtin_namespace
    )
    summary = {k: v for k, v in inspected.items() if k != "_files_data"}
    return archive_bytes, summary


def scaffold_plugin_package_bytes(
    *,
    plugin_id: str,
    name: str,
    category: PluginCategory,
    description: str = "",
    version: str = "0.1.0",
) -> tuple[bytes, dict[str, Any]]:
    """Generate a ready-to-import standard .dpplugin scaffold for the requested plugin category."""
    pid = plugin_id.strip().lower()
    if not _PLUGIN_ID_RE.match(pid):
        raise ValidationError(
            "plugin_id must match ^[a-z0-9][a-z0-9._-]{2,120}$",
            code="INVALID_PLUGIN_ID",
        )
    if pid.startswith(BUILTIN_ID_PREFIX):
        raise SecurityBoundaryError(
            "Scaffold plugin_id must not use reserved deerport.builtin.* namespace",
            code="BUILTIN_PLUGIN_CONFLICT",
        )
    if category not in VALID_CATEGORIES:
        raise ValidationError(
            f"Unsupported plugin category '{category}'",
            details={"allowed": list(VALID_CATEGORIES)},
        )
    clean_name = name.strip() or pid
    clean_desc = description.strip() or f"DeerPort {category} plugin scaffold for {clean_name}"

    files: dict[str, bytes] = {}
    manifest: dict[str, Any] = {
        "plugin_id": pid,
        "name": clean_name,
        "version": version.strip() or "0.1.0",
        "min_deerport_version": "2.0.0",
        "description": clean_desc,
        "categories": [category],
        "permissions": [],
        "capabilities": [],
        "config_schema": {},
    }

    if category == "appearance":
        theme_id = re.sub(r"[^a-z0-9_-]", "-", pid.split(".")[-1])[:48].strip("-") or "custom-theme"
        if len(theme_id) < 2:
            theme_id = f"th-{theme_id}"
        manifest["runtime"] = "declarative"
        manifest["entrypoint"] = None
        manifest["appearance_spec"] = {
            "theme_id": theme_id,
            "display_name": clean_name,
            "theme_file": "theme.json",
            "tokens": {},
        }
        theme_doc = {
            "tokens": {
                "--dp-bg": "#f8fafc",
                "--dp-surface": "#ffffff",
                "--dp-text": "#0f172a",
                "--dp-accent": "#4f46e5",
                "--dp-border": "#e2e8f0",
            }
        }
        files["theme.json"] = json.dumps(theme_doc, ensure_ascii=False, indent=2).encode("utf-8")
    elif category == "launch_provider":
        plat_key = re.sub(r"[^a-z0-9_-]", "", pid.split(".")[-1])[:32] or "custom"
        manifest["runtime"] = "declarative"
        manifest["entrypoint"] = None
        manifest["platform_specs"] = [
            {
                "platform_key": plat_key,
                "display_name": clean_name,
                "allowed_schemes": [f"x-{plat_key}"],
                "launch_uri_template": f"x-{plat_key}://launch/{{id}}",
                "store_url_template": "https://example.org/item/{id}",
                "id_pattern": "^[A-Za-z0-9._-]+$",
                "launch_label": f"通过 {clean_name} 启动",
            }
        ]
    else:
        cap_type = {
            "external_library": "importer",
            "media_adapter": "adapter",
            "metadata_scraper": "scraper",
            "automation_hook": "hook",
        }[category]
        manifest["runtime"] = "python_inproc"
        manifest["entrypoint"] = "plugin:register"
        manifest["permissions"] = (
            ["nodes:read", "proposals:create", "events:subscribe:node.created"]
            if category == "automation_hook"
            else ["nodes:read", "proposals:create"]
        )
        manifest["capabilities"] = [
            {
                "type": cap_type,
                "id": f"{cap_type}_main",
                "title": f"{clean_name} ({cap_type})",
                "description": clean_desc,
            }
        ]
        if category == "automation_hook":
            plugin_py = (
                f'"""Scaffold entrypoint for {clean_name} ({pid})."""\n\n'
                "from __future__ import annotations\n\n"
                "from typing import Any\n\n\n"
                "def register(ctx: Any) -> None:\n"
                '    """Register automation hook with DeerPort PluginContext."""\n'
                "    async def _on_node_created(payload: dict[str, Any]) -> dict[str, Any]:\n"
                '        return {"ok": True, "plugin_id": ctx.plugin_id, "event": "node.created", "payload": payload}\n\n'
                '    ctx.on_event("node.created", _on_node_created, priority=50)\n'
            )
        else:
            reg_method = f"register_{cap_type}"
            plugin_py = (
                f'"""Scaffold entrypoint for {clean_name} ({pid})."""\n\n'
                "from __future__ import annotations\n\n"
                "from typing import Any\n\n\n"
                "def register(ctx: Any) -> None:\n"
                f'    """Register {category} capability with DeerPort PluginContext."""\n'
                "    def _handler(params: dict[str, Any]) -> dict[str, Any]:\n"
                '        return {"ok": True, "plugin_id": ctx.plugin_id, "params": params}\n\n'
                f'    ctx.{reg_method}("{cap_type}_main", _handler)\n'
            )
        files["plugin.py"] = plugin_py.encode("utf-8")

    files["manifest.json"] = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")
    files["README.md"] = (
        f"# {clean_name}\n\n"
        f"- Plugin ID: `{pid}`\n"
        f"- Category: `{category}`\n"
        f"- Runtime: `{manifest['runtime']}`\n"
    ).encode()

    checksums = {p: hashlib.sha256(b).hexdigest() for p, b in sorted(files.items())}
    files["checksums.json"] = json.dumps(checksums, ensure_ascii=False, indent=2).encode("utf-8")

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel in sorted(files):
            zf.writestr(rel, files[rel])
    archive_bytes = buf.getvalue()
    inspected = inspect_dpplugin_bytes(archive_bytes)
    return archive_bytes, {k: v for k, v in inspected.items() if k != "_files_data"}
