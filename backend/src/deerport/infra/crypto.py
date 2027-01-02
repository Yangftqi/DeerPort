"""Local symmetric encryption helper for BYOK LLM provider API keys with atomic key publication."""

from __future__ import annotations

import base64
import binascii
import os
import uuid
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken


def _load_validated_key(key_file: Path) -> bytes:
    stored = key_file.read_bytes().strip()
    if not stored:
        raise ValueError(f"Stored LLM key file is empty/corrupt: {key_file.name}")
    # Strict canonical URL-safe Base64 validation (exact 32 decoded bytes, no trailing/ignored junk)
    try:
        raw = base64.urlsafe_b64decode(stored)
    except (ValueError, binascii.Error) as exc:
        raise ValueError(f"Stored LLM key file has invalid base64: {key_file.name}") from exc
    if len(raw) != 32 or base64.urlsafe_b64encode(raw) != stored:
        raise ValueError(f"Stored LLM key file is corrupt or non-canonical: {key_file.name}")
    Fernet(stored)
    return stored


def _get_or_create_key(data_dir: Path) -> bytes:
    resolved_dir = data_dir.resolve()
    resolved_dir.mkdir(parents=True, exist_ok=True)
    key_file = resolved_dir / ".llm_key"
    if key_file.exists():
        return _load_validated_key(key_file)

    generated = Fernet.generate_key()
    tmp_file = resolved_dir / f".llm_key.{uuid.uuid4().hex}.tmp"
    try:
        fd = os.open(str(tmp_file), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(generated)
            fh.flush()
            os.fsync(fh.fileno())
        try:
            # Atomic non-overwriting publish via hard link (works on both Windows NTFS & POSIX)
            os.link(str(tmp_file), str(key_file))
            return generated
        except FileExistsError:
            return _load_validated_key(key_file)
    finally:
        tmp_file.unlink(missing_ok=True)


def encrypt_secret(data_dir: Path, plaintext: str) -> str:
    fernet = Fernet(_get_or_create_key(data_dir))
    return fernet.encrypt(plaintext.encode("utf-8")).decode("ascii")


def decrypt_secret(data_dir: Path, ciphertext: str) -> str:
    fernet = Fernet(_get_or_create_key(data_dir))
    try:
        return fernet.decrypt(ciphertext.encode("ascii")).decode("utf-8")
    except InvalidToken as exc:
        raise ValueError("Unable to decrypt stored provider API key") from exc


def secret_last4(plaintext: str) -> str:
    trimmed = plaintext.strip()
    if len(trimmed) <= 4:
        return "*" * len(trimmed)
    return trimmed[-4:]
