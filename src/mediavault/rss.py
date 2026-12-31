"""RSS and podcast feed support: parse feeds, track seen items, download new media."""

from __future__ import annotations

import json
import logging
import os
import re
import time
import uuid
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Union
from urllib.parse import urljoin, urlparse
from urllib.request import Request, urlopen

from .config import default_config_path
from .exceptions import MVDError
from .utils import ensure_dir, sanitize_filename

logger = logging.getLogger("mediavault")

NS = {
    "atom": "http://www.w3.org/2005/Atom",
    "itunes": "http://www.itunes.com/dtds/podcast-1.0.dtd",
    "media": "http://search.yahoo.com/mrss/",
    "content": "http://purl.org/rss/1.0/modules/content/",
}

AUDIO_EXT = {
    "audio/mpeg": ".mp3",
    "audio/mp3": ".mp3",
    "audio/mp4": ".m4a",
    "audio/x-m4a": ".m4a",
    "audio/aac": ".aac",
    "audio/ogg": ".ogg",
    "audio/opus": ".opus",
    "audio/flac": ".flac",
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
    "video/mp4": ".mp4",
    "video/webm": ".webm",
    "video/x-matroska": ".mkv",
    "application/octet-stream": "",
}
DEFAULT_HEADERS = {"User-Agent": "mediavault-rss/1.0 (https://github.com/MrAmirR3zaie)"}


@dataclass
class FeedItem:
    """One episode or item from a feed."""

    guid: str
    title: str
    url: str
    link: Optional[str] = None
    published: Optional[str] = None
    description: str = ""
    duration: Optional[float] = None
    filesize: Optional[int] = None
    media_type: Optional[str] = None

    def as_dict(self) -> Dict[str, Any]:
        return {
            "guid": self.guid,
            "title": self.title,
            "url": self.url,
            "link": self.link,
            "published": self.published,
            "description": self.description,
            "duration": self.duration,
            "filesize": self.filesize,
            "media_type": self.media_type,
        }


@dataclass
class Feed:
    """Parsed RSS or Atom feed."""

    title: str
    link: Optional[str] = None
    description: str = ""
    items: List[FeedItem] = field(default_factory=list)

    def as_dict(self) -> Dict[str, Any]:
        return {
            "title": self.title,
            "link": self.link,
            "description": self.description,
            "items": [item.as_dict() for item in self.items],
        }


def _text(element: Optional[ET.Element]) -> str:
    if element is None:
        return ""
    text = element.text or ""
    if not text and len(element):
        text = "".join(part.text or "" for part in element.itertext())
    return " ".join(text.split())


def _child(element: ET.Element, *names: str) -> Optional[ET.Element]:
    for name in names:
        if ":" in name:
            prefix, local = name.split(":", 1)
            found = element.find(f"{{{NS.get(prefix, prefix)}}}{local}")
        else:
            found = element.find(name)
        if found is not None:
            return found
    return None


def _parse_duration(value: Optional[str]) -> Optional[float]:
    if not value:
        return None
    text = str(value).strip()
    if not text:
        return None
    if ":" in text:
        parts = text.split(":")
        try:
            numbers = [float(part) for part in parts]
        except ValueError:
            return None
        seconds = 0.0
        for number in numbers:
            seconds = seconds * 60 + number
        return seconds
    try:
        return float(text)
    except ValueError:
        return None


def _enclosure_url(item: ET.Element, base: Optional[str]) -> tuple[Optional[str], Optional[str], Optional[int]]:
    enclosure = item.find("enclosure")
    if enclosure is not None:
        url = enclosure.attrib.get("url")
        kind = enclosure.attrib.get("type")
        try:
            size = int(enclosure.attrib.get("length") or 0) or None
        except ValueError:
            size = None
        if url:
            return urljoin(base or "", url), kind, size
    # Atom links
    for link in item.findall(f"{{{NS['atom']}}}link"):
        rel = link.attrib.get("rel", "alternate")
        href = link.attrib.get("href")
        if rel == "enclosure" and href:
            try:
                size = int(link.attrib.get("length") or 0) or None
            except ValueError:
                size = None
            return urljoin(base or "", href), link.attrib.get("type"), size
    # Media RSS content
    media_content = _child(item, "media:content")
    if media_content is not None:
        url = media_content.attrib.get("url")
        if url:
            try:
                size = int(media_content.attrib.get("fileSize") or 0) or None
            except ValueError:
                size = None
            return urljoin(base or "", url), media_content.attrib.get("type"), size
    return None, None, None


def parse_feed(data: Union[str, bytes]) -> Feed:
    """Parse RSS 2.0, RSS 1.0 (RDF) or Atom XML into a :class:`Feed`."""
    raw = data.encode("utf-8") if isinstance(data, str) else bytes(data)
    if not raw.strip():
        raise MVDError("Feed is empty.")
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise MVDError(f"Invalid feed XML: {exc}") from exc

    tag = root.tag.lower()
    if tag.endswith("feed"):
        title = _text(root.find(f"{{{NS['atom']}}}title")) or "Untitled feed"
        link_el = root.find(f"{{{NS['atom']}}}link")
        link = link_el.attrib.get("href") if link_el is not None else None
        description = _text(root.find(f"{{{NS['atom']}}}subtitle"))
        items: List[FeedItem] = []
        for entry in root.findall(f"{{{NS['atom']}}}entry"):
            entry_id = _text(entry.find(f"{{{NS['atom']}}}id")) or _text(
                entry.find(f"{{{NS['atom']}}}title")
            )
            entry_title = _text(entry.find(f"{{{NS['atom']}}}title")) or entry_id
            page_link = None
            for link_node in entry.findall(f"{{{NS['atom']}}}link"):
                if link_node.attrib.get("rel", "alternate") == "alternate":
                    page_link = link_node.attrib.get("href")
                    break
            url, media_type, size = _enclosure_url(entry, link)
            if not url:
                url = page_link or ""
            if not url:
                continue
            published = _text(entry.find(f"{{{NS['atom']}}}published")) or _text(
                entry.find(f"{{{NS['atom']}}}updated")
            )
            summary = _text(entry.find(f"{{{NS['atom']}}}summary")) or _text(
                entry.find(f"{{{NS['atom']}}}content")
            )
            items.append(
                FeedItem(
                    guid=entry_id or url,
                    title=entry_title,
                    url=urljoin(link or "", url),
                    link=page_link,
                    published=published or None,
                    description=summary,
                    duration=_parse_duration(_text(_child(entry, "itunes:duration"))),
                    filesize=size,
                    media_type=media_type,
                )
            )
        return Feed(title=title, link=link, description=description, items=items)

    if tag.endswith("rss") or tag.endswith("rdf"):
        channel = root.find("channel")
        if channel is None:
            raise MVDError("Feed has no channel.")
        title = _text(channel.find("title")) or "Untitled feed"
        link = _text(channel.find("link")) or None
        description = _text(channel.find("description"))
        items = []
        item_elements = channel.findall("item")
        if not item_elements and tag.endswith("rdf"):
            item_elements = [el for el in root.findall("{http://purl.org/rss/1.0/}item")]
        for item in item_elements:
            item_title = _text(item.find("title"))
            page_link = _text(item.find("link")) or None
            guid = _text(item.find("guid"))
            url, media_type, size = _enclosure_url(item, link or page_link)
            if not url:
                url = page_link or ""
            if not url:
                continue
            if not guid:
                guid = url
            items.append(
                FeedItem(
                    guid=guid,
                    title=item_title or guid,
                    url=urljoin(link or page_link or "", url),
                    link=page_link,
                    published=_text(item.find("pubDate")) or None,
                    description=_text(item.find("description")),
                    duration=_parse_duration(_text(_child(item, "itunes:duration"))),
                    filesize=size,
                    media_type=media_type,
                )
            )
        return Feed(title=title, link=link, description=description, items=items)

    raise MVDError("Unknown feed format. Expected RSS or Atom.")


def fetch_feed_bytes(url: str, timeout: float = 20.0, headers: Optional[Dict[str, str]] = None) -> bytes:
    """Download the raw XML of a feed URL."""
    request_headers = dict(DEFAULT_HEADERS)
    request_headers.update(headers or {})
    request = Request(str(url), headers=request_headers)
    try:
        with urlopen(request, timeout=float(timeout)) as response:
            return response.read()
    except Exception as exc:
        raise MVDError(f"Cannot load feed {url}: {exc}") from exc


def fetch_feed(url: str, timeout: float = 20.0, headers: Optional[Dict[str, str]] = None) -> Feed:
    """Download and parse a feed URL."""
    return parse_feed(fetch_feed_bytes(url, timeout=timeout, headers=headers))


def default_feeds_path() -> Path:
    return default_config_path().parent / "feeds.json"


def default_rss_history_path() -> Path:
    return default_config_path().parent / "rss_history.jsonl"


def guess_extension(item: FeedItem) -> str:
    """Choose a file extension from the media type or the URL."""
    kind = (item.media_type or "").split(";")[0].strip().lower()
    if kind in AUDIO_EXT and AUDIO_EXT[kind]:
        return AUDIO_EXT[kind]
    path = urlparse(item.url).path
    suffix = Path(path).suffix.lower()
    if suffix and len(suffix) <= 6 and re.fullmatch(r"\.[a-z0-9]+", suffix):
        return suffix
    if kind.startswith("audio/"):
        return ".mp3"
    if kind.startswith("video/"):
        return ".mp4"
    return ".bin"


def download_url(
    url: str,
    target: Union[str, os.PathLike[str]],
    *,
    headers: Optional[Dict[str, str]] = None,
    timeout: float = 60.0,
    progress: Optional[Callable[[int, Optional[int]], None]] = None,
    resume: bool = True,
) -> Path:
    """Download a direct file URL with resume support (uses ``.part`` files)."""
    destination = Path(target).expanduser()
    destination.parent.mkdir(parents=True, exist_ok=True)
    part = destination.with_name(destination.name + ".part")
    request_headers = dict(DEFAULT_HEADERS)
    request_headers.update(headers or {})
    existing = part.stat().st_size if resume and part.is_file() else 0
    if existing:
        request_headers["Range"] = f"bytes={existing}-"
    request = Request(str(url), headers=request_headers)
    try:
        response = urlopen(request, timeout=float(timeout))
    except Exception as exc:
        raise MVDError(f"Download failed: {exc}") from exc
    with response:
        status = getattr(response, "status", None) or response.getcode()
        if existing and status != 206:
            existing = 0
            part.unlink(missing_ok=True)
        length_header = response.headers.get("Content-Length")
        total: Optional[int] = None
        if length_header and str(length_header).isdigit():
            total = int(length_header) + existing
        written = existing
        mode = "ab" if existing else "wb"
        with part.open(mode) as handle:
            while True:
                block = response.read(64 * 1024)
                if not block:
                    break
                handle.write(block)
                written += len(block)
                if progress:
                    try:
                        progress(written, total)
                    except Exception:
                        pass
    if total is not None and written != total:
        raise MVDError(f"Download incomplete: got {written} of {total} bytes.")
    part.replace(destination)
    return destination


class FeedStore:
    """Keep feed subscriptions and seen item ids in a JSON file."""

    def __init__(self, path: Optional[Union[str, os.PathLike[str]]] = None):
        self.path = Path(path).expanduser() if path else default_feeds_path()
        self._feeds: Dict[str, Dict[str, Any]] = {}
        self.load()

    def load(self) -> Dict[str, Dict[str, Any]]:
        self._feeds = {}
        if self.path.is_file():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise MVDError(f"Cannot read feeds file {self.path}: {exc}") from exc
            if isinstance(data, dict) and isinstance(data.get("feeds"), dict):
                data = data["feeds"]
            if isinstance(data, dict):
                self._feeds = {
                    str(key): dict(value)
                    for key, value in data.items()
                    if isinstance(value, dict) and value.get("url")
                }
        return self.list()

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        payload = {"version": 1, "feeds": self._feeds}
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    def add(
        self,
        url: str,
        *,
        output_dir: Optional[str] = None,
        media_type: str = "audio",
        interval_minutes: int = 60,
        title: Optional[str] = None,
    ) -> Dict[str, Any]:
        text = str(url or "").strip()
        if not text.startswith(("http://", "https://")):
            raise ValueError("Feed URL must start with http:// or https://")
        for existing in self._feeds.values():
            if existing.get("url") == text:
                return dict(existing)
        feed_id = uuid.uuid4().hex[:10]
        entry = {
            "id": feed_id,
            "url": text,
            "title": title or text,
            "output_dir": str(Path(output_dir).expanduser()) if output_dir else ".",
            "media_type": str(media_type or "audio"),
            "interval_minutes": max(1, int(interval_minutes)),
            "seen": [],
            "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "last_checked": None,
            "last_error": None,
        }
        self._feeds[feed_id] = entry
        self.save()
        return dict(entry)

    def remove(self, feed_id: str) -> bool:
        if feed_id in self._feeds:
            del self._feeds[feed_id]
            self.save()
            return True
        return False

    def get(self, feed_id: str) -> Optional[Dict[str, Any]]:
        item = self._feeds.get(feed_id)
        return dict(item) if item else None

    def list(self) -> List[Dict[str, Any]]:
        return [dict(item) for item in self._feeds.values()]

    def mark_seen(self, feed_id: str, guids: Iterable[str]) -> None:
        entry = self._feeds.get(feed_id)
        if not entry:
            return
        seen = list(entry.get("seen") or [])
        for guid in guids:
            text = str(guid)
            if text and text not in seen:
                seen.append(text)
        entry["seen"] = seen[-5000:]
        entry["last_checked"] = time.strftime("%Y-%m-%d %H:%M:%S")
        self.save()


class FeedManager:
    """Check feeds, download new episodes and record history."""

    def __init__(
        self,
        store: Optional[FeedStore] = None,
        history_file: Optional[Union[str, os.PathLike[str]]] = None,
        timeout: float = 20.0,
        fetcher: Optional[Callable[[str], Feed]] = None,
    ):
        self.store = store or FeedStore()
        self.history_file = (
            Path(history_file).expanduser() if history_file else default_rss_history_path()
        )
        self.timeout = float(timeout)
        self.fetcher = fetcher or (lambda url: fetch_feed(url, timeout=self.timeout))

    def _history(self, entry: Dict[str, Any]) -> None:
        try:
            self.history_file.parent.mkdir(parents=True, exist_ok=True)
            with self.history_file.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except OSError:
            logger.debug("Cannot write RSS history", exc_info=True)

    def history(self, limit: Optional[int] = None) -> List[Dict[str, Any]]:
        if not self.history_file.is_file():
            return []
        rows: List[Dict[str, Any]] = []
        for line in self.history_file.read_text(encoding="utf-8").splitlines():
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(item, dict):
                rows.append(item)
        rows.reverse()
        return rows[:limit] if limit is not None else rows

    def new_items(self, feed_entry: Dict[str, Any], feed: Optional[Feed] = None) -> List[FeedItem]:
        """Return items of the feed that were never seen before."""
        data = feed or self.fetcher(feed_entry["url"])
        seen = set(feed_entry.get("seen") or [])
        return [item for item in data.items if item.guid not in seen and item.url]

    @staticmethod
    def _target_path(feed_entry: Dict[str, Any], item: FeedItem, directory: Path) -> Path:
        extension = guess_extension(item)
        base = sanitize_filename(item.title or "episode")[:120]
        return directory / f"{base}{extension}"

    def check(
        self,
        feed_id: Optional[str] = None,
        *,
        download: bool = False,
        limit: Optional[int] = None,
        progress: Optional[Callable[[str, int, Optional[int]], None]] = None,
    ) -> List[Dict[str, Any]]:
        """Check one feed (or all) and optionally download new items."""
        entries = [self.store.get(feed_id)] if feed_id else self.store.list()
        if feed_id and not entries[0]:
            raise MVDError(f"Feed not found: {feed_id}")
        reports: List[Dict[str, Any]] = []
        for entry in entries:
            if not entry:
                continue
            report: Dict[str, Any] = {
                "feed_id": entry["id"],
                "url": entry["url"],
                "title": entry.get("title"),
                "new": [],
                "downloaded": [],
                "errors": [],
            }
            try:
                feed = self.fetcher(entry["url"])
                if feed.title and entry.get("title") in (None, "", entry["url"]):
                    entry["title"] = feed.title
                items = self.new_items(entry, feed)
                report["title"] = entry["title"]
                report["new"] = [item.as_dict() for item in items]
                if limit is not None and limit >= 0:
                    items = items[: int(limit)]
                if download:
                    directory = ensure_dir(entry.get("output_dir") or ".")
                    done_guids: List[str] = []
                    for item in items:
                        target = self._target_path(entry, item, directory)
                        try:
                            def _progress(done: int, total: Optional[int], name: str = str(target)) -> None:
                                if progress:
                                    progress(name, done, total)

                            path = download_url(
                                item.url,
                                target,
                                timeout=max(60.0, self.timeout),
                                progress=_progress,
                            )
                            report["downloaded"].append(
                                {"guid": item.guid, "title": item.title, "path": str(path), "ok": True}
                            )
                            done_guids.append(item.guid)
                        except Exception as exc:
                            report["errors"].append(
                                {"guid": item.guid, "title": item.title, "error": str(exc)}
                            )
                    if done_guids:
                        self.store.mark_seen(entry["id"], done_guids)
                entry["last_checked"] = time.strftime("%Y-%m-%d %H:%M:%S")
                entry["last_error"] = None
            except Exception as exc:
                report["errors"].append({"error": str(exc)})
                entry["last_error"] = str(exc)
            # Persist title, last_checked and last_error.
            stored = self.store._feeds.get(entry["id"])
            if stored is not None:
                stored.update(
                    {
                        key: entry.get(key)
                        for key in ("title", "last_checked", "last_error")
                    }
                )
                self.store.save()
            self._history(
                {
                    "time": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "feed_id": entry["id"],
                    "url": entry["url"],
                    "new": len(report["new"]),
                    "downloaded": len(report["downloaded"]),
                    "errors": len(report["errors"]),
                }
            )
            reports.append(report)
        return reports

    def due_feeds(self, now: Optional[float] = None) -> List[Dict[str, Any]]:
        """Feeds whose interval since the last check has passed."""
        current = now if now is not None else time.time()
        due = []
        for entry in self.store.list():
            last = entry.get("last_checked")
            interval = int(entry.get("interval_minutes") or 60) * 60
            if not last:
                due.append(entry)
                continue
            try:
                parsed = time.mktime(time.strptime(str(last), "%Y-%m-%d %H:%M:%S"))
            except ValueError:
                due.append(entry)
                continue
            if current - parsed >= interval:
                due.append(entry)
        return due

    def check_due(self, download: bool = True, limit: Optional[int] = None) -> List[Dict[str, Any]]:
        """Check only the feeds that are due now."""
        reports: List[Dict[str, Any]] = []
        for entry in self.due_feeds():
            reports.extend(self.check(entry["id"], download=download, limit=limit))
        return reports


__all__ = [
    "Feed",
    "FeedItem",
    "FeedManager",
    "FeedStore",
    "default_feeds_path",
    "default_rss_history_path",
    "download_url",
    "fetch_feed",
    "fetch_feed_bytes",
    "guess_extension",
    "parse_feed",
]
