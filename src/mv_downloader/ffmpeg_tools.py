"""ffmpeg helpers for local media edits: GIF, speed, crop, watermark, audio."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import List, Optional, Sequence, Union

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
    run_ffmpeg(
        [
            "-i", source,
            "-vf", f"crop={int(width)}:{int(height)}:{x}:{y}",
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
) -> Path:
    """Overlay a logo image on the video."""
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
    chain = "[1:v]format=rgba,colorchannelmixer=aa={:.2f}[wm];[0:v][wm]overlay={}".format(
        max(0.0, min(1.0, float(opacity))), overlay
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
    run_ffmpeg(["-i", source, "-vn", "-c:a", "copy", target], ffmpeg_location)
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


__all__ = [
    "require_ffmpeg",
    "run_ffmpeg",
    "make_gif",
    "change_speed",
    "crop_video",
    "add_watermark",
    "loudnorm_audio",
    "remove_audio",
    "extract_audio",
    "merge_audio",
    "split_audio",
]
