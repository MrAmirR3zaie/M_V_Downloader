"""Subtitle helpers: clean, shift and translate SRT files."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, Union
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
    request = Request(url, headers={"User-Agent": "mediavault (https://github.com/MrAmirR3zaie)"})
    try:
        with urlopen(request, timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8"))
    except Exception as exc:
        raise MVDError(f"Translation service failed: {exc}") from exc
    translated = (data.get("responseData") or {}).get("translatedText")
    if not translated:
        raise MVDError("Translation service returned no text.")
    return str(translated)


def _libre_translate(
    text: str, source_lang: str, target_lang: str, timeout: float = 10.0
) -> str:
    src = "auto" if source_lang in ("auto", "", None) else source_lang
    body = json.dumps({"q": text, "source": src, "target": target_lang, "format": "text"}).encode("utf-8")
    request = Request(
        "https://libretranslate.de/translate",
        data=body,
        headers={
            "User-Agent": "mediavault (https://github.com/MrAmirR3zaie)",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8"))
    except Exception as exc:
        raise MVDError(f"LibreTranslate failed: {exc}") from exc
    translated = data.get("translatedText")
    if not translated:
        raise MVDError("LibreTranslate returned no text.")
    return str(translated)


def _lingva_translate(
    text: str, source_lang: str, target_lang: str, timeout: float = 10.0
) -> str:
    src = "auto" if source_lang in ("auto", "", None) else source_lang
    url = f"https://lingva.ml/api/v1/{quote(src)}/{quote(target_lang)}/{quote(text)}"
    request = Request(url, headers={"User-Agent": "mediavault (https://github.com/MrAmirR3zaie)"})
    try:
        with urlopen(request, timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8"))
    except Exception as exc:
        raise MVDError(f"Lingva failed: {exc}") from exc
    translated = data.get("translation")
    if not translated:
        raise MVDError("Lingva returned no text.")
    return str(translated)


SERVICES: Dict[str, Callable[..., str]] = {
    "mymemory": _mymemory_translate,
    "libre": _libre_translate,
    "lingva": _lingva_translate,
}


def translate_text(
    text: str,
    source_lang: str,
    target_lang: str,
    service: str = "auto",
    timeout: float = 10.0,
) -> str:
    """Translate one line with a service chain. Try the next service on errors."""
    name = (service or "auto").lower()
    if name in SERVICES:
        return SERVICES[name](text, source_lang, target_lang, timeout=timeout)
    if name not in ("", "auto"):
        raise MVDError(f"Unknown translation service {service!r}. Use auto, mymemory, libre or lingva.")
    errors: List[str] = []
    for label, func in SERVICES.items():
        try:
            result = func(text, source_lang, target_lang, timeout=timeout)
            if result:
                return result
        except Exception as exc:
            errors.append(f"{label}: {exc}")
    raise MVDError("All translation services failed. " + "; ".join(errors))


class TranslationMemory:
    """Save translated lines in a JSON file and reuse them for later files."""

    def __init__(self, path: Union[str, Path]):
        self.path = Path(path).expanduser()
        self._data: Dict[str, str] = {}
        if self.path.is_file():
            try:
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    self._data = {str(k): str(v) for k, v in loaded.items()}
            except (OSError, json.JSONDecodeError):
                self._data = {}

    @staticmethod
    def key(source_lang: str, target_lang: str, text: str) -> str:
        return json.dumps([source_lang, target_lang, text], ensure_ascii=False)

    def get(self, source_lang: str, target_lang: str, text: str) -> Optional[str]:
        return self._data.get(self.key(source_lang, target_lang, text))

    def put(self, source_lang: str, target_lang: str, text: str, translated: str) -> None:
        self._data[self.key(source_lang, target_lang, text)] = translated

    def __len__(self) -> int:
        return len(self._data)

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self._data, ensure_ascii=False, indent=1), encoding="utf-8")


def translate_srt(
    text: str,
    target_lang: str,
    source_lang: str = "auto",
    translator: Optional[Translator] = None,
    memory: Optional[TranslationMemory] = None,
) -> str:
    """Translate the text of every cue in *text*.

    Without *translator*, a chain of free services is tried (MyMemory, then
    LibreTranslate, then Lingva). Pass *translator* to use your own function
    ``(text, source_lang, target_lang) -> str`` (or offline).
    """
    if not target_lang:
        raise ValueError("target_lang must not be empty")
    translate = translator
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
            if plain in cache:
                lines.append(cache[plain])
                continue
            remembered = memory.get(source_lang, target_lang, plain) if memory else None
            if remembered is not None:
                cache[plain] = remembered
            else:
                value = translate(plain, source_lang, target_lang) if translate else translate_text(
                    plain, source_lang, target_lang
                )
                cache[plain] = value
                if memory is not None:
                    memory.put(source_lang, target_lang, plain, value)
            lines.append(cache[plain])
        result.append(Cue(cue.index, cue.start, cue.end, "\n".join(lines)))
    return to_srt(result)


def translate_srt_file(
    path: Union[str, Path],
    target_lang: str,
    output: Optional[Union[str, Path]] = None,
    source_lang: str = "auto",
    translator: Optional[Translator] = None,
    service: str = "auto",
    memory: Optional[Union[TranslationMemory, str, Path]] = None,
) -> Path:
    """Translate an SRT file and save it as ``<name>.<lang>.srt`` by default.

    *memory* can be a :class:`TranslationMemory` or a JSON file path.
    """
    source = Path(path).expanduser()
    if not source.is_file():
        raise MVDError(f"Subtitle file not found: {source}")
    text = source.read_text(encoding="utf-8", errors="replace")
    memory_obj: Optional[TranslationMemory]
    if isinstance(memory, TranslationMemory):
        memory_obj = memory
    elif memory:
        memory_obj = TranslationMemory(memory)
    else:
        memory_obj = None
    if translator is None:
        def translator(text_line: str, src: str, tgt: str) -> str:
            return translate_text(text_line, src, tgt, service=service)

    translated = translate_srt(
        text,
        target_lang,
        source_lang=source_lang,
        translator=translator,
        memory=memory_obj,
    )
    target = Path(output).expanduser() if output else source.with_name(
        f"{source.stem}.{target_lang}.srt"
    )
    target.write_text(clean_srt(translated), encoding="utf-8")
    if memory_obj is not None:
        memory_obj.save()
    return target


def detect_language(text: str) -> Optional[str]:
    """Guess the main language of subtitle or plain text from its letters."""
    value = re.sub(r"\d{2}:\d{2}:\d{2},\d{3}.*|^\d+$", "", str(text), flags=re.MULTILINE)
    counts = {
        "fa": len(re.findall(r"[\u067e\u0686\u0698\u06af\u06a9\u06cc]", value)),
        "ar": len(re.findall(r"[\u0600-\u06ff]", value)),
        "ru": len(re.findall(r"[\u0400-\u04ff]", value)),
        "hi": len(re.findall(r"[\u0900-\u097f]", value)),
        "zh": len(re.findall(r"[\u4e00-\u9fff]", value)),
        "ja": len(re.findall(r"[\u3040-\u30ff]", value)),
        "ko": len(re.findall(r"[\uac00-\ud7af]", value)),
        "en": len(re.findall(r"[A-Za-z]", value)),
    }
    best = max(counts, key=lambda code: counts[code])
    best_count = counts[best]
    if best_count == 0:
        return None
    # Persian has its own letters, so prefer it when they appear often enough.
    if counts["fa"] > 0 and counts["fa"] >= 0.1 * counts["ar"]:
        return "fa"
    if best == "ar" and counts["ar"] == counts["fa"]:
        return "ar"
    return best


def search_subtitles(
    directory: Union[str, Path],
    query: str,
    extensions: Sequence[str] = (".srt", ".vtt"),
    limit: int = 100,
) -> List[Dict[str, Any]]:
    """Search *query* in subtitle files under *directory*."""
    needle = str(query or "").strip().lower()
    if not needle:
        return []
    root = Path(directory).expanduser()
    if not root.is_dir():
        raise MVDError(f"Folder not found: {root}")
    suffixes = {ext.lower() if ext.startswith(".") else "." + ext.lower() for ext in extensions}
    matches: List[Dict[str, Any]] = []
    files: List[Path] = []
    for path in sorted(root.rglob("*")):
        if path.is_file() and path.suffix.lower() in suffixes:
            files.append(path)
    for path in files:
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for number, line in enumerate(lines, 1):
            if needle in line.lower():
                matches.append({"file": str(path), "line": number, "text": line.strip()})
                if len(matches) >= max(1, int(limit)):
                    return matches
    return matches


# ---------------------------------------------------- format conversion
_VTT_TIME_RE = re.compile(
    r"(?:(\d{1,2}):)?(\d{2}):(\d{2})\.(\d{3})\s*-->\s*(?:(\d{1,2}):)?(\d{2}):(\d{2})\.(\d{3})"
)
_SUPPORTED_SUBTITLE_FORMATS = ("srt", "vtt", "ass")


def detect_subtitle_format(text: str) -> str:
    """Guess the subtitle format from its content (``srt``, ``vtt`` or ``ass``)."""
    value = str(text or "").lstrip("\ufeff")
    head = value[:400]
    if head.startswith("WEBVTT") or "\nWEBVTT" in head:
        return "vtt"
    if "[Script Info]" in head or "Dialogue:" in value[:4000]:
        return "ass"
    if _TIME_RE.search(value):
        return "srt"
    if _VTT_TIME_RE.search(value):
        return "vtt"
    return "srt"


def parse_vtt(text: str) -> List[Cue]:
    """Parse WebVTT text into cues."""
    cues: List[Cue] = []
    clean = str(text or "").replace("\ufeff", "").replace("\r\n", "\n")
    blocks = re.split(r"\n\s*\n", clean.strip())
    for block in blocks:
        lines = [line.strip() for line in block.split("\n") if line.strip()]
        if not lines or lines[0].startswith("WEBVTT") or lines[0].startswith("NOTE"):
            continue
        time_index = None
        match = None
        for index, line in enumerate(lines):
            found = _VTT_TIME_RE.search(line)
            if found:
                time_index = index
                match = found
                break
        if time_index is None or match is None:
            continue

        def to_ms(h: Optional[str], m: str, s: str, ms: str) -> int:
            return (((int(h or 0) * 60 + int(m)) * 60 + int(s)) * 1000) + int(ms)

        start_ms = to_ms(match.group(1), match.group(2), match.group(3), match.group(4))
        end_ms = to_ms(match.group(5), match.group(6), match.group(7), match.group(8))
        body = "\n".join(lines[time_index + 1 :])
        body = re.sub(r"<[^>]+>", "", body)
        cues.append(
            Cue(len(cues) + 1, _from_ms(start_ms), _from_ms(end_ms), body.strip())
        )
    return cues


def to_vtt(cues: Sequence[Cue]) -> str:
    """Build WebVTT text from cues."""
    parts = ["WEBVTT", ""]
    for number, cue in enumerate(cues, 1):
        start = cue.start.replace(",", ".")
        end = cue.end.replace(",", ".")
        parts.append(f"{number}\n{start} --> {end}\n{cue.text}\n")
    return "\n".join(parts)


def _ass_time(value: str) -> str:
    match = _TIME_RE.search(f"{value} --> {value}")
    if not match:
        return "0:00:00.00"
    ms = _to_ms(match.group(1), match.group(2), match.group(3), match.group(4))
    hours, rest = divmod(ms, 3_600_000)
    minutes, rest = divmod(rest, 60_000)
    seconds, millis = divmod(rest, 1000)
    return f"{hours:d}:{minutes:02d}:{seconds:02d}.{millis // 10:02d}"


def parse_ass(text: str) -> List[Cue]:
    """Parse the Dialogue lines of an ASS/SSA subtitle."""
    cues: List[Cue] = []
    for line in str(text or "").splitlines():
        if not line.startswith("Dialogue:"):
            continue
        payload = line[len("Dialogue:") :].strip()
        parts = payload.split(",", 9)
        if len(parts) < 10:
            continue
        start_raw, end_raw, body = parts[1].strip(), parts[2].strip(), parts[9]

        def ass_ms(value: str) -> int:
            match = re.match(r"(\d+):(\d{2}):(\d{2})[.](\d{2})", value)
            if not match:
                return 0
            h, m, s, cs = (int(part) for part in match.groups())
            return ((h * 60 + m) * 60 + s) * 1000 + cs * 10

        start_ms = ass_ms(start_raw)
        end_ms = ass_ms(end_raw)
        body = re.sub(r"\{[^}]*\}", "", body)
        body = body.replace("\\N", "\n").replace("\\n", "\n").strip()
        cues.append(Cue(len(cues) + 1, _from_ms(start_ms), _from_ms(end_ms), body))
    return cues


def to_ass(cues: Sequence[Cue], font: str = "Arial", font_size: int = 20) -> str:
    """Build a simple ASS subtitle from cues."""
    header = (
        "[Script Info]\nScriptType: v4.00+\nWrapStyle: 0\nScaledBorderAndShadow: yes\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, "
        "BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, "
        "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Default,{font},{font_size},&H00FFFFFF,&H000000FF,&H00000000,&H64000000,"
        "0,0,0,0,100,100,0,0,1,2,0,2,10,10,10,1\n\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    lines = []
    for cue in cues:
        body = cue.text.replace("\n", "\\N")
        lines.append(
            f"Dialogue: 0,{_ass_time(cue.start)},{_ass_time(cue.end)},Default,,0,0,0,,{body}"
        )
    return header + "\n".join(lines) + "\n"


def convert_subtitle_text(
    text: str,
    src_format: Optional[str] = None,
    dst_format: str = "srt",
) -> str:
    """Convert subtitle text between SRT, VTT and ASS."""
    target = str(dst_format or "srt").strip().lower().lstrip(".")
    if target not in _SUPPORTED_SUBTITLE_FORMATS:
        raise MVDError(
            f"Unsupported subtitle format {dst_format!r}. Use one of {', '.join(_SUPPORTED_SUBTITLE_FORMATS)}."
        )
    source = str(src_format or "").strip().lower().lstrip(".") or detect_subtitle_format(text)
    if source == "srt":
        cues = parse_srt(text)
    elif source == "vtt":
        cues = parse_vtt(text)
    elif source == "ass" or source == "ssa":
        cues = parse_ass(text)
    else:
        raise MVDError(f"Unsupported subtitle format: {src_format!r}")
    if not cues:
        raise MVDError("No subtitle cues were found in the file.")
    if target == "srt":
        return to_srt(cues)
    if target == "vtt":
        return to_vtt(cues)
    return to_ass(cues)


def convert_subtitle_file(
    src: Union[str, Path],
    dst_format: str,
    dst: Optional[Union[str, Path]] = None,
    *,
    offset_seconds: float = 0.0,
) -> Path:
    """Convert a subtitle file to another format and optionally shift the time."""
    source = Path(src).expanduser()
    if not source.is_file():
        raise MVDError(f"Subtitle file not found: {source}")
    target_format = str(dst_format or "srt").strip().lower().lstrip(".")
    if target_format not in _SUPPORTED_SUBTITLE_FORMATS:
        raise MVDError(
            f"Unsupported subtitle format {dst_format!r}. Use one of {', '.join(_SUPPORTED_SUBTITLE_FORMATS)}."
        )
    text = source.read_text(encoding="utf-8", errors="replace")
    source_format = detect_subtitle_format(text)
    if source_format == "srt":
        cues = parse_srt(text)
    elif source_format == "vtt":
        cues = parse_vtt(text)
    else:
        cues = parse_ass(text)
    if not cues:
        raise MVDError("No subtitle cues were found in the file.")
    if offset_seconds:
        offset_ms = int(round(float(offset_seconds) * 1000))
        shifted: List[Cue] = []
        for cue in cues:
            match = _TIME_RE.search(f"{cue.start} --> {cue.end}")
            if not match:
                continue
            start_ms = max(0, _to_ms(*match.group(1, 2, 3, 4)) + offset_ms)
            end_ms = _to_ms(*match.group(5, 6, 7, 8)) + offset_ms
            if end_ms <= 0:
                continue
            shifted.append(Cue(cue.index, _from_ms(start_ms), _from_ms(end_ms), cue.text))
        cues = shifted
    if target_format == "srt":
        output = to_srt(cues)
    elif target_format == "vtt":
        output = to_vtt(cues)
    else:
        output = to_ass(cues)
    target = Path(dst).expanduser() if dst else source.with_suffix(f".{target_format}")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(output, encoding="utf-8")
    return target


def resync_subtitle_file(
    src: Union[str, Path], offset_seconds: float, dst: Optional[Union[str, Path]] = None
) -> Path:
    """Move the timing of an existing subtitle file by *offset_seconds*."""
    source = Path(src).expanduser()
    if not source.is_file():
        raise MVDError(f"Subtitle file not found: {source}")
    text = source.read_text(encoding="utf-8", errors="replace")
    fmt = detect_subtitle_format(text)
    target = Path(dst).expanduser() if dst else source
    return convert_subtitle_file(source, fmt, target, offset_seconds=offset_seconds)


def batch_convert_subtitles(
    files: Sequence[Union[str, Path]],
    dst_format: str,
    output_dir: Optional[Union[str, Path]] = None,
    *,
    offset_seconds: float = 0.0,
) -> List[Dict[str, Any]]:
    """Convert many subtitle files; errors do not stop the batch."""
    results: List[Dict[str, Any]] = []
    target_dir = Path(output_dir).expanduser() if output_dir else None
    for item in files:
        source = Path(item).expanduser()
        try:
            dst = None
            if target_dir is not None:
                dst = target_dir / f"{source.stem}.{str(dst_format).lower().lstrip('.')}"
            path = convert_subtitle_file(source, dst_format, dst, offset_seconds=offset_seconds)
            results.append({"src": str(source), "dst": str(path), "ok": True, "error": None})
        except Exception as exc:
            results.append({"src": str(source), "dst": None, "ok": False, "error": str(exc)})
    return results


__all__ = [
    "Cue",
    "TranslationMemory",
    "SERVICES",
    "parse_srt",
    "to_srt",
    "clean_srt",
    "shift_srt",
    "translate_text",
    "translate_srt",
    "translate_srt_file",
    "detect_language",
    "search_subtitles",
    "detect_subtitle_format",
    "parse_vtt",
    "parse_ass",
    "to_vtt",
    "to_ass",
    "convert_subtitle_text",
    "convert_subtitle_file",
    "resync_subtitle_file",
    "batch_convert_subtitles",
]
