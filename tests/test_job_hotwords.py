import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from app.stt import Whisper
from app.web_jobs import _job_hotwords


@pytest.mark.parametrize(("env", "extra", "expected"), [
    ("", None, None),
    (" base ", [], "base"),
    ("", " multi word ", "multi word"),
    ("base", [" 가 ", "", "가", "나"], "base, 가, 나"),
    ("x" * 197, ["too long", "가", "나"], "x" * 197 + ", 가"),
    ("x" * 201, None, "x" * 200),
])
def test_whisper_hints(monkeypatch: pytest.MonkeyPatch, env: str,
                       extra: str | list[str] | None, expected: str | None) -> None:
    monkeypatch.setenv("STUDIO_STT_HOTWORDS", env)
    backend = MagicMock()
    backend.WhisperModel.return_value.transcribe.return_value = ([], None)
    with patch.dict("sys.modules", faster_whisper=backend):
        Whisper("tiny", "cpu", hotwords=extra).recognize(Path("sample.wav"))
    kwargs = backend.WhisperModel.return_value.transcribe.call_args.kwargs
    if expected is None:
        assert "hotwords" not in kwargs
    else:
        assert kwargs["hotwords"] == expected


def test_job_glossary(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    directory = Path("storage/glossary")
    directory.mkdir(parents=True)
    glossary = directory / "alpha.json"
    for word in ["first", "updated"]:
        glossary.write_text(json.dumps({"corrections": [
            {"term": "wrong", "replacement": word}
        ]}), encoding="utf-8")
        for org in ["alpha", "beta", None]:
            (tmp_path / "task.json").write_text(json.dumps({"org_id": org}), encoding="utf-8")
            assert _job_hotwords(tmp_path) == ([word] if org == "alpha" else [])
