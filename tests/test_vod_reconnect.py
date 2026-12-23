"""Exercise the CLI's real HTTP transport without contacting Chzzk."""

import shutil
import subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import pytest

from app.cli import main
from app.vod.resolver import ChzzkVod


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
                    reason="FFmpeg and FFprobe required")
def test_vod_cli_resumes_after_http_disconnect(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = tmp_path / "fixture.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=25",
                    "-f", "lavfi", "-i", "sine=frequency=550", "-t", "4", "-c:v", "libx264",
                    "-c:a", "aac", "-movflags", "+faststart", str(source)], check=True, timeout=30)
    content = source.read_bytes()
    cutoff = len(content) // 2
    offsets: list[int] = []

    class Origin(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            requested = self.headers.get("Range")
            start = int(requested.removeprefix("bytes=").split("-")[0]) if requested else 0
            offsets.append(start)
            self.send_response(206 if requested else 200)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(len(content) - start))
            if requested:
                self.send_header("Content-Range", f"bytes {start}-{len(content)-1}/{len(content)}")
            self.end_headers()
            self.wfile.write(content[start:cutoff] if len(offsets) == 1 else content[start:])
            self.close_connection = True

    with ThreadingHTTPServer(("127.0.0.1", 0), Origin) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        url = "https://chzzk.naver.com/video/7"
        vod = ChzzkVod("7", "fixture", 4000, "test", f"http://127.0.0.1:{server.server_port}/file.mp4", url)
        monkeypatch.setattr("app.cli.resolve_vod", lambda _: vod)
        cache = tmp_path / "cache"
        args = ["vod", url, "--cache-dir", str(cache), "--db", str(tmp_path / "media.db")]
        try:
            assert main(args) == 0
            assert offsets == [0, cutoff]
            assert main(args) == 0
            assert offsets == [0, cutoff]
        finally:
            server.shutdown()
            thread.join()

    def decoded_hashes(path: Path) -> bytes:
        return subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(path),
                                        "-map", "0:v", "-map", "0:a", "-f", "streamhash", "-"], timeout=30)

    assert decoded_hashes(cache / "chzzk-7.mp4") == decoded_hashes(source)
    assert not list(cache.glob("*.partial.mp4"))


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
                    reason="FFmpeg and FFprobe required")
def test_hls_segment_disconnect(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    playlist = tmp_path / "index.m3u8"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=25",
                    "-f", "lavfi", "-i", "sine=frequency=550", "-t", "6", "-c:v", "libx264",
                    "-g", "50", "-sc_threshold", "0", "-c:a", "aac", "-f", "hls",
                    "-hls_time", "2", "-hls_playlist_type", "vod", str(playlist)],
                   check=True, timeout=30)
    assets = {f.name: f.read_bytes() for f in tmp_path.iterdir()}
    target = "index1.ts"
    cutoff = len(assets[target]) // 2
    offsets: list[int] = []

    class Origin(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            name = self.path.lstrip("/")
            if name not in assets:
                self.send_error(404)
                return
            content = assets[name]
            requested = self.headers.get("Range")
            start = int(requested[6:].split("-")[0]) if requested else 0
            self.send_response(206 if requested else 200)
            self.send_header("Accept-Ranges", "bytes")
            if requested:
                self.send_header("Content-Range", f"bytes {start}-{len(content)-1}/{len(content)}")
            self.send_header("Content-Length", str(len(content)-start))
            self.end_headers()
            if name == target:
                offsets.append(start)
            stop = cutoff if name == target and len(offsets) == 1 else len(content)
            self.wfile.write(content[start:stop])
            self.close_connection = True

    with ThreadingHTTPServer(("127.0.0.1", 0), Origin) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        url = "https://chzzk.naver.com/video/8"
        vod = ChzzkVod("8", "hls fixture", 6000, "UPLOAD",
                       f"http://127.0.0.1:{server.server_port}/index.m3u8", url)
        monkeypatch.setattr("app.cli.resolve_vod", lambda _: vod)
        try:
            assert main(["vod", url, "--cache-dir", str(tmp_path / "cache"),
                         "--db", str(tmp_path / "media.db")]) == 0
        finally:
            server.shutdown()
            thread.join()
    # Either transport-level range recovery or the single clean HLS restart.
    assert offsets in ([0, cutoff], [0, 0])
    def packets(path: Path) -> bytes:
        return subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(path), "-map", "0:v",
                                        "-map", "0:a", "-f", "streamhash", "-"], timeout=30)
    assert packets(tmp_path / "cache/chzzk-8.mp4") == packets(playlist)
