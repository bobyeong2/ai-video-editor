import json
from pathlib import Path
from uuid import uuid4
from unittest.mock import patch

import pytest

from app.services.review_context import context


def test_episode_only_includes_its_audio_and_local_times(tmp_path: Path) -> None:
    analysis = tmp_path / str(uuid4())
    analysis.mkdir()
    parent = tmp_path / "output"
    output = parent / "export"
    output.mkdir(parents=True)
    (parent / "task.json").write_text(json.dumps({"parent":analysis.name}))
    (analysis / "transcripts.json").write_text(json.dumps({"utterances":[
        {"track":1,"start_ms":5100,"end_ms":6000,"text":"before"},
        {"track":2,"start_ms":15100,"end_ms":16000,"text":"wrong track"},
        {"track":1,"start_ms":15100,"end_ms":16000,"text":"included"}]}))
    edits = [{"file":f"clip-{i:04}.mp4","start_ms":src,"end_ms":src+2000,
              "timeline_start_ms":at,"timeline_end_ms":at+2000}
             for i,src,at in [(1,5000,0),(2,15000,2000)]]
    episodes = [{"file":f"episode-{i:03}.mp4","duration_ms":2000} for i in (1,2)]
    (output / "edits.json").write_text(json.dumps({"edits":edits,"episodes":episodes,"audio":[1]}))
    data = json.loads(context(parent,output/"episode-002.mp4",2000,"memo"))
    assert data["dialogue"] == [[100,1000,"included"]]
    assert data["timeline"] == [{"start_ms":0,"end_ms":2000,"name":""}]
    with patch("app.services.review_context.Whisper") as model, patch("app.services.review_context.run") as extract:
        (analysis / "transcripts.json").write_text(json.dumps({"utterances":[
            {"track":1,"start_ms":5100,"end_ms":6000,"text":"before"}]}))
        model.return_value.recognize.return_value = [(0.1,1.0,"after")]
        full = json.loads(context(parent,output/"final.mp4",4000,""))
        assert full["dialogue"] == [[100,1000,"before"],[2100,3000,"after"]]
        assert full["coverage"]["checked_ms"] == 2000
        model.assert_called_once_with("small","cpu")
        extract.reset_mock()
        def stop() -> None:
            raise InterruptedError
        with pytest.raises(InterruptedError):
            context(parent,output/"final.mp4",4000,"",stop)
        extract.assert_not_called()
