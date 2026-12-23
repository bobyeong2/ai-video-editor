import json
import sqlite3
from pathlib import Path

from app.stt import transcribe


def test_track_isolation_overlap_ownership_and_rerun(tmp_path: Path) -> None:
    class MockSTT:
        def recognize(self, wav: Path) -> list[tuple[float, float, str]]:
            return [(1, 3, "context"), (21, 23, wav.stem)]

    for name in ("mic", "discord"):
        (tmp_path / name).touch()
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"source": "vod", "segments": [{"index": 1,
        "core_ms": [300000, 600000], "extract_ms": [280000, 620000],
        "audio": {"1": "mic", "2": "discord"}}]}))
    database = tmp_path / "test.db"
    for _ in range(2):
        assert transcribe(manifest, database, MockSTT()) == 2
    with sqlite3.connect(database) as db:
        assert db.execute("SELECT track,start_ms,end_ms,text FROM segment_transcripts ORDER BY track").fetchall() == [
            (1, 301000, 303000, "mic"), (2, 301000, 303000, "discord")]
