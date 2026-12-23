"""Persistence records used by media ingest."""

from dataclasses import dataclass


@dataclass(frozen=True)
class RecordingRecord:
    id: int
    path: str
    fingerprint: str
    duration_ms: int
    created_at: str


@dataclass(frozen=True)
class TrackRecord:
    id: int
    recording_id: int
    stream_index: int
    role: str
    codec: str | None
    codec_type: str
    start_ms: int
    duration_ms: int | None
    time_base: str | None


@dataclass(frozen=True)
class IngestResult:
    recording: RecordingRecord
    tracks: tuple[TrackRecord, ...]
    duplicate: bool
