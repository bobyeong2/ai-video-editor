import json
import subprocess
from pathlib import Path

import pytest

from app.media.probe import ProbeError, parse_ffprobe_json, probe_media


def _payload(*, streams: list[dict], duration: str = "120.500", packets: list[dict] | None = None) -> str:
    return json.dumps({"format": {"duration": duration}, "streams": streams, "packets": packets or []})


def test_parse_audio_free_file() -> None:
    result = parse_ffprobe_json(
        Path("capture.mkv"),
        _payload(streams=[{"index": 0, "codec_type": "video", "codec_name": "h264", "start_time": "0", "duration": "120.5", "time_base": "1/1000"}]),
    )

    assert result.duration_ms == 120_500
    assert len(result.streams) == 1
    assert result.streams[0].role == "video"


def test_parse_four_track_mkv_preserves_stream_mapping() -> None:
    streams = [
        {"index": 0, "codec_type": "video", "codec_name": "h264"},
        {"index": 1, "codec_type": "audio", "codec_name": "pcm_s16le"},
        {"index": 2, "codec_type": "audio", "codec_name": "pcm_s16le"},
        {"index": 3, "codec_type": "audio", "codec_name": "pcm_s16le"},
        {"index": 4, "codec_type": "audio", "codec_name": "pcm_s16le"},
    ]

    result = parse_ffprobe_json(Path("four-track.mkv"), _payload(streams=streams))

    assert [stream.stream_index for stream in result.streams] == [0, 1, 2, 3, 4]
    assert [stream.role for stream in result.streams[1:]] == ["audio-unmapped"] * 4


def test_parse_vfr_uses_packet_pts_not_fps() -> None:
    result = parse_ffprobe_json(
        Path("vfr.mp4"),
        _payload(
            streams=[{"index": 0, "codec_type": "video", "codec_name": "h264", "time_base": "1/90000"}],
            packets=[
                {"stream_index": 0, "pts_time": "0.000", "dts_time": "0.000", "duration_time": "0.041"},
                {"stream_index": 0, "pts_time": "0.083", "dts_time": "0.083", "duration_time": "0.033"},
            ],
        ),
    )

    assert [packet.pts_ms for packet in result.streams[0].packets] == [0, 83]
    assert [packet.duration_ms for packet in result.streams[0].packets] == [41, 33]


def test_probe_reports_corrupt_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    media = tmp_path / "corrupt.mkv"
    media.write_bytes(b"not-media")
    monkeypatch.setattr("app.media.probe.shutil.which", lambda _: "ffprobe.exe")
    monkeypatch.setattr(
        "app.media.probe.subprocess.run",
        lambda *args, **kwargs: subprocess.CompletedProcess(args[0], 1, "", "Invalid data found"),
    )

    with pytest.raises(ProbeError, match="FFprobe failed"):
        probe_media(media)
