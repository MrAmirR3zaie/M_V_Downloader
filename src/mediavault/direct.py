"""Direct HTTP/HTTPS downloader with parallel parts, resume and recovery."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

from .exceptions import MVDError

DEFAULT_CHUNK = 256 * 1024
USER_AGENT = "MediaVault/3.0 (+https://github.com/MrAmirR3zaie)"


class DirectError(MVDError):
    """Raised when a direct download fails."""


class DownloadCancelled(DirectError):
    """Raised when the user cancels a direct download."""


class NetworkMonitor:
    """Simple connectivity probe based on TCP connects."""

    def __init__(
        self,
        targets: Optional[List[Tuple[str, int]]] = None,
        timeout: float = 2.0,
        cache_seconds: float = 2.0,
    ):
        self.targets = list(targets or [("1.1.1.1", 53), ("8.8.8.8", 53)])
        self.timeout = float(timeout)
        self.cache_seconds = float(cache_seconds)
        self._lock = threading.Lock()
        self._last_ok = True
        self._last_check = 0.0

    def is_online(self, force: bool = False) -> bool:
        now = time.time()
        with self._lock:
            if not force and now - self._last_check < self.cache_seconds:
                return self._last_ok
        ok = False
        for host, port in self.targets:
            try:
                with socket.create_connection((host, int(port)), timeout=self.timeout):
                    ok = True
                    break
            except OSError:
                continue
        with self._lock:
            self._last_ok = ok
            self._last_check = time.time()
        return ok

    def wait_until_online(self, stop: Optional[threading.Event] = None, poll: float = 1.0) -> bool:
        """Block until the network is back.  Return False when *stop* is set."""
        while not self.is_online(force=True):
            if stop is not None and stop.is_set():
                return False
            time.sleep(poll)
        return True


def _parse_content_disposition(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    match = re.search(r"filename\\*?=(?:UTF-8''|\\\")?([^\\\";]+)", value, re.IGNORECASE)
    if not match:
        return None
    name = urllib.parse.unquote(match.group(1).strip().strip('"'))
    return os.path.basename(name) or None


def safe_filename(name: str) -> str:
    """Remove path separators and characters that are unsafe in file names."""
    cleaned = re.sub(r'[<>:"/\\\\|?*\\x00-\\x1f]+', "_", str(name)).strip(" .")
    return cleaned or "download.bin"


def file_digest(path: Union[str, os.PathLike[str]], algorithm: str = "sha256") -> str:
    """Return the hex digest of a file."""
    try:
        hasher = hashlib.new(algorithm)
    except ValueError as exc:
        raise DirectError(f"Unknown checksum algorithm: {algorithm}") from exc
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            hasher.update(block)
    return hasher.hexdigest()


class _SpeedLimiter:
    def __init__(self, bytes_per_second: Optional[float]):
        self.rate = float(bytes_per_second) if bytes_per_second else 0.0
        self._lock = threading.Lock()
        self._next = time.monotonic()

    def consume(self, amount: int) -> None:
        if self.rate <= 0:
            return
        with self._lock:
            now = time.monotonic()
            if self._next < now:
                self._next = now
            wait = self._next - time.monotonic()
            self._next += amount / self.rate
        if wait > 0:
            time.sleep(min(wait, 5.0))


class DirectDownloader:
    """Download a direct link in parallel parts with resume and checksums."""

    def __init__(
        self,
        output_dir: Union[str, os.PathLike[str]] = ".",
        *,
        parts: int = 4,
        retries: int = 3,
        timeout: float = 30.0,
        chunk_size: int = DEFAULT_CHUNK,
        speed_limit: Optional[float] = None,
        headers: Optional[Dict[str, str]] = None,
        min_free_space_mb: int = 0,
        progress: Optional[Callable[[Dict[str, Any]], None]] = None,
    ):
        self.output_dir = Path(output_dir).expanduser()
        self.parts = max(1, int(parts or 1))
        self.retries = max(0, int(retries or 0))
        self.timeout = float(timeout or 30.0)
        self.chunk_size = max(1024, int(chunk_size or DEFAULT_CHUNK))
        self.speed_limit = float(speed_limit) if speed_limit else 0.0
        self.headers = {"User-Agent": USER_AGENT, **dict(headers or {})}
        self.min_free_space_mb = max(0, int(min_free_space_mb or 0))
        self.progress = progress
        self.cancel_event = threading.Event()
        self.pause_event = threading.Event()
        self._limiter = _SpeedLimiter(self.speed_limit)
        self._lock = threading.Lock()
        self._done_bytes = 0

    # ------------------------------------------------------------- controls
    def cancel(self) -> None:
        self.cancel_event.set()

    def pause(self) -> None:
        self.pause_event.set()

    def resume_control(self) -> None:
        self.pause_event.clear()

    def _wait_if_paused(self) -> None:
        while self.pause_event.is_set():
            if self.cancel_event.is_set():
                raise DownloadCancelled("Download cancelled.")
            time.sleep(0.1)
        if self.cancel_event.is_set():
            raise DownloadCancelled("Download cancelled.")

    def _emit(self, total: int, status: str = "downloading", filename: str = "") -> None:
        if not self.progress:
            return
        with self._lock:
            done = self._done_bytes
        try:
            self.progress(
                {
                    "status": status,
                    "downloaded_bytes": done,
                    "total_bytes": total,
                    "filename": filename,
                    "speed": self.speed_limit or None,
                }
            )
        except Exception:
            pass

    # ------------------------------------------------------------- metadata
    def _request(self, url: str, method: str = "GET", headers: Optional[Dict[str, str]] = None) -> Any:
        merged = dict(self.headers)
        merged.update(headers or {})
        request = urllib.request.Request(url, method=method, headers=merged)
        return urllib.request.urlopen(request, timeout=self.timeout)

    def probe(self, url: str) -> Dict[str, Any]:
        """Return size, range support, file name and validators for *url*."""
        scheme = urllib.parse.urlparse(url).scheme.lower()
        if scheme not in ("http", "https"):
            raise DirectError("Only http and https links are supported.")
        size = None
        supports_range = False
        name = os.path.basename(urllib.parse.urlparse(url).path) or None
        etag = last_modified = None
        try:
            with self._request(url, "HEAD") as response:
                size = int(response.headers.get("Content-Length")) if response.headers.get("Content-Length") else None
                supports_range = "bytes" in (response.headers.get("Accept-Ranges") or "").lower()
                name = _parse_content_disposition(response.headers.get("Content-Disposition")) or name
                etag = response.headers.get("ETag")
                last_modified = response.headers.get("Last-Modified")
        except (urllib.error.URLError, OSError, ValueError):
            pass
        if size is None or not supports_range:
            try:
                with self._request(url, "GET", {"Range": "bytes=0-0"}) as response:
                    content_range = response.headers.get("Content-Range") or ""
                    match = re.search(r"/(\\d+)", content_range)
                    if match:
                        size = int(match.group(1))
                        supports_range = True
                    elif response.status == 200:
                        length = response.headers.get("Content-Length")
                        if length and size is None:
                            size = int(length)
                    name = _parse_content_disposition(response.headers.get("Content-Disposition")) or name
                    etag = etag or response.headers.get("ETag")
                    last_modified = last_modified or response.headers.get("Last-Modified")
            except urllib.error.HTTPError as exc:
                if exc.code != 416:
                    raise DirectError(f"Server error {exc.code}: {exc.reason}") from exc
        return {
            "url": url,
            "size": size,
            "supports_range": bool(supports_range),
            "filename": safe_filename(name or "download.bin"),
            "etag": etag,
            "last_modified": last_modified,
        }

    # -------------------------------------------------------------- download
    def download(
        self,
        url: str,
        filename: Optional[str] = None,
        *,
        checksum: Optional[str] = None,
        checksum_algo: str = "sha256",
        resume: bool = True,
        overwrite: bool = False,
    ) -> Dict[str, Any]:
        """Download *url* and return a result dict.

        The final file only appears after size and checksum checks pass.  A
        ``.part`` file and a ``.part.json`` state file keep progress on disk.
        """
        info = self.probe(url)
        name = safe_filename(filename or info["filename"])
        self.output_dir.mkdir(parents=True, exist_ok=True)
        target = self.output_dir / name
        if target.exists() and not overwrite:
            target = _unique_path(target)
        part_path = target.with_name(target.name + ".part")
        state_path = target.with_name(target.name + ".part.json")
        total = int(info["size"] or 0)
        if total and self.min_free_space_mb:
            free = shutil.disk_usage(self.output_dir).free
            needed = total + self.min_free_space_mb * 1024 * 1024
            if free < needed:
                raise DirectError(
                    f"Not enough free disk space: need {needed // (1024 * 1024)} MB, free {free // (1024 * 1024)} MB"
                )

        state: Optional[Dict[str, Any]] = None
        if resume and state_path.is_file() and part_path.is_file():
            try:
                state = json.loads(state_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                state = None
            if state:
                changed = (
                    state.get("etag") != info["etag"]
                    or state.get("last_modified") != info["last_modified"]
                    or int(state.get("total") or 0) != total
                )
                if changed:
                    # The remote file changed; a safe restart is the only option.
                    state = None
                    try:
                        part_path.unlink()
                    except OSError:
                        pass
                elif part_path.stat().st_size != total and total:
                    # Partial writes are tracked per byte ranges, so a size
                    # mismatch means the file is not a valid preallocated part.
                    state = None

        ranges: List[List[int]] = []
        if state and total:
            ranges = [list(r) for r in state.get("ranges") or []]
            state["ranges"] = ranges
        self._worker_error = None
        if not total:
            # Unknown size: single stream, no parallel parts.
            return self._download_stream(info, target, part_path, state_path, checksum, checksum_algo)
        if not state or not ranges:
            if part_path.exists():
                part_path.unlink()
            with open(part_path, "wb") as handle:
                handle.truncate(total)
            ranges = _split_ranges(total, self.parts, info["supports_range"])
            state = {
                "url": url,
                "etag": info["etag"],
                "last_modified": info["last_modified"],
                "total": total,
                "ranges": ranges,
                "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            }
            self._save_state(state_path, state)
        self._done_bytes = total - sum(max(0, int(r[1] - r[0] + 1)) for r in ranges)
        self._state = state
        self._state_path = state_path
        self._emit(total, "downloading", target.name)

        errors: List[str] = []

        def worker(index: int) -> None:
            if info["supports_range"]:
                self._fetch_range(url, part_path, ranges[index], total)
            elif index == 0:
                self._fetch_range(url, part_path, ranges[index], total)

        if info["supports_range"] and len(ranges) > 1:
            threads = [threading.Thread(target=worker, args=(i,), daemon=True) for i in range(len(ranges))]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        else:
            worker(0)
        # Any error is recorded through _fetch_range raising in the thread.
        if getattr(self, "_worker_error", None):
            message = str(self._worker_error)
            self._worker_error = None
            errors.append(message)
        if self.cancel_event.is_set():
            raise DownloadCancelled("Download cancelled.")
        if errors:
            raise DirectError(errors[0])
        actual_size = part_path.stat().st_size
        if actual_size != total:
            raise DirectError(f"Size check failed: expected {total} bytes, got {actual_size}")
        if checksum and checksum_algo in ("sha256", "sha1", "sha512"):
            digest = file_digest(part_path, checksum_algo)
            allowed = {part.strip().lower() for part in str(checksum).split(",") if part.strip()}
            if digest.lower() not in allowed:
                raise DirectError(f"Checksum mismatch ({checksum_algo}): got {digest}")
        part_path.replace(target)
        try:
            state_path.unlink()
        except OSError:
            pass
        self._done_bytes = total
        self._emit(total, "finished", target.name)
        return {
            "ok": True,
            "url": url,
            "path": str(target),
            "size": total,
            "ranges": len(ranges),
            "checksum": file_digest(target, checksum_algo) if checksum else None,
        }

    def _save_state(self, state_path: Path, state: Dict[str, Any]) -> None:
        try:
            state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            pass

    def _fetch_range(self, url: str, part_path: Path, span: List[int], total: int) -> None:
        start, end = int(span[0]), int(span[1])
        position = start
        attempt = 0
        while position <= end:
            self._wait_if_paused()
            try:
                headers = {"Range": f"bytes={position}-{end}"}
                with self._request(url, "GET", headers) as response:
                    with open(part_path, "r+b") as handle:
                        handle.seek(position)
                        while position <= end:
                            self._wait_if_paused()
                            block = response.read(min(self.chunk_size, end - position + 1))
                            if not block:
                                break
                            handle.write(block)
                            position += len(block)
                            with self._lock:
                                self._done_bytes += len(block)
                            self._limiter.consume(len(block))
                            self._emit(total, "downloading", part_path.name)
                    span[0] = position
                    span[1] = end
                    self._save_state(self._state_path, self._state)
                if position <= end:
                    raise DirectError("Connection closed before the range was complete.")
            except DownloadCancelled:
                raise
            except Exception as exc:
                attempt += 1
                if attempt > self.retries:
                    self._worker_error = exc  # type: ignore[attr-defined]
                    raise DirectError(f"Part {start}-{end} failed: {exc}") from exc
                time.sleep(min(2 ** attempt * 0.25, 5.0))

    def _download_stream(
        self,
        info: Dict[str, Any],
        target: Path,
        part_path: Path,
        state_path: Path,
        checksum: Optional[str],
        checksum_algo: str,
    ) -> Dict[str, Any]:
        url = info["url"]
        existing = part_path.stat().st_size if part_path.is_file() else 0
        headers = {"Range": f"bytes={existing}-"} if existing else {}
        attempt = 0
        while True:
            self._wait_if_paused()
            try:
                with self._request(url, "GET", headers) as response:
                    status = getattr(response, "status", 200)
                    mode = "ab" if existing and status == 206 else "wb"
                    if mode == "wb":
                        existing = 0
                    with open(part_path, mode) as handle:
                        while True:
                            self._wait_if_paused()
                            block = response.read(self.chunk_size)
                            if not block:
                                break
                            handle.write(block)
                            existing += len(block)
                            self._limiter.consume(len(block))
                            with self._lock:
                                self._done_bytes = existing
                            self._emit(0, "downloading", target.name)
                break
            except DownloadCancelled:
                raise
            except Exception as exc:
                attempt += 1
                if attempt > self.retries:
                    raise DirectError(f"Download failed: {exc}") from exc
                time.sleep(min(2 ** attempt * 0.25, 5.0))
                headers = {"Range": f"bytes={part_path.stat().st_size}-"} if part_path.is_file() else {}
        if checksum and checksum_algo in ("sha256", "sha1", "sha512"):
            digest = file_digest(part_path, checksum_algo)
            allowed = {p.strip().lower() for p in str(checksum).split(",") if p.strip()}
            if digest.lower() not in allowed:
                raise DirectError(f"Checksum mismatch ({checksum_algo}): got {digest}")
        part_path.replace(target)
        try:
            state_path.unlink()
        except OSError:
            pass
        self._emit(existing, "finished", target.name)
        return {
            "ok": True,
            "url": url,
            "path": str(target),
            "size": existing,
            "ranges": 1,
            "checksum": file_digest(target, checksum_algo) if checksum else None,
        }


def _split_ranges(total: int, parts: int, supports_range: bool) -> List[List[int]]:
    if not supports_range or parts <= 1 or total <= 0:
        return [[0, total - 1]]
    parts = min(parts, max(1, total // 1))
    size = max(1, total // parts)
    ranges: List[List[int]] = []
    for index in range(parts):
        start = index * size
        end = total - 1 if index == parts - 1 else min(total - 1, start + size - 1)
        if start <= end:
            ranges.append([start, end])
    return ranges or [[0, total - 1]]


def _unique_path(path: Path) -> Path:
    counter = 1
    while True:
        candidate = path.with_name(f"{path.stem} ({counter}){path.suffix}")
        if not candidate.exists():
            return candidate
        counter += 1


class RecoveryManager:
    """Retry direct downloads after network loss and resume from disk."""

    def __init__(
        self,
        *,
        output_dir: Union[str, os.PathLike[str]] = ".",
        monitor: Optional[NetworkMonitor] = None,
        db: Optional[Any] = None,
        retries: int = 3,
        max_wait_cycles: int = 30,
        poll_seconds: float = 1.0,
        **downloader_kwargs: Any,
    ):
        self.output_dir = Path(output_dir).expanduser()
        self.monitor = monitor or NetworkMonitor()
        self.db = db
        self.retries = max(0, int(retries))
        self.max_wait_cycles = max(0, int(max_wait_cycles))
        self.poll_seconds = float(poll_seconds)
        self.downloader_kwargs = downloader_kwargs
        self.stop_event = threading.Event()
        self._current: Optional[DirectDownloader] = None
        self._state_dir = self.output_dir

    def _record(self, kind: str, message: str, data: Dict[str, Any]) -> None:
        if self.db is not None:
            try:
                self.db.add_event(kind, message, data)
            except Exception:
                pass

    def download(
        self,
        url: str,
        filename: Optional[str] = None,
        *,
        checksum: Optional[str] = None,
        checksum_algo: str = "sha256",
        **kwargs: Any,
    ) -> Dict[str, Any]:
        """Download with reconnect waiting, retry and resume."""
        attempts = 0
        waits = 0
        last_error = ""
        while not self.stop_event.is_set():
            if not self.monitor.is_online(force=True):
                waits += 1
                self._record("recovery.offline", "Internet connection lost; waiting", {"url": url, "waits": waits})
                if waits > self.max_wait_cycles:
                    raise DirectError("No internet connection. Download paused and will resume later.")
                if not self.monitor.wait_until_online(self.stop_event, self.poll_seconds):
                    raise DownloadCancelled("Recovery stopped.")
            downloader = DirectDownloader(self.output_dir, **{**self.downloader_kwargs, **kwargs})
            self._current = downloader
            try:
                result = downloader.download(
                    url, filename, checksum=checksum, checksum_algo=checksum_algo, resume=True
                )
                self._record("recovery.done", "Download finished", {"url": url, "path": result.get("path")})
                return result
            except DownloadCancelled:
                raise
            except Exception as exc:
                last_error = str(exc)
                attempts += 1
                self._record(
                    "recovery.retry",
                    "Download interrupted; will retry",
                    {"url": url, "attempt": attempts, "error": last_error},
                )
                if attempts > self.retries:
                    raise DirectError(f"Download failed after {attempts} attempt(s): {last_error}") from exc
                # Wait for the connection to come back, keeping the .part files.
                self.monitor.wait_until_online(self.stop_event, self.poll_seconds)
                time.sleep(min(2 ** attempts * 0.25, 5.0))
            finally:
                self._current = None
        raise DownloadCancelled("Recovery stopped.")

    def resume_interrupted(self) -> List[Dict[str, Any]]:
        """Return info about unfinished ``.part`` files that can be resumed."""
        pending: List[Dict[str, Any]] = []
        for state_file in sorted(self.output_dir.glob("*.part.json")):
            try:
                state = json.loads(state_file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            part = state_file.with_name(state_file.name[: -len(".json")])
            if not part.is_file():
                continue
            done = sum(max(0, int(r[1] - r[0])) for r in state.get("ranges") or [])
            pending.append(
                {
                    "url": state.get("url"),
                    "part": str(part),
                    "downloaded": done,
                    "total": state.get("total"),
                }
            )
        return pending

    def pause(self) -> None:
        if self._current:
            self._current.pause()

    def resume(self) -> None:
        if self._current:
            self._current.resume_control()

    def cancel(self) -> None:
        self.stop_event.set()
        if self._current:
            self._current.cancel()


__all__ = [
    "DirectDownloader",
    "DirectError",
    "DownloadCancelled",
    "NetworkMonitor",
    "RecoveryManager",
    "file_digest",
    "safe_filename",
]
