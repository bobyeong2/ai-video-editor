import json
from pathlib import Path
from threading import Event
from unittest.mock import Mock

import pytest
from google.genai import errors, types

from app.llm.provider import GeminiProvider, ReviewError


def response(end: int = 1000) -> Mock:
    evidence = {"time_ms": 500, "source": "audio", "description": "reaction"}
    return Mock(text=json.dumps({"summary": "sample", "highlights": [
        {"start_ms": 0, "end_ms": end, "title": "T", "reason": "R", "score": 72,
         "confidence": .7, "tags": [], "evidence": [evidence]}],
        "overall_score": 60, "overall_reason": "sample"}))


@pytest.fixture
def setup(tmp_path: Path):
    client = Mock()
    client.files.upload.return_value = types.File(name="files/mock", state=types.FileState.ACTIVE)
    path = tmp_path / "candidate.mp4"
    path.touch()
    return client, GeminiProvider(client, "mock", 2, 1), path, Event()


@pytest.mark.parametrize("first", [Mock(text="{"), response(70000),
                                   errors.ClientError(429, {"error": {"message": "busy"}}), TimeoutError()])
def test_retry_and_convert(setup, first):
    client, provider, path, stop = setup
    client.models.generate_content.side_effect = [first, response()]
    result = provider.review(path, 1400000, 1460000, "", stop)
    highlight, = result.highlights
    assert (highlight.start_ms, highlight.end_ms, highlight.evidence[0].time_ms) == (
        1400000, 1401000, 1400500)
    assert provider.remaining == 0
    client.files.delete.assert_called_once_with(name="files/mock")


def test_cancel_during_call(setup):
    client, provider, path, stop = setup
    def cancel(**kwargs):
        stop.set()
        return response()
    client.models.generate_content.side_effect = cancel
    with pytest.raises(ReviewError, match="cancelled"):
        provider.review(path, 0, 60000, "", stop)
    client.files.delete.assert_called_once()


def test_budget_blocks_repair_and_next_upload(setup):
    client, provider, path, stop = setup
    provider.remaining = 1
    client.models.generate_content.return_value = Mock(text="bad")
    for _ in range(2):
        with pytest.raises(ReviewError, match="limit"):
            provider.review(path, 0, 60000, "", stop)
    client.models.generate_content.assert_called_once()
    client.files.upload.assert_called_once()
    client.files.delete.assert_called_once()
