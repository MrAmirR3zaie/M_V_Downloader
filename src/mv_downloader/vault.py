"""Small encrypted vault for cookie files.

The vault uses only the standard library: PBKDF2-HMAC-SHA256 for the key,
HMAC-SHA256 as a stream (counter mode) for encryption and HMAC-SHA256 for
authentication. It protects cookies at rest on your own computer.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from .config import default_config_path
from .exceptions import MVDError

ITERATIONS = 200_000


def default_vault_path() -> Path:
    override = os.environ.get("MVD_VAULT_PATH")
    if override:
        return Path(override).expanduser()
    return default_config_path().parent / "vault.json"


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _unb64(text: str) -> bytes:
    return base64.b64decode(text.encode("ascii"))


def _keys(password: str, salt: bytes) -> tuple:
    material = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, ITERATIONS, dklen=64)
    return material[:32], material[32:]


def _stream_xor(key: bytes, nonce: bytes, data: bytes) -> bytes:
    output = bytearray()
    counter = 0
    while len(output) < len(data):
        block = hmac.new(key, nonce + counter.to_bytes(8, "big"), hashlib.sha256).digest()
        output.extend(block)
        counter += 1
    return bytes(a ^ b for a, b in zip(data, output))


def encrypt_bytes(data: bytes, password: str) -> Dict[str, str]:
    """Encrypt *data* with *password*. Return a JSON-safe record."""
    if not password:
        raise MVDError("Vault password is required.")
    salt = secrets.token_bytes(16)
    nonce = secrets.token_bytes(16)
    enc_key, mac_key = _keys(password, salt)
    ciphertext = _stream_xor(enc_key, nonce, data)
    tag = hmac.new(mac_key, nonce + ciphertext, hashlib.sha256).digest()
    return {
        "salt": _b64(salt),
        "nonce": _b64(nonce),
        "data": _b64(ciphertext),
        "tag": _b64(tag),
    }


def decrypt_bytes(record: Dict[str, str], password: str) -> bytes:
    """Decrypt a record made by :func:`encrypt_bytes`."""
    if not password:
        raise MVDError("Vault password is required.")
    try:
        salt = _unb64(record["salt"])
        nonce = _unb64(record["nonce"])
        ciphertext = _unb64(record["data"])
        tag = _unb64(record["tag"])
    except (KeyError, ValueError) as exc:
        raise MVDError("Vault record is damaged.") from exc
    enc_key, mac_key = _keys(password, salt)
    expected = hmac.new(mac_key, nonce + ciphertext, hashlib.sha256).digest()
    if not hmac.compare_digest(expected, tag):
        raise MVDError("Wrong vault password or damaged data.")
    return _stream_xor(enc_key, nonce, ciphertext)


class CookieVault:
    """Store cookie files encrypted in one JSON file."""

    def __init__(self, path: Optional[Union[str, os.PathLike[str]]] = None, password: Optional[str] = None):
        self.path = Path(path).expanduser() if path else default_vault_path()
        self._password = password
        self._data: Dict[str, Any] = {"version": 1, "items": {}}
        self.load()

    @property
    def password(self) -> str:
        value = self._password or os.environ.get("MVD_VAULT_PASSWORD")
        if not value:
            raise MVDError("Set MVD_VAULT_PASSWORD or pass a password.")
        return value

    def load(self) -> None:
        if self.path.is_file():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise MVDError(f"Cannot read vault file {self.path}: {exc}") from exc
            if not isinstance(data, dict) or not isinstance(data.get("items"), dict):
                raise MVDError("Vault file has a wrong format.")
            self._data = data

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(json.dumps(self._data, indent=2), encoding="utf-8")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        tmp.replace(self.path)

    def names(self) -> List[str]:
        return sorted(self._data.get("items", {}).keys())

    def __contains__(self, name: str) -> bool:
        return name in self._data.get("items", {})

    def save_cookies(self, name: str, content: Union[str, bytes, os.PathLike[str]]) -> None:
        """Encrypt and store a cookie file (or raw text) under *name*."""
        key = str(name).strip()
        if not key:
            raise MVDError("Vault name must not be empty.")
        if isinstance(content, (str, os.PathLike)) and Path(str(content)).is_file():
            data = Path(str(content)).expanduser().read_bytes()
        elif isinstance(content, bytes):
            data = content
        else:
            data = str(content).encode("utf-8")
        self._data.setdefault("items", {})[key] = encrypt_bytes(data, self.password)
        self.save()

    def load_cookies(self, name: str) -> bytes:
        record = self._data.get("items", {}).get(name)
        if record is None:
            raise MVDError(f"No cookies named {name!r} in the vault.")
        return decrypt_bytes(record, self.password)

    def export_cookies(self, name: str, destination: Union[str, os.PathLike[str]]) -> Path:
        data = self.load_cookies(name)
        target = Path(destination).expanduser()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        try:
            os.chmod(target, 0o600)
        except OSError:
            pass
        return target

    def remove(self, name: str) -> bool:
        items = self._data.get("items", {})
        if name not in items:
            return False
        del items[name]
        self.save()
        return True


__all__ = [
    "CookieVault",
    "default_vault_path",
    "encrypt_bytes",
    "decrypt_bytes",
]
