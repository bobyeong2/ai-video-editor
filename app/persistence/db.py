"""SQLite schema and small query helpers for the ingest stage."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from app.persistence.models import RecordingRecord, TrackRecord


SCHEMA_VERSION = 1


def connect_database(path: Path) -> sqlite3.Connection:
    """Open a WAL-enabled SQLite database and apply migrations."""

    path = path.expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA journal_mode = WAL")
    migrate(connection)
    return connection


def migrate(connection: sqlite3.Connection) -> None:
    """Apply the idempotent initial schema migration."""

    connection.executescript(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version INTEGER PRIMARY KEY,
            applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS recordings (
            id INTEGER PRIMARY KEY,
            path TEXT NOT NULL,
            fingerprint TEXT NOT NULL UNIQUE,
            duration_ms INTEGER NOT NULL CHECK (duration_ms >= 0),
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS tracks (
            id INTEGER PRIMARY KEY,
            recording_id INTEGER NOT NULL REFERENCES recordings(id) ON DELETE CASCADE,
            stream_index INTEGER NOT NULL,
            role TEXT NOT NULL,
            codec TEXT,
            codec_type TEXT NOT NULL,
            start_ms INTEGER NOT NULL,
            duration_ms INTEGER,
            time_base TEXT,
            UNIQUE(recording_id, stream_index)
        );
        CREATE TABLE IF NOT EXISTS track_pts (
            id INTEGER PRIMARY KEY,
            track_id INTEGER NOT NULL REFERENCES tracks(id) ON DELETE CASCADE,
            packet_order INTEGER NOT NULL,
            pts_ms INTEGER,
            dts_ms INTEGER,
            duration_ms INTEGER,
            UNIQUE(track_id, packet_order)
        );
        CREATE INDEX IF NOT EXISTS idx_track_pts_track_order ON track_pts(track_id, packet_order);
        """
    )
    connection.execute(
        "INSERT OR IGNORE INTO schema_migrations(version) VALUES (?)", (SCHEMA_VERSION,)
    )
    connection.commit()


def get_recording_by_fingerprint(connection: sqlite3.Connection, fingerprint: str) -> RecordingRecord | None:
    row = connection.execute(
        "SELECT id, path, fingerprint, duration_ms, created_at FROM recordings WHERE fingerprint = ?",
        (fingerprint,),
    ).fetchone()
    if row is None:
        return None
    return RecordingRecord(**dict(row))


def get_tracks(connection: sqlite3.Connection, recording_id: int) -> tuple[TrackRecord, ...]:
    rows = connection.execute(
        """SELECT id, recording_id, stream_index, role, codec, codec_type,
                  start_ms, duration_ms, time_base
           FROM tracks WHERE recording_id = ? ORDER BY stream_index""",
        (recording_id,),
    ).fetchall()
    return tuple(TrackRecord(**dict(row)) for row in rows)
