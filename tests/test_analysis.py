import json
import sqlite3
import subprocess
import sys
from pathlib import Path
from threading import Event
from unittest.mock import Mock

import pytest

from app.llm.provider import Review
from app.services.analysis import AnalysisError, analyze


@pytest.fixture
def inputs(tmp_path: Path):
    windows = [{"start_ms": i*5000, "end_ms": (i+1)*5000,
                "audio": {"1": {"rms_norm": float(i == 0)}}} for i in range(30)]
    signals, manifest = tmp_path / "s.json", tmp_path / "m.json"
    signals.write_text(json.dumps({"source": "vod", "windows": windows}))
    manifest.write_text(json.dumps({"source": "vod", "duration_ms": 7200000}))
    (tmp_path / "0-20000.mp4").write_bytes(b"mock")
    return signals, manifest, tmp_path / "work"


def test_resume_and_change_config(inputs):
    provider = Mock()
    provider.review.return_value = Review(summary="observed", highlights=[], overall_score=0, overall_reason="n/a")
    options = dict(provider=provider, model="one", clips=inputs[0].parent)
    first = analyze(*inputs, **options)
    assert first == analyze(*inputs, **options)
    provider.review.assert_called_once()
    options["model"] = "two"
    assert analyze(*inputs, **options) != first
    assert provider.review.call_count == 2
    hours = json.loads(first.read_text(encoding="utf-8"))["hours"]
    assert [h["observed_ms"] for h in hours] == [150000, 0]
    assert hours[1]["summaries"] == []
    assert analyze(*inputs, fraction=0) != first


def test_process_death_then_resume(inputs):
    script = """
import os, sys
from pathlib import Path
from app.services import analysis
analysis.hourly = lambda *args: os._exit(17)
analysis.analyze(*(Path(p) for p in sys.argv[1:]))
"""
    proc = subprocess.run([sys.executable, "-c", script, *map(str, inputs)], timeout=60)
    assert proc.returncode == 17
    with sqlite3.connect(inputs[2] / "checkpoint.sqlite3") as db:
        assert db.execute("select state, done from jobs").fetchone() == ("RUNNING", 1)
        assert analyze(*inputs).exists()
        assert db.execute("select state from jobs").fetchone() == ("SUCCEEDED",)


def test_uncertain_call_not_replayed_and_cancellation(inputs):
    provider = Mock()
    provider.review.side_effect = RuntimeError("lost response")
    opts = dict(provider=provider, model="one", clips=inputs[0].parent)
    with pytest.raises(RuntimeError, match="lost"):
        analyze(*inputs, **opts)
    with pytest.raises(AnalysisError, match="unknown"):
        analyze(*inputs, **opts)
    provider.review.assert_called_once()
    stop = Event()
    stop.set()
    with pytest.raises(AnalysisError, match="cancelled"):
        analyze(*inputs, cancelled=stop)
