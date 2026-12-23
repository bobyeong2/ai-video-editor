"""Resolve public Chzzk VOD URLs into downloadable playback metadata."""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable


class VodResolveError(RuntimeError):
    """Raised when a public Chzzk VOD cannot be resolved."""


@dataclass(frozen=True)
class ChzzkVod:
    video_number: str
    title: str | None
    duration_ms: int | None
    video_status: str | None
    playback_url: str
    source_url: str


JsonFetcher = Callable[[str], dict[str, Any]]
VOD_URL_PATTERN = re.compile(r"^https://chzzk\.naver\.com/video/(?P<video_number>[1-9][0-9]*)/?$")


def extract_video_number(source_url: str) -> str:
    """Validate a public Chzzk VOD URL and return its numeric video id."""

    # Shared timestamps and tracking parameters are not part of the video ID.
    page_url = source_url.strip().partition("#")[0].partition("?")[0]
    match = VOD_URL_PATTERN.fullmatch(page_url)
    if match is None:
        raise VodResolveError("expected a public Chzzk VOD URL: https://chzzk.naver.com/video/<number>")
    return match.group("video_number")


def fetch_json(url: str, *, timeout: int = 20) -> dict[str, Any]:
    """Fetch JSON using the standard library without cookies or shell commands."""

    request = urllib.request.Request(url, headers={"User-Agent": "AI-Game-Highlight-Studio/0.1"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        if error.code in (401, 403, 404, 410):
            raise VodResolveError(f"VOD unavailable or not public (HTTP {error.code})") from None
        raise VodResolveError(f"metadata request failed (HTTP {error.code})") from None
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise VodResolveError(f"could not fetch Chzzk VOD metadata: {error}") from error
    if not isinstance(payload, dict):
        raise VodResolveError("Chzzk VOD metadata response must be an object")
    return payload


def _duration_ms(content: dict[str, Any]) -> int | None:
    value = content.get("duration")
    if value is None:
        return None
    try:
        return int(value) * 1000
    except (TypeError, ValueError) as error:
        raise VodResolveError(f"invalid Chzzk VOD duration: {value!r}") from error


def _playback_from_content(content: dict[str, Any], video_number: str) -> str:
    status = content.get("vodStatus")
    if status == "ABR_HLS":
        video_id = content.get("videoId")
        in_key = content.get("inKey")
        if not isinstance(video_id, str) or not isinstance(in_key, str):
            raise VodResolveError(f"Chzzk VOD {video_number} has incomplete ABR_HLS metadata")
        query = urllib.parse.urlencode({"key": in_key, "env": "real", "lc": "ko_KR", "cpl": "ko_KR"})
        return f"https://apis.naver.com/neonplayer/vodplay/v1/playback/{video_id}?{query}"

    raw_playback = content.get("liveRewindPlaybackJson")
    if not isinstance(raw_playback, str):
        raise VodResolveError(f"Chzzk VOD {video_number} has no playback manifest")
    try:
        playback = json.loads(raw_playback)
    except json.JSONDecodeError as error:
        raise VodResolveError(f"Chzzk VOD {video_number} has invalid playback metadata") from error
    media = playback.get("media") if isinstance(playback, dict) else None
    if not isinstance(media, list) or not media or not isinstance(media[0], dict):
        raise VodResolveError(f"Chzzk VOD {video_number} has no playable media")
    path = media[0].get("path")
    if not isinstance(path, str) or not path.startswith("https://"):
        raise VodResolveError(f"Chzzk VOD {video_number} has no playable media path")
    return path


def resolve_vod(source_url: str, *, json_fetcher: JsonFetcher = fetch_json) -> ChzzkVod:
    """Resolve metadata and a playback manifest for a public VOD URL."""

    video_number = extract_video_number(source_url)
    endpoint = f"https://api.chzzk.naver.com/service/v3/videos/{video_number}"
    response = json_fetcher(endpoint)
    content = response.get("content")
    if not isinstance(content, dict):
        raise VodResolveError(f"Chzzk VOD {video_number} response has no content")
    title = content.get("videoTitle") if isinstance(content.get("videoTitle"), str) else None
    return ChzzkVod(
        video_number=video_number,
        title=title,
        duration_ms=_duration_ms(content),
        video_status=content.get("vodStatus") if isinstance(content.get("vodStatus"), str) else None,
        playback_url=_playback_from_content(content, video_number),
        source_url=source_url.strip(),
    )
