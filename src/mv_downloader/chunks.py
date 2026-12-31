"""Parallel ranged download of one file from several proxies."""

from __future__ import annotations

import os
import tempfile
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Union
from urllib.request import ProxyHandler, Request, build_opener

from .exceptions import MVDError

DEFAULT_HEADERS = {"User-Agent": "mv-downloader (https://github.com/MrAmirR3zaie)"}
ProgressFn = Callable[[int, int], None]


def _opener(proxy: Optional[str]) -> Any:
    if proxy:
        return build_opener(ProxyHandler({"http": proxy, "https": proxy}))
    return build_opener()


def _open_range(
    url: str,
    start: int,
    end: int,
    proxy: Optional[str],
    headers: Optional[Dict[str, str]],
    timeout: float,
    retries: int = 2,
) -> Any:
    request_headers = dict(DEFAULT_HEADERS)
    request_headers.update(headers or {})
    request_headers["Range"] = f"bytes={start}-{end}"
    opener = _opener(proxy)
    last_error: Optional[Exception] = None
    for attempt in range(retries + 1):
        try:
            request = Request(url, headers=request_headers)
            return opener.open(request, timeout=timeout)
        except Exception as exc:
            last_error = exc
            if attempt < retries:
                time.sleep(0.3 * (attempt + 1))
    raise MVDError(f"Range request failed: {last_error}")


def download_in_chunks(
    url: str,
    output: Union[str, os.PathLike[str]],
    parts: int = 4,
    proxies: Optional[Iterable[str]] = None,
    headers: Optional[Dict[str, str]] = None,
    timeout: float = 30.0,
    progress: Optional[ProgressFn] = None,
) -> Path:
    """Download *url* in *parts* parallel byte ranges and join them.

    Each part uses the next proxy from *proxies*, so the load is spread over
    several connections. The server must support HTTP Range requests.
    """
    if int(parts) < 1:
        raise MVDError("parts must be at least 1")
    parts = int(parts)
    target = Path(output).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    proxy_list: List[Optional[str]] = list(proxies or []) or [None]

    probe = _open_range(url, 0, 0, proxy_list[0], headers, timeout)
    try:
        status = getattr(probe, "status", None) or probe.getcode()
        content_range = probe.headers.get("Content-Range") or ""
        probe.read()
    finally:
        probe.close()
    if status != 206 or "/" not in content_range:
        raise MVDError("The server does not support ranged downloads.")
    try:
        total = int(content_range.rsplit("/", 1)[1])
    except ValueError as exc:
        raise MVDError("The server sent an invalid file size.") from exc
    if total <= 0:
        raise MVDError("The server reported an empty file.")

    chunk_size = max(1, (total + parts - 1) // parts)
    ranges = []
    start = 0
    while start < total:
        end = min(total - 1, start + chunk_size - 1)
        ranges.append((start, end))
        start = end + 1

    tmp_dir = Path(tempfile.mkdtemp(prefix="mvd-chunks-"))
    part_files = [tmp_dir / f"part_{index:04d}" for index in range(len(ranges))]
    downloaded = [0] * len(ranges)
    done_bytes = 0

    def fetch(index: int, start: int, end: int) -> int:
        proxy = proxy_list[index % len(proxy_list)]
        response = _open_range(url, start, end, proxy, headers, timeout)
        written = 0
        try:
            with part_files[index].open("wb") as fh:
                while True:
                    block = response.read(64 * 1024)
                    if not block:
                        break
                    fh.write(block)
                    written += len(block)
                    downloaded[index] = written
        finally:
            response.close()
        expected = end - start + 1
        if written != expected:
            raise MVDError(f"Part {index + 1} is incomplete ({written} of {expected} bytes).")
        return written

    try:
        with ThreadPoolExecutor(max_workers=min(parts, len(ranges))) as pool:
            futures = {
                pool.submit(fetch, index, start, end): index
                for index, (start, end) in enumerate(ranges)
            }
            for future in as_completed(futures):
                done_bytes += future.result()
                if progress:
                    progress(done_bytes, total)
        tmp_target = tmp_dir / "joined"
        with tmp_target.open("wb") as joined:
            for part in part_files:
                with part.open("rb") as fh:
                    while True:
                        block = fh.read(1024 * 1024)
                        if not block:
                            break
                        joined.write(block)
        if tmp_target.stat().st_size != total:
            raise MVDError("Joined file size does not match the remote file size.")
        tmp_target.replace(target)
    finally:
        for part in part_files:
            try:
                part.unlink()
            except OSError:
                pass
        try:
            tmp_dir.rmdir()
        except OSError:
            pass
    return target


__all__ = ["download_in_chunks"]
