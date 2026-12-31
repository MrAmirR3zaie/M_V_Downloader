"""Cloud backup: WebDAV, S3 (optional boto3), Dropbox and Google Drive tokens."""

from __future__ import annotations

import base64
import json
import logging
import mimetypes
import os
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Union
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

from .config import default_config_path
from .exceptions import CloudError, CloudUnavailableError
from .storage import file_hash

logger = logging.getLogger("mediavault")
PathLike = Union[str, os.PathLike[str]]
Transport = Callable[[str, str, Dict[str, str], Optional[bytes], float], tuple[int, Dict[str, str], bytes]]


def urllib_transport(
    method: str,
    url: str,
    headers: Dict[str, str],
    body: Optional[bytes],
    timeout: float,
) -> tuple[int, Dict[str, str], bytes]:
    request = Request(url, data=body, headers=headers, method=method)
    try:
        with urlopen(request, timeout=float(timeout)) as response:
            data = response.read()
            return int(getattr(response, "status", None) or response.getcode() or 200), dict(response.headers), data
    except HTTPError as exc:
        return int(exc.code), dict(exc.headers or {}), exc.read() if hasattr(exc, "read") else b""
    except (URLError, TimeoutError, OSError) as exc:
        raise ConnectionError(str(exc)) from exc


class BackupProvider:
    """Base class for cloud backup providers."""

    name = "base"

    def ensure_dir(self, remote_dir: str) -> None:
        return None

    def upload(self, local_path: Path, remote_path: str) -> Dict[str, Any]:
        raise NotImplementedError

    def stat(self, remote_path: str) -> Optional[Dict[str, Any]]:
        raise NotImplementedError

    def delete(self, remote_path: str) -> bool:
        return False


class WebDAVProvider(BackupProvider):
    """Upload files to a WebDAV share (Nextcloud, ownCloud, Apache, nginx)."""

    name = "webdav"

    def __init__(
        self,
        base_url: str,
        username: str,
        password: str,
        timeout: float = 60.0,
        transport: Optional[Transport] = None,
    ):
        if not str(base_url or "").startswith(("http://", "https://")):
            raise ValueError("WebDAV URL must start with http:// or https://")
        self.base_url = str(base_url).rstrip("/")
        self.username = str(username or "")
        self.password = str(password or "")
        if not self.username:
            raise ValueError("WebDAV username is required")
        if not self.password:
            raise ValueError("WebDAV password is required")
        self.timeout = float(timeout)
        self.transport = transport or urllib_transport

    def _auth(self) -> str:
        token = base64.b64encode(f"{self.username}:{self.password}".encode("utf-8")).decode("ascii")
        return f"Basic {token}"

    def _url(self, remote_path: str) -> str:
        clean = "/".join(part for part in str(remote_path).strip("/").split("/") if part)
        return f"{self.base_url}/{quote(clean)}"

    def _request(
        self,
        method: str,
        remote_path: str,
        body: Optional[bytes] = None,
        headers: Optional[Dict[str, str]] = None,
    ) -> tuple[int, Dict[str, str], bytes]:
        merged = {"Authorization": self._auth(), "User-Agent": "mediavault-backup/1.0"}
        merged.update(headers or {})
        return self.transport(method, self._url(remote_path), merged, body, self.timeout)

    def ensure_dir(self, remote_dir: str) -> None:
        parts = [part for part in str(remote_dir).strip("/").split("/") if part]
        current = ""
        for part in parts:
            current = f"{current}/{part}" if current else part
            status, _headers, _body = self._request("MKCOL", current)
            if status not in (200, 201, 204, 301, 405):
                raise CloudError(f"WebDAV MKCOL {current} failed with HTTP {status}")

    def upload(self, local_path: Path, remote_path: str) -> Dict[str, Any]:
        source = Path(local_path)
        data = source.read_bytes()
        parent = "/".join(str(remote_path).strip("/").split("/")[:-1])
        if parent:
            self.ensure_dir(parent)
        content_type = mimetypes.guess_type(source.name)[0] or "application/octet-stream"
        status, _headers, body = self._request(
            "PUT",
            remote_path,
            data,
            {"Content-Type": content_type, "Content-Length": str(len(data))},
        )
        if status not in (200, 201, 204):
            raise CloudError(f"WebDAV PUT failed with HTTP {status}: {body[:200]!r}")
        return {"remote_path": str(remote_path).strip("/"), "size": len(data), "status": status}

    def stat(self, remote_path: str) -> Optional[Dict[str, Any]]:
        status, headers, _body = self._request("HEAD", remote_path)
        if status == 404:
            return None
        if status >= 400:
            raise CloudError(f"WebDAV HEAD failed with HTTP {status}")
        lowered = {str(key).lower(): value for key, value in headers.items()}
        length = lowered.get("content-length")
        return {"remote_path": str(remote_path).strip("/"), "size": int(length) if length and str(length).isdigit() else None}

    def delete(self, remote_path: str) -> bool:
        status, _headers, _body = self._request("DELETE", remote_path)
        return status in (200, 204, 404)


class S3Provider(BackupProvider):
    """Upload files to an Amazon S3 or S3-compatible bucket (needs boto3)."""

    name = "s3"

    def __init__(
        self,
        bucket: str,
        prefix: str = "",
        *,
        endpoint_url: Optional[str] = None,
        region_name: Optional[str] = None,
        access_key: Optional[str] = None,
        secret_key: Optional[str] = None,
    ):
        try:
            import boto3  # type: ignore
        except Exception as exc:
            raise CloudUnavailableError(
                "S3 backup needs boto3. Install it with: pip install 'mediavault[cloud]'"
            ) from exc
        if not bucket:
            raise ValueError("S3 bucket is required")
        self.bucket = str(bucket)
        self.prefix = str(prefix or "").strip("/")
        self.client = boto3.client(
            "s3",
            endpoint_url=endpoint_url or None,
            region_name=region_name or None,
            aws_access_key_id=access_key or None,
            aws_secret_access_key=secret_key or None,
        )

    def _key(self, remote_path: str) -> str:
        clean = str(remote_path).strip("/")
        return f"{self.prefix}/{clean}" if self.prefix else clean

    def upload(self, local_path: Path, remote_path: str) -> Dict[str, Any]:
        source = Path(local_path)
        key = self._key(remote_path)
        self.client.upload_file(str(source), self.bucket, key)
        return {"remote_path": key, "size": source.stat().st_size}

    def stat(self, remote_path: str) -> Optional[Dict[str, Any]]:
        key = self._key(remote_path)
        try:
            head = self.client.head_object(Bucket=self.bucket, Key=key)
        except Exception as exc:
            response = getattr(exc, "response", {}) or {}
            code = str((response.get("Error") or {}).get("Code") or "")
            if code in ("404", "NoSuchKey", "NotFound"):
                return None
            raise CloudError(f"S3 HEAD failed: {exc}") from exc
        return {"remote_path": key, "size": int(head.get("ContentLength") or 0)}

    def delete(self, remote_path: str) -> bool:
        self.client.delete_object(Bucket=self.bucket, Key=self._key(remote_path))
        return True


class DropboxProvider(BackupProvider):
    """Upload files to Dropbox with a user access token."""

    name = "dropbox"

    def __init__(
        self,
        access_token: str,
        *,
        remote_dir: str = "/mediavault",
        content_url: str = "https://content.dropboxapi.com",
        api_url: str = "https://api.dropboxapi.com",
        timeout: float = 120.0,
        transport: Optional[Transport] = None,
    ):
        if not access_token:
            raise ValueError("Dropbox access token is required")
        self.access_token = str(access_token)
        self.remote_dir = "/" + str(remote_dir or "").strip("/")
        self.content_url = content_url.rstrip("/")
        self.api_url = api_url.rstrip("/")
        self.timeout = float(timeout)
        self.transport = transport or urllib_transport

    def _full(self, remote_path: str) -> str:
        clean = str(remote_path).strip("/")
        return f"{self.remote_dir}/{clean}" if clean else self.remote_dir

    def _headers(self, extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
        merged = {"Authorization": f"Bearer {self.access_token}"}
        merged.update(extra or {})
        return merged

    def upload(self, local_path: Path, remote_path: str) -> Dict[str, Any]:
        source = Path(local_path)
        data = source.read_bytes()
        arg = json.dumps(
            {"path": self._full(remote_path), "mode": "overwrite", "mute": True}
        )
        status, _headers, body = self.transport(
            "POST",
            f"{self.content_url}/2/files/upload",
            self._headers({"Dropbox-API-Arg": arg, "Content-Type": "application/octet-stream"}),
            data,
            self.timeout,
        )
        if status not in (200, 201):
            raise CloudError(f"Dropbox upload failed with HTTP {status}: {body[:200]!r}")
        return {"remote_path": self._full(remote_path), "size": len(data), "status": status}

    def stat(self, remote_path: str) -> Optional[Dict[str, Any]]:
        payload = json.dumps({"path": self._full(remote_path)}).encode("utf-8")
        status, _headers, body = self.transport(
            "POST",
            f"{self.api_url}/2/files/get_metadata",
            self._headers({"Content-Type": "application/json"}),
            payload,
            self.timeout,
        )
        if status == 409 or status == 404:
            return None
        if status != 200:
            raise CloudError(f"Dropbox metadata failed with HTTP {status}: {body[:200]!r}")
        try:
            data = json.loads(body.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise CloudError("Dropbox returned invalid JSON.") from exc
        return {"remote_path": data.get("path_display") or self._full(remote_path), "size": data.get("size")}

    def ensure_dir(self, remote_dir: str) -> None:
        payload = json.dumps({"path": self._full(remote_dir), "autorename": False}).encode("utf-8")
        self.transport(
            "POST",
            f"{self.api_url}/2/files/create_folder_v2",
            self._headers({"Content-Type": "application/json"}),
            payload,
            self.timeout,
        )


class GoogleDriveProvider(BackupProvider):
    """Upload files to Google Drive with an OAuth access token."""

    name = "gdrive"

    def __init__(
        self,
        access_token: str,
        *,
        folder_id: Optional[str] = None,
        api_url: str = "https://www.googleapis.com",
        timeout: float = 120.0,
        transport: Optional[Transport] = None,
    ):
        if not access_token:
            raise ValueError("Google Drive access token is required")
        self.access_token = str(access_token)
        self.folder_id = folder_id
        self.api_url = api_url.rstrip("/")
        self.timeout = float(timeout)
        self.transport = transport or urllib_transport

    def _headers(self, extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
        merged = {"Authorization": f"Bearer {self.access_token}"}
        merged.update(extra or {})
        return merged

    def upload(self, local_path: Path, remote_path: str) -> Dict[str, Any]:
        source = Path(local_path)
        data = source.read_bytes()
        name = str(remote_path).strip("/").replace("/", "_")
        metadata: Dict[str, Any] = {"name": name}
        if self.folder_id:
            metadata["parents"] = [self.folder_id]
        boundary = "mvd" + uuid.uuid4().hex
        meta_bytes = json.dumps(metadata).encode("utf-8")
        mime = mimetypes.guess_type(source.name)[0] or "application/octet-stream"
        body = (
            f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n".encode("utf-8")
            + meta_bytes
            + f"\r\n--{boundary}\r\nContent-Type: {mime}\r\n\r\n".encode("utf-8")
            + data
            + f"\r\n--{boundary}--\r\n".encode("utf-8")
        )
        status, _headers, response_body = self.transport(
            "POST",
            f"{self.api_url}/upload/drive/v3/files?uploadType=multipart&fields=id,name",
            self._headers({"Content-Type": f"multipart/related; boundary={boundary}"}),
            body,
            self.timeout,
        )
        if status not in (200, 201):
            raise CloudError(f"Google Drive upload failed with HTTP {status}: {response_body[:200]!r}")
        return {"remote_path": name, "size": len(data), "status": status}

    def stat(self, remote_path: str) -> Optional[Dict[str, Any]]:
        name = str(remote_path).strip("/").replace("/", "_")
        query = f"name = '{name.replace(chr(39), '')}' and trashed = false"
        params = urlencode({"q": query, "fields": "files(id,name,size)", "pageSize": 1})
        status, _headers, body = self.transport(
            "GET",
            f"{self.api_url}/drive/v3/files?{params}",
            self._headers(),
            None,
            self.timeout,
        )
        if status != 200:
            raise CloudError(f"Google Drive search failed with HTTP {status}")
        try:
            files = (json.loads(body.decode("utf-8")) or {}).get("files") or []
        except (ValueError, UnicodeDecodeError):
            files = []
        if not files:
            return None
        size = files[0].get("size")
        return {"remote_path": name, "size": int(size) if size and str(size).isdigit() else None}


def default_backup_index_path() -> Path:
    return default_config_path().parent / "backup_index.json"


class CloudBackup:
    """Upload local files, skip duplicates, verify sizes and keep an index."""

    def __init__(
        self,
        provider: BackupProvider,
        index_path: Optional[Union[str, os.PathLike[str]]] = None,
        remote_prefix: str = "",
        history_file: Optional[Union[str, os.PathLike[str]]] = None,
    ):
        self.provider = provider
        self.index_path = Path(index_path).expanduser() if index_path else default_backup_index_path()
        self.remote_prefix = str(remote_prefix or "").strip("/")
        self.history_file = (
            Path(history_file).expanduser()
            if history_file
            else self.index_path.with_name("backup_history.jsonl")
        )
        self._index: Dict[str, Dict[str, Any]] = {}
        self.load()

    def load(self) -> Dict[str, Dict[str, Any]]:
        self._index = {}
        if self.index_path.is_file():
            try:
                data = json.loads(self.index_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise CloudError(f"Cannot read backup index {self.index_path}: {exc}") from exc
            if isinstance(data, dict):
                self._index = {str(k): dict(v) for k, v in data.items() if isinstance(v, dict)}
        return dict(self._index)

    def save(self) -> None:
        self.index_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.index_path.with_name(self.index_path.name + ".tmp")
        tmp.write_text(json.dumps(self._index, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.index_path)

    def _remote_path(self, local_path: Path, remote_path: Optional[str]) -> str:
        clean = str(remote_path).strip("/") if remote_path else local_path.name
        return f"{self.remote_prefix}/{clean}" if self.remote_prefix else clean

    def _history(self, entry: Dict[str, Any]) -> None:
        try:
            self.history_file.parent.mkdir(parents=True, exist_ok=True)
            with self.history_file.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except OSError:
            logger.debug("Cannot write backup history", exc_info=True)

    def history(self, limit: Optional[int] = None) -> List[Dict[str, Any]]:
        if not self.history_file.is_file():
            return []
        rows = []
        for line in self.history_file.read_text(encoding="utf-8").splitlines():
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(item, dict):
                rows.append(item)
        rows.reverse()
        return rows[:limit] if limit is not None else rows

    def upload_file(
        self,
        local_path: PathLike,
        remote_path: Optional[str] = None,
        *,
        verify: bool = True,
        force: bool = False,
    ) -> Dict[str, Any]:
        """Upload one file. Returns a result dict; never raises on provider errors."""
        source = Path(local_path).expanduser()
        if not source.is_file():
            return {"ok": False, "path": str(source), "skipped": False, "error": "file not found"}
        key = str(source.resolve())
        stat = source.stat()
        remote = self._remote_path(source, remote_path)
        digest = file_hash(source)
        cached = self._index.get(key)
        if (
            not force
            and cached
            and cached.get("remote_path") == remote
            and int(cached.get("size") or -1) == stat.st_size
            and cached.get("sha256") == digest
        ):
            return {
                "ok": True,
                "path": key,
                "remote_path": remote,
                "skipped": True,
                "reason": "already uploaded",
                "size": stat.st_size,
            }
        try:
            self.provider.upload(source, remote)
            if verify:
                remote_info = self.provider.stat(remote)
                if remote_info is None:
                    raise CloudError("Upload finished but the remote file was not found.")
                remote_size = remote_info.get("size")
                if remote_size is not None and int(remote_size) != stat.st_size:
                    raise CloudError(
                        f"Remote size {remote_size} does not match local size {stat.st_size}."
                    )
            self._index[key] = {
                "remote_path": remote,
                "size": stat.st_size,
                "sha256": digest,
                "uploaded_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            }
            self.save()
            result = {
                "ok": True,
                "path": key,
                "remote_path": remote,
                "skipped": False,
                "size": stat.st_size,
                "verified": bool(verify),
            }
        except Exception as exc:
            result = {
                "ok": False,
                "path": key,
                "remote_path": remote,
                "skipped": False,
                "error": str(exc),
            }
        self._history({"time": time.strftime("%Y-%m-%d %H:%M:%S"), **result})
        return result

    def backup_dir(
        self,
        root: PathLike,
        *,
        remote_prefix: Optional[str] = None,
        extensions: Optional[List[str]] = None,
        verify: bool = True,
        force: bool = False,
        limit: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Upload every matching file under *root* independently."""
        base = Path(root).expanduser()
        if not base.is_dir():
            return {"ok": False, "error": f"Folder not found: {base}", "results": []}
        prefix = self.remote_prefix if remote_prefix is None else str(remote_prefix).strip("/")
        allowed = {item.lower().lstrip(".") for item in (extensions or [])}
        results: List[Dict[str, Any]] = []
        for path in sorted(base.rglob("*")):
            if not path.is_file():
                continue
            if allowed and path.suffix.lower().lstrip(".") not in allowed:
                continue
            relative = path.relative_to(base).as_posix()
            remote = f"{prefix}/{relative}" if prefix else relative
            results.append(self.upload_file(path, remote, verify=verify, force=force))
            if limit is not None and len(results) >= int(limit):
                break
        failed = [row for row in results if not row.get("ok")]
        return {
            "ok": not failed,
            "total": len(results),
            "uploaded": sum(1 for row in results if row.get("ok") and not row.get("skipped")),
            "skipped": sum(1 for row in results if row.get("skipped")),
            "failed": len(failed),
            "results": results,
        }


__all__ = [
    "BackupProvider",
    "CloudBackup",
    "DropboxProvider",
    "GoogleDriveProvider",
    "S3Provider",
    "WebDAVProvider",
    "default_backup_index_path",
    "urllib_transport",
]
