"""Subtitle helpers: clean, shift and translate SRT files."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional, Sequence, Union
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

from .exceptions import MVDError

_TIME_RE = re.compile(
    r"(\d{2}):(\d{2}):(\d{2})[,.](\d{3})\s*-->\s*(\d{2}):(\d{2}):(\d{2})[,.](\d{3})"
)
_TAG_RE = re.compile(r"<[^>]+>|\{[^}]*\}")
_WORD_RE = re.compile(r"[A-Za-z\u0600-\u06FF]")

# translator(text, source_lang, target_lang) -> translated text
Translator = Callable[[str, str, str], str]


@dataclass
class Cue:
    """One subtitle entry."""

    index: int
    start: str
    end: str
    text: str


def _to_ms(h: str, m: str, s: str, ms: str) -> int:
    return ((int(h) * 60 + int(m)) * 60 + int(s)) * 1000 + int(ms)


def _from_ms(value: int) -> str:
    value = max(0, int(value))
    hours, rest = divmod(value, 3_600_000)
    minutes, rest = divmod(rest, 60_000)
    seconds, millis = divmod(rest, 1000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"


def parse_srt(text: str) -> List[Cue]:
    """Parse SRT text into cues. Malformed blocks are skipped."""
    cues: List[Cue] = []
    blocks = re.split(r"\r?\n\s*\r?\n", text.replace("\r\n", "\n").strip())
    for block in blocks:
        lines = [line.strip() for line in block.split("\n") if line.strip()]
        if len(lines) < 2:
            continue
        time_index = 1 if lines[0].isdigit() else 0
        if len(lines) <= time_index:
            continue
        match = _TIME_RE.search(lines[time_index])
        if not match:
            continue
        start = f"{match.group(1)}:{match.group(2)}:{match.group(3)},{match.group(4)}"
        end = f"{match.group(5)}:{match.group(6)}:{match.group(7)},{match.group(8)}"
        cues.append(Cue(len(cues) + 1, start, end, "\n".join(lines[time_index + 1 :])))
    return cues


def to_srt(cues: Sequence[Cue]) -> str:
    """Build SRT text from cues."""
    parts = []
    for number, cue in enumerate(cues, 1):
        parts.append(f"{number}\n{cue.start} --> {cue.end}\n{cue.text}\n")
    return "\n".join(parts)


def clean_srt(text: str) -> str:
    """Remove style tags, duplicate lines and extra blank lines from SRT text."""
    cues = parse_srt(text)
    cleaned: List[Cue] = []
    for cue in cues:
        lines: List[str] = []
        for raw in cue.text.split("\n"):
            line = _TAG_RE.sub("", raw).strip()
            if line and (not lines or lines[-1] != line):
                lines.append(line)
        if lines:
            cleaned.append(Cue(cue.index, cue.start, cue.end, "\n".join(lines)))
    return to_srt(cleaned) if cleaned else text


def shift_srt(text: str, seconds: float) -> str:
    """Move every cue in *text* by *seconds* (negative moves earlier)."""
    cues = parse_srt(text)
    if not cues:
        return text
    offset = int(round(float(seconds) * 1000))
    shifted: List[Cue] = []
    for cue in cues:
        start = _TIME_RE.search(f"{cue.start} --> {cue.end}")
        if not start:
            continue
        start_ms = _to_ms(*start.group(1, 2, 3, 4)) + offset
        end_ms = _to_ms(*start.group(5, 6, 7, 8)) + offset
        if end_ms <= 0:
            continue
        start_ms = max(0, start_ms)
        shifted.append(
            Cue(cue.index, _from_ms(start_ms), _from_ms(end_ms), cue.text)
        )
    return to_srt(shifted)


def _mymemory_translate(text: str, source_lang: str, target_lang: str, timeout: float = 10.0) -> str:
    src = "autodetect" if source_lang in ("auto", "", None) else source_lang
    query = urlencode({"q": text, "langpair": f"{src}|{target_lang}"})
    url = f"https://api.mymemory.translated.net/get?{query}"
    request = Request(url, headers={"User-Agent": "mv-downloader (https://github.com/MrAmirR3zaie)"})
    try:
        with urlopen(request, timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8"))
    except Exception as exc:
        raise MVDError(f"Translation service failed: {exc}") from exc
    translated = (data.get("responseData") or {}).get("translatedText")
    if not translated:
        raise MVDError("Translation service returned no text.")
    return str(translated)


def translate_srt(
    text: str,
    target_lang: str,
    source_lang: str = "auto",
    translator: Optional[Translator] = None,
) -> str:
    """Translate the text of every cue in *text*.

    The default service uses the free MyMemory web API. Pass *translator* to use
    your own function ``(text, source_lang, target_lang) -> str`` (or offline).
    """
    if not target_lang:
        raise ValueError("target_lang must not be empty")
    translate = translator or _mymemory_translate
    cues = parse_srt(text)
    if not cues:
        raise MVDError("No subtitle cues found.")
    cache: dict = {}
    result: List[Cue] = []
    for cue in cues:
        lines: List[str] = []
        for line in cue.text.split("\n"):
            plain = line.strip()
            if not plain:
                continue
            if not _WORD_RE.search(plain):
                # Numbers, music notes and symbols stay unchanged.
                lines.append(plain)
                continue
            if plain not in cache:
                cache[plain] = translate(plain, source_lang, target_lang)
            lines.append(cache[plain])
        result.append(Cue(cue.index, cue.start, cue.end, "\n".join(lines)))
    return to_srt(result)


def translate_srt_file(
    path: Union[str, Path],
    target_lang: str,
    output: Optional[Union[str, Path]] = None,
    source_lang: str = "auto",
    translator: Optional[Translator] = None,
) -> Path:
    """Translate an SRT file and save it as ``<name>.<lang>.srt`` by default."""
    source = Path(path).expanduser()
    if not source.is_file():
        raise MVDError(f"Subtitle file not found: {source}")
    text = source.read_text(encoding="utf-8", errors="replace")
    translated = translate_srt(text, target_lang, source_lang=source_lang, translator=translator)
    target = Path(output).expanduser() if output else source.with_name(
        f"{source.stem}.{target_lang}.srt"
    )
    target.write_text(clean_srt(translated), encoding="utf-8")
    return target


__all__ = [
    "Cue",
    "parse_srt",
    "to_srt",
    "clean_srt",
    "shift_srt",
    "translate_srt",
    "translate_srt_file",
]
