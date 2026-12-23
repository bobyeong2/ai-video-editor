"""Register a probed media file in the local SQLite database."""

from __future__ import annotations

import hashlib
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Callable

import structlog

from app.media.probe import MediaProbe, probe_media
from app.persistence.db import connect_database, get_recording_by_fingerprint, get_tracks
from app.persistence.models import IngestResult, RecordingRecord, TrackRecord


logger = structlog.get_logger(__name__)
ProbeFunction = Callable[[Path], MediaProbe]


class IngestError(RuntimeError):
    """Raised when a media file cannot be safely ingested."""


def fingerprint_file(path: Path, *, chunk_size: int = 1024 * 1024) -> str:
    """Return a deterministic SHA-256 fingerprint of a regular file."""

    if not path.is_file():
        raise IngestError(f"media file does not exist: {path}")
    digest = hashlib.sha256()
    try:
        with path.open("rb") as file_handle:
            for chunk in iter(lambda: file_handle.read(chunk_size), b""):
                digest.update(chunk)
    except OSError as error:
        raise IngestError(f"could not fingerprint media file {path}: {error}") from error
    return digest.hexdigest()


def _insert_new_recording(
    connection: sqlite3.Connection,
    path: Path,
    fingerprint: str,
    probe: MediaProbe,
) -> IngestResult:
    created_at = datetime.now(UTC).isoformat()
    cursor = connection.execute(
        "INSERT INTO recordings(path, fingerprint, duration_ms, created_at) VALUES (?, ?, ?, ?)",
        (str(path), fingerprint, probe.duration_ms, created_at),
    )
    recording_id = int(cursor.lastrowid)
    for stream in probe.streams:
        track_cursor = connection.execute(
            """INSERT INTO tracks(
                   recording_id, stream_index, role, codec, codec_type,
                   start_ms, duration_ms, time_base
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                recording_id,
                stream.stream_index,
                stream.role,
                stream.codec_name,
                stream.codec_type,
                stream.start_ms,
                stream.duration_ms,
                stream.time_base,
            ),
        )
        track_id = int(track_cursor.lastrowid)
        connection.executemany(
            """INSERT INTO track_pts(track_id, packet_order, pts_ms, dts_ms, duration_ms)
               VALUES (?, ?, ?, ?, ?)""",
            (
                (track_id, order, packet.pts_ms, packet.dts_ms, packet.duration_ms)
                for order, packet in enumerate(stream.packets)
            ),
        )
    connection.commit()
    recording = RecordingRecord(
        id=recording_id,
        path=str(path),
        fingerprint=fingerprint,
        duration_ms=probe.duration_ms,
        created_at=created_at,
    )
    return IngestResult(recording=recording, tracks=get_tracks(connection, recording_id), duplicate=False)


def ingest_media(
    path: Path,
    database_path: Path,
    *,
    probe_function: ProbeFunction = probe_media,
    verified_fingerprint: str | None = None,
) -> IngestResult:
    """Probe and register a media file, returning an existing record on duplicates."""

    resolved_path = path.expanduser().resolve()
    # Only a server-side caller that hashed the exact published bytes supplies this.
    fingerprint = verified_fingerprint or fingerprint_file(resolved_path)
    connection = connect_database(database_path)
    try:
        existing = get_recording_by_fingerprint(connection, fingerprint)
        if existing is not None:
            tracks = get_tracks(connection, existing.id)
            logger.info("media_ingest_duplicate", recording_id=existing.id, path=str(resolved_path))
            return IngestResult(recording=existing, tracks=tracks, duplicate=True)
        media_probe = probe_function(resolved_path)
        result = _insert_new_recording(connection, resolved_path, fingerprint, media_probe)
        logger.info(
            "media_ingest_complete",
            recording_id=result.recording.id,
            track_count=len(result.tracks),
            duration_ms=result.recording.duration_ms,
        )
        return result
    except sqlite3.IntegrityError as error:
        connection.rollback()
        raise IngestError(f"could not store media metadata for {resolved_path}: {error}") from error
    finally:
        connection.close()
