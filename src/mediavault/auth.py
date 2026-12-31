"""Multi-user authentication, roles, sessions, tokens and audit log."""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import time
from typing import Any, Dict, List, Optional, Tuple

from .db import Database, now_text
from .exceptions import MVDError

PBKDF2_ITERATIONS = 210_000
ROLES = ("admin", "user", "readonly")
ROLE_ALIASES = {"administrator": "admin", "standard": "user", "read_only": "readonly", "read-only": "readonly"}

# What each role may do.  Every API/CLI action maps to one of these names.
PERMISSIONS: Dict[str, Tuple[str, ...]] = {
    "admin": (
        "download",
        "queue",
        "library_read",
        "library_write",
        "settings",
        "users",
        "backup",
        "analytics",
        "workers",
        "devices",
        "read",
    ),
    "user": ("download", "queue", "library_read", "library_write", "analytics", "devices", "read"),
    "readonly": ("library_read", "analytics", "read"),
}

USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{2,48}$")
MIN_PASSWORD_LENGTH = 8


class AuthError(MVDError):
    """Authentication or permission error with an HTTP status code."""

    def __init__(self, message: str, status: int = 401, code: str = "unauthorized"):
        super().__init__(message)
        self.status = status
        self.code = code


def normalize_role(role: str) -> str:
    text = str(role or "").strip().lower()
    text = ROLE_ALIASES.get(text, text)
    if text not in ROLES:
        raise AuthError(f"Unknown role: {role}. Use one of: {', '.join(ROLES)}", 400, "bad_request")
    return text


def role_permissions(role: str) -> Tuple[str, ...]:
    return PERMISSIONS.get(normalize_role(role), ())


def hash_password(password: str, salt: Optional[str] = None, iterations: int = PBKDF2_ITERATIONS) -> str:
    """Hash a password with PBKDF2-HMAC-SHA256 and a random salt."""
    if not isinstance(password, str) or not password:
        raise AuthError("Password must not be empty.", 400, "bad_request")
    salt_bytes = os.urandom(16)
    salt_text = salt if salt is not None else salt_bytes.hex()
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), bytes.fromhex(salt_text), int(iterations)
    ).hex()
    return f"pbkdf2_sha256${int(iterations)}${salt_text}${digest}"


def verify_password(password: str, stored: str) -> bool:
    """Check *password* against a hash made by :func:`hash_password`."""
    try:
        algorithm, iterations, salt, expected = str(stored).split("$", 3)
    except ValueError:
        return False
    if algorithm != "pbkdf2_sha256":
        return False
    try:
        actual = hashlib.pbkdf2_hmac(
            "sha256", str(password).encode("utf-8"), bytes.fromhex(salt), int(iterations)
        ).hex()
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(actual, expected)


def _token_hash(token: str) -> str:
    return hashlib.sha256(str(token).encode("utf-8")).hexdigest()


class AuthManager:
    """Manage users, sessions, API tokens and the audit log in SQLite."""

    def __init__(
        self,
        db: Database,
        *,
        session_ttl: int = 24 * 3600,
        max_failed_attempts: int = 5,
        lockout_seconds: int = 300,
    ):
        self.db = db
        self.session_ttl = int(session_ttl)
        self.max_failed_attempts = int(max_failed_attempts)
        self.lockout_seconds = int(lockout_seconds)

    # -------------------------------------------------------------- audit log
    def audit(
        self,
        action: str,
        user: Optional[Dict[str, Any]] = None,
        target: Optional[str] = None,
        ip: Optional[str] = None,
        detail: Optional[str] = None,
    ) -> None:
        try:
            self.db.execute(
                "INSERT INTO audit_log(user_id, username, action, target, ip, detail, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    (user or {}).get("id"),
                    (user or {}).get("username") or "system",
                    str(action),
                    target,
                    ip,
                    detail,
                    now_text(),
                ),
            )
        except Exception:
            pass

    def audit_entries(self, limit: int = 100) -> List[Dict[str, Any]]:
        return self.db.query("SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (int(limit),))

    # ------------------------------------------------------------------ users
    def user_count(self) -> int:
        return int(self.db.scalar("SELECT COUNT(*) FROM users", default=0))

    def _public_user(self, row: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        if not row:
            return None
        user = {
            "id": row["id"],
            "username": row["username"],
            "role": row["role"],
            "active": bool(row["active"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "permissions": list(role_permissions(row["role"])),
        }
        return user

    def ensure_admin(self, password: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """Create the first administrator when no user exists.

        *password* may come from ``MVD_ADMIN_PASSWORD``.  When omitted a strong
        random password is generated and returned once; it is not stored in
        clear text.
        """
        if self.user_count() > 0:
            return None
        password = password or os.environ.get("MVD_ADMIN_PASSWORD") or secrets.token_urlsafe(18)
        user = self.create_user("admin", password, "admin")
        user["initial_password"] = password
        return user

    def create_user(
        self, username: str, password: str, role: str = "user", active: bool = True
    ) -> Dict[str, Any]:
        name = str(username or "").strip()
        if not USERNAME_RE.match(name):
            raise AuthError(
                "Username must be 2-48 characters: letters, digits, dot, dash or underscore.",
                400,
                "bad_request",
            )
        if len(str(password or "")) < MIN_PASSWORD_LENGTH:
            raise AuthError(
                f"Password must have at least {MIN_PASSWORD_LENGTH} characters.", 400, "bad_request"
            )
        role_name = normalize_role(role)
        if self.get_user(name) is not None:
            raise AuthError("Username already exists.", 409, "conflict")
        stamp = now_text()
        self.db.execute(
            "INSERT INTO users(username, password_hash, role, active, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (name, hash_password(password), role_name, 1 if active else 0, stamp, stamp),
        )
        user = self.get_user(name)
        assert user is not None
        self.audit("user.create", target=name, detail=role_name)
        return user

    def get_user(self, username_or_id: Any) -> Optional[Dict[str, Any]]:
        if isinstance(username_or_id, int) or str(username_or_id).isdigit():
            row = self.db.query_one("SELECT * FROM users WHERE id = ?", (int(username_or_id),))
        else:
            row = self.db.query_one("SELECT * FROM users WHERE username = ?", (str(username_or_id),))
        return self._public_user(row)

    def _raw_user(self, username: str) -> Optional[Dict[str, Any]]:
        return self.db.query_one("SELECT * FROM users WHERE username = ?", (str(username),))

    def list_users(self) -> List[Dict[str, Any]]:
        rows = self.db.query("SELECT * FROM users ORDER BY id")
        return [self._public_user(row) for row in rows if row]

    def set_active(self, username: str, active: bool, actor: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        user = self._require(username)
        if not active and user["role"] == "admin" and self._active_admins() <= 1:
            raise AuthError("Cannot disable the last active administrator.", 400, "bad_request")
        self.db.execute(
            "UPDATE users SET active = ?, updated_at = ? WHERE id = ?",
            (1 if active else 0, now_text(), user["id"]),
        )
        if not active:
            self.db.execute("DELETE FROM sessions WHERE user_id = ?", (user["id"],))
        self.audit("user.disable" if not active else "user.enable", actor, user["username"])
        return self.get_user(user["id"]) or {}

    def set_role(self, username: str, role: str, actor: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        user = self._require(username)
        role_name = normalize_role(role)
        if user["role"] == "admin" and role_name != "admin" and self._active_admins() <= 1:
            raise AuthError("Cannot remove the last active administrator.", 400, "bad_request")
        self.db.execute(
            "UPDATE users SET role = ?, updated_at = ? WHERE id = ?",
            (role_name, now_text(), user["id"]),
        )
        self.audit("user.role", actor, user["username"], detail=role_name)
        return self.get_user(user["id"]) or {}

    def delete_user(self, username: str, actor: Optional[Dict[str, Any]] = None) -> bool:
        user = self._require(username)
        if user["role"] == "admin" and self._active_admins() <= 1:
            raise AuthError("Cannot delete the last active administrator.", 400, "bad_request")
        self.db.execute("DELETE FROM users WHERE id = ?", (user["id"],))
        self.audit("user.delete", actor, user["username"])
        return True

    def change_password(
        self,
        username: str,
        old_password: Optional[str],
        new_password: str,
        actor: Optional[Dict[str, Any]] = None,
        ip: Optional[str] = None,
    ) -> bool:
        user = self._require(username)
        # Administrators may reset other users' passwords without the old one.
        is_admin = bool(actor and actor.get("role") == "admin")
        if not is_admin:
            if not verify_password(old_password or "", user["password_hash"]):
                raise AuthError("Current password is wrong.", 403, "forbidden")
        if len(str(new_password or "")) < MIN_PASSWORD_LENGTH:
            raise AuthError(
                f"Password must have at least {MIN_PASSWORD_LENGTH} characters.", 400, "bad_request"
            )
        self.db.execute(
            "UPDATE users SET password_hash = ?, updated_at = ? WHERE id = ?",
            (hash_password(new_password), now_text(), user["id"]),
        )
        # Old sessions and tokens stop working after a password change.
        self.db.execute("DELETE FROM sessions WHERE user_id = ?", (user["id"],))
        self.audit("user.password", actor or self._public_user(user), user["username"], ip)
        return True

    def _require(self, username: str) -> Dict[str, Any]:
        row = self._raw_user(username) if not str(username).isdigit() else self.db.query_one(
            "SELECT * FROM users WHERE id = ?", (int(username),)
        )
        if row is None:
            raise AuthError("User not found.", 404, "not_found")
        return row

    def _active_admins(self) -> int:
        return int(self.db.scalar("SELECT COUNT(*) FROM users WHERE role='admin' AND active=1", default=0))

    # -------------------------------------------------------------- login
    def authenticate(self, username: str, password: str, ip: Optional[str] = None) -> Dict[str, Any]:
        """Check credentials.  Raise :class:`AuthError` on failure."""
        row = self._raw_user(username)
        if row is None:
            # Same error and timing hint as a wrong password.
            hash_password(str(password or "x"))
            raise AuthError("Wrong username or password.", 401, "invalid_credentials")
        if row["locked_until"] and float(row["locked_until"]) > time.time():
            wait = int(float(row["locked_until"]) - time.time())
            raise AuthError(f"Account is locked. Try again in {wait} seconds.", 429, "locked")
        if not row["active"]:
            raise AuthError("Account is disabled.", 403, "disabled")
        if not verify_password(password, row["password_hash"]):
            attempts = int(row["failed_attempts"]) + 1
            locked_until = time.time() + self.lockout_seconds if attempts >= self.max_failed_attempts else 0
            self.db.execute(
                "UPDATE users SET failed_attempts = ?, locked_until = ? WHERE id = ?",
                (0 if locked_until else attempts, locked_until, row["id"]),
            )
            self.audit("auth.fail", None, row["username"], ip, "bad password")
            raise AuthError("Wrong username or password.", 401, "invalid_credentials")
        self.db.execute(
            "UPDATE users SET failed_attempts = 0, locked_until = 0 WHERE id = ?", (row["id"],)
        )
        self.audit("auth.login", self._public_user(row), row["username"], ip)
        return self._public_user(row) or {}

    def login(
        self,
        username: str,
        password: str,
        ip: Optional[str] = None,
        user_agent: Optional[str] = None,
        ttl: Optional[int] = None,
    ) -> Dict[str, Any]:
        user = self.authenticate(username, password, ip)
        token, expires_at = self._create_session(user["id"], ip, user_agent, ttl)
        return {"user": user, "token": token, "expires_at": expires_at}

    def _create_session(
        self, user_id: int, ip: Optional[str], user_agent: Optional[str], ttl: Optional[int] = None
    ) -> Tuple[str, float]:
        token = secrets.token_urlsafe(32)
        expires_at = time.time() + int(ttl or self.session_ttl)
        self.db.execute(
            "INSERT INTO sessions(token_hash, user_id, created_at, expires_at, ip, user_agent) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (_token_hash(token), user_id, now_text(), expires_at, ip, (user_agent or "")[:200]),
        )
        return token, expires_at

    def resolve_session(self, token: str) -> Optional[Dict[str, Any]]:
        if not token:
            return None
        row = self.db.query_one("SELECT * FROM sessions WHERE token_hash = ?", (_token_hash(token),))
        if row is None:
            return None
        if float(row["expires_at"]) <= time.time():
            self.db.execute("DELETE FROM sessions WHERE token_hash = ?", (row["token_hash"],))
            return None
        user = self.get_user(int(row["user_id"]))
        if user is None or not user["active"]:
            return None
        return user

    def logout(self, token: str) -> bool:
        cur = self.db.execute("DELETE FROM sessions WHERE token_hash = ?", (_token_hash(token),))
        return cur.rowcount > 0

    def purge_expired(self) -> int:
        cur = self.db.execute("DELETE FROM sessions WHERE expires_at <= ?", (time.time(),))
        return cur.rowcount

    # ---------------------------------------------------------- API tokens
    def issue_token(
        self,
        user_id: Optional[int],
        name: str,
        expires_days: Optional[int] = None,
        actor: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        text = str(name or "").strip() or "api-token"
        token = "mvd_" + secrets.token_urlsafe(32)
        expires_at = time.time() + expires_days * 86400 if expires_days else None
        cur = self.db.execute(
            "INSERT INTO api_tokens(user_id, name, token_hash, created_at, expires_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (user_id, text, _token_hash(token), now_text(), expires_at),
        )
        self.audit("token.create", actor, text)
        return {"id": int(cur.lastrowid), "name": text, "token": token, "expires_at": expires_at}

    def resolve_token(self, token: str) -> Optional[Dict[str, Any]]:
        if not token:
            return None
        row = self.db.query_one("SELECT * FROM api_tokens WHERE token_hash = ?", (_token_hash(token),))
        if row is None or row["revoked"]:
            return None
        if row["expires_at"] is not None and float(row["expires_at"]) <= time.time():
            return None
        if row["user_id"] is None:
            return {"id": None, "username": "token", "role": "admin", "active": True,
                    "permissions": list(role_permissions("admin"))}
        user = self.get_user(int(row["user_id"]))
        if user is None or not user["active"]:
            return None
        self.db.execute(
            "UPDATE api_tokens SET last_used_at = ? WHERE id = ?", (now_text(), row["id"])
        )
        return user

    def list_tokens(self, user_id: Optional[int] = None) -> List[Dict[str, Any]]:
        if user_id is None:
            rows = self.db.query("SELECT * FROM api_tokens ORDER BY id")
        else:
            rows = self.db.query("SELECT * FROM api_tokens WHERE user_id = ? ORDER BY id", (user_id,))
        result = []
        for row in rows:
            result.append(
                {
                    "id": row["id"],
                    "user_id": row["user_id"],
                    "name": row["name"],
                    "created_at": row["created_at"],
                    "expires_at": row["expires_at"],
                    "revoked": bool(row["revoked"]),
                    "last_used_at": row["last_used_at"],
                }
            )
        return result

    def revoke_token(self, token_id: int, actor: Optional[Dict[str, Any]] = None) -> bool:
        cur = self.db.execute("UPDATE api_tokens SET revoked = 1 WHERE id = ?", (int(token_id),))
        if cur.rowcount:
            self.audit("token.revoke", actor, str(token_id))
        return cur.rowcount > 0

    # -------------------------------------------------------------- checks
    @staticmethod
    def can(user: Optional[Dict[str, Any]], permission: str) -> bool:
        if user is None:
            return False
        permissions = user.get("permissions")
        if permissions:
            if "*" in permissions:
                return True
            role = str(user.get("role") or "")
            if role in ROLES and permission in role_permissions(role):
                return True
            return permission in permissions
        role = str(user.get("role") or "readonly")
        if role not in ROLES:
            return False
        return permission in role_permissions(role)

    def authenticate_request(self, headers: Dict[str, str]) -> Optional[Dict[str, Any]]:
        """Resolve the acting user from Authorization/X-API-Key headers."""
        lowered = {str(k).lower(): v for k, v in (headers or {}).items()}
        bearer = ""
        authorization = lowered.get("authorization", "")
        if authorization.lower().startswith("bearer "):
            bearer = authorization[7:].strip()
        api_key = (lowered.get("x-api-key") or "").strip()
        candidate = bearer or api_key
        if not candidate:
            return None
        user = self.resolve_session(candidate)
        if user is not None:
            user = dict(user)
            user["auth_via"] = "session"
            return user
        user = self.resolve_token(candidate)
        if user is not None:
            user = dict(user)
            user["auth_via"] = "token"
            return user
        return None


__all__ = [
    "AuthError",
    "AuthManager",
    "MIN_PASSWORD_LENGTH",
    "PERMISSIONS",
    "ROLES",
    "hash_password",
    "normalize_role",
    "role_permissions",
    "verify_password",
]
