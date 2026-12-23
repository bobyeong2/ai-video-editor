"""FFprobe integration and normalized media metadata."""

from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any


class ProbeError(RuntimeError):
    """Raised when FFprobe cannot produce valid media metadata."""


@dataclass(frozen=True)
class ProbedPacket:
    """A packet timestamp normalized to integer milliseconds."""

    stream_index: int
    pts_ms: int | None
    dts_ms: int | None
    duration_ms: int | None


@dataclass(frozen=True)
class ProbedStream:
    """Normalized FFprobe stream metadata."""

    stream_index: int
    codec_type: str
    codec_name: str | None
    start_ms: int
    duration_ms: int | None
    time_base: str | None
    packets: tuple[ProbedPacket, ...]

    @property
    def role(self) -> str:
        """Return a safe initial role for user mapping."""

        if self.codec_type == "video":
            return "video"
        if self.codec_type == "audio":
            return "audio-unmapped"
        return self.codec_type


@dataclass(frozen=True)
class MediaProbe:
    """Media metadata required by the ingest stage."""

    path: Path
    duration_ms: int
    streams: tuple[ProbedStream, ...]


def _timestamp_ms(value: Any, *, field_name: str) -> int | None:
    if value is None or value == "N/A":
        return None
    try:
        return round(float(value) * 1000)
    except (TypeError, ValueError) as error:
        raise ProbeError(f"invalid {field_name} timestamp: {value!r}") from error


def _required_int(value: Any, *, field_name: str) -> int:
    if isinstance(value, bool):
        raise ProbeError(f"invalid {field_name}: {value!r}")
    try:
        return int(value)
    except (TypeError, ValueError) as error:
        raise ProbeError(f"invalid {field_name}: {value!r}") from error


def _parse_packet(raw: dict[str, Any], stream_index: int) -> ProbedPacket:
    return ProbedPacket(
        stream_index=stream_index,
        pts_ms=_timestamp_ms(raw.get("pts_time"), field_name="pts_time"),
        dts_ms=_timestamp_ms(raw.get("dts_time"), field_name="dts_time"),
        duration_ms=_timestamp_ms(raw.get("duration_time"), field_name="duration_time"),
    )


def _parse_stream(raw: dict[str, Any], packets_by_stream: dict[int, list[ProbedPacket]]) -> ProbedStream:
    stream_index = _required_int(raw.get("index"), field_name="stream index")
    codec_type = raw.get("codec_type")
    if not isinstance(codec_type, str) or not codec_type:
        raise ProbeError(f"stream {stream_index} has no codec_type")
    start_ms = _timestamp_ms(raw.get("start_time"), field_name="start_time")
    return ProbedStream(
        stream_index=stream_index,
        codec_type=codec_type,
        codec_name=raw.get("codec_name") if isinstance(raw.get("codec_name"), str) else None,
        start_ms=start_ms or 0,
        duration_ms=_timestamp_ms(raw.get("duration"), field_name="duration"),
        time_base=raw.get("time_base") if isinstance(raw.get("time_base"), str) else None,
        packets=tuple(packets_by_stream.get(stream_index, ())),
    )


def parse_ffprobe_json(path: Path, payload: str) -> MediaProbe:
    """Parse FFprobe JSON without relying on frame rate for timing."""

    try:
        document = json.loads(payload)
    except json.JSONDecodeError as error:
        raise ProbeError(f"FFprobe returned invalid JSON for {path}") from error
    if not isinstance(document, dict):
        raise ProbeError("FFprobe JSON root must be an object")

    raw_format = document.get("format")
    if not isinstance(raw_format, dict):
        raise ProbeError("FFprobe JSON has no format object")
    duration_ms = _timestamp_ms(raw_format.get("duration"), field_name="format duration")
    if duration_ms is None or duration_ms < 0:
        raise ProbeError("FFprobe JSON has no valid media duration")

    raw_streams = document.get("streams")
    if not isinstance(raw_streams, list) or not raw_streams:
        raise ProbeError("FFprobe JSON has no streams")

    packets_by_stream: dict[int, list[ProbedPacket]] = {}
    raw_packets = document.get("packets", [])
    if raw_packets is not None and not isinstance(raw_packets, list):
        raise ProbeError("FFprobe packets must be an array")
    for raw_packet in raw_packets:
        if not isinstance(raw_packet, dict):
            raise ProbeError("FFprobe packet must be an object")
        stream_index = _required_int(raw_packet.get("stream_index"), field_name="packet stream index")
        packets_by_stream.setdefault(stream_index, []).append(_parse_packet(raw_packet, stream_index))

    streams = tuple(
        sorted(
            (_parse_stream(raw, packets_by_stream) for raw in raw_streams if isinstance(raw, dict)),
            key=lambda stream: stream.stream_index,
        )
    )
    if len(streams) != len(raw_streams):
        raise ProbeError("FFprobe streams must be objects")
    return MediaProbe(path=path, duration_ms=duration_ms, streams=streams)


def probe_media(path: Path, *, ffprobe: str = "ffprobe") -> MediaProbe:
    """Run FFprobe with an argument list and parse its JSON output."""

    resolved_path = path.expanduser().resolve()
    if not resolved_path.is_file():
        raise ProbeError(f"media file does not exist: {resolved_path}")
    executable = shutil.which(ffprobe)
    if executable is None:
        raise ProbeError(f"FFprobe executable not found on PATH: {ffprobe}")

    command = [
        executable,
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        "-show_packets",
        str(resolved_path),
    ]
    try:
        result = subprocess.run(command, check=False, capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ProbeError(f"could not run FFprobe for {resolved_path}: {error}") from error
    if result.returncode != 0:
        detail = result.stderr.strip() or "unknown FFprobe error"
        raise ProbeError(f"FFprobe failed for {resolved_path}: {detail}")
    return parse_ffprobe_json(resolved_path, result.stdout)
