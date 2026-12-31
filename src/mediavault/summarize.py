"""Text summaries and chapters from subtitle text (no external model needed)."""

from __future__ import annotations

import re
from collections import Counter
from typing import Any, Dict, List, Optional

from .subtitles import parse_srt

_WORD_RE = re.compile(r"[A-Za-z\u0600-\u06FF0-9']+")
_SENT_RE = re.compile(r"(?<=[.!?؟。])\s+|\n+")
_STOPWORDS = {
    "the", "and", "for", "that", "this", "with", "you", "are", "was", "were", "have",
    "has", "but", "not", "all", "can", "will", "from", "they", "them", "then", "than",
    "there", "here", "what", "when", "where", "who", "how", "why", "into", "your",
    "our", "its", "his", "her", "she", "him", "been", "being", "just", "like", "about",
    "of", "to", "in", "on", "at", "is", "it", "a", "an", "as", "be", "or", "by", "we",
    "i", "do", "so", "if", "up", "out", "no", "yes", "oh", "yeah",
}


def split_sentences(text: str) -> List[str]:
    """Split plain text into sentences."""
    rows = []
    for line in str(text or "").replace("\r", "").split("\n"):
        line = re.sub(r"^\s*(?:\d+\s*)?(?:\d{1,2}:\d{2}(?::\d{2})?[,.]\d{3}\s*-->.*)?$", "", line)
        line = re.sub(r"<[^>]+>|\{[^}]*\}", "", line).strip()
        if not line:
            continue
        for sentence in _SENT_RE.split(line):
            sentence = sentence.strip()
            if len(sentence) >= 2:
                rows.append(sentence)
    return rows


def summarize_text(text: str, max_sentences: int = 5) -> str:
    """Make a short extractive summary from plain text or SRT text."""
    sentences = split_sentences(text)
    if not sentences:
        return ""
    limit = max(1, int(max_sentences))
    if len(sentences) <= limit:
        return " ".join(sentences)
    words = [
        word.lower()
        for word in _WORD_RE.findall(text.lower())
        if word.lower() not in _STOPWORDS and len(word) > 1
    ]
    scores: Dict[str, float] = {w: float(c) for w, c in Counter(words).items()}
    ranked: List[tuple] = []
    for index, sentence in enumerate(sentences):
        tokens = [w.lower() for w in _WORD_RE.findall(sentence.lower())]
        if not tokens:
            continue
        score = sum(scores.get(token, 0.0) for token in tokens) / (len(tokens) ** 0.5)
        # Very short lines such as "Yes." are less useful.
        if len(tokens) < 3:
            score *= 0.3
        ranked.append((score, index))
    ranked.sort(reverse=True)
    chosen = sorted(index for _score, index in ranked[:limit])
    return " ".join(sentences[index] for index in chosen)


def build_chapters(
    srt_text: str,
    interval_seconds: float = 60.0,
    max_title_words: int = 6,
) -> List[Dict[str, Any]]:
    """Group subtitle cues into chapters of about *interval_seconds*."""
    cues = parse_srt(srt_text)
    if not cues:
        return []
    interval = max(1.0, float(interval_seconds))
    chapters: List[Dict[str, Any]] = []
    current_start: Optional[float] = None
    words: List[str] = []
    chapter_start = 0.0

    def cue_start_seconds(start: str) -> float:
        hms, ms = start.split(",")
        h, m, s = (int(part) for part in hms.split(":"))
        return h * 3600 + m * 60 + s + int(ms) / 1000.0

    for cue in cues:
        start = cue_start_seconds(cue.start)
        if current_start is None:
            current_start = start
            chapter_start = start
        if start - chapter_start >= interval and words:
            chapters.append(
                {
                    "start": chapter_start,
                    "time": _fmt(chapter_start),
                    "title": " ".join(words[:max_title_words]),
                }
            )
            words = []
            chapter_start = start
            current_start = start
        clean = re.sub(r"<[^>]+>|\{[^}]*\}", " ", cue.text)
        for word in clean.split():
            if len(words) < max_title_words and word not in ("-", "..."):
                words.append(word)
    if words or current_start is not None:
        title = " ".join(words[:max_title_words]) or "Start"
        chapters.append({"start": chapter_start, "time": _fmt(chapter_start), "title": title})
    return chapters


def _fmt(seconds: float) -> str:
    total = int(max(0, seconds))
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours:d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def chapters_to_text(chapters: List[Dict[str, Any]]) -> str:
    """Format chapters as one line per chapter: ``MM:SS Title``."""
    return "\n".join(f"{item['time']} {item['title']}".rstrip() for item in chapters)


__all__ = [
    "split_sentences",
    "summarize_text",
    "build_chapters",
    "chapters_to_text",
]
