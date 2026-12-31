"""Plugin-based site extractors for Instagram, TikTok, X, Spotify and yt-dlp sites.

Every platform lives in its own class.  The registry picks the extractor whose
URL patterns match, and plugins can add more extractors with the official
plugin API (see ``docs/developer.md``).

Rules:
* Only public data or data the user is allowed to access with their own cookies
  and session is used.
* Spotify support reads metadata through the official oEmbed / Web API only.
  DRM-protected audio is never downloaded or decrypted.
"""

from __future__ import annotations

import json
import os
import re
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Pattern, Sequence

from .exceptions import MVDError

EXTRACTOR_API_VERSION = 1


class ExtractorError(MVDError):
    """Extractor failure with a site-specific, user-readable message."""


@dataclass
class MediaInfo:
    """Normalised information about one media item."""

    site: str
    url: str
    title: str = ""
    uploader: Optional[str] = None
    thumbnail: Optional[str] = None
    duration: Optional[float] = None
    media_id: Optional[str] = None
    description: Optional[str] = None
    formats: List[Dict[str, Any]] = field(default_factory=list)
    extra: Dict[str, Any] = field(default_factory=dict)
    downloadable: bool = True

    def as_dict(self) -> Dict[str, Any]:
        return {
            "site": self.site,
            "url": self.url,
            "title": self.title,
            "uploader": self.uploader,
            "thumbnail": self.thumbnail,
            "duration": self.duration,
            "media_id": self.media_id,
            "description": self.description,
            "formats": list(self.formats),
            "extra": dict(self.extra),
            "downloadable": self.downloadable,
        }


class BaseExtractor:
    """Base class for all extractors.

    Set ``name``, ``patterns`` and ``priority`` (higher wins).  Implement
    :meth:`extract` and return a :class:`MediaInfo` or a dict.
    """

    name = "base"
    patterns: Sequence[str] = ()
    priority = 10
    plugin_type = "extractor"

    def __init__(self, **options: Any):
        self.options = dict(options)

    def matches(self, url: str) -> bool:
        text = str(url or "")
        return any(re.match(pattern, text, re.IGNORECASE) for pattern in self.patterns)

    def info(self) -> Dict[str, Any]:
        return {"name": self.name, "priority": self.priority, "patterns": list(self.patterns)}

    def extract(self, url: str, **options: Any) -> MediaInfo:  # pragma: no cover - interface
        raise NotImplementedError


def _ytdlp_options(options: Dict[str, Any]) -> Dict[str, Any]:
    opts: Dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "noplaylist": True,
        "socket_timeout": 30,
    }
    cookiefile = options.get("cookiefile")
    if cookiefile:
        opts["cookiefile"] = str(cookiefile)
    browser = options.get("cookies_from_browser")
    if browser:
        opts["cookiesfrombrowser"] = (str(browser),)
    proxy = options.get("proxy")
    if proxy:
        opts["proxy"] = str(proxy)
    return opts


def extract_with_ytdlp(url: str, **options: Any) -> Dict[str, Any]:
    """Call yt-dlp's official Python API without downloading."""
    try:
        import yt_dlp  # type: ignore
    except Exception as exc:  # pragma: no cover - dependency is required
        raise ExtractorError("yt-dlp is not installed. Run: pip install yt-dlp") from exc
    try:
        with yt_dlp.YoutubeDL(_ytdlp_options(options)) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as exc:
        message = str(exc)
        lowered = message.lower()
        if "login" in lowered or "cookies" in lowered or "sign in" in lowered:
            raise ExtractorError(
                "This content needs a login. Use your own cookies with --cookies-from-browser "
                "or --cookiefile. MediaVault does not bypass logins or access controls."
            ) from exc
        if "private" in lowered:
            raise ExtractorError("This content is private. Only your own authorized session can open it.") from exc
        if "unavailable" in lowered or "not available" in lowered:
            raise ExtractorError("This content is not available in your region or was removed.") from exc
        raise ExtractorError(f"Could not read media info: {message}") from exc
    if not isinstance(info, dict):
        raise ExtractorError("The site returned no media info.")
    return info


def _info_from_ytdlp(site: str, url: str, info: Dict[str, Any]) -> MediaInfo:
    formats: List[Dict[str, Any]] = []
    for fmt in info.get("formats") or []:
        if not isinstance(fmt, dict):
            continue
        formats.append(
            {
                "format_id": fmt.get("format_id"),
                "ext": fmt.get("ext"),
                "width": fmt.get("width"),
                "height": fmt.get("height"),
                "fps": fmt.get("fps"),
                "vcodec": fmt.get("vcodec"),
                "acodec": fmt.get("acodec"),
                "filesize": fmt.get("filesize") or fmt.get("filesize_approx"),
                "note": fmt.get("format_note"),
            }
        )
    return MediaInfo(
        site=site,
        url=url,
        title=str(info.get("title") or ""),
        uploader=info.get("uploader") or info.get("channel") or info.get("creator"),
        thumbnail=info.get("thumbnail"),
        duration=float(info["duration"]) if info.get("duration") is not None else None,
        media_id=str(info.get("id") or ""),
        description=info.get("description"),
        formats=formats,
        extra={
            "webpage_url": info.get("webpage_url") or url,
            "view_count": info.get("view_count"),
            "like_count": info.get("like_count"),
            "upload_date": info.get("upload_date"),
            "extractor_key": info.get("extractor_key"),
        },
    )


class YtDlpExtractor(BaseExtractor):
    """Fallback extractor for every site that yt-dlp supports."""

    name = "ytdlp"
    patterns = (r"^https?://",)
    priority = 0

    def extract(self, url: str, **options: Any) -> MediaInfo:
        info = extract_with_ytdlp(url, **options)
        return _info_from_ytdlp(self.name, url, info)


class _SiteYtDlpExtractor(BaseExtractor):
    site = "site"
    login_hint = "This content may need a login. Pass your own cookies (never share them)."

    def extract(self, url: str, **options: Any) -> MediaInfo:
        try:
            info = extract_with_ytdlp(url, **options)
        except ExtractorError as exc:
            raise ExtractorError(f"{self.site}: {exc}. {self.login_hint}") from exc
        result = _info_from_ytdlp(self.site, url, info)
        if not result.title and not result.formats:
            raise ExtractorError(f"{self.site}: no media was found at this link.")
        return result


class InstagramExtractor(_SiteYtDlpExtractor):
    name = "instagram"
    site = "instagram"
    priority = 30
    patterns = (r"^https?://(?:www\.)?instagram\.com/(?:p|reel|reels|tv|stories)/",)
    login_hint = "Public posts work without cookies; private posts need your own session cookies."


class TikTokExtractor(_SiteYtDlpExtractor):
    name = "tiktok"
    site = "tiktok"
    priority = 30
    patterns = (r"^https?://(?:www\.|m\.|vm\.|vt\.)?tiktok\.com/",)
    login_hint = "Some videos are region-locked or need your own cookies."


class TwitterExtractor(_SiteYtDlpExtractor):
    name = "x"
    site = "x"
    priority = 30
    patterns = (r"^https?://(?:www\.|mobile\.)?(?:twitter|x)\.com/",)
    login_hint = "Sensitive or age-restricted posts need your own login cookies."


class YouTubeExtractor(_SiteYtDlpExtractor):
    name = "youtube"
    site = "youtube"
    priority = 20
    patterns = (r"^https?://(?:www\.|m\.|music\.)?(?:youtube\.com|youtu\.be)/",)
    login_hint = "Age-restricted or member videos need your own cookies."


SPOTIFY_PATTERNS = (
    r"^https?://open\.spotify\.com/(?:intl-[a-z]{2}/)?(track|album|playlist|episode|show|artist)/([A-Za-z0-9]+)",
    r"^https?://spotify\.link/[A-Za-z0-9]+",
)


class SpotifyExtractor(BaseExtractor):
    """Spotify metadata only (official oEmbed and Web API).

    MediaVault does not download or decrypt Spotify audio.  Tracks in a
    playlist are listed only when the user provides their own Spotify Web API
    credentials (``MVD_SPOTIFY_CLIENT_ID`` and ``MVD_SPOTIFY_CLIENT_SECRET``)
    and the public Web API returns the playlist.
    """

    name = "spotify"
    priority = 40
    patterns = SPOTIFY_PATTERNS
    oembed_url = "https://open.spotify.com/oembed"
    token_url = "https://accounts.spotify.com/api/token"
    api_url = "https://api.spotify.com/v1"

    def _fetch_json(self, url: str, headers: Optional[Dict[str, str]] = None, data: Optional[bytes] = None) -> Dict[str, Any]:
        request = urllib.request.Request(url, data=data, headers=headers or {})
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                return json.loads(response.read().decode("utf-8") or "{}")
        except Exception as exc:
            raise ExtractorError(f"Spotify metadata request failed: {exc}") from exc

    def _kind_and_id(self, url: str) -> tuple[str, str]:
        match = re.match(SPOTIFY_PATTERNS[0], url, re.IGNORECASE)
        if not match:
            return "unknown", ""
        return match.group(1).lower(), match.group(2)

    def _app_token(self) -> Optional[str]:
        client_id = os.environ.get("MVD_SPOTIFY_CLIENT_ID")
        client_secret = os.environ.get("MVD_SPOTIFY_CLIENT_SECRET")
        if not client_id or not client_secret:
            return None
        import base64

        basic = base64.b64encode(f"{client_id}:{client_secret}".encode()).decode()
        payload = urllib.parse.urlencode({"grant_type": "client_credentials"}).encode()
        try:
            data = self._fetch_json(
                self.token_url,
                {"Authorization": f"Basic {basic}", "Content-Type": "application/x-www-form-urlencoded"},
                payload,
            )
        except ExtractorError:
            return None
        return data.get("access_token")

    def extract(self, url: str, **options: Any) -> MediaInfo:
        kind, media_id = self._kind_and_id(url)
        query = urllib.parse.urlencode({"url": url})
        oembed = self._fetch_json(f"{self.oembed_url}?{query}")
        info = MediaInfo(
            site="spotify",
            url=url,
            title=str(oembed.get("title") or "Spotify item"),
            uploader=oembed.get("author_name"),
            thumbnail=oembed.get("thumbnail_url"),
            duration=None,
            media_id=media_id or None,
            description="Spotify metadata only. Audio streams are DRM protected and not downloaded.",
            extra={"kind": kind, "provider": oembed.get("provider_name"), "thumb_width": oembed.get("thumbnail_width")},
            downloadable=False,
        )
        if kind == "track" and media_id:
            token = self._app_token()
            if token:
                try:
                    track = self._fetch_json(
                        f"{self.api_url}/tracks/{media_id}", {"Authorization": f"Bearer {token}"}
                    )
                    info.title = str(track.get("name") or info.title)
                    info.duration = (float(track.get("duration_ms") or 0) / 1000.0) or None
                    artists = ", ".join(a.get("name", "") for a in track.get("artists") or [])
                    info.uploader = artists or info.uploader
                    info.extra["album"] = (track.get("album") or {}).get("name")
                    info.extra["release_date"] = (track.get("album") or {}).get("release_date")
                    info.extra["external_url"] = (track.get("external_urls") or {}).get("spotify")
                except ExtractorError:
                    pass
        elif kind == "playlist" and media_id:
            token = self._app_token()
            if token:
                try:
                    playlist = self._fetch_json(
                        f"{self.api_url}/playlists/{media_id}",
                        {"Authorization": f"Bearer {token}"},
                    )
                    tracks = []
                    for entry in ((playlist.get("tracks") or {}).get("items") or [])[:200]:
                        track = entry.get("track") or {}
                        tracks.append(
                            {
                                "title": track.get("name"),
                                "artists": [a.get("name") for a in track.get("artists") or []],
                                "duration_seconds": (float(track.get("duration_ms") or 0) / 1000.0) or None,
                                "url": (track.get("external_urls") or {}).get("spotify"),
                            }
                        )
                    info.extra["tracks"] = tracks
                    info.extra["track_count"] = len(tracks)
                except ExtractorError:
                    pass
        return info


class ExtractorRegistry:
    """Find and run the right extractor for a URL."""

    def __init__(self, extractors: Optional[Iterable[BaseExtractor]] = None, *, with_builtins: bool = True):
        self._extractors: List[BaseExtractor] = []
        if with_builtins:
            for cls in (
                SpotifyExtractor,
                InstagramExtractor,
                TikTokExtractor,
                TwitterExtractor,
                YouTubeExtractor,
                YtDlpExtractor,
            ):
                self.register(cls())
        for extractor in extractors or []:
            self.register(extractor)

    def register(self, extractor: Any, *, options: Optional[Dict[str, Any]] = None) -> None:
        if isinstance(extractor, type) and issubclass(extractor, BaseExtractor):
            extractor = extractor(**(options or {}))
        if not isinstance(extractor, BaseExtractor):
            raise ExtractorError("Extractor must be a BaseExtractor subclass or instance.")
        self._extractors = [item for item in self._extractors if item.name != extractor.name]
        self._extractors.append(extractor)
        self._extractors.sort(key=lambda item: item.priority, reverse=True)

    def get(self, url: str) -> Optional[BaseExtractor]:
        for extractor in self._extractors:
            if extractor.matches(url):
                return extractor
        return None

    def extract(self, url: str, **options: Any) -> MediaInfo:
        extractor = self.get(url)
        if extractor is None:
            raise ExtractorError(f"No extractor supports this URL: {url}")
        result = extractor.extract(url, **options)
        if isinstance(result, dict):
            result = MediaInfo(**{"site": extractor.name, "url": url, **result})
        if not isinstance(result, MediaInfo):
            raise ExtractorError("Extractor returned an unsupported result type.")
        return result

    def describe(self) -> List[Dict[str, Any]]:
        return [extractor.info() for extractor in self._extractors]

    def load_plugins(self, plugin_manager: Any) -> List[str]:
        """Register extractors from plugins.

        A plugin can define ``register_extractors(registry)`` or expose classes
        with ``plugin_type = "extractor"``.
        """
        loaded: List[str] = []
        for plugin in getattr(plugin_manager, "plugins", []):
            register = getattr(plugin, "register_extractors", None)
            if callable(register):
                try:
                    register(self)
                    loaded.append(getattr(plugin, "__name__", str(plugin)))
                except Exception:
                    continue
            for value in vars(plugin).values() if hasattr(plugin, "__dict__") else []:
                if (
                    isinstance(value, type)
                    and issubclass(value, BaseExtractor)
                    and value is not BaseExtractor
                    and value.__module__ == getattr(plugin, "__name__", "")
                ):
                    try:
                        self.register(value())
                        loaded.append(value.name)
                    except Exception:
                        continue
        return loaded


__all__ = [
    "BaseExtractor",
    "EXTRACTOR_API_VERSION",
    "ExtractorError",
    "ExtractorRegistry",
    "InstagramExtractor",
    "MediaInfo",
    "SpotifyExtractor",
    "TikTokExtractor",
    "TwitterExtractor",
    "YtDlpExtractor",
    "YouTubeExtractor",
    "extract_with_ytdlp",
]
