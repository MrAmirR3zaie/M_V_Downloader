"""Real FFmpeg tests for 3.0.0 media tools (skipped when ffmpeg is missing)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from mediavault.db import Database
from mediavault.library import MediaLibrary, probe_media
from mediavault.mediapro import (
    ConversionQueue,
    ThumbnailGenerator,
    analyze_silence,
    detect_scenes,
    remove_watermark,
    smart_compress,
    split_scenes,
)

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
                                reason="ffmpeg and ffprobe are needed")


def _run(args):
    completed = subprocess.run(args, capture_output=True, text=True, timeout=120)
    assert completed.returncode == 0, completed.stderr[-400:]
    return completed


@pytest.fixture(scope="module")
def video(tmp_path_factory):
    folder = tmp_path_factory.mktemp("ffmpeg")
    path = folder / "sample.mp4"
    _run([
        "ffmpeg", "-y", "-v", "error",
        "-f", "lavfi", "-i", "testsrc=duration=3:size=320x240:rate=15",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
        "-c:v", "mpeg4", "-q:v", "5", "-c:a", "aac", "-shortest", str(path),
    ])
    return path


def test_probe_and_library_cover(video, tmp_path):
    info = probe_media(video)
    assert info["probed"] is True
    assert info["width"] == 320 and info["height"] == 240
    assert 2.5 <= info["duration"] <= 3.5
    assert info["codec"]
    library = MediaLibrary(Database(tmp_path / "mvd.db"), video.parent, thumbnails_dir=tmp_path / "thumbs")
    report = library.scan(video.parent)
    assert report["added"] >= 1
    item = library.get_by_path(video)
    cover = library.generate_thumbnail(item["id"], width=160)
    assert cover and Path(cover).is_file() and Path(cover).stat().st_size > 100
    assert library.get(item["id"])["thumbnail"] == cover


def test_thumbnail_generator_formats_and_title(video, tmp_path):
    generator = ThumbnailGenerator()
    for fmt in ("jpg", "png", "webp"):
        result = generator.generate(
            video, tmp_path / f"cover.{fmt}", fmt=fmt, width=320, title="Demo title", count=3,
        )
        assert result["ok"] and Path(result["cover"]).is_file()
        assert Path(result["cover"]).stat().st_size > 100
        assert result["candidates"]


def test_scene_detection_and_split(tmp_path):
    colored = tmp_path / "colors.mp4"
    _run([
        "ffmpeg", "-y", "-v", "error",
        "-f", "lavfi", "-i", "color=c=red:duration=1.2:size=160x120:rate=10",
        "-f", "lavfi", "-i", "color=c=blue:duration=1.2:size=160x120:rate=10",
        "-f", "lavfi", "-i", "color=c=green:duration=1.2:size=160x120:rate=10",
        "-filter_complex", "[0:v][1:v][2:v]concat=n=3:v=1:a=0[v]", "-map", "[v]",
        "-c:v", "mpeg4", "-q:v", "4", str(colored),
    ])
    result = detect_scenes(colored, threshold=0.3, min_scene_len=0.5)
    assert result["ok"] and len(result["scenes"]) >= 2
    assert result["scenes"][0]["start"] == 0.0
    outputs = split_scenes(colored, tmp_path / "scenes", threshold=0.3, min_scene_len=0.5)
    assert outputs and all(path.is_file() and path.stat().st_size > 0 for path in outputs)
    with pytest.raises(Exception):
        detect_scenes(tmp_path / "not-media.mp4")


def test_silence_analysis_and_smart_compress(tmp_path):
    audio = tmp_path / "talk.m4a"
    _run([
        "ffmpeg", "-y", "-v", "error",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
        "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono:d=1.5",
        "-f", "lavfi", "-i", "sine=frequency=660:duration=1",
        "-filter_complex", "[0:a][1:a][2:a]concat=n=3:v=0:a=1[a]", "-map", "[a]",
        "-c:a", "aac", "-b:a", "96k", str(audio),
    ])
    analysis = analyze_silence(audio, profile="podcast", min_silence=0.5)
    assert analysis["ok"] and analysis["silences"] and analysis["removable_seconds"] >= 0.5
    assert analysis["keep"]
    preview = smart_compress(audio, profile="music-safe", preview=True)
    assert preview["preview"] is True and "dst" not in preview
    output = tmp_path / "compressed.m4a"
    result = smart_compress(audio, output, profile="lecture", min_silence=0.5, loudnorm=False)
    assert result["ok"] and output.is_file() and output.stat().st_size > 0
    duration = probe_media(output)["duration"]
    assert duration is not None and duration < analysis["duration"]
    explicit = tmp_path / "safe.m4a"
    safe = smart_compress(audio, explicit, profile="music-safe", confirm_music_safe=True, loudnorm=False)
    assert safe["ok"] and explicit.is_file()


def test_watermark_cover_creates_new_file(video, tmp_path):
    original = video.read_bytes()
    target = tmp_path / "clean.mp4"
    out = remove_watermark(video, target, x=5, y=5, width=60, height=30)
    assert out.is_file() and out.stat().st_size > 0
    assert video.read_bytes() == original
    timed = tmp_path / "clean_timed.mp4"
    out2 = remove_watermark(video, timed, x=5, y=5, width=60, height=30, start=0, end=1)
    assert out2.is_file() and out2.stat().st_size > 0


def test_conversion_queue_real_ffmpeg(video, tmp_path):
    db = Database(tmp_path / "mvd.db")
    queue = ConversionQueue(db)
    queue.save_profile("tiny_mpeg4", {"ext": "mp4", "args": ["-c:v", "mpeg4", "-q:v", "8", "-an"], "description": "tiny"})
    jobs = queue.add([video], "tiny_mpeg4", output_dir=tmp_path / "out")
    assert len(jobs) == 1
    results = queue.run()
    assert results[0]["ok"] is True
    output = Path(results[0]["output"])
    assert output.is_file() and output.stat().st_size > 0
    assert queue.items()[0]["status"] == "done"
