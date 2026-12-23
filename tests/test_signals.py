import json
import wave
from pathlib import Path

import numpy as np
import pytest

from app import signals


@pytest.mark.parametrize("level", [0, 24000])
def test_silence_or_constant_loud_background(tmp_path: Path, monkeypatch, level: int) -> None:
    path = tmp_path / "audio.wav"
    with wave.open(str(path), "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", ""))
        wav.writeframes(np.full(80000, level, dtype="<i2").tobytes())
    monkeypatch.setattr(signals, "get_speech_timestamps", lambda samples: [])
    rows = signals.audio_features(path, 0, [(0, 5000)])
    signals.normalize(rows, "rms")
    assert rows[0]["rms"] == pytest.approx(level/32768)
    assert rows[0]["vad_density"] == rows[0]["rms_norm"] == 0


def test_static_frames_and_absent_audio(tmp_path: Path, monkeypatch) -> None:
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"source": "vod", "segments": [{"core_ms": [0, 7000],
        "frames": [{"path": "static.jpg", "seek_ms": t} for t in (0, 5000)], "audio": {}}]}))
    monkeypatch.setattr(signals, "thumbnail", lambda _: np.zeros((2, 2)))
    out = tmp_path / "signals.json"
    assert signals.extract(manifest, out) == 2
    first, last = json.loads(out.read_text())["windows"]
    assert first["frame_change"] is None
    assert last["audio"] == {}
    assert last["end_ms"] == 7000
    assert last["frame_change"] == last["frame_change_norm"] == 0
