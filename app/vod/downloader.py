"""Download resolved Chzzk VOD media to a local cache with FFmpeg."""

from __future__ import annotations

import shutil
import json
import subprocess
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit

from filelock import FileLock
from app.vod.resolver import ChzzkVod, extract_video_number


class VodDownloadError(RuntimeError):
    """Raised when a VOD cannot be cached locally."""


Runner = Callable[..., subprocess.CompletedProcess[str]]


def download_vod(
    vod: ChzzkVod,
    cache_dir: Path,
    *,
    ffmpeg: str = "ffmpeg",
    runner: Runner = subprocess.run,
) -> Path:
    """Download a VOD using FFmpeg stream copy into a deterministic cache path."""

    if extract_video_number(vod.source_url) != vod.video_number:
        raise VodDownloadError("inconsistent VOD identifier")
    cache_dir = cache_dir.expanduser().resolve()
    cache_dir.mkdir(parents=True, exist_ok=True)
    output_path = cache_dir / f"chzzk-{vod.video_number}.mp4"
    with FileLock(str(output_path) + ".lock", timeout=0):
        if output_path.exists():
            validate_cache(output_path, vod.duration_ms)
            return output_path
        partial = output_path.with_suffix(".partial.mp4")
        if partial.exists():
            # Only recover a previous process's output if completeness is verifiable.
            if vod.duration_ms:
                try:
                    validate_cache(partial, vod.duration_ms)
                except VodDownloadError:
                    pass
                else:
                    partial.rename(output_path)
                    return output_path
            partial.unlink()
        if shutil.disk_usage(cache_dir).free < 256 * 1024**2:
            raise VodDownloadError("캐시 저장 공간 부족: 최소 여유 공간 256 MiB")
        executable = shutil.which(ffmpeg)
        if executable is None:
            raise VodDownloadError(f"FFmpeg executable not found on PATH: {ffmpeg}")
        try:
            # HLS fragment reads may not inherit top-level HTTP reconnect options.
            # Retry the whole remux once; do not append to a truncated MP4.
            attempts = 2 if urlsplit(vod.playback_url).path.lower().endswith(".m3u8") else 1
            for attempt in range(attempts):
                try:
                    transfer(vod, partial, executable, runner)
                    validate_cache(partial, vod.duration_ms)
                    break
                except VodDownloadError:
                    if attempt + 1 == attempts:
                        raise
                    partial.unlink(missing_ok=True)
            partial.rename(output_path)
        finally:
            partial.unlink(missing_ok=True)
    return output_path


def validate_cache(path: Path, expected_ms: int | None) -> None:
    try:
        result = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
            "format=duration:stream=codec_type", "-of", "json", str(path)],
            check=True, capture_output=True, timeout=60)
        info = json.loads(result.stdout)
        duration = round(float(info["format"]["duration"]) * 1000)
        if duration <= 0 or not any(s["codec_type"] == "video" for s in info["streams"]):
            raise ValueError("no usable video")
        if expected_ms and abs(duration - expected_ms) > 1500:
            raise ValueError("incomplete duration")
    except (ValueError, KeyError, OverflowError, OSError, subprocess.SubprocessError) as error:
        raise VodDownloadError(f"could not verify cached video: {path.name}") from error


def transfer(vod: ChzzkVod, partial: Path, executable: str, runner: Runner) -> None:
    command = [
        executable,
        # No -xerror: live-rewind HLS occasionally has a handful of corrupt packets
        # that aren't worth aborting the whole transfer over. validate_cache() below
        # independently verifies duration and stream validity after the copy.
        "-nostdin", "-n", "-v", "error",
        "-reconnect", "1", "-reconnect_on_network_error", "1", "-reconnect_delay_max", "8",
        # Naver negotiates JSON by default at this extensionless DASH endpoint.
        *(["-headers", "Accept: application/dash+xml\r\n"] if vod.video_status == "ABR_HLS" else []),
        "-i",
        vod.playback_url,
        "-c",
        "copy",
        str(partial),
    ]
    try:
        result = runner(command, check=False, capture_output=True, text=True, timeout=3600)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise VodDownloadError(f"could not download Chzzk VOD {vod.video_number}") from None
    if result.returncode != 0:
        raise VodDownloadError(f"FFmpeg failed for Chzzk VOD {vod.video_number} (exit {result.returncode})")
