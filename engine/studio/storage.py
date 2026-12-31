"""Encrypted files for recordings and voices, and the keys that protect them."""

import base64
import os
import re
import secrets
from functools import lru_cache
from pathlib import Path

import keyring
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from keyring.errors import KeyringError

from studio.config import get_settings

_KEY = re.compile(r"^[a-z]+/[0-9a-f-]{36}\.[a-z]+$")
_SERVICE = "voice-studio"


def _secret(name: str, configured: str | None) -> str:
    """From the environment, else from the system keychain, where it is created on first use."""
    if configured:
        return configured
    try:
        value = keyring.get_password(_SERVICE, name)
        if value is None:
            value = base64.b64encode(secrets.token_bytes(32)).decode()
            keyring.set_password(_SERVICE, name, value)
        return value
    except KeyringError as exc:
        raise RuntimeError(
            f"This computer has no usable keychain. Set {name.upper()} in engine/.env."
        ) from exc


@lru_cache
def signing_key() -> str:
    return _secret("secret_key", get_settings().secret_key)


class Storage:
    """AES-256-GCM files. The file's name is authenticated together with its content."""

    def __init__(self, root: Path, key_base64: str) -> None:
        key = base64.b64decode(key_base64, validate=True)
        if len(key) != 32:
            raise ValueError("STORAGE_KEY must be 32 bytes, base64 encoded")
        self._root, self._cipher = root.resolve(), AESGCM(key)

    def _path(self, key: str) -> Path:
        if not _KEY.match(key):
            raise ValueError("Invalid storage key")
        return self._root / key

    def put(self, key: str, data: bytes) -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        nonce = os.urandom(12)
        partial = path.with_name(path.name + ".partial")
        with open(os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as file:
            file.write(nonce + self._cipher.encrypt(nonce, data, key.encode()))
        partial.replace(path)

    def get(self, key: str) -> bytes:
        blob = self._path(key).read_bytes()
        return self._cipher.decrypt(blob[:12], blob[12:], key.encode())

    def delete(self, key: str | None) -> None:
        if key:
            self._path(key).unlink(missing_ok=True)


@lru_cache
def get_storage() -> Storage:
    settings = get_settings()
    return Storage(settings.data_dir / "files", _secret("storage_key", settings.storage_key))
