"""Check FFmpeg subtitle path quoting."""

from pathlib import Path

from app.services.subtitles_filter import filter_fragment


def test_windows_drive() -> None:
    path = Path(r"E:\WorkSpace\ai-VEA\storage\x.ass")
    assert filter_fragment(path) == r"subtitles='E\:/WorkSpace/ai-VEA/storage/x.ass'"


def test_spaces_and_graph_delimiters() -> None:
    path = Path(r"E:\Game Clips\[1], test.ass")
    assert filter_fragment(path) == r"subtitles='E\:/Game Clips/[1], test.ass'"


def test_apostrophe_survives_both_parsers() -> None:
    path = Path(r"E:\Bob's\x.ass")
    assert filter_fragment(path) == r"subtitles='E\:/Bob\'\''s/x.ass'"
