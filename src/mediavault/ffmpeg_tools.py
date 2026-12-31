"""ffmpeg helpers for local media edits: GIF, speed, crop, watermark, audio."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Union

from .exceptions import FFmpegNotFoundError, MVDError
from .utils import check_ffmpeg, find_ffmpeg

PathLike = Union[str, "Path"]


def require_ffmpeg(ffmpeg_location: Optional[str] = None) -> str:
    """Return the ffmpeg binary path or raise :class:`FFmpegNotFoundError`."""
    if ffmpeg_location:
        return ffmpeg_location
    if not check_ffmpeg():
        raise FFmpegNotFoundError("ffmpeg was not found. Install ffmpeg or pass ffmpeg_location.")
    path = find_ffmpeg()
    if not path:
        raise FFmpegNotFoundError("ffmpeg was not found.")
    return path


def run_ffmpeg(
    args: Sequence[str],
    ffmpeg_location: Optional[str] = None,
    timeout: Optional[float] = None,
) -> subprocess.CompletedProcess:
    """Run ffmpeg with *args* and raise MVDError when it fails."""
    binary = require_ffmpeg(ffmpeg_location)
    command: List[str] = [binary, "-y", "-hide_banner", "-loglevel", "error", *map(str, args)]
    try:
        proc = subprocess.run(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            text=True,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise MVDError(f"ffmpeg failed to start: {exc}") from exc
    if proc.returncode != 0:
        message = (proc.stderr or proc.stdout or "").strip().splitlines()
        detail = message[-1] if message else f"exit code {proc.returncode}"
        raise MVDError(f"ffmpeg failed: {detail}")
    return proc


def _check_src(src: PathLike) -> Path:
    path = Path(src).expanduser()
    if not path.is_file():
        raise MVDError(f"Source file not found: {path}")
    return path


def make_gif(
    src: PathLike,
    dst: PathLike,
    start: float = 0.0,
    duration: float = 5.0,
    width: int = 480,
    fps: int = 12,
    ffmpeg_location: Optional[str] = None,
) -> Path:
    """Convert a part of *src* into an animated GIF."""
    source = _check_src(src)
    target = Path(dst).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    if duration <= 0:
        raise MVDError("duration must be positive")
    vf = (
        f"fps={int(fps)},scale={int(width)}:-1:flags=lanczos,"
        "split[s0][s1];[s0]palettegen=max_colors=128[p];[s1][p]paletteuse=dither=bayer"
    )
    run_ffmpeg(
        [
            "-ss", str(start), "-t", str(duration), "-i", source,
            "-vf", vf, "-loop", "0", target,
        ],
        ffmpeg_location,
    )
    return target


def _atempo_chain(factor: float) -> str:
    # atempo accepts values between 0.5 and 2.0, so chain filters for larger changes.
    parts: List[str] = []
    value = float(factor)
    while value > 2.0:
        parts.append("atempo=2.0")
        value /= 2.0
    while value < 0.5:
        parts.append("atempo=0.5")
        value /= 0.5
    parts.append(f"atempo={value:.4f}")
    return ",".join(parts)


def change_speed(
    src: PathLike,
    dst: PathLike,
    factor: float = 2.0,
    keep_audio: bool = True,
    ffmpeg_location: Optional[str] = None,
) -> Path:
    """Change the speed of a video (0.5 = half speed, 2 = double speed)."""
    source = _check_src(src)
    target = Path(dst).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    if factor <= 0:
        raise MVDError("factor must be positive")
    args = ["-i", source, "-filter:v", f"setpts=PTS/{factor}"]
    if keep_audio:
        args += ["-filter:a", _atempo_chain(factor)]
    else:
        args.append("-an")
    args.append(target)
    run_ffmpeg(args, ffmpeg_location)
    return target


def crop_video(
    src: PathLike,
    dst: PathLike,
    width: int,
    height: int,
    x: Union[int, str] = "center",
    y: Union[int, str] = "center",
    ffmpeg_location: Optional[str] = None,
) -> Path:
    """Cut a rectangle of *width* x *height* from the video."""
    source = _check_src(src)
    target = Path(dst).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    if int(width) <= 0 or int(height) <= 0:
        raise MVDError("width and height must be positive")
    x_expr = "(iw-ow)/2" if str(x).lower() == "center" else x
    y_expr = "(ih-oh)/2" if str(y).lower() == "center" else y
    run_ffmpeg(
        [
            "-i", source,
            "-vf", f"crop={int(width)}:{int(height)}:{x_expr}:{y_expr}",
            "-c:a", "copy", target,
        ],
        ffmpeg_location,
    )
    return target


def add_watermark(
    src: PathLike,
    image: PathLike,
    dst: PathLike,
    position: str = "bottom-right",
    margin: int = 10,
    opacity: float = 1.0,
    ffmpeg_location: Optional[str] = None,
    scale: Optional[float] = None,
) -> Path:
    """Overlay a logo image on the video.

    *scale* resizes the logo relative to its own size, e.g. ``0.5`` or ``1.5``.
    """
    source = _check_src(src)
    logo = _check_src(image)
    target = Path(dst).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    positions = {
        "top-left": f"{margin}:{margin}",
        "top-right": f"W-w-{margin}:{margin}",
        "bottom-left": f"{margin}:H-h-{margin}",
        "bottom-right": f"W-w-{margin}:H-h-{margin}",
        "center": "(W-w)/2:(H-h)/2",
    }
    overlay = positions.get(position, positions["bottom-right"])
    scale_filter = ""
    if scale is not None:
        factor = float(scale)
        if factor <= 0:
            raise MVDError("Watermark scale must be positive")
        scale_filter = f"scale=iw*{factor:g}:-1,"
    chain = "[1:v]{}format=rgba,colorchannelmixer=aa={:.2f}[wm];[0:v][wm]overlay={}".format(
        scale_filter, max(0.0, min(1.0, float(opacity))), overlay
    )
    run_ffmpeg(
        ["-i", source, "-i", logo, "-filter_complex", chain, "-c:a", "copy", target],
        ffmpeg_location,
    )
    return target


def loudnorm_audio(
    src: PathLike,
    dst: Optional[PathLike] = None,
    target_lufs: float = -16.0,
    ffmpeg_location: Optional[str] = None,
) -> Path:
    """Make the loudness of a video/audio file more even."""
    source = _check_src(src)
    target = Path(dst).expanduser() if dst else source.with_name(source.stem + "_norm" + source.suffix)
    target.parent.mkdir(parents=True, exist_ok=True)
    run_ffmpeg(
        [
            "-i", source,
            "-af", f"loudnorm=I={float(target_lufs):g}:TP=-1.5:LRA=11",
            "-c:v", "copy", target,
        ],
        ffmpeg_location,
    )
    return target


def remove_audio(
    src: PathLike,
    dst: PathLike,
    ffmpeg_location: Optional[str] = None,
) -> Path:
    """Remove the audio track and keep the video stream."""
    source = _check_src(src)
    target = Path(dst).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    run_ffmpeg(["-i", source, "-an", "-c:v", "copy", target], ffmpeg_location)
    return target


def extract_audio(
    src: PathLike,
    dst: PathLike,
    ffmpeg_location: Optional[str] = None,
) -> Path:
    """Save only the audio stream of *src* into *dst*."""
    source = _check_src(src)
    target = Path(dst).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    codecs = {
        ".wav": "pcm_s16le",
        ".flac": "flac",
        ".aiff": "pcm_s16be",
        ".aif": "pcm_s16be",
        ".mp3": "libmp3lame",
        ".m4a": "aac",
        ".m4b": "aac",
        ".aac": "aac",
        ".ogg": "libvorbis",
        ".oga": "libvorbis",
        ".opus": "libopus",
    }
    codec = codecs.get(target.suffix.lower(), "copy")
    run_ffmpeg(["-i", source, "-vn", "-c:a", codec, target], ffmpeg_location)
    return target


def merge_audio(
    video: PathLike,
    audio: PathLike,
    dst: PathLike,
    replace: bool = True,
    shortest: bool = False,
    ffmpeg_location: Optional[str] = None,
) -> Path:
    """Put an audio file on a video. With *replace* the old audio is removed."""
    video_path = _check_src(video)
    audio_path = _check_src(audio)
    target = Path(dst).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    args: List[object] = ["-i", video_path, "-i", audio_path, "-map", "0:v:0"]
    if replace:
        args += ["-map", "1:a:0"]
    else:
        args += ["-map", "0:a?", "-map", "1:a:0"]
    if shortest:
        args.append("-shortest")
    args += ["-c:v", "copy", "-c:a", "aac", target]
    run_ffmpeg(args, ffmpeg_location)
    return target


def split_audio(
    src: PathLike,
    output_dir: PathLike,
    segment_seconds: float = 1800,
    ffmpeg_location: Optional[str] = None,
) -> List[Path]:
    """Split an audio file into segments of *segment_seconds*."""
    source = _check_src(src)
    directory = Path(output_dir).expanduser()
    directory.mkdir(parents=True, exist_ok=True)
    if segment_seconds <= 0:
        raise MVDError("segment_seconds must be positive")
    pattern = directory / f"{source.stem}_part_%03d{source.suffix}"
    before = set(directory.glob(f"{source.stem}_part_*{source.suffix}"))
    run_ffmpeg(
        [
            "-i", source,
            "-f", "segment", "-segment_time", str(int(segment_seconds)),
            "-c", "copy", pattern,
        ],
        ffmpeg_location,
    )
    after = sorted(set(directory.glob(f"{source.stem}_part_*{source.suffix}")) - before)
    return after


def _escape_filter_path(path: Path) -> str:
    text = str(path).replace("\\", "/")
    for char in (":", "'", "[", "]", ",", ";"):
        text = text.replace(char, "\\" + char)
    return text


def burn_subtitles(
    src: PathLike,
    srt: PathLike,
    dst: PathLike,
    force_style: Optional[str] = None,
    ffmpeg_location: Optional[str] = None,
) -> Path:
    """Burn subtitles into the video picture (hard subtitles)."""
    source = _check_src(src)
    subtitle = _check_src(srt)
    target = Path(dst).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    vf = f"subtitles='{_escape_filter_path(subtitle)}'"
    if force_style:
        vf += f":force_style='{str(force_style).replace(chr(39), '')}'"
    run_ffmpeg(["-i", source, "-vf", vf, "-c:a", "copy", target], ffmpeg_location)
    return target


def remove_silence(
    src: PathLike,
    dst: PathLike,
    threshold_db: float = -35.0,
    min_duration: float = 0.5,
    ffmpeg_location: Optional[str] = None,
) -> Path:
    """Cut silent parts from an audio or video file."""
    source = _check_src(src)
    target = Path(dst).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    if min_duration <= 0:
        raise MVDError("min_duration must be positive")
    threshold = f"{float(threshold_db):g}dB"
    af = (
        f"silenceremove=start_periods=1:start_duration={min_duration}:"
        f"start_threshold={threshold}:stop_periods=-1:"
        f"stop_duration={min_duration}:stop_threshold={threshold}"
    )
    run_ffmpeg(["-i", source, "-af", af, "-c:v", "copy", target], ffmpeg_location)
    return target


def convert_image(
    src: PathLike,
    dst: PathLike,
    width: Optional[int] = None,
    height: Optional[int] = None,
    quality: int = 85,
    ffmpeg_location: Optional[str] = None,
) -> Path:
    """Resize and/or compress an image (quality 1-100, higher is better)."""
    source = _check_src(src)
    target = Path(dst).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    filters: List[str] = []
    if width or height:
        w = int(width) if width else -2
        h = int(height) if height else -2
        filters.append(f"scale={w}:{h}:force_original_aspect_ratio=decrease")
    args: List[object] = ["-i", source]
    if filters:
        args += ["-vf", ",".join(filters)]
    q = max(1, min(31, int(round((100 - float(quality)) * 30 / 100)) + 1))
    args += ["-q:v", str(q), target]
    run_ffmpeg(args, ffmpeg_location)
    return target


def _find_font() -> Optional[str]:
    candidates = [
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/System/Library/Fonts/Helvetica.ttc",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        "C:/Windows/Fonts/arial.ttf",
    ]
    for item in candidates:
        if Path(item).is_file():
            return item
    return None


def add_text(
    src: PathLike,
    dst: PathLike,
    text: str,
    position: str = "bottom",
    size: int = 36,
    color: str = "white",
    start: float = 0.0,
    end: Optional[float] = None,
    fade: bool = True,
    font: Optional[str] = None,
    ffmpeg_location: Optional[str] = None,
) -> Path:
    """Draw a text title on the video, with a short fade-in by default."""
    source = _check_src(src)
    target = Path(dst).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    if not str(text).strip():
        raise MVDError("text must not be empty")
    if start < 0:
        raise MVDError("start must not be negative")
    if end is not None and end <= start:
        raise MVDError("end must be after start")
    escaped = str(text)
    for old, new in (("\\", "\\\\"), (":", "\\:"), ("'", "\\'"), ("%", "\\%")):
        escaped = escaped.replace(old, new)
    positions = {
        "top": "x=(w-text_w)/2:y=40",
        "bottom": "x=(w-text_w)/2:y=h-text_h-40",
        "center": "x=(w-text_w)/2:y=(h-text_h)/2",
    }
    xy = positions.get(position, positions["bottom"])
    fontfile = font or _find_font()
    parts = [f"text='{escaped}'", "expansion=none", f"fontsize={int(size)}", f"fontcolor={color}", xy]
    if fontfile:
        parts.insert(1, f"fontfile='{str(fontfile).replace(chr(58), chr(92) + chr(58))}'")
    if start > 0 or end is not None:
        if end is not None:
            parts.append(f"enable='between(t,{start},{end})'")
        else:
            parts.append(f"enable='gte(t,{start})'")
    if fade:
        parts.append(f"alpha='if(lt(t,{start}+0.5),(t-{start})/0.5,1)'")
    try:
        run_ffmpeg(
            ["-i", source, "-vf", "drawtext=" + ":".join(parts), "-c:a", "copy", target],
            ffmpeg_location,
        )
    except MVDError as exc:
        message = str(exc).lower()
        if "filter not found" not in message and "no such filter" not in message:
            raise
        return _add_text_ass(
            source, target, text, position, size, color, start, end, fade, ffmpeg_location
        )
    return target


def _ass_color(color: str) -> str:
    names = {
        "white": "&H00FFFFFF",
        "black": "&H00000000",
        "red": "&H000000FF",
        "green": "&H0000FF00",
        "yellow": "&H0000FFFF",
        "blue": "&H00FF0000",
        "cyan": "&H00FFFF00",
        "magenta": "&H00FF00FF",
    }
    value = str(color or "white").strip().lower()
    if value in names:
        return names[value]
    if len(value) == 7 and value.startswith("#"):
        try:
            r, g, b = value[1:3], value[3:5], value[5:7]
            return f"&H00{b}{g}{r}".upper()
        except ValueError:
            pass
    return names["white"]


def _ass_time(seconds: float) -> str:
    total = max(0.0, float(seconds))
    hours = int(total // 3600)
    minutes = int((total % 3600) // 60)
    secs = total % 60
    return f"{hours}:{minutes:02d}:{secs:05.2f}"


def _add_text_ass(
    source: Path,
    target: Path,
    text: str,
    position: str,
    size: int,
    color: str,
    start: float,
    end: Optional[float],
    fade: bool,
    ffmpeg_location: Optional[str],
) -> Path:
    """Fallback for ffmpeg builds without the drawtext filter (uses libass)."""
    alignment = {"top": 8, "center": 5}.get(str(position).lower(), 2)
    body = str(text).replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}")
    body = body.replace("\r\n", "\\N").replace("\n", "\\N").replace("\r", "\\N")
    if fade:
        body = "{\\fad(500,0)}" + body
    end_time = _ass_time(end if end is not None else 359999.0)
    ass = (
        "[Script Info]\nScriptType: v4.00+\nPlayResX: 1280\nPlayResY: 720\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, "
        "BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, "
        "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Default,Arial,{int(size)},{_ass_color(color)},&H000000FF,&H00000000,"
        f"&H80000000,0,0,0,0,100,100,0,0,1,2,0,{alignment},20,20,40,1\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        f"Dialogue: 0,{_ass_time(start)},{end_time},Default,,0,0,0,,{body}\n"
    )
    ass_path = target.parent / f".mvd_text_{target.stem}.ass"
    ass_path.write_text(ass, encoding="utf-8")
    try:
        vf = f"subtitles='{_escape_filter_path(ass_path)}'"
        run_ffmpeg(["-i", source, "-vf", vf, "-c:a", "copy", target], ffmpeg_location)
    finally:
        try:
            ass_path.unlink()
        except OSError:
            pass
    return target


def resize_video(
    src: PathLike,
    dst: PathLike,
    width: Optional[int] = None,
    height: Optional[int] = None,
    keep_aspect: bool = True,
    ffmpeg_location: Optional[str] = None,
) -> Path:
    """Change the resolution or aspect ratio of a video."""
    source = _check_src(src)
    target = Path(dst).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    if not width and not height:
        raise MVDError("width or height is required")
    if width and height:
        w, h = int(width), int(height)
        if keep_aspect:
            vf = (
                f"scale={w}:{h}:force_original_aspect_ratio=decrease,"
                f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2"
            )
        else:
            vf = f"scale={w}:{h}"
    elif width:
        vf = f"scale={int(width)}:-2"
    else:
        vf = f"scale=-2:{int(height)}"
    run_ffmpeg(["-i", source, "-vf", vf, "-c:a", "copy", target], ffmpeg_location)
    return target


def rotate_video(
    src: PathLike,
    dst: PathLike,
    angle: int = 90,
    ffmpeg_location: Optional[str] = None,
) -> Path:
    """Rotate a video clockwise by 90, 180 or 270 degrees."""
    source = _check_src(src)
    target = Path(dst).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    value = int(angle) % 360
    if value == 90:
        vf = "transpose=1"
    elif value == 180:
        vf = "hflip,vflip"
    elif value == 270:
        vf = "transpose=2"
    else:
        raise MVDError("angle must be 90, 180 or 270")
    run_ffmpeg(["-i", source, "-vf", vf, "-c:a", "copy", target], ffmpeg_location)
    return target


def detect_gpu_encoders(ffmpeg_location: Optional[str] = None) -> Dict[str, Optional[str]]:
    """Ask ffmpeg for hardware H.264/HEVC encoders."""
    binary = require_ffmpeg(ffmpeg_location)
    try:
        proc = subprocess.run(
            [binary, "-hide_banner", "-encoders"],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError):
        return {"h264": None, "hevc": None}
    text = proc.stdout or ""
    h264 = next(
        (name for name in ("h264_videotoolbox", "h264_nvenc", "h264_qsv", "h264_amf") if name in text),
        None,
    )
    hevc = next(
        (name for name in ("hevc_videotoolbox", "hevc_nvenc", "hevc_qsv", "hevc_amf") if name in text),
        None,
    )
    return {"h264": h264, "hevc": hevc}


def compress_video(
    src: PathLike,
    dst: PathLike,
    crf: int = 28,
    preset: str = "medium",
    gpu: Optional[Union[bool, str]] = None,
    ffmpeg_location: Optional[str] = None,
) -> Path:
    """Re-encode a video with a lower bitrate. *gpu* picks a hardware encoder."""
    source = _check_src(src)
    target = Path(dst).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    if not 0 <= int(crf) <= 51:
        raise MVDError("crf must be between 0 and 51")
    encoder: Optional[str] = None
    codec = "hevc" if str(gpu).lower() in ("hevc", "h265", "hevc-nvenc") else "h264"
    if gpu:
        detected = detect_gpu_encoders(ffmpeg_location)
        encoder = str(gpu) if gpu is not True and str(gpu) not in ("auto", "h264", "hevc") else detected.get(codec)
        if not encoder:
            raise MVDError("No hardware encoder was found. Try gpu without value after checking ffmpeg.")
    args: List[object] = ["-i", source]
    if encoder:
        args += ["-c:v", encoder]
        if "nvenc" in encoder:
            args += ["-rc", "constqp", "-qp", str(int(crf))]
        elif "videotoolbox" in encoder:
            args += ["-q:v", str(int(crf))]
        else:
            args += ["-global_quality", str(int(crf))]
    else:
        args += ["-c:v", "libx264", "-crf", str(int(crf)), "-preset", preset]
    args += ["-c:a", "aac", "-b:a", "128k", target]
    run_ffmpeg(args, ffmpeg_location)
    return target


def concat_media(
    files: Sequence[PathLike],
    dst: PathLike,
    ffmpeg_location: Optional[str] = None,
) -> Path:
    """Join files with the same codecs into one file (concatenate)."""
    sources = [_check_src(item) for item in files]
    if len(sources) < 2:
        raise MVDError("concat needs at least two input files")
    target = Path(dst).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    list_file = target.with_name(target.name + ".concat.txt")
    lines = []
    for item in sources:
        escaped = str(item.resolve()).replace("'", "'\\''")
        lines.append(f"file '{escaped}'")
    list_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    try:
        run_ffmpeg(
            ["-f", "concat", "-safe", "0", "-i", list_file, "-c", "copy", target],
            ffmpeg_location,
        )
    finally:
        try:
            list_file.unlink()
        except OSError:
            pass
    return target


def convert_media(
    src: PathLike,
    dst: PathLike,
    ffmpeg_location: Optional[str] = None,
) -> Path:
    """Convert a file to the format given by the extension of *dst*."""
    source = _check_src(src)
    target = Path(dst).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.suffix.lower() == ".gif":
        return make_gif(source, target, ffmpeg_location=ffmpeg_location)
    run_ffmpeg(["-i", source, target], ffmpeg_location)
    return target


def _probe_media(src: PathLike, ffmpeg_location: Optional[str] = None) -> dict:
    """Read duration and stream presence from ffmpeg's info output."""
    import re as _re
    import subprocess as _subprocess

    source = _check_src(src)
    binary = require_ffmpeg(ffmpeg_location)
    try:
        proc = _subprocess.run(
            [binary, "-hide_banner", "-i", str(source)],
            stdout=_subprocess.PIPE,
            stderr=_subprocess.PIPE,
            text=True,
            timeout=30,
        )
    except (OSError, _subprocess.SubprocessError) as exc:
        raise MVDError(f"ffmpeg failed to start: {exc}") from exc
    info = (proc.stderr or "") + (proc.stdout or "")
    duration = 0.0
    match = _re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", info)
    if match:
        hours, minutes, seconds = match.groups()
        duration = int(hours) * 3600 + int(minutes) * 60 + float(seconds)
    return {
        "duration": duration,
        "has_video": "Video:" in info,
        "has_audio": "Audio:" in info,
    }


def probe_duration(src: PathLike, ffmpeg_location: Optional[str] = None) -> float:
    """Return the duration of a media file in seconds."""
    return float(_probe_media(src, ffmpeg_location)["duration"])


def detect_silence(
    src: PathLike,
    threshold_db: float = -35.0,
    min_duration: float = 0.5,
    ffmpeg_location: Optional[str] = None,
) -> List[dict]:
    """Find silent ranges in an audio or video file (before removing them)."""
    import re as _re
    import subprocess as _subprocess

    source = _check_src(src)
    if min_duration <= 0:
        raise MVDError("min_duration must be positive")
    binary = require_ffmpeg(ffmpeg_location)
    threshold = f"{float(threshold_db):g}dB"
    command = [
        binary, "-hide_banner", "-i", str(source),
        "-af", f"silencedetect=noise={threshold}:d={min_duration}",
        "-f", "null", "-",
    ]
    try:
        proc = _subprocess.run(
            command, stdout=_subprocess.PIPE, stderr=_subprocess.PIPE, text=True, timeout=300
        )
    except (OSError, _subprocess.SubprocessError) as exc:
        raise MVDError(f"ffmpeg failed to start: {exc}") from exc
    output = proc.stderr or ""
    ranges: List[dict] = []
    start: Optional[float] = None
    for line in output.splitlines():
        start_match = _re.search(r"silence_start:\s*(-?\d+(?:\.\d+)?)", line)
        if start_match:
            start = max(0.0, float(start_match.group(1)))
            continue
        end_match = _re.search(r"silence_end:\s*(-?\d+(?:\.\d+)?)", line)
        if end_match:
            end = float(end_match.group(1))
            if start is not None and end > start:
                ranges.append({"start": round(start, 3), "end": round(end, 3), "duration": round(end - start, 3)})
            start = None
    return ranges


def cut_segments(
    src: PathLike,
    dst: PathLike,
    segments: Sequence[Sequence[object]],
    mode: str = "keep",
    ffmpeg_location: Optional[str] = None,
) -> Path:
    """Keep or remove several time ranges in one pass.

    *segments* is a list of ``(start, end)`` values (seconds or ``1:30``).
    ``mode="keep"`` keeps only these ranges; ``mode="remove"`` removes them.
    """
    from .utils import parse_time

    source = _check_src(src)
    target = Path(dst).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    mode_norm = str(mode or "keep").lower()
    if mode_norm not in ("keep", "remove"):
        raise MVDError("mode must be keep or remove")
    if not segments:
        raise MVDError("segments must not be empty")
    parsed: List[tuple[float, float]] = []
    for pair in segments:
        if len(pair) != 2:
            raise MVDError("Each segment needs a start and an end time.")
        start = parse_time(pair[0])
        end = parse_time(pair[1])
        if end <= start:
            raise MVDError("Segment end must be after start.")
        parsed.append((start, end))
    parsed.sort()
    info = _probe_media(source, ffmpeg_location)
    duration = info["duration"]

    if mode_norm == "remove":
        if duration <= 0:
            raise MVDError("Cannot read the media duration for remove mode.")
        kept: List[tuple[float, float]] = []
        cursor = 0.0
        for start, end in parsed:
            if start > cursor:
                kept.append((cursor, min(start, duration)))
            cursor = max(cursor, end)
        if cursor < duration:
            kept.append((cursor, duration))
        parsed = [(start, end) for start, end in kept if end > start]
        if not parsed:
            raise MVDError("All of the media would be removed.")

    parts: List[str] = []
    labels: List[str] = []
    for index, (start, end) in enumerate(parsed):
        parts.append(
            f"[0:v]trim=start={start:.3f}:end={end:.3f},setpts=PTS-STARTPTS[v{index}]"
            if info["has_video"]
            else None
        )
        parts.append(
            f"[0:a]atrim=start={start:.3f}:end={end:.3f},asetpts=PTS-STARTPTS[a{index}]"
            if info["has_audio"]
            else None
        )
        if info["has_video"] and info["has_audio"]:
            labels.append(f"[v{index}][a{index}]")
        elif info["has_video"]:
            labels.append(f"[v{index}]")
        else:
            labels.append(f"[a{index}]")
    graph = ";".join(part for part in parts if part)
    graph += f";{''.join(labels)}concat=n={len(parsed)}:v={1 if info['has_video'] else 0}:a={1 if info['has_audio'] else 0}[vout]"
    if not info["has_audio"]:
        graph = graph.replace("[vout]", "[vout]")
    args: List[object] = ["-i", source, "-filter_complex", graph, "-map", "[vout]"]
    if info["has_audio"]:
        args += ["-map", "[vout]", "-c:v", "libx264", "-crf", "20", "-preset", "medium", "-c:a", "aac", "-b:a", "192k"]
    else:
        args += ["-c:v", "libx264", "-crf", "20", "-preset", "medium"]
    args.append(target)
    # concat with one output label for both streams needs only one [vout] map.
    if info["has_video"] and info["has_audio"]:
        args = ["-i", source, "-filter_complex", graph, "-map", "[vout]",
                "-c:v", "libx264", "-crf", "20", "-preset", "medium",
                "-c:a", "aac", "-b:a", "192k", target]
    run_ffmpeg(args, ffmpeg_location)
    return target


def change_aspect_ratio(
    src: PathLike,
    dst: PathLike,
    ratio: str = "16:9",
    height: int = 1080,
    mode: str = "pad",
    color: str = "black",
    ffmpeg_location: Optional[str] = None,
) -> Path:
    """Fit a video into another aspect ratio (pad adds bars, crop cuts edges)."""
    source = _check_src(src)
    target = Path(dst).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    mode_norm = str(mode or "pad").lower()
    if mode_norm not in ("pad", "crop"):
        raise MVDError("mode must be pad or crop")
    text = str(ratio or "16:9").replace("x", ":")
    try:
        left, right = (float(part) for part in text.split(":", 1))
    except ValueError as exc:
        raise MVDError("ratio must look like 16:9") from exc
    if left <= 0 or right <= 0:
        raise MVDError("ratio values must be positive")
    out_h = max(2, int(int(height) // 2) * 2)
    out_w = max(2, int(round(out_h * left / right / 2.0)) * 2)
    if mode_norm == "pad":
        vf = (
            f"scale={out_w}:{out_h}:force_original_aspect_ratio=decrease,"
            f"pad={out_w}:{out_h}:(ow-iw)/2:(oh-ih)/2:color={color}"
        )
    else:
        vf = f"scale={out_w}:{out_h}:force_original_aspect_ratio=increase,crop={out_w}:{out_h}"
    run_ffmpeg(
        ["-i", source, "-vf", vf, "-c:v", "libx264", "-crf", "23", "-preset", "medium",
         "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", target],
        ffmpeg_location,
    )
    return target


SOCIAL_RATIOS = {
    "tiktok": ("9:16", 1920),
    "reels": ("9:16", 1920),
    "shorts": ("9:16", 1920),
    "vertical": ("9:16", 1920),
    "instagram": ("1:1", 1080),
    "square": ("1:1", 1080),
    "youtube": ("16:9", 1080),
    "twitter": ("16:9", 1080),
    "x": ("16:9", 1080),
}


def social_preset(
    src: PathLike,
    dst: PathLike,
    platform: str = "tiktok",
    ffmpeg_location: Optional[str] = None,
) -> Path:
    """Make a video ready for a social network (ratio, crop and H.264 MP4)."""
    key = str(platform or "tiktok").strip().lower()
    if key not in SOCIAL_RATIOS:
        raise MVDError(f"Unknown social platform {platform!r}. Use one of {', '.join(sorted(SOCIAL_RATIOS))}.")
    ratio, height = SOCIAL_RATIOS[key]
    return change_aspect_ratio(
        src, dst, ratio=ratio, height=height, mode="crop", ffmpeg_location=ffmpeg_location
    )


def fade(
    src: PathLike,
    dst: PathLike,
    fade_in: float = 1.0,
    fade_out: float = 1.0,
    ffmpeg_location: Optional[str] = None,
) -> Path:
    """Add a fade-in at the start and a fade-out at the end."""
    source = _check_src(src)
    target = Path(dst).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    if fade_in < 0 or fade_out < 0:
        raise MVDError("fade values must not be negative")
    info = _probe_media(source, ffmpeg_location)
    duration = info["duration"]
    filters: List[str] = []
    audio_filters: List[str] = []
    if fade_in > 0:
        if info["has_video"]:
            filters.append(f"fade=t=in:st=0:d={float(fade_in):.3f}")
        if info["has_audio"]:
            audio_filters.append(f"afade=t=in:st=0:d={float(fade_in):.3f}")
    if fade_out > 0:
        if duration <= 0:
            raise MVDError("Cannot read the media duration for fade-out.")
        start = max(0.0, duration - float(fade_out))
        if info["has_video"]:
            filters.append(f"fade=t=out:st={start:.3f}:d={float(fade_out):.3f}")
        if info["has_audio"]:
            audio_filters.append(f"afade=t=out:st={start:.3f}:d={float(fade_out):.3f}")
    args: List[object] = ["-i", source]
    if filters:
        args += ["-vf", ",".join(filters)]
    if audio_filters:
        args += ["-af", ",".join(audio_filters)]
    if filters:
        args += ["-c:v", "libx264", "-crf", "20", "-preset", "medium"]
    else:
        args += ["-c:v", "copy"]
    if audio_filters:
        args += ["-c:a", "aac", "-b:a", "192k"]
    args.append(target)
    run_ffmpeg(args, ffmpeg_location)
    return target


def convert_codec(
    src: PathLike,
    dst: PathLike,
    video_codec: str = "libx264",
    audio_codec: str = "aac",
    crf: Optional[int] = 23,
    preset: str = "medium",
    ffmpeg_location: Optional[str] = None,
) -> Path:
    """Re-encode a video with another codec."""
    source = _check_src(src)
    target = Path(dst).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    info = _probe_media(source, ffmpeg_location)
    args: List[object] = ["-i", source]
    if info["has_video"]:
        args += ["-c:v", str(video_codec), "-preset", str(preset)]
        if crf is not None:
            args += ["-crf", str(int(crf))]
    else:
        args += ["-vn"]
    if info["has_audio"]:
        args += ["-c:a", str(audio_codec)]
    args.append(target)
    run_ffmpeg(args, ffmpeg_location)
    return target


__all__ = [
    "require_ffmpeg",
    "run_ffmpeg",
    "probe_duration",
    "detect_silence",
    "cut_segments",
    "change_aspect_ratio",
    "social_preset",
    "fade",
    "convert_codec",
    "make_gif",
    "change_speed",
    "crop_video",
    "add_watermark",
    "loudnorm_audio",
    "remove_audio",
    "extract_audio",
    "merge_audio",
    "split_audio",
    "burn_subtitles",
    "remove_silence",
    "convert_image",
    "add_text",
    "resize_video",
    "rotate_video",
    "detect_gpu_encoders",
    "compress_video",
    "concat_media",
    "convert_media",
]
