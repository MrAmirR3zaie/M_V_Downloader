"""Visual media library backed by SQLite and ffprobe/ffmpeg."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import urllib.parse
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple, Union

from .db import Database, now_text
from .exceptions import MVDError
from .utils import find_ffmpeg

VIDEO_EXTENSIONS = {
    ".mp4", ".mkv", ".webm", ".mov", ".avi", ".flv", ".m4v", ".ts", ".wmv", ".mpg", ".mpeg", ".3gp", ".ogv",
}
AUDIO_EXTENSIONS = {".mp3", ".m4a", ".aac", ".wav", ".flac", ".ogg", ".opus", ".wma", ".aiff", ".alac"}
MEDIA_EXTENSIONS = VIDEO_EXTENSIONS | AUDIO_EXTENSIONS
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}

SITE_HOSTS = {
    "youtube.com": "youtube",
    "youtu.be": "youtube",
    "instagram.com": "instagram",
    "tiktok.com": "tiktok",
    "twitter.com": "x",
    "x.com": "x",
    "spotify.com": "spotify",
    "soundcloud.com": "soundcloud",
    "vimeo.com": "vimeo",
    "twitch.tv": "twitch",
}

SORT_COLUMNS = {
    "name": "name",
    "title": "title",
    "date": "downloaded_at",
    "added": "added_at",
    "size": "size",
    "duration": "duration",
    "format": "fmt",
    "source": "source",
}


def detect_site(url: Optional[str]) -> str:
    """Return a short site name from a URL, or ``local``."""
    if not url:
        return "local"
    try:
        host = urllib.parse.urlparse(str(url)).hostname or ""
    except ValueError:
        return "local"
    host = host.lower().split(":")[0]
    for domain, name in SITE_HOSTS.items():
        if host == domain or host.endswith("." + domain):
            return name
    return host.replace("www.", "") or "local"


def _probe_binary(ffmpeg_location: Optional[str] = None) -> Optional[str]:
    if ffmpeg_location:
        candidate = Path(ffmpeg_location)
        if candidate.is_dir():
            candidate = candidate / "ffprobe"
        if candidate.is_file():
            return str(candidate)
    ffmpeg = find_ffmpeg()
    if ffmpeg:
        suffix = ".exe" if str(ffmpeg).lower().endswith(".exe") else ""
        sibling = Path(ffmpeg).with_name("ffprobe" + suffix)
        if sibling.is_file():
            return str(sibling)
    return shutil.which("ffprobe")


def probe_media(path: Union[str, os.PathLike[str]], ffmpeg_location: Optional[str] = None) -> Dict[str, Any]:
    """Read duration, resolution, codec and format of a media file."""
    file_path = Path(path).expanduser()
    result: Dict[str, Any] = {
        "path": str(file_path),
        "size": file_path.stat().st_size if file_path.is_file() else 0,
        "duration": None,
        "width": None,
        "height": None,
        "fmt": file_path.suffix.lower().lstrip(".") or None,
        "codec": None,
        "audio_codec": None,
        "probed": False,
    }
    ffprobe = _probe_binary(ffmpeg_location)
    if not ffprobe or not file_path.is_file():
        return result
    command = [
        ffprobe, "-v", "error", "-print_format", "json",
        "-show_format", "-show_streams", str(file_path),
    ]
    try:
        completed = subprocess.run(command, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return result
    if completed.returncode != 0:
        return result
    try:
        data = json.loads(completed.stdout or "{}")
    except ValueError:
        return result
    fmt = data.get("format") or {}
    streams = data.get("streams") or []
    duration = fmt.get("duration")
    if duration is not None:
        try:
            result["duration"] = float(duration)
        except (TypeError, ValueError):
            pass
    format_name = str(fmt.get("format_name") or "")
    if format_name:
        result["fmt"] = file_path.suffix.lower().lstrip(".") or format_name.split(",")[0]
    for stream in streams:
        kind = stream.get("codec_type")
        if kind == "video" and result["width"] is None:
            result["width"] = int(stream.get("width") or 0) or None
            result["height"] = int(stream.get("height") or 0) or None
            result["codec"] = stream.get("codec_name")
            if result["duration"] is None and stream.get("duration"):
                try:
                    result["duration"] = float(stream["duration"])
                except (TypeError, ValueError):
                    pass
        elif kind == "audio" and result["audio_codec"] is None:
            result["audio_codec"] = stream.get("codec_name")
    if result["codec"] is None and result["audio_codec"]:
        result["codec"] = result["audio_codec"]
    result["probed"] = True
    return result


class MediaLibrary:
    """Keep the database in sync with media files on disk."""

    def __init__(
        self,
        db: Database,
        output_dir: Optional[Union[str, os.PathLike[str]]] = None,
        *,
        thumbnails_dir: Optional[Union[str, os.PathLike[str]]] = None,
        ffmpeg_location: Optional[str] = None,
    ):
        self.db = db
        self.output_dir = Path(output_dir).expanduser().resolve() if output_dir else None
        self.thumbnails_dir = (
            Path(thumbnails_dir).expanduser()
            if thumbnails_dir
            else db.path.parent / "thumbnails"
        )
        self.ffmpeg_location = ffmpeg_location

    # ------------------------------------------------------------------ scan
    def _iter_media(self, root: Path, recursive: bool = True) -> Iterable[Path]:
        if recursive:
            for base, dirs, files in os.walk(root):
                dirs[:] = sorted(d for d in dirs if not d.startswith("."))
                for name in sorted(files):
                    path = Path(base) / name
                    if path.suffix.lower() in MEDIA_EXTENSIONS:
                        yield path
        else:
            for path in sorted(root.iterdir()):
                if path.is_file() and path.suffix.lower() in MEDIA_EXTENSIONS:
                    yield path

    def _history_sources(self) -> Dict[str, str]:
        rows = self.db.query(
            "SELECT path, url FROM download_history WHERE path IS NOT NULL ORDER BY id DESC"
        )
        sources: Dict[str, str] = {}
        for row in rows:
            path = str(row.get("path") or "")
            if path and path not in sources:
                sources[path] = detect_site(row.get("url"))
        return sources

    def scan(
        self,
        directory: Optional[Union[str, os.PathLike[str]]] = None,
        *,
        recursive: bool = True,
        thumbnails: bool = False,
        prune_missing: bool = True,
        progress: Optional[Any] = None,
    ) -> Dict[str, Any]:
        """Find media files in *directory* and add or update them in the DB."""
        root = Path(directory).expanduser().resolve() if directory else self.output_dir
        if root is None:
            raise MVDError("No library directory is set.")
        if not root.is_dir():
            raise MVDError(f"Library folder not found: {root}")
        self.output_dir = root if self.output_dir is None else self.output_dir
        sources = self._history_sources()
        report = {"ok": True, "root": str(root), "added": 0, "updated": 0, "unchanged": 0, "missing": 0, "errors": []}
        seen: set[str] = set()
        for path in self._iter_media(root, recursive):
            if progress:
                try:
                    progress(str(path))
                except Exception:
                    pass
            try:
                stat = path.stat()
                key = str(path)
                seen.add(key)
                row = self.db.query_one("SELECT * FROM media_files WHERE path = ?", (key,))
                if row and row.get("mtime") == stat.st_mtime and row.get("size") == stat.st_size:
                    if row.get("status") == "missing":
                        self.db.execute(
                            "UPDATE media_files SET status = 'ready', updated_at = ? WHERE id = ?",
                            (now_text(), row["id"]),
                        )
                    report["unchanged"] += 1
                    continue
                info = probe_media(path, self.ffmpeg_location)
                source = sources.get(key) or sources.get(str(path.resolve())) or "local"
                stamp = now_text()
                if row:
                    self.db.execute(
                        "UPDATE media_files SET name = ?, size = ?, duration = ?, width = ?, height = ?, "
                        "fmt = ?, codec = ?, source = ?, status = 'ready', mtime = ?, updated_at = ? "
                        "WHERE id = ?",
                        (
                            path.name, stat.st_size, info.get("duration"), info.get("width"),
                            info.get("height"), info.get("fmt"), info.get("codec"), source,
                            stat.st_mtime, stamp, row["id"],
                        ),
                    )
                    report["updated"] += 1
                else:
                    self.db.execute(
                        "INSERT INTO media_files(path, name, title, size, duration, width, height, fmt, "
                        "codec, source, downloaded_at, added_at, updated_at, status, mtime) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'ready', ?)",
                        (
                            key, path.name, path.stem, stat.st_size, info.get("duration"),
                            info.get("width"), info.get("height"), info.get("fmt"), info.get("codec"),
                            source, stamp, stamp, stamp, stat.st_mtime,
                        ),
                    )
                    report["added"] += 1
                if thumbnails:
                    try:
                        self.generate_thumbnail(key)
                    except Exception as exc:
                        report["errors"].append(f"thumbnail {path.name}: {exc}")
            except OSError as exc:
                report["errors"].append(f"{path}: {exc}")
        if prune_missing:
            for row in self.db.query("SELECT id, path, status FROM media_files"):
                path = str(row["path"])
                if path in seen:
                    continue
                # Only mark files under the scanned folder as missing; other
                # entries may belong to a different library folder.
                try:
                    inside = Path(path).resolve() == root or root in Path(path).resolve().parents
                except OSError:
                    inside = False
                if inside and not Path(path).is_file() and row.get("status") != "missing":
                    self.db.execute(
                        "UPDATE media_files SET status = 'missing', updated_at = ? WHERE id = ?",
                        (now_text(), row["id"]),
                    )
                    report["missing"] += 1
        self.db.add_event("library.scan", "Library scan finished", report)
        return report

    def refresh(self, item_id: Optional[int] = None) -> int:
        """Mark files that vanished as missing and files that came back as ready."""
        rows = (
            self.db.query("SELECT id, path, status FROM media_files WHERE id = ?", (int(item_id),))
            if item_id is not None
            else self.db.query("SELECT id, path, status FROM media_files")
        )
        changed = 0
        for row in rows:
            status = "ready" if Path(str(row["path"])).is_file() else "missing"
            if status != row["status"]:
                self.db.execute(
                    "UPDATE media_files SET status = ?, updated_at = ? WHERE id = ?",
                    (status, now_text(), row["id"]),
                )
                changed += 1
        return changed

    # ----------------------------------------------------------------- query
    def items(
        self,
        *,
        query: Optional[str] = None,
        fmt: Optional[str] = None,
        source: Optional[str] = None,
        status: Optional[str] = None,
        min_size: Optional[int] = None,
        max_size: Optional[int] = None,
        min_duration: Optional[float] = None,
        max_duration: Optional[float] = None,
        date_from: Optional[str] = None,
        date_to: Optional[str] = None,
        sort: str = "added",
        order: str = "desc",
        limit: int = 100,
        offset: int = 0,
    ) -> Dict[str, Any]:
        """Search and filter library entries."""
        where: List[str] = []
        params: List[Any] = []
        if query:
            where.append("(name LIKE ? OR title LIKE ? OR path LIKE ?)")
            pattern = f"%{query}%"
            params.extend([pattern, pattern, pattern])
        if fmt:
            where.append("LOWER(fmt) = ?")
            params.append(str(fmt).lower().lstrip("."))
        if source:
            where.append("LOWER(source) = ?")
            params.append(str(source).lower())
        if status:
            where.append("status = ?")
            params.append(str(status))
        for column, op, value in (
            ("size", ">=", min_size),
            ("size", "<=", max_size),
            ("duration", ">=", min_duration),
            ("duration", "<=", max_duration),
            ("downloaded_at", ">=", date_from),
            ("downloaded_at", "<=", date_to),
        ):
            if value is not None:
                where.append(f"{column} {op} ?")
                params.append(value)
        clause = (" WHERE " + " AND ".join(where)) if where else ""
        column = SORT_COLUMNS.get(str(sort).lower(), "added_at") if sort not in SORT_COLUMNS.values() else sort
        direction = "ASC" if str(order).lower() == "asc" else "DESC"
        total = int(self.db.scalar(f"SELECT COUNT(*) FROM media_files{clause}", params, default=0))
        limit = max(1, min(1000, int(limit)))
        offset = max(0, int(offset))
        rows = self.db.query(
            f"SELECT * FROM media_files{clause} ORDER BY {column} {direction}, id DESC LIMIT ? OFFSET ?",
            params + [limit, offset],
        )
        return {"ok": True, "items": rows, "total": total, "limit": limit, "offset": offset}

    def get(self, item_id: int) -> Optional[Dict[str, Any]]:
        return self.db.query_one("SELECT * FROM media_files WHERE id = ?", (int(item_id),))

    def get_by_path(self, path: Union[str, os.PathLike[str]]) -> Optional[Dict[str, Any]]:
        resolved = str(Path(path).expanduser())
        row = self.db.query_one("SELECT * FROM media_files WHERE path = ?", (resolved,))
        if row is None:
            row = self.db.query_one(
                "SELECT * FROM media_files WHERE path = ?", (str(Path(path).expanduser().resolve()),)
            )
        return row

    def details(self, item_id: int) -> Dict[str, Any]:
        row = self.get(item_id)
        if row is None:
            raise MVDError("Library item not found.")
        info = probe_media(row["path"], self.ffmpeg_location)
        exists = Path(str(row["path"])).is_file()
        return {"ok": True, "item": row, "exists": exists, "probe": info}

    def facets(self) -> Dict[str, Any]:
        formats = [r["fmt"] for r in self.db.query("SELECT DISTINCT fmt FROM media_files WHERE fmt IS NOT NULL ORDER BY fmt")]
        sources = [r["source"] for r in self.db.query("SELECT DISTINCT source FROM media_files WHERE source IS NOT NULL ORDER BY source")]
        return {"formats": formats, "sources": sources}

    def stats(self) -> Dict[str, Any]:
        row = self.db.query_one(
            "SELECT COUNT(*) AS files, COALESCE(SUM(size), 0) AS total_size, "
            "COALESCE(SUM(duration), 0) AS total_duration, "
            "SUM(CASE WHEN status = 'missing' THEN 1 ELSE 0 END) AS missing "
            "FROM media_files"
        ) or {}
        return {
            "files": int(row.get("files") or 0),
            "total_size": int(row.get("total_size") or 0),
            "total_duration": float(row.get("total_duration") or 0),
            "missing": int(row.get("missing") or 0),
        }

    # ------------------------------------------------------------- thumbnails
    def generate_thumbnail(
        self,
        item_or_path: Union[int, str, os.PathLike[str]],
        *,
        position: Optional[float] = None,
        width: int = 320,
        fmt: str = "jpg",
    ) -> Optional[str]:
        """Create a cover image with ffmpeg and store its path in the DB."""
        row: Optional[Dict[str, Any]] = None
        if isinstance(item_or_path, int) or str(item_or_path).isdigit():
            row = self.get(int(item_or_path))
            if row is None:
                raise MVDError("Library item not found.")
            path = Path(row["path"])
        else:
            path = Path(item_or_path)
            row = self.get_by_path(path)
        if not path.is_file():
            raise MVDError(f"Media file not found: {path}")
        ffmpeg = None
        if self.ffmpeg_location:
            candidate = Path(self.ffmpeg_location).expanduser()
            if candidate.is_dir():
                candidate = candidate / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
            if candidate.is_file():
                ffmpeg = str(candidate)
        ffmpeg = ffmpeg or find_ffmpeg()
        if not ffmpeg:
            raise MVDError("ffmpeg is not installed. Run: mediavault update --ffmpeg")
        if position is None:
            duration = (row or {}).get("duration")
            if not duration:
                duration = probe_media(path, self.ffmpeg_location).get("duration")
            position = min(max(float(duration or 0) * 0.1, 0.0), 10.0) if duration else 1.0
        self.thumbnails_dir.mkdir(parents=True, exist_ok=True)
        key = __import__("hashlib").sha1(str(path.resolve()).encode("utf-8")).hexdigest()[:16]
        out = self.thumbnails_dir / f"{key}.{fmt}"
        command = [
            ffmpeg, "-y", "-v", "error", "-ss", f"{position:.2f}", "-i", str(path),
            "-frames:v", "1", "-vf", f"scale={int(width)}:-2", str(out),
        ]
        completed = subprocess.run(command, capture_output=True, text=True, timeout=120)
        if completed.returncode != 0 or not out.is_file():
            raise MVDError(f"Could not create thumbnail: {completed.stderr.strip()[:200]}")
        if row:
            self.db.execute(
                "UPDATE media_files SET thumbnail = ?, updated_at = ? WHERE id = ?",
                (str(out), now_text(), row["id"]),
            )
        return str(out)

    def set_thumbnail(self, item_id: int, image_path: Union[str, os.PathLike[str]]) -> str:
        row = self.get(item_id)
        if row is None:
            raise MVDError("Library item not found.")
        image = Path(image_path).expanduser()
        if not image.is_file() or image.suffix.lower() not in IMAGE_EXTENSIONS:
            raise MVDError("Cover must be a JPG, PNG or WebP image.")
        self.thumbnails_dir.mkdir(parents=True, exist_ok=True)
        target = self.thumbnails_dir / f"item-{int(item_id)}{image.suffix.lower()}"
        shutil.copy2(image, target)
        self.db.execute(
            "UPDATE media_files SET thumbnail = ?, updated_at = ? WHERE id = ?",
            (str(target), now_text(), int(item_id)),
        )
        return str(target)

    # ------------------------------------------------------------ file actions
    def rename(self, item_id: int, new_name: str) -> Dict[str, Any]:
        row = self.get(item_id)
        if row is None:
            raise MVDError("Library item not found.")
        old = Path(str(row["path"]))
        if not old.is_file():
            raise MVDError("File is missing on disk.")
        name = Path(str(new_name)).name.strip()
        if not name:
            raise MVDError("New name must not be empty.")
        if not Path(name).suffix:
            name = name + old.suffix
        target = old.with_name(name)
        if target == old:
            return {"ok": True, "item": row}
        if target.exists():
            raise MVDError(f"File already exists: {target.name}")
        old.rename(target)
        self.db.execute(
            "UPDATE media_files SET path = ?, name = ?, title = ?, updated_at = ? WHERE id = ?",
            (str(target), target.name, target.stem, now_text(), int(item_id)),
        )
        self.db.add_event("library.rename", f"{old.name} -> {target.name}", {"id": int(item_id)})
        return {"ok": True, "item": self.get(int(item_id))}

    def delete(self, item_id: int, *, confirm: bool = False) -> Dict[str, Any]:
        """Delete a library file.  Refuses unless *confirm* is True."""
        row = self.get(item_id)
        if row is None:
            raise MVDError("Library item not found.")
        if not confirm:
            raise MVDError("Deleting a file needs explicit confirmation (confirm=true).")
        path = Path(str(row["path"]))
        removed = False
        if path.is_file():
            path.unlink()
            removed = True
        self.db.execute("DELETE FROM media_files WHERE id = ?", (int(item_id),))
        self.db.add_event("library.delete", f"Deleted {path}", {"id": int(item_id)})
        return {"ok": True, "deleted": removed, "path": str(path)}

    def remove_missing(self) -> int:
        """Remove database rows for files that no longer exist on disk."""
        self.refresh()
        cur = self.db.execute("DELETE FROM media_files WHERE status = 'missing'")
        return cur.rowcount


__all__ = [
    "AUDIO_EXTENSIONS",
    "IMAGE_EXTENSIONS",
    "MEDIA_EXTENSIONS",
    "MediaLibrary",
    "SITE_HOSTS",
    "VIDEO_EXTENSIONS",
    "detect_site",
    "probe_media",
]
