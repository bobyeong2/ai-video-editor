"""Check ASS event selection, timing and text."""

import pytest

from app.services.captions import TRACK_COLOURS, build_ass, build_srt


def _utterance(start: int, end: int, text: str = "자막") -> dict:
    return {"start_ms": start, "end_ms": end, "text": text, "track": 1}


def test_reversed_utterance_raises_value_error() -> None:
    with pytest.raises(ValueError, match="end_ms"):
        build_ass([_utterance(1500, 1400)], 1000, 2000)


def test_only_starts_inside_clip() -> None:
    rows = [
        _utterance(999, 1200, "before"),
        _utterance(1000, 1500, "inside"),
        _utterance(2000, 2500, "after"),
    ]
    doc = build_ass(rows, 1000, 2000)
    assert doc.count("Dialogue:") == 1
    assert "0:00:00.00,0:00:00.50" in doc
    assert doc.endswith(",inside\n")


def test_relative_times() -> None:
    doc = build_ass([_utterance(11230, 12450)], 10000, 15000)
    assert "Dialogue: 0,0:00:01.23,0:00:02.45," in doc


def test_clamped_end() -> None:
    doc = build_ass([_utterance(1500, 3000)], 1000, 2019)
    assert "0:00:00.50,0:00:01.01," in doc


def test_hour_rollover() -> None:
    doc = build_ass([_utterance(3_599_990, 3_600_010)], 0, 4_000_000)
    assert "0:59:59.99,1:00:00.01," in doc


def test_escape_override_and_line_breaks() -> None:
    doc = build_ass([_utterance(0, 500, "와, {\\b0}\r\n둘\n셋")], 0, 500)
    assert doc.rstrip().endswith(r"와, \{\b0\}\N둘\N셋")


def test_correct_before_escaping() -> None:
    rows = [_utterance(0, 500, "BOT")]
    corrections = [{"term": "bot", "replacement": "{바텀}"}]
    assert build_ass(rows, 0, 500, corrections).rstrip().endswith(r"\{바텀\}")
    assert build_ass(rows, 0, 500).rstrip().endswith("BOT")


def test_empty_document() -> None:
    doc = build_ass([], 1000, 2000)
    assert doc.startswith("[Script Info]\n")
    assert "[V4+ Styles]\nFormat:" in doc
    assert "Style: " not in doc
    assert "[Events]\nFormat:" in doc
    assert "Dialogue:" not in doc
    outside = build_ass([_utterance(0, 500)], 1000, 2000)
    assert "Style: Highlight1," in outside
    assert "Dialogue:" not in outside


def test_mixed_tracks_reference_distinct_styles() -> None:
    rows = [_utterance(0, 500) | {"track": track} for track in (3, 1, 3)]
    lines = build_ass(rows, 0, 500).splitlines()
    styles = [line.split(",") for line in lines if line.startswith("Style: ")]
    assert sorted(style[0] for style in styles) == ["Style: Highlight1", "Style: Highlight3"]
    assert styles[0][3] != styles[1][3]
    events = [line.split(",")[3] for line in lines if line.startswith("Dialogue:")]
    assert events == ["Highlight3", "Highlight1", "Highlight3"]


def test_track_palette_wraps() -> None:
    assert len(set(TRACK_COLOURS)) >= 4
    repeat = len(TRACK_COLOURS)
    rows = [_utterance(0, 500) | {"track": track} for track in (0, repeat)]
    lines = build_ass(rows, 0, 500).splitlines()
    colours = {
        line.split(",")[0]: line.split(",")[3] for line in lines if line.startswith("Style: ")
    }
    assert colours["Style: Highlight0"] == colours[f"Style: Highlight{repeat}"] == TRACK_COLOURS[0]


def _edit(start: int, end: int, timeline_start: int) -> dict:
    return {"start_ms": start, "end_ms": end, "timeline_start_ms": timeline_start}


def test_srt_shifts_to_timeline_position() -> None:
    doc = build_srt([_utterance(1200, 1500)], [_edit(1000, 2000, 5000)])
    assert doc == "1\n00:00:05,200 --> 00:00:05,500\n자막\n"


def test_srt_reversed_utterance_raises_value_error() -> None:
    with pytest.raises(ValueError, match="end_ms"):
        build_srt([_utterance(1500, 1400)], [_edit(1000, 2000, 0)])


def test_srt_only_starts_inside_clip() -> None:
    rows = [
        _utterance(999, 1200, "before"),
        _utterance(1000, 1500, "inside"),
        _utterance(2000, 2500, "after"),
    ]
    doc = build_srt(rows, [_edit(1000, 2000, 0)])
    assert doc.count(" --> ") == 1
    assert "inside" in doc


def test_srt_clamped_end() -> None:
    doc = build_srt([_utterance(1500, 3000)], [_edit(1000, 2000, 0)])
    assert "00:00:00,500 --> 00:00:01,000" in doc


def test_srt_sorted_across_multiple_edits() -> None:
    # edit[0] places source [0,100) ("first") at timeline 1000-1100;
    # edit[1] places source [100,200) ("second") at timeline 0-100.
    rows = [_utterance(100, 200, "second"), _utterance(0, 100, "first")]
    edits = [_edit(0, 100, 1000), _edit(100, 200, 0)]
    doc = build_srt(rows, edits)
    assert doc.index("second") < doc.index("first")
    assert doc.startswith("1\n00:00:00,000 --> 00:00:00,100\nsecond\n\n2\n")


def test_srt_applies_corrections_and_normalizes_newlines() -> None:
    rows = [_utterance(0, 500, "BOT\r\n줄바꿈")]
    corrections = [{"term": "bot", "replacement": "바텀"}]
    doc = build_srt(rows, [_edit(0, 500, 0)], corrections)
    assert "바텀\n줄바꿈" in doc
    assert build_srt(rows, [_edit(0, 500, 0)]).count("BOT\n줄바꿈") == 1


def test_srt_multi_track_prefix_only_when_multiple_tracks() -> None:
    rows = [_utterance(0, 500, "a") | {"track": 2}, _utterance(0, 500, "b") | {"track": 1}]
    doc = build_srt(rows, [_edit(0, 500, 0)])
    assert "[트랙 2] a" in doc
    assert "[트랙 1] b" in doc
    single = build_srt([_utterance(0, 500, "solo")], [_edit(0, 500, 0)])
    assert "[트랙" not in single


def test_srt_empty_when_nothing_to_show() -> None:
    assert build_srt([], [_edit(0, 500, 0)]) == ""
    assert build_srt([_utterance(0, 500)], []) == ""
