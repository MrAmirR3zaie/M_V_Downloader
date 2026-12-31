"""Analytics and reports built from the SQLite database."""

from __future__ import annotations

import csv
import io
import json
import shutil
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from .db import Database

REPORTS = ("summary", "daily", "weekly", "monthly", "errors", "conversions")


class Analytics:
    """Read statistics from real tables; never invent numbers."""

    def __init__(self, db: Database, output_dir: Optional[Union[str, Path]] = None):
        self.db = db
        self.output_dir = Path(output_dir).expanduser() if output_dir else None

    # ----------------------------------------------------------- basic totals
    def summary(self) -> Dict[str, Any]:
        history = self.db.query_one(
            "SELECT COUNT(*) AS total, "
            "COALESCE(SUM(CASE WHEN ok = 1 THEN 1 ELSE 0 END), 0) AS ok, "
            "COALESCE(SUM(CASE WHEN ok = 0 THEN 1 ELSE 0 END), 0) AS failed, "
            "COALESCE(SUM(CASE WHEN ok = 1 THEN COALESCE(size, 0) ELSE 0 END), 0) AS bytes "
            "FROM download_history"
        ) or {}
        queue = self.db.query("SELECT status, COUNT(*) AS n FROM download_queue GROUP BY status")
        queue_counts = {str(row["status"]): int(row["n"]) for row in queue}
        conversions = self.db.query(
            "SELECT status, COUNT(*) AS n FROM conversion_jobs GROUP BY status"
        )
        conversion_counts = {str(row["status"]): int(row["n"]) for row in conversions}
        media = self.db.query_one(
            "SELECT COUNT(*) AS files, COALESCE(SUM(size), 0) AS bytes FROM media_files WHERE status = 'ready'"
        ) or {}
        disk: Dict[str, Any] = {}
        folder = self.output_dir or Path(".")
        try:
            target = folder if folder.exists() else Path(".")
            usage = shutil.disk_usage(target)
            disk = {"path": str(target), "total": usage.total, "used": usage.used, "free": usage.free}
        except OSError:
            disk = {}
        return {
            "ok": True,
            "downloads_total": int(history.get("total") or 0),
            "downloads_ok": int(history.get("ok") or 0),
            "downloads_failed": int(history.get("failed") or 0),
            "active_downloads": queue_counts.get("running", 0),
            "queue_pending": queue_counts.get("pending", 0),
            "queue": queue_counts,
            "bandwidth_bytes": int(history.get("bytes") or 0),
            "media_files": int(media.get("files") or 0),
            "media_bytes": int(media.get("bytes") or 0),
            "conversions": conversion_counts,
            "conversions_total": sum(conversion_counts.values()),
            "disk": disk,
            "top_errors": self.errors(limit=5),
        }

    def _history_rows(self, start: str) -> List[Dict[str, Any]]:
        return self.db.query(
            "SELECT substr(timestamp, 1, 10) AS day, "
            "COALESCE(SUM(CASE WHEN ok = 1 THEN 1 ELSE 0 END), 0) AS ok, "
            "COALESCE(SUM(CASE WHEN ok = 0 THEN 1 ELSE 0 END), 0) AS failed, "
            "COALESCE(SUM(CASE WHEN ok = 1 THEN COALESCE(size, 0) ELSE 0 END), 0) AS bytes "
            "FROM download_history WHERE substr(timestamp, 1, 10) >= ? GROUP BY day ORDER BY day",
            (start,),
        )

    def daily(self, days: int = 30) -> List[Dict[str, Any]]:
        days = max(1, min(366, int(days)))
        start_day = date.today() - timedelta(days=days - 1)
        rows = {row["day"]: row for row in self._history_rows(start_day.isoformat())}
        series: List[Dict[str, Any]] = []
        for offset in range(days):
            day = (start_day + timedelta(days=offset)).isoformat()
            row = rows.get(day) or {}
            series.append(
                {
                    "date": day,
                    "ok": int(row.get("ok") or 0),
                    "failed": int(row.get("failed") or 0),
                    "downloads": int(row.get("ok") or 0) + int(row.get("failed") or 0),
                    "bytes": int(row.get("bytes") or 0),
                }
            )
        return series

    def weekly(self, weeks: int = 12) -> List[Dict[str, Any]]:
        weeks = max(1, min(104, int(weeks)))
        today = date.today()
        monday = today - timedelta(days=today.weekday())
        start = monday - timedelta(weeks=weeks - 1)
        rows = self._history_rows(start.isoformat())
        buckets: Dict[str, Dict[str, Any]] = {}
        for row in rows:
            try:
                day = date.fromisoformat(str(row["day"]))
            except ValueError:
                continue
            key = (day - timedelta(days=day.weekday())).isoformat()
            bucket = buckets.setdefault(key, {"ok": 0, "failed": 0, "bytes": 0})
            bucket["ok"] += int(row.get("ok") or 0)
            bucket["failed"] += int(row.get("failed") or 0)
            bucket["bytes"] += int(row.get("bytes") or 0)
        result: List[Dict[str, Any]] = []
        for offset in range(weeks):
            week_start = (start + timedelta(weeks=offset)).isoformat()
            bucket = buckets.get(week_start) or {"ok": 0, "failed": 0, "bytes": 0}
            result.append({"week_start": week_start, **bucket, "downloads": bucket["ok"] + bucket["failed"]})
        return result

    def monthly(self, months: int = 12) -> List[Dict[str, Any]]:
        months = max(1, min(60, int(months)))
        today = date.today()
        first = today.replace(day=1)
        starts: List[date] = []
        year, month = first.year, first.month
        for _ in range(months):
            starts.append(date(year, month, 1))
            month -= 1
            if month == 0:
                month = 12
                year -= 1
        starts.reverse()
        rows = self._history_rows(starts[0].isoformat())
        buckets: Dict[str, Dict[str, Any]] = {}
        for row in rows:
            key = str(row["day"])[:7]
            bucket = buckets.setdefault(key, {"ok": 0, "failed": 0, "bytes": 0})
            bucket["ok"] += int(row.get("ok") or 0)
            bucket["failed"] += int(row.get("failed") or 0)
            bucket["bytes"] += int(row.get("bytes") or 0)
        result: List[Dict[str, Any]] = []
        for start in starts:
            key = start.isoformat()[:7]
            bucket = buckets.get(key) or {"ok": 0, "failed": 0, "bytes": 0}
            result.append({"month": key, **bucket, "downloads": bucket["ok"] + bucket["failed"]})
        return result

    def errors(self, limit: int = 10) -> List[Dict[str, Any]]:
        rows = self.db.query(
            "SELECT error, COUNT(*) AS count FROM download_history "
            "WHERE ok = 0 AND error IS NOT NULL AND error != '' "
            "GROUP BY error ORDER BY count DESC LIMIT ?",
            (int(limit),),
        )
        result = [{"error": row["error"], "count": int(row["count"])} for row in rows]
        extra = self.db.query(
            "SELECT error, COUNT(*) AS count FROM conversion_jobs "
            "WHERE status = 'failed' AND error IS NOT NULL GROUP BY error ORDER BY count DESC LIMIT ?",
            (int(limit),),
        )
        for row in extra:
            result.append({"error": f"conversion: {row['error']}", "count": int(row["count"])})
        result.sort(key=lambda row: row["count"], reverse=True)
        return result[: int(limit)]

    def conversions(self, days: int = 30) -> List[Dict[str, Any]]:
        days = max(1, min(366, int(days)))
        start_day = (date.today() - timedelta(days=days - 1)).isoformat()
        rows = self.db.query(
            "SELECT substr(created_at, 1, 10) AS day, status, COUNT(*) AS n FROM conversion_jobs "
            "WHERE substr(created_at, 1, 10) >= ? GROUP BY day, status ORDER BY day",
            (start_day,),
        )
        buckets: Dict[str, Dict[str, int]] = {}
        for row in rows:
            bucket = buckets.setdefault(str(row["day"]), {"done": 0, "failed": 0, "other": 0})
            status = str(row["status"])
            if status in ("done", "failed"):
                bucket[status] += int(row["n"])
            else:
                bucket["other"] += int(row["n"])
        result: List[Dict[str, Any]] = []
        for offset in range(days):
            day = (date.today() - timedelta(days=days - 1 - offset)).isoformat()
            bucket = buckets.get(day) or {"done": 0, "failed": 0, "other": 0}
            result.append({"date": day, **bucket})
        return result

    def report(self, name: str, **kwargs: Any) -> Any:
        name = str(name or "summary").lower()
        if name == "summary":
            return self.summary()
        if name == "daily":
            return self.daily(kwargs.get("days", 30))
        if name == "weekly":
            return self.weekly(kwargs.get("weeks", 12))
        if name == "monthly":
            return self.monthly(kwargs.get("months", 12))
        if name == "errors":
            return self.errors(kwargs.get("limit", 10))
        if name == "conversions":
            return self.conversions(kwargs.get("days", 30))
        raise ValueError(f"Unknown report: {name}. Use one of: {', '.join(REPORTS)}")

    # ---------------------------------------------------------------- export
    def export(
        self,
        report: str = "daily",
        fmt: str = "json",
        *,
        target: Optional[Union[str, Path]] = None,
        **kwargs: Any,
    ) -> Dict[str, Any]:
        """Export one report as JSON or CSV.  Returns the text and file path."""
        fmt = str(fmt or "json").lower()
        if fmt not in ("json", "csv"):
            raise ValueError("format must be json or csv")
        data = self.report(report, **kwargs)
        if fmt == "json":
            text = json.dumps(data, ensure_ascii=False, indent=2, default=str)
        else:
            text = _to_csv(data)
        result: Dict[str, Any] = {"ok": True, "report": report, "format": fmt, "content": text}
        if target:
            path = Path(target).expanduser()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
            result["path"] = str(path)
        return result


def _to_csv(data: Any) -> str:
    if isinstance(data, dict):
        rows = [{"metric": key, "value": _cell(value)} for key, value in data.items()]
    elif isinstance(data, list):
        rows = [{key: _cell(value) for key, value in row.items()} for row in data if isinstance(row, dict)]
    else:
        rows = [{"value": _cell(data)}]
    if not rows:
        return ""
    columns: List[str] = []
    for row in rows:
        for key in row:
            if key not in columns:
                columns.append(key)
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=columns, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue()


def _cell(value: Any) -> Any:
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, default=str)
    return value


__all__ = ["Analytics", "REPORTS"]
