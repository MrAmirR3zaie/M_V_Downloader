"""Disk space checks, duplicate detection and safe cleanup."""

from __future__ import annotations

import hashlib
import os
import shutil
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Union

PathLike = Union[str, os.PathLike[str]]

TEMP_SUFFIXES = (".tmp", ".temp", ".mvd-chunks")
PARTIAL_SUFFIXES = (".part", ".ytdl", ".mvdpart")
IGNORED_DIRS = {".git", "__pycache__", ".venv", "venv", "node_modules"}


def disk_usage(path: PathLike = ".") -> Dict[str, Any]:
    """Return total, used and free bytes for the disk that holds *path*."""
    target = Path(path).expanduser()
    if not target.exists():
        target = target.parent if target.parent.exists() else Path(".")
    usage = shutil.disk_usage(str(target))
    percent = round(usage.used * 100.0 / usage.total, 2) if usage.total else 0.0
    return {
        "path": str(target.resolve()),
        "total": int(usage.total),
        "used": int(usage.used),
        "free": int(usage.free),
        "percent_used": percent,
    }


def check_free_space(path: PathLike, min_free_bytes: int) -> Dict[str, Any]:
    """Check that *path* has at least *min_free_bytes* of free space."""
    usage = disk_usage(path)
    required = max(0, int(min_free_bytes))
    return {
        "ok": usage["free"] >= required,
        "free": usage["free"],
        "required": required,
        "short_by": max(0, required - usage["free"]),
        "path": usage["path"],
    }


def file_hash(path: PathLike, algorithm: str = "sha256", chunk_size: int = 1024 * 1024) -> str:
    """Return the hex digest of a file, read in chunks."""
    digest = hashlib.new(algorithm)
    with Path(path).expanduser().open("rb") as handle:
        while True:
            block = handle.read(chunk_size)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def _walk_files(root: Path) -> Iterable[Path]:
    for current, dirs, files in os.walk(root):
        dirs[:] = [name for name in dirs if name not in IGNORED_DIRS]
        for name in files:
            path = Path(current) / name
            if path.is_symlink():
                continue
            yield path


def find_duplicates(
    root: PathLike,
    min_size: int = 1,
    hash_algorithm: str = "sha256",
) -> List[List[str]]:
    """Return groups of files with identical content, largest group first."""
    base = Path(root).expanduser()
    if not base.is_dir():
        raise ValueError(f"Folder not found: {base}")
    by_size: Dict[int, List[Path]] = {}
    for path in _walk_files(base):
        try:
            size = path.stat().st_size
        except OSError:
            continue
        if size < int(min_size):
            continue
        by_size.setdefault(size, []).append(path)

    groups: List[List[str]] = []
    for size, paths in by_size.items():
        if len(paths) < 2:
            continue
        by_hash: Dict[str, List[str]] = {}
        for path in paths:
            try:
                digest = file_hash(path, algorithm=hash_algorithm)
            except OSError:
                continue
            by_hash.setdefault(digest, []).append(str(path.resolve()))
        for items in by_hash.values():
            if len(items) > 1:
                groups.append(sorted(items))
    groups.sort(key=lambda group: (-len(group), group[0]))
    return groups


def find_large_files(
    root: PathLike,
    min_size_bytes: int = 100 * 1024 * 1024,
    limit: int = 50,
) -> List[Dict[str, Any]]:
    """Return files larger than *min_size_bytes*, biggest first."""
    base = Path(root).expanduser()
    if not base.is_dir():
        raise ValueError(f"Folder not found: {base}")
    rows: List[Dict[str, Any]] = []
    for path in _walk_files(base):
        try:
            size = path.stat().st_size
        except OSError:
            continue
        if size >= int(min_size_bytes):
            rows.append({"path": str(path.resolve()), "size": int(size)})
    rows.sort(key=lambda row: row["size"], reverse=True)
    return rows[: max(1, int(limit))] if limit else rows


def find_temp_files(root: PathLike) -> List[Path]:
    """Return temporary files (``*.tmp``, ``*.temp``) in *root*."""
    base = Path(root).expanduser()
    if not base.is_dir():
        return []
    found = []
    for path in _walk_files(base):
        if path.suffix.lower() in (".tmp", ".temp"):
            found.append(path.resolve())
    return sorted(found)


def find_partial_files(root: PathLike) -> List[Path]:
    """Return partial download files (``*.part``, ``*.ytdl``)."""
    base = Path(root).expanduser()
    if not base.is_dir():
        return []
    found = []
    for path in _walk_files(base):
        if path.suffix.lower() in PARTIAL_SUFFIXES:
            found.append(path.resolve())
    return sorted(found)


def cleanup(
    root: PathLike,
    *,
    remove_temp: bool = True,
    remove_partial: bool = False,
    dry_run: bool = True,
    older_than_seconds: Optional[float] = None,
) -> Dict[str, Any]:
    """Delete temporary files after explicit confirmation.

    ``dry_run`` defaults to True: nothing is deleted unless the caller passes
    ``dry_run=False`` (the CLI also requires ``--yes`` for partial files).
    """
    base = Path(root).expanduser()
    if not base.exists():
        raise ValueError(f"Folder not found: {base}")
    candidates: List[Path] = []
    if remove_temp:
        candidates.extend(find_temp_files(base))
    if remove_partial:
        candidates.extend(find_partial_files(base))
    seen = set()
    unique: List[Path] = []
    for path in candidates:
        if path not in seen:
            seen.add(path)
            unique.append(path)

    now = time.time()
    removed: List[str] = []
    skipped: List[Dict[str, str]] = []
    freed = 0
    for path in unique:
        try:
            stat = path.stat()
        except OSError as exc:
            skipped.append({"path": str(path), "reason": str(exc)})
            continue
        if older_than_seconds is not None and (now - stat.st_mtime) < float(older_than_seconds):
            skipped.append({"path": str(path), "reason": "too new"})
            continue
        if dry_run:
            removed.append(str(path))
            freed += stat.st_size
            continue
        try:
            path.unlink()
            removed.append(str(path))
            freed += stat.st_size
        except OSError as exc:
            skipped.append({"path": str(path), "reason": str(exc)})
    return {
        "dry_run": bool(dry_run),
        "removed": removed,
        "skipped": skipped,
        "freed_bytes": freed,
        "count": len(removed),
    }


def report(
    root: PathLike,
    *,
    min_duplicate_size: int = 1,
    large_size_bytes: int = 100 * 1024 * 1024,
    limit: int = 20,
) -> Dict[str, Any]:
    """Combine disk usage, duplicates, large files and temporary files."""
    base = Path(root).expanduser()
    if not base.is_dir():
        raise ValueError(f"Folder not found: {base}")
    groups = find_duplicates(base, min_size=min_duplicate_size)
    wasted = 0
    for group in groups:
        try:
            wasted += Path(group[0]).stat().st_size * (len(group) - 1)
        except OSError:
            pass
    return {
        "path": str(base.resolve()),
        "disk": disk_usage(base),
        "duplicates": groups[: max(1, int(limit))],
        "duplicate_groups": len(groups),
        "duplicate_wasted_bytes": wasted,
        "large_files": find_large_files(base, min_size_bytes=large_size_bytes, limit=limit),
        "temp_files": [str(path) for path in find_temp_files(base)],
        "partial_files": [
            {"path": str(path), "size": path.stat().st_size}
            for path in find_partial_files(base)
            if path.exists()
        ],
    }


__all__ = [
    "check_free_space",
    "cleanup",
    "disk_usage",
    "file_hash",
    "find_duplicates",
    "find_large_files",
    "find_partial_files",
    "find_temp_files",
    "report",
]
