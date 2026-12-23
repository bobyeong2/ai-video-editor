from pathlib import Path

import pytest

from app.media.segments import SegmentError, prepare_segments, ranges


def test_short_tail_and_clipped_margins() -> None:
    assert ranges(300_010) == [(0, 300_000, 0, 300_010),
                               (300_000, 300_010, 280_000, 300_010)]
    assert len(ranges(600_000)) == 2


def test_invalid_pts_no_artifacts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    media = tmp_path / "a b.mp4"
    media.touch()
    monkeypatch.setattr("app.media.segments.run", lambda _: '{"format":{"duration":"3"},'
                        '"streams":[{"codec_type":"video","start_time":"NaN"} ,'
                        '{"codec_type":"audio","start_time":"1"}]}')
    with pytest.raises(SegmentError, match="timing"):
        prepare_segments(media, tmp_path / "out", None, None)
    assert not (tmp_path / "out").exists()
