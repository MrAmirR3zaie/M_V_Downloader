"""SQLite storage layer for MediaVault.

This module is the single source of operational data for the server, web
dashboard, media library, authentication, scheduler, analytics, backups and
distributed workers.  Old JSON files (config, queue, history, feeds, sync jobs)
are copied into the database once, after a backup of each file is written.
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Optional, Sequence, Tuple, Union

from .config import Config, default_config_path
from .exceptions import MVDError

SCHEMA_VERSION = 1
DB_ENV = "MVD_DB_PATH"

SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    applied_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'user',
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    failed_attempts INTEGER NOT NULL DEFAULT 0,
    locked_until REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    expires_at REAL NOT NULL,
    ip TEXT,
    user_agent TEXT,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS api_tokens (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER,
    name TEXT NOT NULL,
    token_hash TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    expires_at REAL,
    revoked INTEGER NOT NULL DEFAULT 0,
    last_used_at TEXT,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS devices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    token_hash TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    last_seen TEXT,
    active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS downloads (
    id TEXT PRIMARY KEY,
    url TEXT NOT NULL,
    status TEXT NOT NULL,
    media_type TEXT,
    progress REAL NOT NULL DEFAULT 0,
    payload TEXT,
    created_at TEXT NOT NULL,
    finished_at TEXT,
    result TEXT
);
CREATE TABLE IF NOT EXISTS download_queue (
    id TEXT PRIMARY KEY,
    url TEXT NOT NULL,
    media_type TEXT NOT NULL DEFAULT 'video',
    kwargs TEXT NOT NULL DEFAULT '{}',
    priority INTEGER NOT NULL DEFAULT 0,
    scheduled_for TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    attempts INTEGER NOT NULL DEFAULT 0,
    path TEXT,
    error TEXT,
    added_at TEXT NOT NULL,
    finished_at TEXT,
    owner_id INTEGER
);
CREATE TABLE IF NOT EXISTS download_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    url TEXT,
    title TEXT,
    path TEXT,
    ok INTEGER NOT NULL DEFAULT 0,
    error TEXT,
    timestamp TEXT NOT NULL,
    media_type TEXT,
    size INTEGER,
    owner_id INTEGER
);
CREATE INDEX IF NOT EXISTS idx_history_time ON download_history(timestamp DESC);
CREATE TABLE IF NOT EXISTS media_files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    path TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    title TEXT,
    size INTEGER NOT NULL DEFAULT 0,
    duration REAL,
    width INTEGER,
    height INTEGER,
    fmt TEXT,
    codec TEXT,
    source TEXT,
    thumbnail TEXT,
    downloaded_at TEXT,
    added_at TEXT NOT NULL,
    updated_at TEXT,
    status TEXT NOT NULL DEFAULT 'ready',
    mtime REAL,
    owner_id INTEGER
);
CREATE INDEX IF NOT EXISTS idx_media_status ON media_files(status);
CREATE TABLE IF NOT EXISTS playlists (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    url TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS playlist_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    playlist_id INTEGER NOT NULL,
    url TEXT NOT NULL,
    title TEXT,
    position INTEGER NOT NULL DEFAULT 0,
    FOREIGN KEY (playlist_id) REFERENCES playlists(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS rss_feeds (
    id TEXT PRIMARY KEY,
    url TEXT NOT NULL,
    data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sync_jobs (
    id TEXT PRIMARY KEY,
    url TEXT,
    data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS conversion_jobs (
    id TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    preset TEXT,
    output TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    error TEXT,
    progress REAL NOT NULL DEFAULT 0,
    priority INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    finished_at TEXT,
    owner_id INTEGER
);
CREATE INDEX IF NOT EXISTS idx_conversion_status ON conversion_jobs(status);
CREATE TABLE IF NOT EXISTS conversion_profiles (
    name TEXT PRIMARY KEY,
    data TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    type TEXT NOT NULL,
    message TEXT,
    data TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS backup_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    path TEXT,
    size INTEGER,
    sha256 TEXT,
    kind TEXT,
    ok INTEGER NOT NULL DEFAULT 1,
    message TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER,
    username TEXT,
    action TEXT NOT NULL,
    target TEXT,
    ip TEXT,
    detail TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS workers (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    token_hash TEXT NOT NULL,
    url TEXT,
    status TEXT NOT NULL DEFAULT 'idle',
    last_seen REAL NOT NULL DEFAULT 0,
    capabilities TEXT
);
CREATE TABLE IF NOT EXISTS worker_jobs (
    id TEXT PRIMARY KEY,
    url TEXT NOT NULL,
    media_type TEXT NOT NULL DEFAULT 'video',
    kwargs TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'pending',
    worker_id TEXT,
    lease_until REAL,
    attempts INTEGER NOT NULL DEFAULT 0,
    priority INTEGER NOT NULL DEFAULT 0,
    result TEXT,
    error TEXT,
    created_at TEXT NOT NULL,
    finished_at TEXT,
    owner_id INTEGER
);
CREATE INDEX IF NOT EXISTS idx_worker_jobs_status ON worker_jobs(status);
CREATE TABLE IF NOT EXISTS oauth_tokens (
    provider TEXT PRIMARY KEY,
    token_data TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""

TABLES = (
    "users",
    "sessions",
    "api_tokens",
    "devices",
    "downloads",
    "download_queue",
    "download_history",
    "media_files",
    "playlists",
    "playlist_items",
    "rss_feeds",
    "sync_jobs",
    "conversion_jobs",
    "conversion_profiles",
    "settings",
    "events",
    "backup_history",
    "audit_log",
    "workers",
    "worker_jobs",
    "oauth_tokens",
)


def now_text() -> str:
    """Return the current local time as ``YYYY-MM-DD HH:MM:SS``."""
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def default_db_path() -> Path:
    """Return the platform-specific path of the SQLite database."""
    return default_config_path().parent / "mediavault.db"


def _json_loads(text: Any, fallback: Any = None) -> Any:
    if text in (None, ""):
        return fallback
    if isinstance(text, (dict, list)):
        return text
    try:
        return json.loads(str(text))
    except (TypeError, ValueError):
        return fallback


class Database:
    """Thread-safe SQLite wrapper with schema management and JSON migration."""

    def __init__(
        self,
        path: Optional[Union[str, os.PathLike[str]]] = None,
        *,
        migrate_json: bool = False,
        data_dir: Optional[Union[str, os.PathLike[str]]] = None,
    ):
        self.path = Path(path).expanduser() if path else default_db_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._local = threading.local()
        self._write_lock = threading.RLock()
        self.init_schema()
        self.migration: Optional[Dict[str, Any]] = None
        if migrate_json:
            source = Path(data_dir).expanduser() if data_dir else self.path.parent
            self.migration = self.migrate_json(source)

    # ------------------------------------------------------------ connections
    def connect(self) -> sqlite3.Connection:
        """Return a connection for the current thread."""
        existing = getattr(self._local, "conn", None)
        if existing is not None:
            return existing
        conn = sqlite3.connect(str(self.path), timeout=30.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 5000")
        try:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA synchronous = NORMAL")
        except sqlite3.DatabaseError:
            pass
        self._local.conn = conn
        return conn

    def close(self) -> None:
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            try:
                conn.close()
            finally:
                self._local.conn = None

    def init_schema(self) -> None:
        with self._write_lock:
            conn = self.connect()
            conn.executescript(SCHEMA)
            row = conn.execute("SELECT MAX(version) AS v FROM schema_migrations").fetchone()
            version = int(row["v"] or 0) if row else 0
            if version < SCHEMA_VERSION:
                conn.execute(
                    "INSERT OR REPLACE INTO schema_migrations(version, applied_at) VALUES (?, ?)",
                    (SCHEMA_VERSION, now_text()),
                )

    def schema_version(self) -> int:
        row = self.connect().execute("SELECT MAX(version) AS v FROM schema_migrations").fetchone()
        return int(row["v"] or 0) if row else 0

    # -------------------------------------------------------------- execution
    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Run several statements in one transaction; roll back on error."""
        with self._write_lock:
            conn = self.connect()
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
            except Exception:
                conn.execute("ROLLBACK")
                raise
            else:
                conn.execute("COMMIT")

    def execute(self, sql: str, params: Sequence[Any] = ()) -> sqlite3.Cursor:
        with self._write_lock:
            return self.connect().execute(sql, tuple(params))

    def executemany(self, sql: str, rows: Iterable[Sequence[Any]]) -> sqlite3.Cursor:
        with self._write_lock:
            return self.connect().executemany(sql, [tuple(r) for r in rows])

    def query(self, sql: str, params: Sequence[Any] = ()) -> List[Dict[str, Any]]:
        rows = self.connect().execute(sql, tuple(params)).fetchall()
        return [dict(row) for row in rows]

    def query_one(self, sql: str, params: Sequence[Any] = ()) -> Optional[Dict[str, Any]]:
        row = self.connect().execute(sql, tuple(params)).fetchone()
        return dict(row) if row else None

    def scalar(self, sql: str, params: Sequence[Any] = (), default: Any = None) -> Any:
        row = self.connect().execute(sql, tuple(params)).fetchone()
        if row is None:
            return default
        value = row[0]
        return default if value is None else value

    def table_counts(self) -> Dict[str, int]:
        counts: Dict[str, int] = {}
        for table in TABLES:
            try:
                counts[table] = int(self.scalar(f"SELECT COUNT(*) FROM {table}", default=0))
            except sqlite3.DatabaseError:
                counts[table] = 0
        return counts

    # --------------------------------------------------------------- settings
    def get_setting(self, key: str, default: Any = None) -> Any:
        row = self.query_one("SELECT value FROM settings WHERE key = ?", (key,))
        if row is None:
            return default
        return _json_loads(row["value"], default)

    def set_setting(self, key: str, value: Any) -> None:
        self.execute(
            "INSERT INTO settings(key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, json.dumps(value, ensure_ascii=False)),
        )

    def all_settings(self) -> Dict[str, Any]:
        return {
            row["key"]: _json_loads(row["value"])
            for row in self.query("SELECT key, value FROM settings ORDER BY key")
        }

    # ----------------------------------------------------------------- events
    def add_event(self, kind: str, message: str = "", data: Optional[Dict[str, Any]] = None) -> None:
        self.execute(
            "INSERT INTO events(type, message, data, created_at) VALUES (?, ?, ?, ?)",
            (kind, message, json.dumps(data or {}, ensure_ascii=False, default=str), now_text()),
        )

    def recent_events(self, limit: int = 50) -> List[Dict[str, Any]]:
        rows = self.query("SELECT * FROM events ORDER BY id DESC LIMIT ?", (int(limit),))
        for row in rows:
            row["data"] = _json_loads(row.get("data"), {})
        return rows

    # -------------------------------------------------------------- migration
    def migrate_json(
        self,
        source_dir: Optional[Union[str, os.PathLike[str]]] = None,
        *,
        backup: bool = True,
    ) -> Dict[str, Any]:
        """Import old JSON files into the database.

        Original files are never deleted.  With *backup* a copy is written to a
        ``migration-backup-<time>`` folder next to the database before import.
        The import is idempotent and runs in one transaction.
        """
        src = Path(source_dir).expanduser() if source_dir else self.path.parent
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        backup_dir = self.path.parent / f"migration-backup-{stamp}"
        report: Dict[str, Any] = {
            "ok": True,
            "source": str(src),
            "backup_dir": None,
            "files": {},
            "imported": {},
            "skipped": [],
            "errors": [],
            "at": now_text(),
        }

        candidates = {
            "config": src / "config.json",
            "queue": src / "queue.json",
            "feeds": src / "feeds.json",
            "sync": src / "sync_jobs.json",
            "history": src / "history.jsonl",
        }
        existing = {name: p for name, p in candidates.items() if p.is_file()}
        if backup and existing:
            backup_dir.mkdir(parents=True, exist_ok=True)
            for name, path in existing.items():
                try:
                    shutil.copy2(path, backup_dir / path.name)
                except OSError as exc:
                    report["errors"].append(f"backup {name}: {exc}")
                    report["ok"] = False
                    return report
            report["backup_dir"] = str(backup_dir)

        for name, path in candidates.items():
            if not path.is_file():
                report["files"][name] = "missing"
                continue
            report["files"][name] = str(path)

        # config -> settings table (only keys not already stored)
        if "config" in existing:
            try:
                data = json.loads(existing["config"].read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    with self.transaction() as conn:
                        count = 0
                        for key, value in data.items():
                            cur = conn.execute(
                                "INSERT OR IGNORE INTO settings(key, value) VALUES (?, ?)",
                                (str(key), json.dumps(value, ensure_ascii=False)),
                            )
                            count += cur.rowcount
                    report["imported"]["settings"] = count
                    report["skipped"].append(
                        f"settings: {len(data) - count} existing key(s) kept"
                    )
                else:
                    report["errors"].append("config.json is not a JSON object")
            except (OSError, json.JSONDecodeError) as exc:
                report["errors"].append(f"config: {exc}")

        # queue -> download_queue
        if "queue" in existing:
            try:
                data = json.loads(existing["queue"].read_text(encoding="utf-8"))
                items = data.get("items", []) if isinstance(data, dict) else data
                if not isinstance(items, list):
                    raise ValueError("queue items must be a list")
                count = 0
                with self.transaction() as conn:
                    for item in items:
                        if not isinstance(item, dict) or not item.get("url"):
                            continue
                        cur = conn.execute(
                            "INSERT OR IGNORE INTO download_queue"
                            "(id, url, media_type, kwargs, priority, scheduled_for, status, "
                            " attempts, path, error, added_at, finished_at, owner_id) "
                            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            (
                                str(item.get("id") or os.urandom(6).hex()),
                                str(item.get("url")),
                                str(item.get("media_type") or "video"),
                                json.dumps(item.get("kwargs") or {}, ensure_ascii=False),
                                int(item.get("priority") or 0),
                                item.get("scheduled_for"),
                                str(item.get("status") or "pending"),
                                int(item.get("attempts") or 0),
                                item.get("path"),
                                item.get("error"),
                                str(item.get("added_at") or now_text()),
                                item.get("finished_at"),
                                item.get("owner_id"),
                            ),
                        )
                        count += cur.rowcount
                report["imported"]["queue"] = count
            except (OSError, ValueError, json.JSONDecodeError) as exc:
                report["errors"].append(f"queue: {exc}")

        # history (JSON lines or JSON list) -> download_history
        if "history" in existing:
            try:
                rows: List[Dict[str, Any]] = []
                for line in existing["history"].read_text(encoding="utf-8").splitlines():
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        item = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(item, dict):
                        rows.append(item)
                count = 0
                with self.transaction() as conn:
                    for item in rows:
                        url = item.get("url")
                        stamp = str(item.get("timestamp") or now_text())
                        if conn.execute(
                            "SELECT 1 FROM download_history WHERE timestamp = ? AND url IS ?",
                            (stamp, url),
                        ).fetchone():
                            continue
                        conn.execute(
                            "INSERT INTO download_history"
                            "(url, title, path, ok, error, timestamp, media_type, size) "
                            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                            (
                                url,
                                item.get("title"),
                                item.get("path"),
                                1 if item.get("ok") else 0,
                                item.get("error"),
                                stamp,
                                item.get("media_type"),
                                item.get("size"),
                            ),
                        )
                        count += 1
                report["imported"]["history"] = count
            except OSError as exc:
                report["errors"].append(f"history: {exc}")

        # RSS feeds -> rss_feeds
        if "feeds" in existing:
            try:
                data = json.loads(existing["feeds"].read_text(encoding="utf-8"))
                items = data.get("feeds", data.get("items", [])) if isinstance(data, dict) else data
                count = 0
                with self.transaction() as conn:
                    for item in items or []:
                        if not isinstance(item, dict) or not item.get("url"):
                            continue
                        feed_id = str(item.get("id") or os.urandom(6).hex())
                        cur = conn.execute(
                            "INSERT OR IGNORE INTO rss_feeds(id, url, data) VALUES (?, ?, ?)",
                            (feed_id, str(item["url"]), json.dumps(item, ensure_ascii=False)),
                        )
                        count += cur.rowcount
                report["imported"]["rss_feeds"] = count
            except (OSError, ValueError, json.JSONDecodeError) as exc:
                report["errors"].append(f"feeds: {exc}")

        # sync jobs -> sync_jobs
        if "sync" in existing:
            try:
                data = json.loads(existing["sync"].read_text(encoding="utf-8"))
                items = data.get("jobs", data.get("items", [])) if isinstance(data, dict) else data
                count = 0
                with self.transaction() as conn:
                    for item in items or []:
                        if not isinstance(item, dict) or not item.get("url"):
                            continue
                        job_id = str(item.get("id") or os.urandom(6).hex())
                        cur = conn.execute(
                            "INSERT OR IGNORE INTO sync_jobs(id, url, data) VALUES (?, ?, ?)",
                            (job_id, str(item["url"]), json.dumps(item, ensure_ascii=False)),
                        )
                        count += cur.rowcount
                report["imported"]["sync_jobs"] = count
            except (OSError, ValueError, json.JSONDecodeError) as exc:
                report["errors"].append(f"sync: {exc}")

        report["ok"] = not report["errors"]
        report["counts"] = self.table_counts()
        self.set_setting("last_migration", report)
        self.add_event("db.migrate", "JSON migration finished", report["imported"])
        return report

    # -------------------------------------------------------------- backup
    def backup(self, target: Union[str, os.PathLike[str]]) -> Path:
        """Write a consistent copy of the database using SQLite's backup API."""
        destination = Path(target).expanduser()
        destination.parent.mkdir(parents=True, exist_ok=True)
        with self._write_lock:
            source = self.connect()
            dest = sqlite3.connect(str(destination))
            try:
                source.backup(dest)
                dest.execute("PRAGMA integrity_check")
            finally:
                dest.close()
        return destination

    def integrity_check(self) -> bool:
        """Return True when SQLite reports the database is healthy."""
        try:
            result = self.scalar("PRAGMA integrity_check", default="")
        except sqlite3.DatabaseError:
            return False
        return str(result).lower() == "ok"

    def restore(self, source: Union[str, os.PathLike[str]]) -> Dict[str, Any]:
        """Replace the live database content from a backup file.

        A safety copy of the current database is written next to it first.
        Only the tables in this schema are copied, inside one transaction.
        """
        src_path = Path(source).expanduser()
        if not src_path.is_file():
            raise MVDError(f"Backup file not found: {src_path}")
        source = sqlite3.connect(str(src_path))
        source.row_factory = sqlite3.Row
        try:
            check = source.execute("PRAGMA integrity_check").fetchone()
            if not check or str(check[0]).lower() != "ok":
                raise MVDError("Backup file failed the integrity check.")
            src_tables = {
                row[0]
                for row in source.execute("SELECT name FROM sqlite_master WHERE type='table'")
            }
            missing = [t for t in TABLES if t not in src_tables]
            if missing:
                raise MVDError(f"Backup is missing tables: {', '.join(missing)}")
            safety = self.path.with_name(self.path.name + ".before-restore")
            self.backup(safety)
            copied: Dict[str, int] = {}
            with self.transaction() as conn:
                conn.execute("PRAGMA foreign_keys = OFF")
                for table in TABLES:
                    conn.execute(f"DELETE FROM {table}")
                    rows = source.execute(f"SELECT * FROM {table}").fetchall()
                    if rows:
                        columns = list(rows[0].keys())
                        marks = ",".join("?" for _ in columns)
                        conn.executemany(
                            f"INSERT INTO {table}({','.join(columns)}) VALUES ({marks})",
                            [tuple(row[c] for c in columns) for row in rows],
                        )
                    copied[table] = len(rows)
            return {"ok": True, "restored": copied, "safety_copy": str(safety)}
        finally:
            source.close()


def open_database(
    path: Optional[Union[str, os.PathLike[str]]] = None,
    *,
    migrate: bool = True,
) -> Database:
    """Open the database from *path*, ``MVD_DB_PATH`` or the default path.

    When *migrate* is True and a legacy JSON file exists in the same folder as
    the database, the files are imported automatically (with a backup).
    """
    db_path = path or os.environ.get(DB_ENV) or None
    db = Database(db_path, migrate_json=False)
    if migrate:
        folder = db.path.parent
        legacy = [
            name
            for name in ("config.json", "queue.json", "feeds.json", "sync_jobs.json", "history.jsonl")
            if (folder / name).is_file()
        ]
        already = db.get_setting("last_migration", None) or {}
        missing = [name for name in legacy if already.get("files", {}).get(name.replace(".json", "").replace(".jsonl", "")) != str(folder / name)]
        if legacy and (not already or missing):
            db.migration = db.migrate_json(folder)
    return db


def config_from_db(db: Database, path: Optional[Union[str, os.PathLike[str]]] = None) -> Config:
    """Build a Config object and fill unknown keys from the settings table."""
    config = Config(path)
    stored = db.all_settings()
    updates = {k: v for k, v in stored.items() if k in config.as_dict()}
    if updates:
        config.update(updates, save=False)
    return config


__all__ = [
    "Database",
    "DB_ENV",
    "SCHEMA_VERSION",
    "TABLES",
    "config_from_db",
    "default_db_path",
    "now_text",
    "open_database",
]
