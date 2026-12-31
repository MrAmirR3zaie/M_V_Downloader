"""CLI parsers and handlers for the Phase 2 features."""

from __future__ import annotations

import getpass
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional

from .config import Config
from .exceptions import MVDError

PHASE2_COMMANDS = (
    "db",
    "users",
    "library",
    "direct",
    "schedule",
    "media",
    "conversions",
    "analytics",
    "dbbackup",
    "worker",
    "workers",
    "oauth",
    "torrent",
    "extractors",
)


def _print_json(data: Any) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2, default=str))


def _db_args(parser: Any) -> None:
    parser.add_argument("--db", help="SQLite database path (default: app data folder).")
    parser.add_argument("--json", action="store_true", help="Print JSON output.")


def add_phase2_parsers(sub: Any) -> None:
    db = sub.add_parser("db", help="Manage the SQLite database and migrate old JSON files.")
    db.add_argument("action", choices=["init", "info", "migrate", "backup", "restore", "check"], nargs="?", default="info")
    db.add_argument("--source", help="Folder with old JSON files for migrate.")
    db.add_argument("--output", help="Backup file for backup/restore.")
    _db_args(db)

    users = sub.add_parser("users", help="Manage user accounts, roles and API tokens.")
    users.add_argument(
        "action",
        choices=["list", "create", "delete", "disable", "enable", "role", "passwd", "token", "tokens", "revoke-token", "audit"],
        nargs="?",
        default="list",
    )
    users.add_argument("username", nargs="?")
    users.add_argument("--role", choices=["admin", "user", "readonly"])
    users.add_argument("--password", help="Password (not recommended on the command line).")
    users.add_argument("--password-env", help="Read the password from this environment variable.")
    users.add_argument("--name", default="cli-token", help="Token name.")
    users.add_argument("--id", type=int, help="Token id for revoke-token.")
    users.add_argument("--expires-days", type=int)
    users.add_argument("--limit", type=int, default=50)
    _db_args(users)

    library = sub.add_parser("library", help="Scan and manage the visual media library.")
    library.add_argument(
        "action",
        choices=["scan", "list", "search", "info", "cover", "rename", "delete", "refresh"],
        nargs="?",
        default="list",
    )
    library.add_argument("args", nargs="*", help="Folder (scan), item id or new name.")
    library.add_argument("--dir", help="Library folder (default: output_dir from config).")
    library.add_argument("--query")
    library.add_argument("--fmt")
    library.add_argument("--source")
    library.add_argument("--min-size", type=int)
    library.add_argument("--max-size", type=int)
    library.add_argument("--sort", default="added")
    library.add_argument("--order", default="desc")
    library.add_argument("--limit", type=int, default=50)
    library.add_argument("--thumbnails", action="store_true", help="Create covers during scan.")
    library.add_argument("--time", type=float, help="Cover frame time in seconds.")
    library.add_argument("--width", type=int, default=320)
    library.add_argument("--yes", action="store_true", help="Confirm deletion.")
    _db_args(library)

    direct = sub.add_parser("direct", help="Download a direct HTTP(S) link with parallel parts and resume.")
    direct.add_argument("url")
    direct.add_argument("-o", "--output-dir", default=".")
    direct.add_argument("--name", help="Saved file name.")
    direct.add_argument("--parts", type=int, default=4)
    direct.add_argument("--retries", type=int, default=3)
    direct.add_argument("--speed-limit", type=float, help="Bytes per second (0 = unlimited).")
    direct.add_argument("--checksum", help="Expected checksum (sha256/sha1/sha512).")
    direct.add_argument("--algo", default="sha256")
    direct.add_argument("--recover", action="store_true", help="Retry after network loss and resume.")
    direct.add_argument("--json", action="store_true")

    schedule = sub.add_parser("schedule", help="Time windows for automatic queue downloads.")
    schedule.add_argument("action", choices=["status", "check", "run", "set", "daemon"], nargs="?", default="status")
    schedule.add_argument("--windows", help='Windows text, e.g. "mon-fri 02:00-06:00; sat,sun 00:00-23:00"')
    schedule.add_argument("--tz", help="Time zone, e.g. Asia/Tehran.")
    schedule.add_argument("--enable", action="store_true")
    schedule.add_argument("--disable", action="store_true")
    schedule.add_argument("--concurrency", type=int)
    schedule.add_argument("--poll", type=float, default=5.0)
    schedule.add_argument("--once", action="store_true", help="With daemon: run one cycle and exit.")
    schedule.add_argument("--config-file", help="Use a custom config file.")
    _db_args(schedule)

    media = sub.add_parser("media", help="Scene detection, smart compress, covers and watermark cover.")
    media.add_argument(
        "action",
        choices=["scenes", "split", "silence", "compress", "cover", "delogo"],
        nargs="?",
        default="scenes",
    )
    media.add_argument("paths", nargs="*", help="Input files.")
    media.add_argument("--threshold", type=float, default=0.35)
    media.add_argument("--min-scene-len", type=float, default=1.0)
    media.add_argument("--profile", default="podcast")
    media.add_argument("--threshold-db", type=float)
    media.add_argument("--min-silence", type=float)
    media.add_argument("--preview", action="store_true")
    media.add_argument("--confirm-music-safe", action="store_true")
    media.add_argument("--no-loudnorm", action="store_true")
    media.add_argument("--out", help="Output file or folder.")
    media.add_argument("--x", type=int)
    media.add_argument("--y", type=int)
    media.add_argument("--w", type=int)
    media.add_argument("--h", type=int)
    media.add_argument("--start", type=float)
    media.add_argument("--end", type=float)
    media.add_argument("--format", default="jpg")
    media.add_argument("--width", type=int, default=1280)
    media.add_argument("--title")
    media.add_argument("--subtitle")
    media.add_argument("--time", type=float)
    media.add_argument("--json", action="store_true")

    conv = sub.add_parser("conversions", help="Persistent batch conversion queue with platform presets.")
    conv.add_argument(
        "action",
        choices=["add", "list", "run", "retry", "clear", "profiles", "save-profile"],
        nargs="?",
        default="list",
    )
    conv.add_argument("files", nargs="*")
    conv.add_argument("--preset", default="mp4_h264")
    conv.add_argument("--output-dir")
    conv.add_argument("--workers", type=int, default=1)
    conv.add_argument("--limit", type=int)
    conv.add_argument("--name")
    conv.add_argument("--ext")
    conv.add_argument("--args", dest="ffmpeg_args")
    conv.add_argument("--description", default="")
    conv.add_argument("--audio-only", action="store_true")
    _db_args(conv)

    analytics = sub.add_parser("analytics", help="Statistics and CSV/JSON reports from the database.")
    analytics.add_argument(
        "action",
        choices=["summary", "daily", "weekly", "monthly", "errors", "conversions", "export"],
        nargs="?",
        default="summary",
    )
    analytics.add_argument("--days", type=int, default=30)
    analytics.add_argument("--weeks", type=int, default=12)
    analytics.add_argument("--months", type=int, default=12)
    analytics.add_argument("--limit", type=int, default=10)
    analytics.add_argument("--report", default="daily")
    analytics.add_argument("--format", choices=["json", "csv"], default="json")
    analytics.add_argument("--output", help="Write the export to this file.")
    analytics.add_argument("--dir", help="Folder for disk usage (default: output_dir).")
    _db_args(analytics)

    dbbackup = sub.add_parser("dbbackup", help="Back up and restore the database and settings.")
    dbbackup.add_argument(
        "action",
        choices=["create", "list", "verify", "restore", "prune", "schedule"],
        nargs="?",
        default="create",
    )
    dbbackup.add_argument("path", nargs="?", help="Backup file for verify/restore.")
    dbbackup.add_argument("--dir", help="Backup folder.")
    dbbackup.add_argument("--retention", type=int, default=7)
    dbbackup.add_argument("--frequency", choices=["daily", "weekly"], default="daily")
    dbbackup.add_argument("--no-config", dest="restore_config", action="store_false", default=True)
    dbbackup.add_argument("--config-file", help="Config file to include in the backup.")
    _db_args(dbbackup)

    worker = sub.add_parser("worker", help="Run this computer as a distributed download worker.")
    worker.add_argument("--server", required=True, help="Central MediaVault server URL.")
    worker.add_argument("--token", required=True, help="Worker token from workers register.")
    worker.add_argument("--name", default="worker")
    worker.add_argument("--once", action="store_true", help="Run one job and exit.")
    worker.add_argument("--max-jobs", type=int, default=0)
    worker.add_argument("--poll", type=float, default=2.0)
    worker.add_argument("--json", action="store_true")

    workers = sub.add_parser("workers", help="Manage workers on a central server (admin token).")
    workers.add_argument("action", choices=["list", "register", "jobs", "submit", "cancel", "remove"], nargs="?", default="list")
    workers.add_argument("value", nargs="?", help="Worker name, job URL or id.")
    workers.add_argument("--server", required=True, help="Central MediaVault server URL.")
    workers.add_argument("--token", required=True, help="Admin API token or login session token.")
    workers.add_argument("--url", help="Worker URL for register.")
    workers.add_argument("--type", default="video", help="Media type for submit.")
    workers.add_argument("--priority", type=int, default=0)
    workers.add_argument("--json", action="store_true")

    oauth = sub.add_parser("oauth", help="Connect Google Drive or Dropbox with OAuth 2.0.")
    oauth.add_argument("action", choices=["status", "login", "revoke", "set-client"], nargs="?", default="status")
    oauth.add_argument("provider", nargs="?", choices=["google", "dropbox"])
    oauth.add_argument("--client-id")
    oauth.add_argument("--client-secret")
    oauth.add_argument("--port", type=int, default=0)
    oauth.add_argument("--timeout", type=float, default=300.0)
    oauth.add_argument("--no-browser", action="store_true")
    _db_args(oauth)

    torrent = sub.add_parser("torrent", help="Optional BitTorrent engine (needs libtorrent).")
    torrent.add_argument("action", choices=["add", "list", "status", "pause", "resume", "remove", "select", "limits"], nargs="?", default="list")
    torrent.add_argument("value", nargs="?", help="Magnet link, .torrent file or info hash.")
    torrent.add_argument("--dir", default=".")
    torrent.add_argument("--port", type=int, default=6881)
    torrent.add_argument("--download-limit", type=int)
    torrent.add_argument("--upload-limit", type=int, default=16)
    torrent.add_argument("--seed", action="store_true", help="Keep seeding after the download finishes.")
    torrent.add_argument("--files", help="Comma separated file indexes to download.")
    torrent.add_argument("--delete-files", action="store_true")
    torrent.add_argument("--json", action="store_true")

    extractors = sub.add_parser("extractors", help="List the installed site extractors.")
    extractors.add_argument("--json", action="store_true")


# --------------------------------------------------------------------- helpers
def _open_db(args: Any) -> Any:
    from .db import open_database

    return open_database(getattr(args, "db", None), migrate=True)


def _config_path(args: Any) -> Optional[str]:
    return getattr(args, "config_file", None)


def _password(args: Any, env_name: str = "MVD_NEW_PASSWORD") -> str:
    env = getattr(args, "password_env", None)
    if env:
        value = os.environ.get(env)
        if not value:
            raise MVDError(f"Environment variable {env} is not set.")
        return value
    if getattr(args, "password", None):
        return str(args.password)
    if not sys.stdin.isatty():
        raise MVDError("Pass --password, --password-env or run in a terminal.")
    first = getpass.getpass("Password: ")
    second = getpass.getpass("Repeat password: ")
    if first != second:
        raise MVDError("Passwords do not match.")
    return first


def _http(server: str, token: str, method: str, path: str, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    url = str(server).rstrip("/") + path
    data = json.dumps(payload or {}).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(
        url, data=data, method=method,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise MVDError(f"Server error {exc.code}: {body[:300]}") from exc
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise MVDError(f"Cannot reach server: {exc}") from exc


# -------------------------------------------------------------------- runners
def run_phase2(args: Any, config: Optional[Config], lang: str = "en") -> int:
    command = args.command
    if command == "db":
        return _run_db(args)
    if command == "users":
        return _run_users(args)
    if command == "library":
        return _run_library(args, config)
    if command == "direct":
        return _run_direct(args)
    if command == "schedule":
        return _run_schedule(args, config)
    if command == "media":
        return _run_media(args)
    if command == "conversions":
        return _run_conversions(args)
    if command == "analytics":
        return _run_analytics(args, config)
    if command == "dbbackup":
        return _run_dbbackup(args)
    if command == "worker":
        return _run_worker(args)
    if command == "workers":
        return _run_workers(args)
    if command == "oauth":
        return _run_oauth(args)
    if command == "torrent":
        return _run_torrent(args)
    if command == "extractors":
        from .extractors import ExtractorRegistry

        rows = ExtractorRegistry().describe()
        if args.json:
            _print_json(rows)
        else:
            for row in rows:
                print(f"{row['name']:12} priority={row['priority']}")
        return 0
    raise MVDError(f"Unknown command: {command}")


def _run_db(args: Any) -> int:
    from .db import TABLES

    action = args.action or "info"
    db = _open_db(args)
    if action == "init":
        result = {"ok": True, "path": str(db.path), "schema_version": db.schema_version(), "counts": db.table_counts()}
    elif action == "info":
        result = {
            "ok": True,
            "path": str(db.path),
            "schema_version": db.schema_version(),
            "counts": db.table_counts(),
            "last_migration": db.get_setting("last_migration"),
            "integrity": db.integrity_check(),
        }
    elif action == "migrate":
        source = Path(args.source).expanduser() if args.source else None
        result = db.migrate_json(source)
    elif action == "backup":
        target = Path(args.output).expanduser() if args.output else db.path.with_name("mediavault-backup.db")
        destination = db.backup(target)
        result = {"ok": True, "path": str(destination), "size": destination.stat().st_size}
    elif action == "restore":
        if not args.output:
            raise MVDError("db restore needs --output BACKUP.db")
        result = db.restore(args.output)
    else:  # check
        result = {"ok": db.integrity_check(), "path": str(db.path), "tables": list(TABLES)}
    if args.json:
        _print_json(result)
    else:
        if action == "info":
            print(f"Database : {result['path']}")
            print(f"Schema   : {result['schema_version']}")
            print(f"Integrity: {'ok' if result['integrity'] else 'FAILED'}")
            for table, count in result["counts"].items():
                if count:
                    print(f"  {table:20} {count}")
        elif action == "check":
            print("Integrity check:", "ok" if result["ok"] else "FAILED")
        elif action == "migrate":
            print("Migration:", "ok" if result.get("ok") else "finished with errors")
            print("Imported :", result.get("imported"))
            if result.get("backup_dir"):
                print("Backup   :", result["backup_dir"])
            for err in result.get("errors") or []:
                print("Error    :", err, file=sys.stderr)
        else:
            print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    return 0 if result.get("ok", True) else 1


def _run_users(args: Any) -> int:
    from .auth import AuthError, AuthManager

    db = _open_db(args)
    auth = AuthManager(db)
    action = args.action or "list"
    try:
        if action == "list":
            rows = auth.list_users()
            if args.json:
                _print_json(rows)
            else:
                print(f"{'id':<4} {'username':<20} {'role':<10} {'active':<7} created")
                for row in rows:
                    print(f"{row['id']:<4} {row['username']:<20} {row['role']:<10} {str(row['active']):<7} {row['created_at']}")
            return 0
        if action == "create":
            if not args.username:
                raise MVDError("users create needs a username")
            password = _password(args)
            user = auth.create_user(args.username, password, args.role or "user")
            print(f"User {user['username']} created with role {user['role']}.")
            return 0
        if action == "token":
            if not args.username:
                raise MVDError("users token needs a username")
            user = auth.get_user(args.username)
            if user is None:
                raise MVDError("User not found.")
            issued = auth.issue_token(user["id"], args.name, args.expires_days)
            print("Token (shown once):", issued["token"])
            return 0
        if action == "tokens":
            rows = auth.list_tokens()
            if args.json:
                _print_json(rows)
            else:
                for row in rows:
                    print(f"{row['id']:<4} user={row['user_id']} name={row['name']} revoked={row['revoked']} last_used={row['last_used_at']}")
            return 0
        if action == "revoke-token":
            if args.id is None:
                raise MVDError("users revoke-token needs --id")
            print("Revoked." if auth.revoke_token(args.id) else "Token not found.")
            return 0
        if action == "audit":
            rows = auth.audit_entries(args.limit)
            if args.json:
                _print_json(rows)
            else:
                for row in rows:
                    print(f"{row['created_at']} {row['username'] or '-':<12} {row['action']:<16} {row['target'] or ''} {row['detail'] or ''}")
            return 0
        if not args.username:
            raise MVDError(f"users {action} needs a username")
        if action == "delete":
            auth.delete_user(args.username)
            print("Deleted.")
        elif action == "disable":
            auth.set_active(args.username, False)
            print("Disabled.")
        elif action == "enable":
            auth.set_active(args.username, True)
            print("Enabled.")
        elif action == "role":
            if not args.role:
                raise MVDError("users role needs --role")
            auth.set_role(args.username, args.role)
            print("Role changed.")
        elif action == "passwd":
            auth.change_password(args.username, None, _password(args), actor={"role": "admin", "username": "cli"})
            print("Password changed.")
        return 0
    except AuthError as exc:
        raise MVDError(str(exc)) from exc


def _library_for(args: Any, config: Optional[Config]) -> Any:
    from .library import MediaLibrary

    folder = getattr(args, "dir", None) or (config.get("output_dir") if config else None) or "."
    return MediaLibrary(_open_db(args), folder)


def _run_library(args: Any, config: Optional[Config]) -> int:
    library = _library_for(args, config)
    action = args.action or "list"
    values = list(getattr(args, "args", []) or [])
    if action == "scan":
        folder = values[0] if values else getattr(args, "dir", None)
        report = library.scan(folder, thumbnails=bool(args.thumbnails))
        if args.json:
            _print_json(report)
        else:
            print(f"Added {report['added']}, updated {report['updated']}, unchanged {report['unchanged']}, missing {report['missing']}.")
            for error in report.get("errors") or []:
                print("Error:", error, file=sys.stderr)
        return 0
    if action == "refresh":
        changed = library.refresh()
        print(f"{changed} item(s) changed status.")
        return 0
    if action in ("list", "search"):
        result = library.items(
            query=getattr(args, "query", None) or (values[0] if values else None),
            fmt=getattr(args, "fmt", None), source=getattr(args, "source", None),
            min_size=getattr(args, "min_size", None), max_size=getattr(args, "max_size", None),
            sort=getattr(args, "sort", "added"), order=getattr(args, "order", "desc"),
            limit=int(getattr(args, "limit", 50) or 50),
        )
        if args.json:
            _print_json(result)
        else:
            for row in result["items"]:
                duration = f"{row['duration']:.0f}s" if row.get("duration") else "-"
                print(f"{row['id']:<5} {row['status']:<8} {row['fmt'] or '-':<5} {duration:<7} {int(row['size']):>12} {row['name']}")
            print(f"Total: {result['total']}")
        return 0
    if not values and action in ("info", "cover", "delete") or (action == "rename" and len(values) < 2):
        raise MVDError(f"library {action} needs an item id" + (" and a new name" if action == "rename" else ""))
    if not str(values[0]).isdigit():
        raise MVDError("Item id must be a number.")
    item_id = int(values[0])
    if action == "info":
        result = library.details(item_id)
        if args.json:
            _print_json(result)
        else:
            item = result["item"]
            for key, value in item.items():
                print(f"{key:15}: {value}")
            print(f"{'exists':15}: {result['exists']}")
        return 0
    if action == "cover":
        path = library.generate_thumbnail(item_id, position=getattr(args, "time", None), width=int(args.width or 320))
        print("Cover:", path)
        return 0
    if action == "rename":
        new_name = " ".join(values[1:])
        result = library.rename(item_id, new_name)
        print("Renamed:", result["item"]["path"])
        return 0
    if action == "delete":
        if not args.yes:
            raise MVDError("Deleting a file needs --yes. Nothing was deleted.")
        result = library.delete(item_id, confirm=True)
        print("Deleted:", result["path"] if result["deleted"] else "(row only; file was already missing)")
        return 0
    raise MVDError(f"Unknown library action: {action}")


def _run_direct(args: Any) -> int:
    from .direct import DirectDownloader, RecoveryManager

    if args.recover:
        manager = RecoveryManager(
            output_dir=args.output_dir, retries=args.retries,
            parts=args.parts, speed_limit=args.speed_limit,
        )
        result = manager.download(args.url, args.name, checksum=args.checksum, checksum_algo=args.algo)
    else:
        downloader = DirectDownloader(args.output_dir, parts=args.parts, retries=args.retries, speed_limit=args.speed_limit)
        result = downloader.download(args.url, args.name, checksum=args.checksum, checksum_algo=args.algo)
    if args.json:
        _print_json(result)
    else:
        print(f"OK: {result['path']} ({result['size']} bytes, {result['ranges']} part(s))")
    return 0


def _run_schedule(args: Any, config: Optional[Config]) -> int:
    from .scheduler import DownloadScheduler, describe_windows, is_within, parse_windows

    action = args.action or "status"
    db = _open_db(args)
    cfg = config or Config()
    stored_windows = cfg.get("schedule_windows") or []
    tz_name = cfg.get("schedule_timezone") or None
    if action == "set":
        if args.windows:
            windows = parse_windows(args.windows)
            cfg.update({"schedule_windows": windows})
            db.set_setting("schedule_windows", windows)
        if args.tz:
            cfg.update({"schedule_timezone": args.tz})
            db.set_setting("schedule_timezone", args.tz)
        if args.enable:
            cfg.update({"schedule_enabled": True})
            db.set_setting("schedule_enabled", True)
        if args.disable:
            cfg.update({"schedule_enabled": False})
            db.set_setting("schedule_enabled", False)
        if args.concurrency:
            cfg.update({"queue_concurrency": int(args.concurrency)})
            db.set_setting("queue_concurrency", int(args.concurrency))
        stored_windows = cfg.get("schedule_windows") or []
        tz_name = cfg.get("schedule_timezone") or None
    windows = parse_windows(stored_windows)
    status = {
        "ok": True,
        "enabled": bool(cfg.get("schedule_enabled", False)),
        "windows": windows,
        "description": describe_windows(windows),
        "timezone": tz_name,
        "active": is_within(windows, tz_name=tz_name) if windows else True,
        "concurrency": int(cfg.get("queue_concurrency") or 1),
    }
    if action in ("status", "set"):
        if args.json:
            _print_json(status)
        else:
            print("Enabled    :", status["enabled"])
            print("Windows    :", status["description"])
            print("Time zone  :", tz_name or "local")
            print("Inside now :", status["active"])
        return 0
    if action == "check":
        print("allowed" if status["active"] else "closed")
        return 0 if status["active"] else 1
    if action in ("run", "daemon"):
        from .downloader import MVDownloader
        from .queue import DownloadQueue

        queue = DownloadQueue(db=db)
        scheduler = DownloadScheduler(
            queue, lambda: MVDownloader(), windows=windows, tz_name=tz_name,
            concurrency=int(cfg.get("queue_concurrency") or 1),
            enabled=bool(cfg.get("schedule_enabled", True)) or action == "run",
            db=db, poll_seconds=float(args.poll or 5.0),
        )
        if action == "run" or args.once:
            report = scheduler.run_once(force=True)
            if args.json:
                _print_json(report)
            else:
                print("Ran:", report.get("ran", 0), "job(s)", "ok" if report.get("ok") else "")
            return 0 if report.get("ok", True) else 1
        scheduler.enabled = bool(cfg.get("schedule_enabled", False))
        print("Scheduler running. Press Ctrl+C to stop. Windows:", status["description"])
        scheduler.start()
        try:
            while scheduler.running:
                time.sleep(0.5)
        except KeyboardInterrupt:
            scheduler.stop()
        return 0
    raise MVDError(f"Unknown schedule action: {action}")


def _run_media(args: Any) -> int:
    from . import mediapro

    action = args.action or "scenes"
    paths = list(args.paths or [])
    if not paths:
        raise MVDError(f"media {action} needs at least one file")
    source = paths[0]
    if action == "scenes":
        result = mediapro.detect_scenes(source, threshold=args.threshold, min_scene_len=args.min_scene_len)
        if args.json:
            _print_json(result)
        else:
            print(f"Duration: {result['duration']}s, scenes: {len(result['scenes'])}")
            for scene in result["scenes"]:
                print(f"  #{scene['index'] + 1:<3} {scene['start']:>8.2f} - {scene['end']:>8.2f} ({scene['duration']:.2f}s)")
        return 0
    if action == "split":
        out_dir = args.out or str(Path(source).parent)
        outputs = mediapro.split_scenes(source, out_dir, threshold=args.threshold, min_scene_len=args.min_scene_len)
        for path in outputs:
            print("Scene:", path)
        return 0
    if action == "silence":
        result = mediapro.analyze_silence(
            source, profile=args.profile, threshold_db=args.threshold_db, min_silence=args.min_silence
        )
        if args.json:
            _print_json(result)
        else:
            print(f"Duration {result['duration']}s, silent {result['removable_seconds']}s in {len(result['silences'])} range(s)")
            for item in result["silences"]:
                print(f"  {item['start']:.2f} - {item['end']:.2f} ({item['duration']:.2f}s)")
        return 0
    if action == "compress":
        result = mediapro.smart_compress(
            source, args.out, profile=args.profile, threshold_db=args.threshold_db,
            min_silence=args.min_silence, preview=bool(args.preview) and not args.out,
            confirm_music_safe=bool(args.confirm_music_safe),
            loudnorm=False if args.no_loudnorm else None,
        )
        if args.json:
            _print_json(result)
        elif result.get("needs_confirmation"):
            print("Needs confirmation:", result.get("message"))
            print("Silent seconds:", result["removable_seconds"])
        elif result.get("preview"):
            print(f"Preview: {result['removable_seconds']}s removable, result would be {result['result_seconds']}s")
        else:
            print("Output:", result["dst"])
        return 0
    if action == "cover":
        result = mediapro.ThumbnailGenerator().generate(
            source, args.out, fmt=args.format, width=int(args.width or 1280),
            title=args.title, subtitle=args.subtitle, time_at=args.time,
        )
        if args.json:
            _print_json(result)
        else:
            print("Cover:", result["cover"])
        return 0
    if action == "delogo":
        if None in (args.x, args.y, args.w, args.h):
            raise MVDError("media delogo needs --x --y --w --h")
        if len(paths) > 1 or args.out and Path(args.out).is_dir():
            out_dir = Path(args.out).expanduser() if args.out else Path(source).parent
            rows = mediapro.remove_watermark_batch(
                paths, x=args.x, y=args.y, width=args.w, height=args.h, output_dir=out_dir,
                start=args.start, end=args.end,
            )
            if args.json:
                _print_json(rows)
            else:
                for row in rows:
                    print("OK:" if row["ok"] else "FAILED:", row["dst"] or row["error"])
            return 0 if all(row["ok"] for row in rows) else 1
        out = mediapro.remove_watermark(
            source, args.out, x=args.x, y=args.y, width=args.w, height=args.h,
            start=args.start, end=args.end,
        )
        print("Output:", out)
        return 0
    raise MVDError(f"Unknown media action: {action}")


def _run_conversions(args: Any) -> int:
    from . import presets as preset_lib
    from .mediapro import ConversionQueue

    queue = ConversionQueue(_open_db(args))
    action = args.action or "list"
    if action == "profiles":
        profiles = queue.list_profiles()
        if args.json:
            _print_json(profiles)
        else:
            for name, data in profiles.items():
                print(f"{name:<22} .{data.get('ext', '?'):<5} {data.get('description', '')}")
        return 0
    if action == "save-profile":
        if not args.name or not args.ext:
            raise MVDError("conversions save-profile needs --name and --ext")
        ffmpeg_args = [part.strip() for part in (args.ffmpeg_args or "").split(",") if part.strip()]
        definition = {
            "description": args.description,
            "ext": args.ext,
            "audio_only": bool(args.audio_only),
            "args": ffmpeg_args,
        }
        preset_lib.save_preset(args.name, definition)
        queue.save_profile(args.name, definition)
        print("Saved profile:", args.name)
        return 0
    if action == "add":
        if not args.files:
            raise MVDError("conversions add needs file paths")
        items = queue.add(args.files, args.preset, output_dir=args.output_dir)
        print(f"Queued {len(items)} job(s).")
        return 0
    if action == "run":
        results = queue.run(workers=int(args.workers or 1), limit=args.limit)
        if args.json:
            _print_json(results)
        else:
            for row in results:
                print(("OK: " + str(row.get("output"))) if row.get("ok") else ("FAILED: " + str(row.get("error"))))
        return 0 if all(row.get("ok") for row in results) else 1
    if action == "retry":
        print("Reset:", queue.retry_failed())
        return 0
    if action == "clear":
        print("Removed:", queue.clear())
        return 0
    jobs = queue.items(limit=200)
    if args.json:
        _print_json(jobs)
    else:
        for job in jobs:
            print(f"{job['id']} {job['status']:<9} {job['preset']:<16} {Path(job['source']).name} {job.get('error') or ''}")
    return 0


def _run_analytics(args: Any, config: Optional[Config]) -> int:
    from .analytics import Analytics

    folder = getattr(args, "dir", None) or (config.get("output_dir") if config else None)
    analytics = Analytics(_open_db(args), folder)
    action = args.action or "summary"
    if action == "summary":
        data = analytics.summary()
        if args.json:
            _print_json(data)
        else:
            print(f"Downloads    : {data['downloads_ok']} ok / {data['downloads_failed']} failed / {data['downloads_total']} total")
            print(f"Queue        : {data['queue']}")
            print(f"Bandwidth    : {data['bandwidth_bytes']} bytes")
            print(f"Library      : {data['media_files']} files, {data['media_bytes']} bytes")
            print(f"Conversions  : {data['conversions']}")
            if data.get("disk"):
                print(f"Disk free    : {data['disk']['free']} of {data['disk']['total']} bytes")
            for row in data.get("top_errors") or []:
                print(f"  error x{row['count']}: {row['error']}")
        return 0
    if action == "export":
        data = analytics.export(
            args.report if args.action == "export" else action, args.format,
            target=args.output, days=args.days, weeks=args.weeks, months=args.months, limit=args.limit,
        )
        if args.output:
            print("Wrote:", data["path"])
        else:
            print(data["content"])
        return 0
    kwargs: Dict[str, Any] = {"days": args.days, "weeks": args.weeks, "months": args.months, "limit": args.limit}
    data = analytics.report(action, **kwargs)
    if args.json:
        _print_json(data)
    else:
        for row in data:
            print("  ".join(f"{k}={v}" for k, v in row.items()))
    return 0


def _run_dbbackup(args: Any) -> int:
    from .backup import BackupManager

    db = _open_db(args)
    manager = BackupManager(
        db, config_path=_config_path(args), backup_dir=getattr(args, "dir", None),
        retention=int(args.retention or 7),
    )
    action = args.action or "create"
    if action == "create":
        result = manager.create(kind="manual")
        if args.json:
            _print_json(result)
        else:
            print("Backup:", result["path"], "verified" if result["verified"] else "FAILED")
        return 0 if result["ok"] else 1
    if action == "list":
        rows = manager.list(limit=100)
        if args.json:
            _print_json(rows)
        else:
            for row in rows:
                print(f"{row['created_at']} {row['kind']:<8} {'ok' if row['ok'] else 'FAILED':<6} {row['size'] or 0:>10} {row['path']}")
        return 0
    if action == "prune":
        removed = manager.prune()
        print(f"Removed {len(removed)} old backup(s).")
        return 0
    if action == "schedule":
        result = manager.run_scheduled(args.frequency)
        if args.json:
            _print_json(result)
        else:
            print("Created backup:" if result.get("created") else "No backup needed:", result.get("path") or result.get("reason"))
        return 0 if result.get("ok", True) else 1
    if not args.path:
        raise MVDError(f"dbbackup {action} needs a backup file path")
    if action == "verify":
        result = manager.verify(args.path)
        if args.json:
            _print_json(result)
        else:
            print("Backup is valid." if result["ok"] else "Backup has problems: " + "; ".join(result["errors"]))
        return 0 if result["ok"] else 1
    if action == "restore":
        result = manager.restore(args.path, restore_config=bool(args.restore_config))
        if args.json:
            _print_json(result)
        else:
            print("Restored:", result["restored"])
            print("Safety copy:", result["safety_copy"])
        return 0
    raise MVDError(f"Unknown dbbackup action: {action}")


def _run_worker(args: Any) -> int:
    from .workers import WorkerClient

    client = WorkerClient(
        args.server, args.token, name=args.name, poll_seconds=float(args.poll or 2.0)
    )
    print(f"Worker {args.name} connected to {args.server}")
    try:
        count = client.run(once=bool(args.once), max_jobs=int(args.max_jobs or 0))
    except KeyboardInterrupt:
        client.stop()
        count = 0
    if args.json:
        _print_json({"ok": True, "finished": count, "completed": client.completed, "failed": client.failed})
    else:
        print(f"Finished jobs: {count} (ok {client.completed}, failed {client.failed})")
    return 0 if client.failed == 0 else 1


def _run_workers(args: Any) -> int:
    action = args.action or "list"
    base = args.server
    token = args.token
    if action == "list":
        data = _http(base, token, "GET", "/api/workers")
    elif action == "register":
        data = _http(base, token, "POST", "/api/workers/register", {"name": args.value or "worker", "url": args.url})
    elif action == "jobs":
        data = _http(base, token, "GET", "/api/workers/jobs")
    elif action == "submit":
        if not args.value:
            raise MVDError("workers submit needs a URL")
        data = _http(base, token, "POST", "/api/workers/jobs", {"url": args.value, "media_type": args.type, "priority": args.priority})
    elif action == "cancel":
        if not args.value:
            raise MVDError("workers cancel needs a job id")
        data = _http(base, token, "POST", f"/api/workers/jobs/{args.value}/cancel", {})
    else:  # remove
        if not args.value:
            raise MVDError("workers remove needs a worker id")
        data = _http(base, token, "DELETE", f"/api/workers/{args.value}")
    if args.json:
        _print_json(data)
    else:
        items = data.get("items") if isinstance(data, dict) else None
        if items is not None:
            for item in items:
                print("  ".join(f"{k}={v}" for k, v in item.items() if k not in ("result", "kwargs")))
        elif data.get("token"):
            print("Worker id:", data.get("id"))
            print("Token (shown once):", data["token"])
        else:
            print(json.dumps(data, ensure_ascii=False, default=str))
    return 0 if data.get("ok", True) else 1


def _run_oauth(args: Any) -> int:
    from .oauth import OAuthManager, authorize_interactive

    action = args.action or "status"
    provider = args.provider or "google"
    db = _open_db(args)
    manager = OAuthManager(db, provider)
    if action == "status":
        status = manager.status()
        if args.json:
            _print_json(status)
        else:
            print("Provider  :", status["label"])
            print("Configured:", status["configured"])
            print("Authorized:", status["authorized"])
            print("Encrypted :", status["encrypted_at_rest"])
            print("Client env:", ", ".join(status["client_env"]))
        return 0
    if action == "set-client":
        if not args.client_id:
            raise MVDError("oauth set-client needs --client-id")
        manager.set_credentials(args.client_id, args.client_secret)
        print("Saved client settings for", provider)
        return 0
    if action == "revoke":
        result = manager.revoke()
        if args.json:
            _print_json(result)
        else:
            print("Disconnected", provider)
        return 0
    if action == "login":
        status = authorize_interactive(
            db, provider, port=int(args.port or 0), timeout=float(args.timeout or 300.0),
            open_browser=not args.no_browser,
        )
        if args.json:
            _print_json(status)
        else:
            print("Connected:", status["label"])
        return 0
    raise MVDError(f"Unknown oauth action: {action}")


def _run_torrent(args: Any) -> int:
    from .torrent import TorrentEngine, torrent_available

    if not torrent_available():
        raise MVDError(
            "Torrent support needs the optional 'libtorrent' package. "
            "Install it with: pip install 'mediavault[torrent]'"
        )
    engine = TorrentEngine(
        args.dir, listen_port=int(args.port or 6881),
        download_limit_kbps=args.download_limit, upload_limit_kbps=int(args.upload_limit or 0),
        seed_after_finish=bool(args.seed),
    )
    action = args.action or "list"
    result: Any
    if action == "list":
        result = engine.list()
    elif action == "add":
        if not args.value:
            raise MVDError("torrent add needs a magnet link or .torrent file")
        if args.value.startswith("magnet:"):
            result = engine.add_magnet(args.value)
        else:
            result = engine.add_torrent_file(args.value)
    elif not args.value:
        raise MVDError(f"torrent {action} needs an info hash")
    elif action == "status":
        result = engine.status(args.value)
    elif action == "pause":
        result = engine.pause(args.value)
    elif action == "resume":
        result = engine.resume(args.value)
    elif action == "remove":
        result = engine.remove(args.value, delete_files=bool(args.delete_files))
    elif action == "select":
        if args.files is None:
            raise MVDError("torrent select needs --files 0,1,2")
        indexes = [int(part) for part in args.files.split(",") if part.strip()]
        result = engine.select_files(args.value, indexes)
    else:  # limits
        result = engine.set_speed_limits(args.download_limit, args.upload_limit)
    if args.json:
        _print_json(result)
    else:
        rows = result if isinstance(result, list) else [result]
        for row in rows:
            if isinstance(row, dict):
                print("  ".join(f"{k}={v}" for k, v in row.items() if k != "files"))
            else:
                print(row)
    return 0


__all__ = ["PHASE2_COMMANDS", "add_phase2_parsers", "run_phase2"]
