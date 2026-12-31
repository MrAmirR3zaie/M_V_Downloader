"""Video processing tools: scene detection, smart compress, covers and delogo."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple, Union

from . import ffmpeg_tools, presets
from .db import Database, now_text
from .exceptions import MVDError
from .utils import find_ffmpeg

PathLike = Union[str, Path]

SMART_PROFILES: Dict[str, Dict[str, Any]] = {
    "podcast": {
        "threshold_db": -35.0,
        "min_silence": 0.6,
        "loudnorm": True,
        "auto_remove": True,
        "description": "Podcast: cuts pauses and evens the voice level",
    },
    "lecture": {
        "threshold_db": -40.0,
        "min_silence": 0.8,
        "loudnorm": True,
        "auto_remove": True,
        "description": "Lecture: cuts long quiet gaps",
    },
    "interview": {
        "threshold_db": -35.0,
        "min_silence": 0.5,
        "loudnorm": True,
        "auto_remove": True,
        "description": "Interview: short pauses removed",
    },
    "youtube": {
        "threshold_db": -35.0,
        "min_silence": 0.4,
        "loudnorm": True,
        "auto_remove": True,
        "description": "YouTube: tight pacing",
    },
    "music-safe": {
        "threshold_db": -50.0,
        "min_silence": 2.0,
        "loudnorm": False,
        "auto_remove": False,
        "description": "Music-safe: never removes music automatically; needs confirm",
    },
}


def _ffmpeg(ffmpeg_location: Optional[str] = None) -> str:
    if ffmpeg_location:
        candidate = Path(ffmpeg_location).expanduser()
        if candidate.is_dir():
            candidate = candidate / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
        if candidate.is_file():
            return str(candidate)
    binary = find_ffmpeg()
    if not binary:
        raise MVDError("ffmpeg is not installed. Run: mediavault update --ffmpeg")
    return binary


def _run(command: List[str], timeout: int = 3600) -> subprocess.CompletedProcess[str]:
    try:
        completed = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        raise MVDError(f"ffmpeg failed to start: {exc}") from exc
    if completed.returncode != 0:
        message = (completed.stderr or "").strip().splitlines()
        raise MVDError(f"ffmpeg error: {message[-1] if message else completed.returncode}")
    return completed


# ------------------------------------------------------------ scene detection
def detect_scenes(
    src: PathLike,
    *,
    threshold: float = 0.35,
    min_scene_len: float = 1.0,
    ffmpeg_location: Optional[str] = None,
) -> Dict[str, Any]:
    """Find scene changes with ffmpeg's scene score filter.

    Returns ``{"duration", "scenes": [{"index", "start", "end", "duration"}]}``.
    """
    source = Path(src).expanduser()
    if not source.is_file():
        raise MVDError(f"File not found: {source}")
    threshold = float(threshold)
    if not 0.0 < threshold < 1.0:
        raise MVDError("threshold must be between 0 and 1.")
    min_scene_len = max(0.0, float(min_scene_len))
    binary = _ffmpeg(ffmpeg_location)
    duration = float(ffmpeg_tools.probe_duration(source, ffmpeg_location) or 0.0)
    filter_expr = f"select='gt(scene,{threshold})',showinfo"
    completed = _run(
        [binary, "-hide_banner", "-i", str(source), "-vf", filter_expr, "-an", "-f", "null", "-"]
    )
    starts = [0.0]
    for line in (completed.stderr or "").splitlines():
        match = re.search(r"pts_time:([0-9.]+)", line)
        if match:
            moment = float(match.group(1))
            if moment > starts[-1] + min_scene_len:
                starts.append(moment)
    if duration <= 0:
        duration = starts[-1] + min_scene_len if len(starts) > 1 else 0.0
    scenes: List[Dict[str, Any]] = []
    for index, start in enumerate(starts):
        end = starts[index + 1] if index + 1 < len(starts) else duration
        if min_scene_len and end - start < min_scene_len and len(starts) > 1:
            continue
        scenes.append(
            {
                "index": len(scenes),
                "start": round(start, 3),
                "end": round(end, 3),
                "duration": round(max(0.0, end - start), 3),
                "keyframe": round(start, 3),
            }
        )
    return {"ok": True, "src": str(source), "duration": round(duration, 3), "threshold": threshold, "scenes": scenes}


def split_scenes(
    src: PathLike,
    output_dir: PathLike,
    *,
    threshold: float = 0.35,
    min_scene_len: float = 1.0,
    ranges: Optional[Sequence[Sequence[float]]] = None,
    ffmpeg_location: Optional[str] = None,
) -> List[Path]:
    """Cut a video into one file per scene (or per manual *ranges*)."""
    source = Path(src).expanduser()
    if ranges is None:
        analysis = detect_scenes(source, threshold=threshold, min_scene_len=min_scene_len, ffmpeg_location=ffmpeg_location)
        ranges = [(s["start"], s["end"]) for s in analysis["scenes"]]
    if not ranges:
        raise MVDError("No scenes found to cut.")
    target_dir = Path(output_dir).expanduser()
    target_dir.mkdir(parents=True, exist_ok=True)
    outputs: List[Path] = []
    for index, span in enumerate(ranges, start=1):
        start, end = float(span[0]), float(span[1])
        if end <= start:
            continue
        target = target_dir / f"{source.stem}_scene{index:02d}{source.suffix}"
        ffmpeg_tools.cut_segments(
            source, target, [(start, end)], mode="keep", ffmpeg_location=ffmpeg_location
        )
        outputs.append(target)
    return outputs


# ------------------------------------------------------------ smart compress
def analyze_silence(
    src: PathLike,
    *,
    profile: Optional[str] = None,
    threshold_db: Optional[float] = None,
    min_silence: Optional[float] = None,
    ffmpeg_location: Optional[str] = None,
) -> Dict[str, Any]:
    """List silent ranges and the time that a compression would remove."""
    settings = SMART_PROFILES.get(str(profile or "podcast")) or SMART_PROFILES["podcast"]
    threshold = float(threshold_db if threshold_db is not None else settings["threshold_db"])
    minimum = float(min_silence if min_silence is not None else settings["min_silence"])
    silences = ffmpeg_tools.detect_silence(src, threshold, minimum, ffmpeg_location=ffmpeg_location)
    duration = float(ffmpeg_tools.probe_duration(src, ffmpeg_location) or 0.0)
    removable = sum(float(item["duration"]) for item in silences)
    keep = keep_segments(silences, duration)
    return {
        "ok": True,
        "src": str(Path(src).expanduser()),
        "profile": profile or "podcast",
        "threshold_db": threshold,
        "min_silence": minimum,
        "duration": round(duration, 3),
        "silences": silences,
        "keep": keep,
        "removable_seconds": round(removable, 3),
        "result_seconds": round(max(0.0, duration - removable), 3),
    }


def keep_segments(silences: Sequence[Dict[str, Any]], duration: float) -> List[Tuple[float, float]]:
    """Return the non-silent ranges of a file."""
    if duration <= 0:
        return []
    keep: List[Tuple[float, float]] = []
    cursor = 0.0
    for item in sorted(silences, key=lambda s: float(s["start"])):
        start, end = max(0.0, float(item["start"])), min(duration, float(item["end"]))
        if start > cursor + 0.05:
            keep.append((round(cursor, 3), round(start, 3)))
        cursor = max(cursor, end)
    if cursor < duration - 0.05:
        keep.append((round(cursor, 3), round(duration, 3)))
    return keep


def smart_compress(
    src: PathLike,
    dst: Optional[PathLike] = None,
    *,
    profile: str = "podcast",
    threshold_db: Optional[float] = None,
    min_silence: Optional[float] = None,
    loudnorm: Optional[bool] = None,
    preview: bool = False,
    confirm_music_safe: bool = False,
    ffmpeg_location: Optional[str] = None,
    progress: Optional[Callable[[str], None]] = None,
) -> Dict[str, Any]:
    """Remove silent parts and normalise the volume.

    ``music-safe`` never removes audio automatically.  It only returns the
    analysis unless the caller passes ``confirm_music_safe=True``.
    """
    profile_name = str(profile or "podcast")
    if profile_name not in SMART_PROFILES:
        raise MVDError(f"Unknown profile: {profile}. Use one of: {', '.join(SMART_PROFILES)}")
    settings = SMART_PROFILES[profile_name]
    source = Path(src).expanduser()
    if not source.is_file():
        raise MVDError(f"File not found: {source}")
    analysis = analyze_silence(
        source, profile=profile_name, threshold_db=threshold_db, min_silence=min_silence,
        ffmpeg_location=ffmpeg_location,
    )
    if preview:
        analysis["preview"] = True
        return analysis
    if not settings.get("auto_remove", True) and not confirm_music_safe:
        analysis["preview"] = True
        analysis["needs_confirmation"] = True
        analysis["message"] = "music-safe profile does not remove audio without confirmation"
        return analysis
    keep = [(float(a), float(b)) for a, b in analysis["keep"]]
    if not keep:
        raise MVDError("No sound was found outside the silent parts.")
    target = Path(dst).expanduser() if dst else source.with_name(f"{source.stem}_compressed{source.suffix}")
    target.parent.mkdir(parents=True, exist_ok=True)
    if progress:
        progress("cutting")
    temp = target.with_name(target.name + ".cut" + target.suffix)
    if len(keep) == 1 and keep[0][0] <= 0.05 and keep[0][1] >= analysis["duration"] - 0.05:
        shutil.copy2(source, temp)
    else:
        ffmpeg_tools.cut_segments(
            source, temp, keep, mode="keep", ffmpeg_location=ffmpeg_location
        )
    use_loudnorm = settings.get("loudnorm", True) if loudnorm is None else bool(loudnorm)
    if use_loudnorm:
        if progress:
            progress("loudnorm")
        final = target.with_name(target.name + ".norm" + target.suffix)
        ffmpeg_tools.loudnorm_audio(temp, final, ffmpeg_location=ffmpeg_location)
        temp.unlink(missing_ok=True)
        final.replace(target)
    else:
        temp.replace(target)
    analysis.update(
        {
            "ok": True,
            "preview": False,
            "dst": str(target),
            "loudnorm": use_loudnorm,
        }
    )
    return analysis


# ---------------------------------------------------------- thumbnail / cover
def _frame_score(path: Path) -> float:
    """Score a frame; higher is sharper.  Uses Pillow when available."""
    try:
        from PIL import Image, ImageFilter  # type: ignore

        with Image.open(path) as image:
            gray = image.convert("L")
            edges = gray.filter(ImageFilter.FIND_EDGES)
            hist = edges.histogram()
            total = sum(hist) or 1
            contrast = sum(i * value for i, value in enumerate(hist)) / total
            brightness = sum(i * value for i, value in enumerate(gray.histogram())) / total
            # Sharp, well-lit frames win; pure black or white frames lose.
            penalty = 0.25 if brightness < 18 or brightness > 240 else 1.0
            return float(contrast * penalty)
    except Exception:
        return float(path.stat().st_size if path.is_file() else 0)


class ThumbnailGenerator:
    """Pick sharp frames and build covers with optional title text."""

    def __init__(self, ffmpeg_location: Optional[str] = None, ffmpeg_exe: Optional[str] = None):
        self.ffmpeg_location = ffmpeg_location
        self.ffmpeg_exe = ffmpeg_exe

    def candidates(
        self, src: PathLike, count: int = 5, *, duration: Optional[float] = None
    ) -> List[Dict[str, Any]]:
        """Extract sample frames to a temp folder and score them."""
        source = Path(src).expanduser()
        if not source.is_file():
            raise MVDError(f"File not found: {source}")
        binary = _ffmpeg(self.ffmpeg_location)
        total = float(duration or ffmpeg_tools.probe_duration(source, self.ffmpeg_location) or 0.0)
        count = max(1, min(20, int(count)))
        if total <= 0:
            moments = [0.0]
        else:
            moments = [round(total * (i + 0.5) / count, 3) for i in range(count)]
        temp = source.parent / f".{source.stem}.thumbs"
        temp.mkdir(parents=True, exist_ok=True)
        rows: List[Dict[str, Any]] = []
        try:
            for index, moment in enumerate(moments):
                frame = temp / f"frame{index:02d}.jpg"
                completed = subprocess.run(
                    [
                        binary, "-y", "-v", "error", "-ss", f"{moment:.3f}", "-i", str(source),
                        "-frames:v", "1", "-vf", "scale=480:-2", str(frame),
                    ],
                    capture_output=True, text=True, timeout=120,
                )
                if completed.returncode == 0 and frame.is_file():
                    rows.append({"time": moment, "path": str(frame), "score": round(_frame_score(frame), 2)})
            rows.sort(key=lambda row: row["score"], reverse=True)
            return rows
        except Exception:
            shutil.rmtree(temp, ignore_errors=True)
            raise

    def generate(
        self,
        src: PathLike,
        dst: Optional[PathLike] = None,
        *,
        fmt: str = "jpg",
        width: int = 1280,
        height: Optional[int] = None,
        title: Optional[str] = None,
        subtitle: Optional[str] = None,
        time_at: Optional[float] = None,
        count: int = 5,
        sizes: Optional[Sequence[Tuple[int, int]]] = None,
    ) -> Dict[str, Any]:
        """Create a cover image (and optional extra sizes) from the best frame."""
        source = Path(src).expanduser()
        if not source.is_file():
            raise MVDError(f"File not found: {source}")
        fmt = str(fmt or "jpg").lower().lstrip(".")
        if fmt == "jpeg":
            fmt = "jpg"
        if fmt not in ("jpg", "png", "webp"):
            raise MVDError("Cover format must be jpg, png or webp.")
        binary = _ffmpeg(self.ffmpeg_location)
        candidates = self.candidates(source, count=count)
        if not candidates:
            raise MVDError("No frame could be extracted from the file.")
        chosen = None
        if time_at is not None:
            chosen = min(candidates, key=lambda row: abs(float(row["time"]) - float(time_at)))
        chosen = chosen or candidates[0]
        target = Path(dst).expanduser() if dst else source.with_name(f"{source.stem}_cover.{fmt}")
        target.parent.mkdir(parents=True, exist_ok=True)
        filters = [f"scale={int(width)}:-2"]
        if height:
            filters = [f"scale={int(width)}:{int(height)}:force_original_aspect_ratio=decrease", "pad=iw:ih"]
        if title or subtitle:
            font = ffmpeg_tools._find_font()  # noqa: SLF001
            safe_title = _escape_drawtext(title or "")
            safe_sub = _escape_drawtext(subtitle or "")
            if font and safe_title:
                filters.append(
                    f"drawtext=fontfile='{font}':text='{safe_title}':fontcolor=white:fontsize=h/14:"
                    "box=1:boxcolor=black@0.55:boxborderw=12:x=(w-text_w)/2:y=h*0.72"
                )
            if font and safe_sub:
                filters.append(
                    f"drawtext=fontfile='{font}':text='{safe_sub}':fontcolor=white:fontsize=h/22:"
                    "box=1:boxcolor=black@0.45:boxborderw=8:x=(w-text_w)/2:y=h*0.84"
                )
        warning: Optional[str] = None
        command = [
            binary, "-y", "-v", "error", "-ss", f"{float(chosen['time']):.3f}", "-i", str(source),
            "-frames:v", "1", "-vf", ",".join(filters), str(target),
        ]
        try:
            _run(command)
        except MVDError:
            # Some ffmpeg builds have no drawtext filter; make the cover plain.
            if not (title or subtitle):
                raise
            warning = "The drawtext filter is missing in this ffmpeg build; the cover has no text."
            plain = [binary, "-y", "-v", "error", "-ss", f"{float(chosen['time']):.3f}", "-i", str(source),
                     "-frames:v", "1", "-vf", f"scale={int(width)}:-2", str(target)]
            _run(plain)
        outputs = [str(target)]
        for w, h in sizes or []:
            extra = target.with_name(f"{target.stem}_{int(w)}x{int(h)}{target.suffix}")
            _run(
                [
                    binary, "-y", "-v", "error", "-i", str(target), "-vf",
                    f"scale={int(w)}:{int(h)}:force_original_aspect_ratio=decrease,pad={int(w)}:{int(h)}:(ow-iw)/2:(oh-ih)/2",
                    str(extra),
                ]
            )
            outputs.append(str(extra))
        shutil.rmtree(Path(candidates[0]["path"]).parent, ignore_errors=True)
        return {
            "ok": True,
            "src": str(source),
            "cover": str(target),
            "outputs": outputs,
            "time": chosen["time"],
            "score": chosen["score"],
            "candidates": [{"time": big["time"], "score": big["score"]} for big in candidates],
            "fmt": fmt,
            "warning": warning,
        }


def _escape_drawtext(text: str) -> str:
    return str(text).replace("\\", "\\\\").replace(":", "\\:").replace("'", "").replace("%", "\\%")


# --------------------------------------------------------------- watermark
def remove_watermark(
    src: PathLike,
    dst: Optional[PathLike] = None,
    *,
    x: int,
    y: int,
    width: int,
    height: int,
    start: Optional[float] = None,
    end: Optional[float] = None,
    ffmpeg_location: Optional[str] = None,
) -> Path:
    """Cover a logo or watermark with ffmpeg ``delogo`` in a new file.

    Only use this on media you own or have permission to edit.
    """
    source = Path(src).expanduser()
    if not source.is_file():
        raise MVDError(f"File not found: {source}")
    if int(width) < 2 or int(height) < 2 or int(x) < 0 or int(y) < 0:
        raise MVDError("Watermark area needs x >= 0, y >= 0, width >= 2 and height >= 2.")
    binary = _ffmpeg(ffmpeg_location)
    filter_text = f"delogo=x={int(x)}:y={int(y)}:w={int(width)}:h={int(height)}"
    if start is not None or end is not None:
        filter_text += f":enable='between(t,{float(start or 0)},{float(end if end is not None else 1e9)})'"
    target = Path(dst).expanduser() if dst else source.with_name(f"{source.stem}_clean{source.suffix}")
    if target.resolve() == source.resolve():
        target = source.with_name(f"{source.stem}_clean{source.suffix}")
    target.parent.mkdir(parents=True, exist_ok=True)
    _run(
        [
            binary, "-y", "-v", "error", "-i", str(source), "-vf", filter_text,
            "-c:a", "copy", str(target),
        ]
    )
    return target


def remove_watermark_batch(
    files: Iterable[PathLike],
    *,
    x: int,
    y: int,
    width: int,
    height: int,
    output_dir: Optional[PathLike] = None,
    start: Optional[float] = None,
    end: Optional[float] = None,
    ffmpeg_location: Optional[str] = None,
) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for item in files:
        source = Path(item).expanduser()
        target = Path(output_dir).expanduser() / f"{source.stem}_clean{source.suffix}" if output_dir else None
        try:
            out = remove_watermark(
                source, target, x=x, y=y, width=width, height=height,
                start=start, end=end, ffmpeg_location=ffmpeg_location,
            )
            rows.append({"src": str(source), "dst": str(out), "ok": True, "error": None})
        except Exception as exc:
            rows.append({"src": str(source), "dst": None, "ok": False, "error": str(exc)})
    return rows


# --------------------------------------------------------- conversion queue
class ConversionQueue:
    """Persistent batch conversion queue stored in SQLite."""

    def __init__(self, db: Database, *, presets_path: Optional[PathLike] = None):
        self.db = db
        self.presets_path = Path(presets_path).expanduser() if presets_path else None
        self._cancel = threading.Event()
        self._paused = threading.Event()
        self.sync_profiles()

    def sync_profiles(self) -> int:
        count = 0
        for name, definition in presets.PRESETS.items():
            row = self.db.query_one("SELECT name FROM conversion_profiles WHERE name = ?", (name,))
            data = json.dumps(definition, ensure_ascii=False)
            if row is None:
                self.db.execute(
                    "INSERT INTO conversion_profiles(name, data, created_at, updated_at) VALUES (?, ?, ?, ?)",
                    (name, data, now_text(), now_text()),
                )
                count += 1
        return count

    def save_profile(self, name: str, definition: Dict[str, Any]) -> Dict[str, Any]:
        self.db.execute(
            "INSERT INTO conversion_profiles(name, data, created_at, updated_at) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(name) DO UPDATE SET data = excluded.data, updated_at = excluded.updated_at",
            (str(name), json.dumps(definition, ensure_ascii=False), now_text(), now_text()),
        )
        return {"name": str(name), **definition}

    def list_profiles(self) -> Dict[str, Dict[str, Any]]:
        rows = self.db.query("SELECT name, data, updated_at FROM conversion_profiles ORDER BY name")
        result: Dict[str, Dict[str, Any]] = {}
        for row in rows:
            try:
                result[row["name"]] = {**json.loads(row["data"]), "updated_at": row["updated_at"]}
            except (ValueError, TypeError):
                continue
        if not result:
            result = {name: dict(value) for name, value in presets.PRESETS.items()}
        return result

    def add(
        self,
        sources: Iterable[PathLike],
        preset: str = "mp4_h264",
        *,
        output_dir: Optional[PathLike] = None,
        priority: int = 0,
        owner_id: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        definition = self.list_profiles().get(preset) or presets.get_preset(preset, self.presets_path)
        if not definition:
            raise MVDError(f"Unknown preset: {preset}")
        items: List[Dict[str, Any]] = []
        for source in sources:
            source_text = str(Path(source).expanduser())
            job_id = hashlib.sha1(f"{source_text}|{preset}|{time.time()}".encode()).hexdigest()[:12]
            self.db.execute(
                "INSERT INTO conversion_jobs(id, source, preset, output, status, priority, created_at, owner_id) "
                "VALUES (?, ?, ?, ?, 'pending', ?, ?, ?)",
                (
                    job_id, source_text, preset,
                    str(Path(output_dir).expanduser()) if output_dir else None,
                    int(priority or 0), now_text(), owner_id,
                ),
            )
            items.append(self.get(job_id) or {"id": job_id})
        return items

    def get(self, job_id: str) -> Optional[Dict[str, Any]]:
        return self.db.query_one("SELECT * FROM conversion_jobs WHERE id = ?", (str(job_id),))

    def items(self, status: Optional[str] = None, limit: int = 200) -> List[Dict[str, Any]]:
        if status:
            return self.db.query(
                "SELECT * FROM conversion_jobs WHERE status = ? ORDER BY priority DESC, created_at LIMIT ?",
                (status, int(limit)),
            )
        return self.db.query(
            "SELECT * FROM conversion_jobs ORDER BY created_at DESC LIMIT ?", (int(limit),)
        )

    def cancel(self) -> None:
        self._cancel.set()

    def pause(self) -> None:
        self._paused.set()

    def resume(self) -> None:
        self._paused.clear()

    def retry_failed(self) -> int:
        cur = self.db.execute(
            "UPDATE conversion_jobs SET status = 'pending', error = NULL WHERE status IN ('failed', 'cancelled')"
        )
        return cur.rowcount

    def clear(self, include_pending: bool = False) -> int:
        if include_pending:
            cur = self.db.execute("DELETE FROM conversion_jobs")
        else:
            cur = self.db.execute("DELETE FROM conversion_jobs WHERE status IN ('done', 'failed', 'cancelled')")
        return cur.rowcount

    def run(
        self,
        *,
        workers: int = 1,
        limit: Optional[int] = None,
        ffmpeg_location: Optional[str] = None,
        preset_path: Optional[PathLike] = None,
        progress: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> List[Dict[str, Any]]:
        """Run pending conversion jobs.  Pause stops new jobs; cancel marks jobs."""
        self._cancel.clear()
        self._paused.clear()
        pending = self.items(status="pending")
        if limit is not None:
            pending = pending[: int(limit)]
        total = len(pending)
        finished = 0
        results: List[Dict[str, Any]] = []
        lock = threading.Lock()

        def work(job: Dict[str, Any]) -> Dict[str, Any]:
            if self._cancel.is_set():
                self.db.execute(
                    "UPDATE conversion_jobs SET status = 'cancelled', finished_at = ? WHERE id = ?",
                    (now_text(), job["id"]),
                )
                return {**job, "status": "cancelled", "error": "cancelled"}
            while self._paused.is_set() and not self._cancel.is_set():
                time.sleep(0.1)
            self.db.execute(
                "UPDATE conversion_jobs SET status = 'running', progress = 0 WHERE id = ?", (job["id"],)
            )
            try:
                definition = self.list_profiles().get(str(job["preset"])) or presets.get_preset(
                    str(job["preset"]), preset_path or self.presets_path
                )
                if not definition:
                    raise MVDError(f"Unknown preset: {job['preset']}")
                source = Path(job["source"])
                out_dir = Path(job["output"]) if job.get("output") else None
                target = out_dir / f"{source.stem}.{definition.get('ext')}" if out_dir else None
                out = presets.apply_preset(
                    source, definition, target, ffmpeg_location=ffmpeg_location, path=preset_path or self.presets_path
                )
                self.db.execute(
                    "UPDATE conversion_jobs SET status = 'done', output = ?, progress = 1, error = NULL, "
                    "finished_at = ? WHERE id = ?",
                    (str(out), now_text(), job["id"]),
                )
                return {"id": job["id"], "status": "done", "output": str(out), "ok": True}
            except Exception as exc:
                self.db.execute(
                    "UPDATE conversion_jobs SET status = 'failed', error = ?, finished_at = ? WHERE id = ?",
                    (str(exc), now_text(), job["id"]),
                )
                return {"id": job["id"], "status": "failed", "error": str(exc), "ok": False}

        if workers and int(workers) > 1:
            with ThreadPoolExecutor(max_workers=int(workers)) as pool:
                futures = [pool.submit(work, job) for job in pending]
                for future in as_completed(futures):
                    result = future.result()
                    with lock:
                        finished += 1
                        results.append(result)
                        if progress:
                            try:
                                progress({"finished": finished, "total": total, "result": result})
                            except Exception:
                                pass
        else:
            for job in pending:
                result = work(job)
                finished += 1
                results.append(result)
                if progress:
                    try:
                        progress({"finished": finished, "total": total, "result": result})
                    except Exception:
                        pass
        return results


__all__ = [
    "ConversionQueue",
    "SMART_PROFILES",
    "ThumbnailGenerator",
    "analyze_silence",
    "detect_scenes",
    "keep_segments",
    "remove_watermark",
    "remove_watermark_batch",
    "smart_compress",
    "split_scenes",
]
