"""Fernet encryption helper for persisted OAuth connector tokens."""

from __future__ import annotations

import os

from cryptography.fernet import Fernet, InvalidToken


def _get_fernet() -> Fernet:
    raw = os.environ.get("CONNECTOR_ENCRYPTION_KEY", "").strip()
    if not raw:
        raise RuntimeError("CONNECTOR_ENCRYPTION_KEY must be configured to persist connector tokens")
    return Fernet(raw.encode("ascii"))


def encrypt_secret(plaintext: str) -> str:
    if not plaintext:
        raise ValueError("plaintext must be non-empty")
    return _get_fernet().encrypt(plaintext.encode("utf-8")).decode("ascii")


def decrypt_secret(ciphertext: str) -> str:
    if not ciphertext:
        raise ValueError("ciphertext must be non-empty")
    try:
        return _get_fernet().decrypt(ciphertext.encode("ascii")).decode("utf-8")
    except InvalidToken as exc:
        raise ValueError("Unable to decrypt connector token") from exc
