"""Optional AES-GCM file and folder encryption (requires ``cryptography``)."""

from __future__ import annotations

import os
import secrets
import struct
import tempfile
import zipfile
from pathlib import Path
from typing import Optional, Union

from .exceptions import CryptoUnavailableError, MVDError

PathLike = Union[str, os.PathLike[str]]

MAGIC = b"MVDENC1\x00"
SALT_SIZE = 16
NONCE_PREFIX_SIZE = 8
NONCE_SIZE = 12
KEY_SIZE = 32
DEFAULT_ITERATIONS = 600_000
DEFAULT_CHUNK_SIZE = 1024 * 1024
ENCRYPTED_SUFFIX = ".mvd"
ENV_PASSWORD = "MVD_ENCRYPTION_PASSWORD"
_FORMAT_VERSION = 1


def crypto_available() -> bool:
    """Return True when the ``cryptography`` package can be imported."""
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM  # noqa: F401

        return True
    except Exception:
        return False


def require_crypto() -> None:
    """Raise a clear error when AES-GCM support is not installed."""
    if not crypto_available():
        raise CryptoUnavailableError(
            "Encryption needs the 'cryptography' package. Install it with: "
            "pip install 'mediavault[crypto]'"
        )


def get_password(password: Optional[str] = None, env_var: str = ENV_PASSWORD) -> str:
    """Return *password* or read it from the environment. Never stores it."""
    value = password if password else os.environ.get(env_var)
    if not value:
        raise MVDError(
            f"No encryption password. Pass --password-env {env_var} with the variable set, "
            f"or set {env_var}."
        )
    return str(value)


def _derive_key(password: str, salt: bytes, iterations: int) -> bytes:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=KEY_SIZE,
        salt=salt,
        iterations=int(iterations),
    )
    return kdf.derive(str(password).encode("utf-8"))


def _aes():
    require_crypto()
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    return AESGCM


def _nonce(prefix: bytes, counter: int) -> bytes:
    return prefix + struct.pack(">I", counter & 0xFFFFFFFF)


def _aad(counter: int, final: bool) -> bytes:
    return b"MVDENC1" + struct.pack(">IB", counter, 1 if final else 0)


def is_encrypted_file(path: PathLike) -> bool:
    """Return True when *path* starts with the MediaVault encryption header."""
    try:
        with Path(path).expanduser().open("rb") as handle:
            return handle.read(len(MAGIC)) == MAGIC
    except OSError:
        return False


def encrypt_file(
    src: PathLike,
    password: str,
    dst: Optional[PathLike] = None,
    *,
    iterations: int = DEFAULT_ITERATIONS,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
) -> Path:
    """Encrypt *src* with AES-GCM and a key derived from *password*."""
    AESGCM = _aes()
    if not password:
        raise MVDError("Encryption password must not be empty.")
    source = Path(src).expanduser()
    if not source.is_file():
        raise MVDError(f"File not found: {source}")
    target = Path(dst).expanduser() if dst else source.with_name(source.name + ENCRYPTED_SUFFIX)
    target.parent.mkdir(parents=True, exist_ok=True)

    salt = secrets.token_bytes(SALT_SIZE)
    nonce_prefix = secrets.token_bytes(NONCE_PREFIX_SIZE)
    key = _derive_key(password, salt, iterations)
    aead = AESGCM(key)
    tmp_target = target.with_name(target.name + ".tmp")

    total = source.stat().st_size
    chunks = max(1, (total + int(chunk_size) - 1) // int(chunk_size))
    try:
        with source.open("rb") as reader, tmp_target.open("wb") as writer:
            writer.write(MAGIC)
            writer.write(struct.pack(">BII", _FORMAT_VERSION, int(iterations), int(chunk_size)))
            writer.write(salt)
            writer.write(nonce_prefix)
            counter = 0
            while True:
                block = reader.read(int(chunk_size))
                final = len(block) == 0 or reader.tell() >= total
                data = block
                if final and not data and counter > 0:
                    break
                ciphertext = aead.encrypt(
                    _nonce(nonce_prefix, counter),
                    data if data else b"",
                    _aad(counter, final),
                )
                writer.write(struct.pack(">I", len(ciphertext)))
                writer.write(ciphertext)
                counter += 1
                if final:
                    break
                if counter > chunks + 2:  # pragma: no cover - guard against bad sizes
                    raise MVDError("Encryption loop did not finish.")
        tmp_target.replace(target)
    except Exception:
        try:
            tmp_target.unlink()
        except OSError:
            pass
        raise
    return target


def decrypt_file(
    src: PathLike,
    password: str,
    dst: Optional[PathLike] = None,
) -> Path:
    """Decrypt a file made by :func:`encrypt_file`. Raises MVDError on bad data."""
    AESGCM = _aes()
    if not password:
        raise MVDError("Decryption password must not be empty.")
    source = Path(src).expanduser()
    if not source.is_file():
        raise MVDError(f"File not found: {source}")
    raw = source.open("rb")
    with raw as reader:
        magic = reader.read(len(MAGIC))
        if magic != MAGIC:
            raise MVDError(f"Not a MediaVault encrypted file: {source}")
        header = reader.read(struct.calcsize(">BII"))
        version, iterations, chunk_size = struct.unpack(">BII", header)
        if version != _FORMAT_VERSION:
            raise MVDError(f"Unsupported encrypted file version: {version}")
        salt = reader.read(SALT_SIZE)
        nonce_prefix = reader.read(NONCE_PREFIX_SIZE)
        key = _derive_key(password, salt, iterations)
        aead = AESGCM(key)

        if dst is None:
            name = source.name
            if name.endswith(ENCRYPTED_SUFFIX):
                name = name[: -len(ENCRYPTED_SUFFIX)]
            target = source.with_name(name)
        else:
            target = Path(dst).expanduser()
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp_target = target.with_name(target.name + ".tmp")
        counter = 0
        finished = False
        try:
            with tmp_target.open("wb") as writer:
                while True:
                    length_raw = reader.read(4)
                    if not length_raw:
                        break
                    if len(length_raw) != 4:
                        raise MVDError("Encrypted file is cut short.")
                    (length,) = struct.unpack(">I", length_raw)
                    ciphertext = reader.read(length)
                    if len(ciphertext) != length:
                        raise MVDError("Encrypted file is cut short.")
                    try:
                        plain = aead.decrypt(
                            _nonce(nonce_prefix, counter),
                            ciphertext,
                            _aad(counter, False),
                        )
                        final = False
                    except Exception:
                        try:
                            plain = aead.decrypt(
                                _nonce(nonce_prefix, counter),
                                ciphertext,
                                _aad(counter, True),
                            )
                            final = True
                        except Exception as exc:
                            raise MVDError(
                                "Wrong password, or the encrypted file was changed."
                            ) from exc
                    writer.write(plain)
                    counter += 1
                    if final:
                        finished = True
                        break
            if not finished:
                raise MVDError("Encrypted file is incomplete or was changed.")
            tmp_target.replace(target)
        except Exception:
            try:
                tmp_target.unlink()
            except OSError:
                pass
            raise
    return target


def encrypt_archive(
    src_dir: PathLike,
    password: str,
    dst: Optional[PathLike] = None,
    *,
    iterations: int = DEFAULT_ITERATIONS,
) -> Path:
    """Zip a folder and encrypt the archive. The archive name gets ``.zip.mvd``."""
    folder = Path(src_dir).expanduser()
    if not folder.is_dir():
        raise MVDError(f"Folder not found: {folder}")
    target = Path(dst).expanduser() if dst else folder.with_name(folder.name + ".zip.mvd")
    handle, temp_name = tempfile.mkstemp(prefix="mvd-archive-", suffix=".zip")
    os.close(handle)
    temp_zip = Path(temp_name)
    try:
        with zipfile.ZipFile(temp_zip, "w", zipfile.ZIP_DEFLATED) as archive:
            for path in sorted(folder.rglob("*")):
                if path.is_file():
                    archive.write(path, path.relative_to(folder))
        return encrypt_file(temp_zip, password, target, iterations=iterations)
    finally:
        try:
            temp_zip.unlink()
        except OSError:
            pass


def decrypt_archive(
    src: PathLike,
    password: str,
    dest_dir: Optional[PathLike] = None,
) -> Path:
    """Decrypt an encrypted zip and extract it into *dest_dir*."""
    source = Path(src).expanduser()
    handle, temp_name = tempfile.mkstemp(prefix="mvd-archive-", suffix=".zip")
    os.close(handle)
    temp_zip = Path(temp_name)
    try:
        decrypt_file(source, password, temp_zip)
        if dest_dir is None:
            name = source.name
            for suffix in (".mvd", ".zip"):
                if name.endswith(suffix):
                    name = name[: -len(suffix)]
            target_dir = source.with_name(name or source.stem + "_files")
        else:
            target_dir = Path(dest_dir).expanduser()
        target_dir.mkdir(parents=True, exist_ok=True)
        root = target_dir.resolve()
        with zipfile.ZipFile(temp_zip) as archive:
            for member in archive.infolist():
                out = (target_dir / member.filename).resolve()
                if root != out and root not in out.parents:
                    raise MVDError("Archive contains an unsafe path.")
            archive.extractall(target_dir)
        return target_dir
    finally:
        try:
            temp_zip.unlink()
        except OSError:
            pass


__all__ = [
    "ENCRYPTED_SUFFIX",
    "ENV_PASSWORD",
    "MAGIC",
    "crypto_available",
    "decrypt_archive",
    "decrypt_file",
    "encrypt_archive",
    "encrypt_file",
    "get_password",
    "is_encrypted_file",
    "require_crypto",
]
