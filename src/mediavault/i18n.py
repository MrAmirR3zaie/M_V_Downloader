"""Translation catalog for MediaVault (English, Persian and more languages).

Add a language with ``register_language("de", {...})`` or by putting
``<code>.json`` files in a directory and calling ``load_catalog_dir(path)``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Iterable, Optional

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
        "paused": "Paused",
        "resumed": "Resumed",
        "download": "Download",
        "pause": "Pause",
        "resume": "Resume",
        "cancel": "Cancel",
        "paste_link": "Paste link",
        "folder": "Folder",
        "settings": "Settings",
        "history": "History",
        "queue": "Queue",
        "format": "Format",
        "quality": "Quality",
        "type": "Type",
        "url": "URL",
        "save": "Save",
        "ready": "Ready",
        "working": "Working...",
        "auth_required": "API key required.",
        "rate_limited": "Too many requests. Try again later.",
        "not_found": "Not found",
        "invalid_json": "Bad JSON body.",
        "encrypt": "Encrypt",
        "decrypt": "Decrypt",
        "sync": "Sync",
        "feeds": "Feeds",
        "storage": "Storage",
        "backup": "Backup",
        "update_available": "A new version is available: {version}",
        "up_to_date": "MediaVault is up to date.",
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
        "paused": "متوقف شد",
        "resumed": "ادامه یافت",
        "download": "دانلود",
        "pause": "توقف",
        "resume": "ادامه",
        "cancel": "لغو",
        "paste_link": "چسباندن لینک",
        "folder": "پوشه",
        "settings": "تنظیمات",
        "history": "تاریخچه",
        "queue": "صف",
        "format": "فرمت",
        "quality": "کیفیت",
        "type": "نوع",
        "url": "لینک",
        "save": "ذخیره",
        "ready": "آماده",
        "working": "در حال کار...",
        "auth_required": "کلید API لازم است.",
        "rate_limited": "درخواست‌ها زیاد است. کمی بعد دوباره تلاش کنید.",
        "not_found": "پیدا نشد",
        "invalid_json": "بدنه JSON نامعتبر است.",
        "encrypt": "رمزگذاری",
        "decrypt": "رمزگشایی",
        "sync": "همگام‌سازی",
        "feeds": "فیدها",
        "storage": "فضای ذخیره‌سازی",
        "backup": "پشتیبان‌گیری",
        "update_available": "نسخه جدید موجود است: {version}",
        "up_to_date": "MediaVault به‌روز است.",
    },
}

LANGUAGE_NAMES = {"en": "English", "fa": "فارسی"}


def register_language(code: str, catalog: Dict[str, str], name: Optional[str] = None) -> None:
    """Add or extend a language catalog. English keys are the fallback."""
    key = str(code or "").strip().lower()
    if not key:
        raise ValueError("Language code must not be empty.")
    target = TRANSLATIONS.setdefault(key, {})
    for name_key, value in dict(catalog).items():
        target[str(name_key)] = str(value)
    if name:
        LANGUAGE_NAMES[key] = str(name)


def load_catalog_dir(directory: str | Path) -> int:
    """Load ``<code>.json`` translation files from *directory*. Return the count."""
    root = Path(directory).expanduser()
    if not root.is_dir():
        return 0
    loaded = 0
    for path in sorted(root.glob("*.json")):
        try:
            data: Any = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(data, dict):
            continue
        mappings = data.get("messages") if isinstance(data.get("messages"), dict) else data
        name = data.get("name") if isinstance(data.get("name"), str) else None
        register_language(path.stem, {str(k): str(v) for k, v in mappings.items()}, name=name)
        loaded += 1
    return loaded


def available_languages() -> Dict[str, str]:
    """Return ``{code: name}`` for every registered language."""
    return {code: LANGUAGE_NAMES.get(code, code) for code in TRANSLATIONS}


def normalize_language(lang: str | None) -> str:
    """Return a supported language code (fallback: English)."""
    code = (lang or DEFAULT_LANGUAGE).strip().lower().replace("_", "-")
    if code in ("fa", "fa-ir", "persian", "farsi"):
        return "fa"
    base = code.split("-", 1)[0]
    if code in TRANSLATIONS:
        return code
    if base in TRANSLATIONS:
        return base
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


def missing_keys(lang: str) -> Iterable[str]:
    """Return English keys that *lang* does not translate yet."""
    catalog = TRANSLATIONS.get(normalize_language(lang), {})
    return [key for key in TRANSLATIONS["en"] if key not in catalog]


__all__ = [
    "DEFAULT_LANGUAGE",
    "LANGUAGE_NAMES",
    "TRANSLATIONS",
    "available_languages",
    "load_catalog_dir",
    "missing_keys",
    "normalize_language",
    "register_language",
    "tr",
]
