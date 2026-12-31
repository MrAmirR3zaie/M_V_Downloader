"""OAuth 2.0 login for Google Drive and Dropbox (authorization code + PKCE).

Client IDs and secrets are never stored in the repository.  Set them in the
environment (``MVD_GOOGLE_CLIENT_ID`` / ``MVD_GOOGLE_CLIENT_SECRET`` and
``MVD_DROPBOX_CLIENT_ID`` / ``MVD_DROPBOX_CLIENT_SECRET``) or in the database
settings table.  Tokens are written to a 0600 file and encrypted with Fernet
when the optional ``cryptography`` package is installed.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

from .db import Database, now_text
from .exceptions import MVDError

PROVIDERS: Dict[str, Dict[str, Any]] = {
    "google": {
        "label": "Google Drive",
        "auth_url": "https://accounts.google.com/o/oauth2/v2/auth",
        "token_url": "https://oauth2.googleapis.com/token",
        "revoke_url": "https://oauth2.googleapis.com/revoke",
        "scopes": ["https://www.googleapis.com/auth/drive.file"],
        "client_env": ("MVD_GOOGLE_CLIENT_ID", "MVD_GOOGLE_CLIENT_SECRET"),
        "extra_auth": {"access_type": "offline", "prompt": "consent"},
    },
    "dropbox": {
        "label": "Dropbox",
        "auth_url": "https://www.dropbox.com/oauth2/authorize",
        "token_url": "https://api.dropboxapi.com/oauth2/token",
        "revoke_url": "https://api.dropboxapi.com/2/auth/token/revoke",
        "scopes": ["files.content.write", "files.content.read", "files.metadata.read"],
        "client_env": ("MVD_DROPBOX_CLIENT_ID", "MVD_DROPBOX_CLIENT_SECRET"),
        "extra_auth": {"token_access_type": "offline"},
    },
}


class OAuthError(MVDError):
    """OAuth configuration or token error."""


def pkce_pair() -> Tuple[str, str]:
    """Return ``(code_verifier, code_challenge)`` using S256."""
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(48)).decode().rstrip("=")
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    )
    return verifier, challenge


def _provider(name: str) -> Dict[str, Any]:
    key = str(name or "").strip().lower()
    if key not in PROVIDERS:
        raise OAuthError(f"Unknown OAuth provider: {name}. Use google or dropbox.")
    return PROVIDERS[key]


def _token_path(db: Database, provider: str) -> Path:
    return db.path.parent / f"oauth_{provider}.json"


def _key_path(db: Database) -> Path:
    return db.path.parent / "oauth.key"


class _TokenVault:
    """Small encrypted token store with files that only the owner can read."""

    def __init__(self, db: Database):
        self.db = db

    def _fernet(self) -> Optional[Any]:
        try:
            from cryptography.fernet import Fernet  # type: ignore
        except Exception:
            return None
        key_file = _key_path(self.db)
        try:
            if key_file.is_file():
                key = key_file.read_bytes().strip()
            else:
                key = Fernet.generate_key()
                key_file.write_bytes(key)
                try:
                    os.chmod(key_file, 0o600)
                except OSError:
                    pass
            return Fernet(key)
        except Exception:
            return None

    def save(self, provider: str, data: Dict[str, Any]) -> Path:
        path = _token_path(self.db, provider)
        raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
        fernet = self._fernet()
        if fernet is not None:
            payload = b"MVD1" + fernet.encrypt(raw)
        else:
            payload = b"MVD0" + raw
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        return path

    def load(self, provider: str) -> Optional[Dict[str, Any]]:
        path = _token_path(self.db, provider)
        if not path.is_file():
            return None
        try:
            payload = path.read_bytes()
        except OSError:
            return None
        if payload.startswith(b"MVD1"):
            fernet = self._fernet()
            if fernet is None:
                return None
            try:
                raw = fernet.decrypt(payload[4:])
            except Exception:
                return None
        elif payload.startswith(b"MVD0"):
            raw = payload[4:]
        else:
            raw = payload
        try:
            data = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return None
        return data if isinstance(data, dict) else None

    def delete(self, provider: str) -> bool:
        path = _token_path(self.db, provider)
        if path.is_file():
            path.unlink()
            return True
        return False


class OAuthManager:
    """Authorize a user and get/refresh access tokens for one provider."""

    def __init__(self, db: Database, provider: str):
        _provider(provider)  # validate
        self.db = db
        self.provider = str(provider).strip().lower()
        self.config = PROVIDERS[self.provider]
        self.vault = _TokenVault(db)

    def credentials(self) -> Tuple[Optional[str], Optional[str]]:
        id_env, secret_env = self.config["client_env"]
        client_id = os.environ.get(id_env) or self.db.get_setting(f"oauth_{self.provider}_client_id")
        client_secret = os.environ.get(secret_env) or self.db.get_setting(f"oauth_{self.provider}_client_secret")
        return (
            str(client_id) if client_id else None,
            str(client_secret) if client_secret else None,
        )

    def configured(self) -> bool:
        client_id, _secret = self.credentials()
        return bool(client_id)

    def set_credentials(self, client_id: str, client_secret: Optional[str] = None) -> None:
        self.db.set_setting(f"oauth_{self.provider}_client_id", str(client_id))
        if client_secret:
            self.db.set_setting(f"oauth_{self.provider}_client_secret", str(client_secret))

    # ------------------------------------------------------------- authorize
    def auth_url(
        self,
        redirect_uri: str,
        *,
        state: Optional[str] = None,
        code_verifier: Optional[str] = None,
    ) -> Dict[str, Any]:
        client_id, _secret = self.credentials()
        if not client_id:
            raise OAuthError(
                f"{self.config['label']} is not configured. Set {self.config['client_env'][0]} "
                "or run: mediavault oauth set-client --provider "
                f"{self.provider} --client-id YOUR_ID"
            )
        state = state or secrets.token_urlsafe(16)
        if code_verifier is None:
            code_verifier, challenge = pkce_pair()
        else:
            challenge = (
                base64.urlsafe_b64encode(hashlib.sha256(code_verifier.encode()).digest()).decode().rstrip("=")
            )
        params = {
            "client_id": client_id,
            "response_type": "code",
            "redirect_uri": redirect_uri,
            "scope": " ".join(self.config["scopes"]),
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            **self.config.get("extra_auth", {}),
        }
        url = f"{self.config['auth_url']}?{urllib.parse.urlencode(params)}"
        return {"url": url, "state": state, "code_verifier": code_verifier, "redirect_uri": redirect_uri}

    def _post(self, url: str, data: Dict[str, str], headers: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
        body = urllib.parse.urlencode(data).encode("utf-8")
        request = urllib.request.Request(url, data=body, headers={"Content-Type": "application/x-www-form-urlencoded", **(headers or {})})
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return json.loads(response.read().decode("utf-8") or "{}")
        except urllib.error.HTTPError as exc:
            text = exc.read().decode("utf-8", errors="replace")
            raise OAuthError(f"{self.config['label']} token request failed ({exc.code}): {text[:200]}") from exc
        except (urllib.error.URLError, OSError, ValueError) as exc:
            raise OAuthError(f"{self.config['label']} token request failed: {exc}") from exc

    def exchange(self, code: str, redirect_uri: str, code_verifier: str) -> Dict[str, Any]:
        client_id, client_secret = self.credentials()
        if not client_id:
            raise OAuthError("OAuth client is not configured.")
        data = {
            "grant_type": "authorization_code",
            "code": str(code),
            "redirect_uri": redirect_uri,
            "client_id": client_id,
            "code_verifier": code_verifier,
        }
        headers: Dict[str, str] = {}
        if self.provider == "dropbox":
            if client_secret:
                basic = base64.b64encode(f"{client_id}:{client_secret}".encode()).decode()
                headers["Authorization"] = f"Basic {basic}"
            else:
                data["client_secret"] = ""
        elif client_secret:
            data["client_secret"] = client_secret
        token = self._post(self.config["token_url"], data, headers)
        self._store(token)
        return self.status()

    def _store(self, token: Dict[str, Any]) -> None:
        now = time.time()
        previous = self.vault.load(self.provider) or {}
        stored = {
            "access_token": token.get("access_token"),
            "refresh_token": token.get("refresh_token") or previous.get("refresh_token"),
            "token_type": token.get("token_type") or "Bearer",
            "scope": token.get("scope") or previous.get("scope"),
            "expires_at": now + float(token.get("expires_in") or 3600) if token.get("access_token") else None,
            "obtained_at": now_text(),
        }
        self.vault.save(self.provider, stored)
        self.db.add_event("oauth.connect", f"{self.config['label']} connected")
        self.db.execute(
            "INSERT INTO oauth_tokens(provider, token_data, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(provider) DO UPDATE SET token_data = excluded.token_data, updated_at = excluded.updated_at",
            (self.provider, json.dumps({"encrypted": _has_crypto()}, ensure_ascii=False), now_text()),
        )

    def status(self) -> Dict[str, Any]:
        stored = self.vault.load(self.provider)
        return {
            "provider": self.provider,
            "label": self.config["label"],
            "configured": self.configured(),
            "authorized": bool(stored and stored.get("access_token")),
            "refreshable": bool(stored and stored.get("refresh_token")),
            "expires_at": stored.get("expires_at") if stored else None,
            "scopes": self.config["scopes"],
            "encrypted_at_rest": _has_crypto(),
            "token_file": str(_token_path(self.db, self.provider)),
            "client_env": list(self.config["client_env"]),
        }

    def get_token(self, *, force_refresh: bool = False) -> str:
        stored = self.vault.load(self.provider)
        if not stored or not stored.get("access_token"):
            raise OAuthError(f"{self.config['label']} is not connected. Run: mediavault oauth login {self.provider}")
        expires_at = stored.get("expires_at")
        expired = expires_at is not None and float(expires_at) <= time.time() + 60
        if force_refresh or expired:
            refresh = stored.get("refresh_token")
            if not refresh:
                raise OAuthError("Token expired and no refresh token exists. Connect the account again.")
            client_id, client_secret = self.credentials()
            data = {
                "grant_type": "refresh_token",
                "refresh_token": refresh,
                "client_id": client_id or "",
            }
            headers: Dict[str, str] = {}
            if self.provider == "dropbox" and client_id and client_secret:
                basic = base64.b64encode(f"{client_id}:{client_secret}".encode()).decode()
                headers["Authorization"] = f"Basic {basic}"
            elif client_secret:
                data["client_secret"] = client_secret
            token = self._post(self.config["token_url"], data, headers)
            merged = dict(token)
            merged.setdefault("refresh_token", refresh)
            self._store(merged)
            stored = self.vault.load(self.provider) or {}
        return str(stored.get("access_token"))

    def revoke(self) -> Dict[str, Any]:
        stored = self.vault.load(self.provider)
        removed = self.vault.delete(self.provider)
        self.db.execute("DELETE FROM oauth_tokens WHERE provider = ?", (self.provider,))
        if stored and stored.get("access_token"):
            try:
                token = stored["access_token"]
                if self.provider == "google":
                    urllib.request.urlopen(
                        urllib.request.Request(
                            f"{self.config['revoke_url']}?token={urllib.parse.quote(token)}", method="POST"
                        ),
                        timeout=15,
                    ).read()
                else:
                    request = urllib.request.Request(
                        self.config["revoke_url"],
                        data=b"{}",
                        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                        method="POST",
                    )
                    urllib.request.urlopen(request, timeout=15).read()
            except Exception:
                pass
        self.db.add_event("oauth.revoke", f"{self.config['label']} disconnected")
        return {"ok": True, "removed": removed, "provider": self.provider}

    # --------------------------------------------------------- file actions
    def _api(self, url: str, *, method: str = "GET", headers: Optional[Dict[str, str]] = None, data: Optional[bytes] = None) -> Dict[str, Any]:
        token = self.get_token()
        request = urllib.request.Request(
            url, data=data, method=method,
            headers={"Authorization": f"Bearer {token}", **(headers or {})},
        )
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                raw = response.read().decode("utf-8") or "{}"
                return json.loads(raw)
        except urllib.error.HTTPError as exc:
            text = exc.read().decode("utf-8", errors="replace")
            raise OAuthError(f"{self.config['label']} API error ({exc.code}): {text[:200]}") from exc
        except (urllib.error.URLError, OSError, ValueError) as exc:
            raise OAuthError(f"{self.config['label']} API error: {exc}") from exc

    def list_folder(self, folder: str = "") -> Dict[str, Any]:
        """List remote files in *folder* (folder ID for Google, path for Dropbox)."""
        if self.provider == "google":
            query = f"'{folder}' in parents and trashed = false" if folder else "trashed = false"
            url = (
                "https://www.googleapis.com/drive/v3/files?"
                + urllib.parse.urlencode({"q": query, "fields": "files(id,name,size,mimeType)", "pageSize": 100})
            )
            data = self._api(url)
            return {"ok": True, "items": data.get("files", [])}
        data = self._api(
            "https://api.dropboxapi.com/2/files/list_folder",
            method="POST",
            headers={"Content-Type": "application/json"},
            data=json.dumps({"path": folder or ""}).encode("utf-8"),
        )
        items = [
            {"name": entry.get("name"), "path": entry.get("path_display"), "size": entry.get("size"), "id": entry.get("id")}
            for entry in data.get("entries", [])
            if entry.get(".tag") == "file"
        ]
        return {"ok": True, "items": items}

    def upload_file(self, local_path: str, remote_name: Optional[str] = None, folder: str = "") -> Dict[str, Any]:
        """Upload one file with the official API and return its remote info."""
        path = Path(local_path).expanduser()
        if not path.is_file():
            raise OAuthError(f"File not found: {path}")
        name = remote_name or path.name
        payload = path.read_bytes()
        if self.provider == "google":
            metadata: Dict[str, Any] = {"name": name}
            if folder:
                metadata["parents"] = [folder]
            boundary = "mvd" + secrets.token_hex(8)
            body = (
                f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n"
                + json.dumps(metadata)
                + f"\r\n--{boundary}\r\nContent-Type: application/octet-stream\r\n\r\n"
            ).encode("utf-8") + payload + f"\r\n--{boundary}--\r\n".encode("utf-8")
            result = self._api(
                "https://www.googleapis.com/upload/drive/v3/files?uploadType=multipart&fields=id,name,size",
                method="POST",
                headers={"Content-Type": f"multipart/related; boundary={boundary}"},
                data=body,
            )
            return {"ok": True, "id": result.get("id"), "name": result.get("name"), "size": result.get("size")}
        remote_path = f"{folder.rstrip('/')}/{name}" if folder else f"/{name}"
        arg = json.dumps({"path": remote_path, "mode": "overwrite", "autorename": False})
        result = self._api(
            "https://content.dropboxapi.com/2/files/upload",
            method="POST",
            headers={
                "Content-Type": "application/octet-stream",
                "Dropbox-API-Arg": arg,
            },
            data=payload,
        )
        return {"ok": True, "id": result.get("id"), "name": result.get("name"), "path": result.get("path_display")}


def _has_crypto() -> bool:
    try:
        from cryptography.fernet import Fernet  # noqa: F401  # type: ignore

        return True
    except Exception:
        return False


def cloud_provider_for(manager: OAuthManager, **kwargs: Any) -> Any:
    """Return a cloud backup provider that uses the OAuth access token."""
    from .cloud import DropboxProvider, GoogleDriveProvider

    token = manager.get_token()
    if manager.provider == "google":
        return GoogleDriveProvider(token, **kwargs)
    return DropboxProvider(token, **kwargs)


class _CallbackHandler(BaseHTTPRequestHandler):
    result: Dict[str, Any] = {}

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def do_GET(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        query = urllib.parse.parse_qs(parsed.query)
        self.result["code"] = (query.get("code") or [""])[0]
        self.result["state"] = (query.get("state") or [""])[0]
        self.result["error"] = (query.get("error") or [""])[0]
        body = (
            "<html><body><h2>MediaVault</h2><p>"
            + ("Login finished. You can close this window." if self.result["code"] else "Login failed.")
            + "</p></body></html>"
        ).encode("utf-8")
        self.send_response(200 if self.result["code"] else 400)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def authorize_interactive(
    db: Database,
    provider: str,
    *,
    port: int = 0,
    timeout: float = 300.0,
    open_browser: bool = True,
    print_fn: Callable[[str], None] = print,
) -> Dict[str, Any]:
    """Run the loopback OAuth flow in a browser and store the tokens."""
    manager = OAuthManager(db, provider)
    server = HTTPServer(("127.0.0.1", int(port)), _CallbackHandler)
    _CallbackHandler.result = {}
    redirect_uri = f"http://127.0.0.1:{server.server_address[1]}/callback"
    request = manager.auth_url(redirect_uri)
    if open_browser:
        try:
            webbrowser.open(request["url"])
        except Exception:
            pass
    print_fn(request["url"])
    print_fn("Waiting for the browser login on " + redirect_uri)
    import threading

    thread = threading.Thread(target=server.handle_request, daemon=True)
    thread.start()
    thread.join(timeout)
    server.server_close()
    result = dict(_CallbackHandler.result)
    if result.get("error"):
        raise OAuthError(f"Authorization was denied: {result['error']}")
    if not result.get("code"):
        raise OAuthError("No authorization code was received before the timeout.")
    if not hmac.compare_digest(str(result.get("state") or ""), str(request["state"])):
        raise OAuthError("The OAuth state value does not match. Login stopped for safety.")
    return manager.exchange(result["code"], redirect_uri, request["code_verifier"])


__all__ = [
    "OAuthError",
    "OAuthManager",
    "PROVIDERS",
    "authorize_interactive",
    "cloud_provider_for",
    "pkce_pair",
]
