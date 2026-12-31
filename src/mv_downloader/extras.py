"""Extra features: lyrics, speech-to-text transcripts."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Union
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .exceptions import MVDError
from .subtitles import to_srt, Cue


def fetch_lyrics(
    title: str,
    artist: Optional[str] = None,
    duration: Optional[float] = None,
    timeout: float = 10.0,
) -> Optional[Dict[str, Any]]:
    """Find lyrics on LRCLIB (no API key needed).

    Returns a dict with ``lyrics``, ``synced_lyrics``, ``title``, ``artist``,
    ``album`` and ``duration``, or None when nothing was found.
    """
    clean_title = (title or "").strip()
    if not clean_title:
        return None
    params: Dict[str, Any] = {"track_name": clean_title}
    if artist:
        params["artist_name"] = artist
    if duration:
        params["duration"] = int(duration)
    url = "https://lrclib.net/api/search?" + urlencode(params)
    request = Request(
        url,
        headers={
            "User-Agent": "mv-downloader (https://github.com/MrAmirR3zaie)",
            "Accept": "application/json",
        },
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8"))
    except Exception as exc:
        raise MVDError(f"Lyrics service failed: {exc}") from exc
    if not isinstance(data, list) or not data:
        return None
    best = next((item for item in data if item.get("syncedLyrics")), data[0])
    return {
        "title": best.get("trackName") or clean_title,
        "artist": best.get("artistName") or artist,
        "album": best.get("albumName"),
        "duration": best.get("duration"),
        "lyrics": best.get("plainLyrics") or best.get("syncedLyrics"),
        "synced_lyrics": best.get("syncedLyrics"),
    }


def save_lyrics(
    lyrics: Dict[str, Any],
    output_dir: Union[str, Path] = ".",
    filename: Optional[str] = None,
) -> Path:
    """Save lyrics as an ``.lrc`` file and return its path."""
    directory = Path(output_dir).expanduser()
    directory.mkdir(parents=True, exist_ok=True)
    stem = filename or f"{lyrics.get('artist') or 'Unknown'} - {lyrics.get('title') or 'lyrics'}"
    safe = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", str(stem)).strip(" .") or "lyrics"
    target = directory / f"{safe}.lrc"
    content = lyrics.get("synced_lyrics") or lyrics.get("lyrics") or ""
    header = f"[ti:{lyrics.get('title') or ''}]\n[ar:{lyrics.get('artist') or ''}]\n"
    if lyrics.get("synced_lyrics"):
        target.write_text(header + content, encoding="utf-8")
    else:
        target.write_text(content, encoding="utf-8")
    return target


def transcribe_audio(
    path: Union[str, Path],
    model: str = "base",
    language: Optional[str] = None,
    output_format: str = "txt",
) -> str:
    """Turn speech in *path* into text with Whisper.

    Needs the optional package ``faster-whisper`` (or ``openai-whisper``):
    ``pip install faster-whisper``.
    Raises :class:`MVDError` when no Whisper package is installed.
    """
    audio = Path(path).expanduser()
    if not audio.is_file():
        raise MVDError(f"Audio file not found: {audio}")
    try:
        from faster_whisper import WhisperModel  # type: ignore

        engine = WhisperModel(model)
        segments, _info = engine.transcribe(str(audio), language=language)
        rows = [(seg.start, seg.end, seg.text.strip()) for seg in segments]
    except ImportError:
        try:
            import whisper  # type: ignore

            engine = whisper.load_model(model)
            data = engine.transcribe(str(audio), language=language, fp16=False)
            rows = []
            for seg in data.get("segments") or []:
                rows.append((float(seg.get("start", 0)), float(seg.get("end", 0)), str(seg.get("text", "")).strip()))
        except ImportError as exc:
            raise MVDError(
                "Whisper is not installed. Run: pip install faster-whisper"
            ) from exc

    if output_format.lower() == "srt":
        cues: List[Cue] = []
        for start, end, text in rows:
            cues.append(
                Cue(
                    len(cues) + 1,
                    _srt_time(float(start)),
                    _srt_time(float(end)),
                    text,
                )
            )
        return to_srt(cues)
    return "\n".join(text for _start, _end, text in rows if text)


def _srt_time(seconds: float) -> str:
    ms = int(round(max(0.0, seconds) * 1000))
    hours, rest = divmod(ms, 3_600_000)
    minutes, rest = divmod(rest, 60_000)
    secs, millis = divmod(rest, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def write_transcript(
    text: str,
    source_path: Union[str, Path],
    output_format: str = "txt",
) -> Path:
    """Write transcript text next to *source_path*."""
    source = Path(source_path).expanduser()
    target = source.with_suffix(f".{output_format.lower()}")
    target.write_text(text, encoding="utf-8")
    return target


__all__ = [
    "fetch_lyrics",
    "save_lyrics",
    "transcribe_audio",
    "write_transcript",
]
