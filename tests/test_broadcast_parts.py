from app.media.segments import run
from app.services.broadcast_parts import generate, transitions


def test_split_original_into_three_playable_files(tmp_path):
    video = tmp_path / "vod.mp4"
    run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=size=64x64:rate=1",
         "-t", "180", "-c:v", "libx264", "-g", "1", str(video)])
    windows = [{"start_ms": start, "end_ms": start + 5000,
                "frame_change_norm": float(60000 <= start < 120000)}
               for start in range(0, 180000, 5000)]
    parts = generate(video, tmp_path, windows, 180000)
    assert [part["file"] for part in parts] == ["opening.mp4", "game.mp4", "closing.mp4"]
    for part in parts:
        duration = run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                        "-of", "csv=p=0", str(tmp_path / "export" / part["file"])])
        assert float(duration) == 60
    assert transitions(windows[:6], 180000) == []
    assert transitions([dict(w, frame_change_norm=0.5) for w in windows], 180000) == []
