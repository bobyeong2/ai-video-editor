import json
import subprocess
from pathlib import Path

import pytest

from app.vod.downloader import VodDownloadError, download_vod
from app.vod.resolver import VodResolveError, extract_video_number, resolve_vod


def test_extract_public_chzzk_vod_number() -> None:
    assert extract_video_number("https://chzzk.naver.com/video/12345") == "12345"
    assert extract_video_number("https://chzzk.naver.com/video/12345/") == "12345"
    assert extract_video_number("https://chzzk.naver.com/video/12345?t=60#player") == "12345"


@pytest.mark.parametrize("status", ["ABR_HLS", "UPLOAD"])
def test_manifest_content_negotiation(status, tmp_path):
    from app.vod.downloader import transfer
    from app.vod.resolver import ChzzkVod
    vod = ChzzkVod("7", None, None, status, "https://cdn.test/manifest", "https://chzzk.naver.com/video/7")
    def runner(command, **kwargs):
        headers = command[:command.index("-i")]
        assert ("Accept: application/dash+xml\r\n" in headers) == (status == "ABR_HLS")
        return subprocess.CompletedProcess(command, 0)
    transfer(vod,tmp_path/"sample.mp4","ffmpeg",runner)


def test_reject_non_vod_or_authenticated_url() -> None:
    with pytest.raises(VodResolveError):
        extract_video_number("https://chzzk.naver.com/live/12345")


def test_resolve_abr_hls_vod_without_real_network() -> None:
    def fetcher(url: str) -> dict:
        assert url.endswith("/service/v3/videos/12345")
        return {
            "content": {
                "videoTitle": "테스트 다시보기",
                "duration": 3600,
                "vodStatus": "ABR_HLS",
                "videoId": "video-id",
                "inKey": "secret-in-key",
            }
        }

    vod = resolve_vod("https://chzzk.naver.com/video/12345", json_fetcher=fetcher)

    assert vod.title == "테스트 다시보기"
    assert vod.duration_ms == 3_600_000
    assert "video-id" in vod.playback_url
    assert "key=secret-in-key" in vod.playback_url


def test_resolve_uploaded_vod_uses_hls_path() -> None:
    vod = resolve_vod(
        "https://chzzk.naver.com/video/7",
        json_fetcher=lambda _: {
            "content": {
                "vodStatus": "UPLOAD",
                "liveRewindPlaybackJson": json.dumps({"media": [{"path": "https://cdn.test/video.m3u8"}]}),
            }
        },
    )

    assert vod.playback_url == "https://cdn.test/video.m3u8"


def test_download_uses_argument_list_and_removes_failed_output(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr("app.vod.downloader.shutil.which", lambda _: "ffmpeg.exe")

    def failed_runner(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        assert command[0] == "ffmpeg.exe"
        assert "https://cdn.test/video.m3u8" in command
        return subprocess.CompletedProcess(command, 1, "", "download failed")

    from app.vod.resolver import ChzzkVod

    with pytest.raises(VodDownloadError, match="FFmpeg failed"):
        download_vod(
            ChzzkVod("7", None, None, "UPLOAD", "https://cdn.test/video.m3u8", "https://chzzk.naver.com/video/7"),
            tmp_path,
            runner=failed_runner,
        )
    assert not (tmp_path / "chzzk-7.mp4").exists()


def test_cache_survives_failure_and_retry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.vod.resolver import ChzzkVod
    from app.vod.downloader import validate_cache
    vod = ChzzkVod("7", None, 1000, "UPLOAD", "https://cdn.test/v", "https://chzzk.naver.com/video/7")
    monkeypatch.setattr("app.vod.downloader.shutil.which", lambda _: "ffmpeg")
    def validate(path: Path, expected: int) -> None:
        if path.read_bytes() != b"complete":
            raise VodDownloadError("incomplete")
    monkeypatch.setattr("app.vod.downloader.validate_cache", validate)
    def fail(command, **kwargs):
        Path(command[-1]).write_bytes(b"truncated")
        raise subprocess.TimeoutExpired(command, 1)
    with pytest.raises(VodDownloadError):
        download_vod(vod, tmp_path, runner=fail)
    assert not list(tmp_path.glob("*.mp4"))
    def succeed(command, **kwargs):
        Path(command[-1]).write_bytes(b"complete")
        return subprocess.CompletedProcess(command, 0, "", "")
    path = download_vod(vod, tmp_path, runner=succeed)
    assert download_vod(vod, tmp_path, runner=fail) == path
    path.rename(path.with_suffix(".partial.mp4"))
    assert download_vod(vod, tmp_path, runner=fail) == path
    path.write_bytes(b"old")
    with pytest.raises(VodDownloadError):
        download_vod(vod, tmp_path, runner=succeed)
    assert path.read_bytes() == b"old"


@pytest.mark.parametrize("response", [{"content": None}, {"content": {"vodStatus": "ABR_HLS"}},
                                      {"content": {"liveRewindPlaybackJson": "not json"}}])
def test_unavailable_or_changed_response(response: dict) -> None:
    with pytest.raises(VodResolveError):
        resolve_vod("https://chzzk.naver.com/video/7", json_fetcher=lambda _: response)
