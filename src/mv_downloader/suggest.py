"""Rule-based title, description and tag suggestions from media info."""

from __future__ import annotations

from typing import Any, Dict, List


def suggest_title_description(info: Dict[str, Any]) -> Dict[str, Any]:
    """Build a cleaner title, a short description and tags from yt-dlp metadata."""
    data = info if isinstance(info, dict) else {}
    raw_title = str(data.get("title") or "Untitled").strip()
    uploader = str(data.get("uploader") or data.get("channel") or "").strip()
    duration = data.get("duration")
    tags_raw = data.get("tags") or []
    if isinstance(tags_raw, str):
        tags_raw = tags_raw.split(",")

    # Add the channel name to the title when it is missing.
    title = raw_title
    if uploader and uploader.lower() not in raw_title.lower():
        title = f"{raw_title} - {uploader}"

    tags: List[str] = []
    for tag in tags_raw:
        text = str(tag).strip().lower()
        if text and text not in tags:
            tags.append(text)
    if uploader:
        key = uploader.lower()
        if key not in tags:
            tags.append(key)
    keywords = [word for word in ("music", "video", "tutorial", "podcast", "news") if word in raw_title.lower()]
    for word in keywords:
        if word not in tags:
            tags.append(word)
    tags = tags[:15]

    lines = [raw_title]
    if uploader:
        lines.append(f"By: {uploader}")
    if duration:
        minutes = int(duration) // 60
        seconds = int(duration) % 60
        lines.append(f"Length: {minutes:02d}:{seconds:02d}")
    if tags:
        lines.append("Tags: " + ", ".join(tags[:8]))
    lines.append("Downloaded with MV Downloader by MrAmirRezaie (https://github.com/MrAmirR3zaie)")

    return {
        "title": title,
        "description": "\n".join(lines),
        "tags": tags,
    }


__all__ = ["suggest_title_description"]
