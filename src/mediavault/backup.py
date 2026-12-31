"""Backup and restore for the database and settings, with retention policy."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import threading
import time
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

from .config import default_config_path
from .db import Database, now_text
from .exceptions import MVDError

BACKUP_PREFIX = "mediavault-backup-"
BACKUP_SUFFIX = ".zip"


def _sha256_file(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            hasher.update(block)
    return hasher.hexdigest()


class BackupManager:
    """Create, verify, restore and rotate backups of MediaVault data."""

    def __init__(
        self,
        db: Database,
        *,
        config_path: Optional[Union[str, os.PathLike[str]]] = None,
        backup_dir: Optional[Union[str, os.PathLike[str]]] = None,
        retention: int = 7,
    ):
        self.db = db
        self.config_path = Path(config_path).expanduser() if config_path else default_config_path()
        self.backup_dir = Path(backup_dir).expanduser() if backup_dir else db.path.parent / "backups"
        self.retention = max(0, int(retention))

    # ---------------------------------------------------------------- create
    def create(self, kind: str = "manual", label: Optional[str] = None) -> Dict[str, Any]:
        """Write one verified backup archive and return its info.

        The live database is copied with SQLite's online backup API, so the
        archive never contains a half-written database.
        """
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        suffix = f"-{label}" if label else ""
        target = self.backup_dir / f"{BACKUP_PREFIX}{stamp}-{kind}{suffix}{BACKUP_SUFFIX}"
        counter = 1
        while target.exists():
            target = self.backup_dir / f"{BACKUP_PREFIX}{stamp}-{kind}{suffix}-{counter}{BACKUP_SUFFIX}"
            counter += 1
        temp_dir = Path(tempfile.mkdtemp(prefix="mvd-backup-"))
        try:
            snapshot = temp_dir / "mediavault.db"
            self.db.backup(snapshot)
            files: Dict[str, Dict[str, Any]] = {}
            files["mediavault.db"] = {
                "size": snapshot.stat().st_size,
                "sha256": _sha256_file(snapshot),
            }
            config_file = None
            if self.config_path.is_file():
                config_file = temp_dir / "config.json"
                shutil.copy2(self.config_path, config_file)
                files["config.json"] = {
                    "size": config_file.stat().st_size,
                    "sha256": _sha256_file(config_file),
                }
            manifest = {
                "format": "mediavault-backup",
                "version": 1,
                "created_at": now_text(),
                "kind": kind,
                "label": label,
                "schema_version": self.db.schema_version(),
                "counts": self.db.table_counts(),
                "files": files,
            }
            manifest_file = temp_dir / "manifest.json"
            manifest_file.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
            with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                archive.write(manifest_file, "manifest.json")
                archive.write(snapshot, "mediavault.db")
                if config_file is not None:
                    archive.write(config_file, "config.json")
            try:
                os.chmod(target, 0o600)
            except OSError:
                pass
            sha = _sha256_file(target)
            check = self.verify(target)
            ok = bool(check["ok"])
            self.db.execute(
                "INSERT INTO backup_history(path, size, sha256, kind, ok, message, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    str(target), target.stat().st_size, sha, kind, 1 if ok else 0,
                    "ok" if ok else "; ".join(check.get("errors") or []), now_text(),
                ),
            )
            self.db.add_event("backup.create", f"Backup {kind}", {"path": str(target), "ok": ok})
            result = {
                "ok": ok,
                "path": str(target),
                "size": target.stat().st_size,
                "sha256": sha,
                "kind": kind,
                "verified": ok,
                "errors": check.get("errors") or [],
            }
            if ok:
                result["pruned"] = self.prune()
            return result
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

    # ---------------------------------------------------------------- verify
    def verify(self, path: Union[str, os.PathLike[str]]) -> Dict[str, Any]:
        """Check archive hashes, manifest fields and SQLite integrity."""
        archive_path = Path(path).expanduser()
        result: Dict[str, Any] = {"ok": False, "path": str(archive_path), "errors": [], "files": [], "manifest": None}
        if not archive_path.is_file():
            result["errors"].append("Backup file not found")
            return result
        temp_dir = Path(tempfile.mkdtemp(prefix="mvd-verify-"))
        try:
            try:
                with zipfile.ZipFile(archive_path) as archive:
                    names = archive.namelist()
                    if "manifest.json" not in names or "mediavault.db" not in names:
                        result["errors"].append("Archive is missing manifest.json or mediavault.db")
                        return result
                    archive.extractall(temp_dir)
            except (zipfile.BadZipFile, OSError) as exc:
                result["errors"].append(f"Cannot open archive: {exc}")
                return result
            try:
                manifest = json.loads((temp_dir / "manifest.json").read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                result["errors"].append(f"Bad manifest: {exc}")
                return result
            result["manifest"] = manifest
            if manifest.get("format") != "mediavault-backup":
                result["errors"].append("Unknown backup format")
            for name, meta in (manifest.get("files") or {}).items():
                file_path = temp_dir / name
                if not file_path.is_file():
                    result["errors"].append(f"Missing file in archive: {name}")
                    continue
                digest = _sha256_file(file_path)
                if digest != meta.get("sha256"):
                    result["errors"].append(f"Hash mismatch for {name}")
                else:
                    result["files"].append(name)
            db_file = temp_dir / "mediavault.db"
            if db_file.is_file():
                import sqlite3

                try:
                    conn = sqlite3.connect(str(db_file))
                    try:
                        check = conn.execute("PRAGMA integrity_check").fetchone()
                        if not check or str(check[0]).lower() != "ok":
                            result["errors"].append("SQLite integrity check failed")
                        tables = {
                            row[0]
                            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
                        }
                        required = {"users", "download_history", "media_files", "settings"}
                        missing = sorted(required - tables)
                        if missing:
                            result["errors"].append("Missing tables: " + ", ".join(missing))
                    finally:
                        conn.close()
                except sqlite3.DatabaseError as exc:
                    result["errors"].append(f"SQLite error: {exc}")
            result["ok"] = not result["errors"]
            return result
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

    # --------------------------------------------------------------- restore
    def restore(
        self,
        path: Union[str, os.PathLike[str]],
        *,
        restore_config: bool = True,
    ) -> Dict[str, Any]:
        """Verify *path* and restore database and (optionally) settings."""
        check = self.verify(path)
        if not check["ok"]:
            raise MVDError("Backup check failed: " + "; ".join(check.get("errors") or []))
        archive_path = Path(path).expanduser()
        temp_dir = Path(tempfile.mkdtemp(prefix="mvd-restore-"))
        try:
            with zipfile.ZipFile(archive_path) as archive:
                archive.extractall(temp_dir)
            restored = self.db.restore(temp_dir / "mediavault.db")
            config_note = None
            if restore_config and (temp_dir / "config.json").is_file() and self.config_path.parent.exists():
                safety = self.config_path.with_name(self.config_path.name + ".before-restore")
                if self.config_path.is_file():
                    shutil.copy2(self.config_path, safety)
                shutil.copy2(temp_dir / "config.json", self.config_path)
                config_note = str(self.config_path)
            self.db.execute(
                "INSERT INTO backup_history(path, size, sha256, kind, ok, message, created_at) "
                "VALUES (?, ?, ?, 'restore', 1, ?, ?)",
                (str(archive_path), archive_path.stat().st_size, _sha256_file(archive_path), "restored", now_text()),
            )
            self.db.add_event("backup.restore", "Backup restored", {"path": str(archive_path)})
            return {
                "ok": True,
                "path": str(archive_path),
                "restored": restored.get("restored"),
                "safety_copy": restored.get("safety_copy"),
                "config_restored": config_note,
            }
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

    # ------------------------------------------------------------------ list
    def list(self, limit: int = 50) -> List[Dict[str, Any]]:
        rows = self.db.query("SELECT * FROM backup_history ORDER BY id DESC LIMIT ?", (int(limit),))
        for row in rows:
            row["exists"] = Path(str(row.get("path") or "")).is_file()
        return rows

    # ----------------------------------------------------------------- prune
    def prune(self, keep: Optional[int] = None) -> List[str]:
        """Delete old automatic/manual archives beyond the retention count."""
        keep_count = self.retention if keep is None else max(0, int(keep))
        if not self.backup_dir.is_dir():
            return []
        archives = sorted(
            (
                path
                for path in self.backup_dir.glob(f"{BACKUP_PREFIX}*{BACKUP_SUFFIX}")
                if path.is_file()
            ),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        removed: List[str] = []
        for path in archives[keep_count:]:
            try:
                path.unlink()
                removed.append(str(path))
            except OSError:
                continue
        if removed:
            self.db.add_event("backup.prune", f"Removed {len(removed)} old backup(s)", {"removed": removed})
        return removed

    # -------------------------------------------------------------- schedule
    def last_auto(self, kind: str = "auto") -> Optional[Dict[str, Any]]:
        return self.db.query_one(
            "SELECT * FROM backup_history WHERE kind = ? AND ok = 1 ORDER BY id DESC LIMIT 1",
            (kind,),
        )

    def run_scheduled(self, frequency: str = "daily", *, force: bool = False) -> Dict[str, Any]:
        """Create an automatic backup if the period passed.  No-op otherwise."""
        frequency = str(frequency or "daily").lower()
        if frequency not in ("daily", "weekly"):
            raise MVDError("Backup frequency must be daily or weekly.")
        last = self.last_auto()
        now = datetime.now()
        due = True
        if last and not force:
            try:
                last_time = datetime.strptime(str(last["created_at"]), "%Y-%m-%d %H:%M:%S")
            except ValueError:
                last_time = None
            if last_time is not None:
                if frequency == "daily":
                    due = last_time.date() < now.date()
                else:
                    due = (now.date() - last_time.date()).days >= 7
        if not due:
            return {
                "ok": True,
                "created": False,
                "reason": "already backed up in this period",
                "last": last.get("created_at") if last else None,
            }
        result = self.create(kind="auto")
        result["created"] = True
        result["frequency"] = frequency
        return result


class BackupScheduler:
    """Background thread that checks the backup schedule."""

    def __init__(
        self,
        manager: BackupManager,
        frequency: str = "daily",
        *,
        poll_seconds: float = 3600.0,
        on_error: Optional[Any] = None,
    ):
        self.manager = manager
        self.frequency = frequency
        self.poll_seconds = max(1.0, float(poll_seconds))
        self.on_error = on_error
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.last_result: Optional[Dict[str, Any]] = None

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def start(self) -> None:
        if self.running:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="mediavault-backup")
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=timeout)
            self._thread = None

    def run_once(self) -> Dict[str, Any]:
        try:
            self.last_result = self.manager.run_scheduled(self.frequency)
        except Exception as exc:
            self.last_result = {"ok": False, "error": str(exc)}
            if self.on_error:
                try:
                    self.on_error(exc)
                except Exception:
                    pass
        return self.last_result or {}

    def _loop(self) -> None:
        while not self._stop.is_set():
            self.run_once()
            self._stop.wait(self.poll_seconds)


__all__ = ["BACKUP_PREFIX", "BackupManager", "BackupScheduler"]
