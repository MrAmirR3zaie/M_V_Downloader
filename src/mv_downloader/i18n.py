"""Small translation layer for CLI messages (English and Persian)."""

from __future__ import annotations

from typing import Dict

DEFAULT_LANGUAGE = "en"

TRANSLATIONS: Dict[str, Dict[str, str]] = {
    "en": {
        "ok": "OK",
        "failed": "FAILED",
        "cancelled": "Cancelled.",
        "error": "Error",
        "hint": "Hint",
        "downloading": "Downloading",
        "done": "Done",
        "dry_run": "Dry run: nothing was downloaded.",
        "queue_empty": "Queue is empty.",
        "queue_added": "Added to queue: {url}",
        "queue_none": "Queue file is empty or missing.",
    },
    "fa": {
        "ok": "موفق",
        "failed": "ناموفق",
        "cancelled": "لغو شد.",
        "error": "خطا",
        "hint": "راهنما",
        "downloading": "در حال دانلود",
        "done": "تمام شد",
        "dry_run": "حالت آزمایشی: چیزی دانلود نشد.",
        "queue_empty": "صف خالی است.",
        "queue_added": "به صف اضافه شد: {url}",
        "queue_none": "فایل صف خالی است یا وجود ندارد.",
    },
}


def normalize_language(lang: str | None) -> str:
    """Return a supported language code (fallback: English)."""
    code = (lang or DEFAULT_LANGUAGE).strip().lower()
    if code in ("fa", "fa-ir", "persian", "farsi"):
        return "fa"
    return "en"


def tr(lang: str | None, key: str, **kwargs: object) -> str:
    """Translate *key* into *lang* and fill ``{name}`` placeholders."""
    code = normalize_language(lang)
    text = TRANSLATIONS.get(code, {}).get(key) or TRANSLATIONS["en"].get(key, key)
    if kwargs:
        try:
            return text.format(**kwargs)
        except Exception:
            return text
    return text
