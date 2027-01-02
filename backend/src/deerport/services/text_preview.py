"""Safe read-only local text preview with encoding detection, truncation safety, and output redaction."""

from __future__ import annotations

import codecs
import fnmatch
import re
from pathlib import Path
from typing import Any

from deerport.domain.errors import ForbiddenError, NotFoundError, ValidationError
from deerport.infra.filesystem import resolve_safe_path_under_root

MAX_PREVIEW_BYTES = 16384

ALLOWED_TEXT_EXTENSIONS = frozenset(
    {
        ".txt",
        ".url",
        ".nfo",
        ".md",
        ".json",
        ".ini",
        ".cfg",
        ".toml",
        ".yaml",
        ".yml",
        ".xml",
    }
)

ALLOWED_EXTENSIONLESS_NAMES = frozenset({"readme", "license", "changelog"})

SENSITIVE_NAME_PATTERNS = (
    ".env",
    ".env.*",
    "*.key",
    "*.pem",
    "*.p12",
    "*.pfx",
    "id_rsa*",
    "id_ed25519*",
    "credentials.json",
    "*secret*",
    "*token*",
    "password*",
    "passwd*",
)

ALLOWED_EXPLICIT_ENCODINGS = frozenset(
    {
        "utf-8",
        "utf-8-sig",
        "utf-16",
        "utf-16-le",
        "utf-16-be",
        "cp932",
        "shift_jis",
        "gb18030",
        "gbk",
        "latin-1",
    }
)

_WINDOWS_PATH_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?:[A-Za-z]:[\\/][^\r\n\"'<>|*?\x00-\x1f]{1,260}|\\\\[A-Za-z0-9._-]+\\[A-Za-z0-9.$_-]+[^\r\n\"'<>|*?\x00-\x1f]{0,200})"
)
_POSIX_SENSITIVE_PATH_RE = re.compile(
    r"(?<![A-Za-z0-9_:])/(?:Users|home|etc|var|opt|root|mnt|Volumes|srv)/[^\s\"'<>|*?]{1,260}"
)
_SECRET_ASSIGN_RE = re.compile(
    r"(?im)((?:[\"'])?\b(?:password|passwd|pwd|secret|client_secret|api[_-]?key|access[_-]?token|refresh[_-]?token|auth[_-]?token|private[_-]?key|bearer[_-]?token|session[_-]?secret)\b(?:[\"'])?\s*[:=]\s*)(?:\"[^\r\n\"]*\"?|'[^\r\n']*'?|[^\s#;,}\r\n]+)"
)
_BEARER_HEADER_RE = re.compile(
    r"(?i)((?:[\"'])?Authorization(?:[\"'])?\s*[:=]\s*(?:[\"'])?Bearer\s+)([^\s\r\n\"']+)"
)
_STANDALONE_BEARER_RE = re.compile(r"(?i)(\bBearer\s+)([A-Za-z0-9._~+/=-]{8,})")


def _is_sensitive_name(name: str) -> bool:
    lower = name.strip().lower()
    if not lower:
        return False
    return any(fnmatch.fnmatch(lower, pat) for pat in SENSITIVE_NAME_PATTERNS)


def _check_path_sensitivity(rel_path: str, resolved_path: Path, root_real: Path) -> None:
    """Enforce sensitive-file blacklist on BOTH requested path and resolved real target."""
    req_parts = [p for p in rel_path.replace("\\", "/").split("/") if p and p != "."]
    for part in req_parts:
        if _is_sensitive_name(part):
            raise ForbiddenError(
                "Requested file matches sensitive credential blacklist",
                code="SENSITIVE_FILE_BLOCKED",
            )
    try:
        real_rel_parts = resolved_path.relative_to(root_real).parts
    except ValueError:
        real_rel_parts = (resolved_path.name,)
    for part in real_rel_parts:
        if _is_sensitive_name(part):
            raise ForbiddenError(
                "Resolved target matches sensitive credential blacklist",
                code="SENSITIVE_FILE_BLOCKED",
            )


def _check_allowed_extension(name: str) -> None:
    lower = name.lower()
    ext = Path(lower).suffix
    if ext:
        if ext not in ALLOWED_TEXT_EXTENSIONS:
            raise ValidationError(
                f"File extension '{ext}' is not in the text preview allowlist",
                code="UNSUPPORTED_TEXT_EXTENSION",
            )
    elif lower not in ALLOWED_EXTENSIONLESS_NAMES:
        raise ValidationError(
            "Extensionless file is not in the allowed documentation filenames list",
            code="UNSUPPORTED_TEXT_EXTENSION",
        )


def _validate_max_bytes(max_bytes: Any) -> int:
    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int):
        raise ValidationError("max_bytes must be an integer between 1 and 16384", code="INVALID_MAX_BYTES")
    if max_bytes < 1 or max_bytes > MAX_PREVIEW_BYTES:
        raise ValidationError(
            f"max_bytes must be between 1 and {MAX_PREVIEW_BYTES}",
            code="INVALID_MAX_BYTES",
        )
    return max_bytes


def _is_binary_bytes(chunk: bytes) -> bool:
    if not chunk:
        return False
    # Allow UTF-16 BOM files which legitimately contain NUL bytes
    if chunk.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return False
    if b"\x00" in chunk:
        return True
    control_count = sum(1 for b in chunk if b < 32 and b not in (9, 10, 13))
    return (control_count / len(chunk)) > 0.10


def _try_decode_truncation_safe(data: bytes, encoding: str, *, truncated: bool) -> str | None:
    """Decode bytes strictly using an incremental decoder so truncated tail sequences don't drop valid chars."""
    try:
        decoder = codecs.getincrementaldecoder(encoding)(errors="strict")
        if truncated:
            return decoder.decode(data, final=False)
        return decoder.decode(data, final=True)
    except (UnicodeError, LookupError):
        return None


def _score_cjk_plausibility(text: str, encoding: str) -> float:
    """Lightweight plausibility score to disambiguate cp932 (Japanese) vs gb18030 (Chinese)."""
    if not text:
        return 0.0
    kana = sum(1 for ch in text if "\u3040" <= ch <= "\u30ff")
    cjk_common = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    halfwidth_katakana = sum(1 for ch in text if "\uff61" <= ch <= "\uff9f")
    bad_ctrl = sum(1 for ch in text if ord(ch) < 32 and ch not in ("\t", "\n", "\r"))
    score = float(cjk_common) * 1.0 - float(bad_ctrl) * 20.0 - float(halfwidth_katakana) * 1.5
    if encoding == "cp932":
        score += float(kana) * 4.0
    elif encoding == "gb18030":
        # Genuine Chinese text rarely produces stray kana when decoded as gb18030
        score -= float(kana) * 1.0
    return score


def _decode_bytes(
    chunk: bytes, *, truncated: bool, explicit_encoding: str | None = None
) -> tuple[str, str, bool]:
    """Return (decoded_text, detected_encoding, encoding_uncertain)."""
    if explicit_encoding is not None:
        enc = explicit_encoding.strip().lower()
        if enc not in ALLOWED_EXPLICIT_ENCODINGS:
            raise ValidationError(
                f"Unsupported encoding '{explicit_encoding}'",
                code="UNSUPPORTED_ENCODING",
                details={"allowed": sorted(ALLOWED_EXPLICIT_ENCODINGS)},
            )
        if enc == "utf-16" and not chunk.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
            raise ValidationError(
                "UTF-16 stream does not start with a BOM; specify 'utf-16-le' or 'utf-16-be'",
                code="ENCODING_BOM_REQUIRED",
            )
        decoded = _try_decode_truncation_safe(chunk, enc, truncated=truncated)
        if decoded is None:
            try:
                decoded = chunk.decode(enc, errors="replace")
            except UnicodeError as exc:
                raise ValidationError(
                    f"Failed to decode text using encoding '{enc}'",
                    code="DECODE_FAILED",
                ) from exc
        return decoded, enc, False

    # 1. BOM-first detection (using strict incremental decoding for truncation/surrogate-pair safety)
    if chunk.startswith(codecs.BOM_UTF8):
        text = _try_decode_truncation_safe(chunk, "utf-8-sig", truncated=truncated)
        if text is not None:
            return text, "utf-8-sig", False
    if chunk.startswith(codecs.BOM_UTF16_LE):
        body = chunk[2:]
        text = _try_decode_truncation_safe(body, "utf-16-le", truncated=truncated)
        if text is not None:
            return text, "utf-16-le", False
        return body.decode("utf-16-le", errors="replace"), "utf-16-le", True
    if chunk.startswith(codecs.BOM_UTF16_BE):
        body = chunk[2:]
        text = _try_decode_truncation_safe(body, "utf-16-be", truncated=truncated)
        if text is not None:
            return text, "utf-16-be", False
        return body.decode("utf-16-be", errors="replace"), "utf-16-be", True

    # 2. Strict UTF-8
    utf8_text = _try_decode_truncation_safe(chunk, "utf-8", truncated=truncated)
    if utf8_text is not None:
        return utf8_text, "utf-8", False

    # 3. CJK disambiguation: cp932 (Shift-JIS) vs gb18030
    cp932_text = _try_decode_truncation_safe(chunk, "cp932", truncated=truncated)
    gb_text = _try_decode_truncation_safe(chunk, "gb18030", truncated=truncated)
    if cp932_text is not None and gb_text is not None:
        s_jp = _score_cjk_plausibility(cp932_text, "cp932")
        s_zh = _score_cjk_plausibility(gb_text, "gb18030")
        uncertain = abs(s_jp - s_zh) < 4.0
        if s_jp > s_zh:
            return cp932_text, "cp932", uncertain
        return gb_text, "gb18030", uncertain
    if cp932_text is not None:
        return cp932_text, "cp932", False
    if gb_text is not None:
        return gb_text, "gb18030", False

    # 4. Fallback
    return chunk.decode("utf-8", errors="replace"), "utf-8", True


def _sanitize_text_output(text: str, host_paths_to_redact: list[Path]) -> tuple[str, bool]:
    """Redact host absolute paths and common credential assignments from preview text."""
    redacted = False
    out = text

    # 1. Exact configured LibraryRoot / Vault / data_dir paths (both backslash and posix forms)
    variants: list[str] = []
    for p in host_paths_to_redact:
        try:
            resolved_p = p.resolve()
            candidates = (str(resolved_p), resolved_p.as_posix())
        except OSError:
            candidates = (str(p), p.as_posix())
        for v in candidates:
            if v and len(v) >= 4 and v not in variants:
                variants.append(v)
    variants.sort(key=len, reverse=True)
    for v in variants:
        pattern = re.compile(re.escape(v), re.IGNORECASE)
        new_out = pattern.sub("[REDACTED_HOST_PATH]", out)
        if new_out != out:
            redacted = True
            out = new_out

    # 2. Generic Windows / POSIX sensitive absolute paths
    for rx in (_WINDOWS_PATH_RE, _POSIX_SENSITIVE_PATH_RE):
        new_out = rx.sub("[REDACTED_HOST_PATH]", out)
        if new_out != out:
            redacted = True
            out = new_out

    # 3. Common credential key-value assignments (INI/YAML/JSON) & Bearer tokens
    for rx in (_SECRET_ASSIGN_RE, _BEARER_HEADER_RE, _STANDALONE_BEARER_RE):
        new_out = rx.sub(r"\1[REDACTED_SECRET]", out)
        if new_out != out:
            redacted = True
            out = new_out

    return out, redacted


def read_safe_text_preview(
    *,
    root_id: str,
    root_abs_path: Path,
    rel_path: str,
    max_bytes: int = MAX_PREVIEW_BYTES,
    encoding: str | None = None,
    host_paths_to_redact: list[Path] | None = None,
) -> dict[str, Any]:
    """Safely read and sanitize a bounded text preview under a whitelisted LibraryRoot."""
    safe_max = _validate_max_bytes(max_bytes)
    try:
        root_real = root_abs_path.expanduser().resolve()
        abs_file, norm_rel = resolve_safe_path_under_root(root_real, rel_path)
    except (ForbiddenError, NotFoundError, ValidationError):
        raise
    except OSError as exc:
        raise ValidationError(
            "Unable to resolve requested path inside library root", code="FILE_READ_FAILED"
        ) from exc

    if not norm_rel:
        raise ValidationError("rel_path must point to a file, not the root directory")

    # Enforce sensitive-file blacklist on BOTH requested path and resolved real target
    _check_path_sensitivity(rel_path, abs_file, root_real)

    try:
        if not abs_file.exists():
            raise NotFoundError("Requested file does not exist inside library root")
        if not abs_file.is_file():
            raise ValidationError("Requested path is not a regular file", code="NOT_A_FILE")
    except OSError as exc:
        raise ValidationError(
            "Unable to inspect requested file inside library root", code="FILE_READ_FAILED"
        ) from exc

    # Enforce extension allowlist on resolved real file name as well
    _check_allowed_extension(abs_file.name)

    try:
        size_bytes = abs_file.stat().st_size
        with abs_file.open("rb") as fh:
            raw = fh.read(safe_max + 1)
    except OSError as exc:
        raise ValidationError(
            "Unable to read requested file inside library root", code="FILE_READ_FAILED"
        ) from exc

    truncated = len(raw) > safe_max
    chunk = raw[:safe_max]

    if _is_binary_bytes(chunk):
        raise ValidationError(
            "File appears to contain binary data and cannot be previewed as text",
            code="BINARY_FILE_NOT_SUPPORTED",
        )

    decoded, detected_encoding, encoding_uncertain = _decode_bytes(
        chunk, truncated=truncated, explicit_encoding=encoding
    )

    redact_targets = list(host_paths_to_redact or [])
    if root_real not in redact_targets:
        redact_targets.append(root_real)
    sanitized, redacted = _sanitize_text_output(decoded, redact_targets)

    return {
        "root_id": root_id,
        "rel_path": norm_rel,
        "size_bytes": size_bytes,
        "read_bytes": len(chunk),
        "truncated": truncated,
        "detected_encoding": detected_encoding,
        "encoding_uncertain": encoding_uncertain,
        "redacted": redacted,
        "content": sanitized,
    }
