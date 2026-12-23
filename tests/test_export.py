import json
import shutil
from pathlib import Path

import pytest

from app.media.segments import run
from app.services import export as service


def test_edl_rounds_half_frame_up_like_browser() -> None:
    result = service.edit_decision_list({"source":"x.mp4","edits":[{"start_ms":150,"end_ms":250}]})
    assert "00:00:00:05 00:00:00:08" in result


def test_encode_failure_leaves_no_partial_export(tmp_path: Path, monkeypatch) -> None:
    media = tmp_path / "source.mp4"
    media.touch()
    report = tmp_path / "report.json"
    report.write_text(json.dumps({"source": str(media), "ranked": [{"start_ms": 0, "end_ms": 300}]}))
    monkeypatch.setattr(service, "probe", lambda _: {"format": {"duration": "1"}, "streams": []})
    def fail(args: list[str]) -> str:
        Path(args[-1]).write_bytes(b"partial")
        raise ValueError("encode failed")
    monkeypatch.setattr(service, "run", fail)
    before = set(tmp_path.iterdir())
    with pytest.raises(ValueError, match="encode failed"):
        service.export(report, tmp_path / "out")
    assert set(tmp_path.iterdir()) == before


def test_fade_applied_only_across_activity_cut(tmp_path: Path, monkeypatch) -> None:
    media = tmp_path / "source.mp4"
    media.touch()
    report = tmp_path / "report.json"
    report.write_text(json.dumps({"source": str(media), "activity_cuts": [600],
        "ranked": [{"start_ms": 0, "end_ms": 500}, {"start_ms": 1000, "end_ms": 1500}]}))
    monkeypatch.setattr(service, "probe", lambda _: {"format": {"duration": "2"}, "streams": []})
    monkeypatch.setattr(service, "verify", lambda *args, **kwargs: None)
    seen_filters = []
    def stub(args: list[str]) -> str:
        if "-vf" in args:
            seen_filters.append(args[args.index("-vf") + 1])
        Path(args[-1]).write_bytes(b"stub")
        return ""
    monkeypatch.setattr(service, "run", stub)
    service.export(report, tmp_path / "out")
    assert "fade=t=out" in seen_filters[0]
    assert "fade=t=in" in seen_filters[1]


def test_captions_add_subtitles_filter_only_when_dialogue_overlaps(tmp_path: Path, monkeypatch) -> None:
    media = tmp_path / "source.mp4"
    media.touch()
    report = tmp_path / "report.json"
    report.write_text(json.dumps({"source": str(media), "ranked": [
        {"start_ms": 0, "end_ms": 500, "name": "with dialogue"},
        {"start_ms": 1000, "end_ms": 1500, "name": "silent"}]}))
    monkeypatch.setattr(service, "probe", lambda _: {"format": {"duration": "2"}, "streams": []})
    monkeypatch.setattr(service, "verify", lambda *args, **kwargs: None)
    seen_filters = []
    def stub(args: list[str]) -> str:
        if "-vf" in args:
            seen_filters.append(args[args.index("-vf") + 1])
        Path(args[-1]).write_bytes(b"stub")
        return ""
    monkeypatch.setattr(service, "run", stub)
    service.export(report, tmp_path / "out", utterances=[{"start_ms": 100, "end_ms": 200, "text": "hi"}],
                    burn_captions=True)
    assert "subtitles=" in seen_filters[0]
    assert "subtitles=" not in seen_filters[1]


def test_captions_default_to_srt_only_without_burning_in(tmp_path: Path, monkeypatch) -> None:
    media = tmp_path / "source.mp4"
    media.touch()
    report = tmp_path / "report.json"
    report.write_text(json.dumps({"source": str(media), "ranked": [{"start_ms": 0, "end_ms": 500}]}))
    monkeypatch.setattr(service, "probe", lambda _: {"format": {"duration": "2"}, "streams": []})
    monkeypatch.setattr(service, "verify", lambda *args, **kwargs: None)
    seen_filters = []
    def stub(args: list[str]) -> str:
        if "-vf" in args:
            seen_filters.append(args[args.index("-vf") + 1])
        Path(args[-1]).write_bytes(b"stub")
        return ""
    monkeypatch.setattr(service, "run", stub)
    out = tmp_path / "out"
    service.export(report, out, utterances=[{"start_ms": 100, "end_ms": 200, "text": "hi"}])
    assert "subtitles=" not in seen_filters[0]
    assert (out / "final.srt").is_file()


def test_captions_also_write_timeline_relative_srt(tmp_path: Path, monkeypatch) -> None:
    media = tmp_path / "source.mp4"
    media.touch()
    report = tmp_path / "report.json"
    report.write_text(json.dumps({"source": str(media), "ranked": [
        {"start_ms": 0, "end_ms": 500}, {"start_ms": 1000, "end_ms": 1500}]}))
    monkeypatch.setattr(service, "probe", lambda _: {"format": {"duration": "2"}, "streams": []})
    monkeypatch.setattr(service, "verify", lambda *args, **kwargs: None)
    def stub(args: list[str]) -> str:
        Path(args[-1]).write_bytes(b"stub")
        return ""
    monkeypatch.setattr(service, "run", stub)
    out = tmp_path / "out"
    service.export(report, out, utterances=[{"start_ms": 100, "end_ms": 200, "text": "hi"}])
    assert json.loads((out / "edits.json").read_text(encoding="utf-8"))["captions"] is True
    srt = (out / "final.srt").read_text(encoding="utf-8")
    assert "00:00:00,100 --> 00:00:00,200" in srt
    assert srt.rstrip().endswith("hi")


def test_no_captions_skip_srt_and_flag_false(tmp_path: Path, monkeypatch) -> None:
    media = tmp_path / "source.mp4"
    media.touch()
    report = tmp_path / "report.json"
    report.write_text(json.dumps({"source": str(media), "ranked": [{"start_ms": 0, "end_ms": 500}]}))
    monkeypatch.setattr(service, "probe", lambda _: {"format": {"duration": "2"}, "streams": []})
    monkeypatch.setattr(service, "verify", lambda *args, **kwargs: None)
    def stub(args: list[str]) -> str:
        Path(args[-1]).write_bytes(b"stub")
        return ""
    monkeypatch.setattr(service, "run", stub)
    out = tmp_path / "out"
    service.export(report, out)
    assert json.loads((out / "edits.json").read_text(encoding="utf-8"))["captions"] is False
    assert not (out / "final.srt").exists()


def test_preserve_order_keeps_manual_sequence(tmp_path: Path, monkeypatch) -> None:
    media = tmp_path / "source.mp4"
    media.touch()
    report = tmp_path / "report.json"
    report.write_text(json.dumps({"source": str(media), "ranked": [
        {"start_ms": 1000, "end_ms": 1500, "name": "second"},
        {"start_ms": 150, "end_ms": 750, "name": "first"}]}))
    monkeypatch.setattr(service, "probe", lambda _: {"format": {"duration": "2"}, "streams": []})
    monkeypatch.setattr(service, "verify", lambda *args, **kwargs: None)
    def stub(args: list[str]) -> str:
        Path(args[-1]).write_bytes(b"stub")
        return ""
    monkeypatch.setattr(service, "run", stub)
    service.export(report, tmp_path / "out", preserve_order=True)
    edits = json.loads((tmp_path / "out" / "edits.json").read_text(encoding="utf-8"))["edits"]
    assert [e["name"] for e in edits] == ["second", "first"]


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="media tools required")
def test_two_clips_with_two_audio_tracks_and_spaces(tmp_path: Path) -> None:
    media = tmp_path / "source with spaces.mp4"
    run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=size=160x90:rate=30",
         "-f", "lavfi", "-i", "sine=frequency=330", "-f", "lavfi", "-i", "sine=frequency=660",
         "-t", "2", "-map", "0:v", "-map", "1:a", "-map", "2:a", str(media)])
    report = tmp_path / "report.json"
    report.write_text(json.dumps({"source": str(media), "ranked": [
        {"start_ms": 1000, "end_ms": 1500}, {"start_ms": 150, "end_ms": 750}]}))
    folder = tmp_path / "export with spaces"
    final = service.export(report, folder, audio=[1, 2])
    service.verify(final, 1100, True)
    edits = json.loads((folder / "edits.json").read_text(encoding="utf-8"))["edits"]
    assert [e["rank"] for e in edits] == [2, 1]
    assert edits[-1]["timeline_end_ms"] == 1100
    assert len((folder / "edits.csv").read_text(encoding="utf-8-sig").splitlines()) == 3
