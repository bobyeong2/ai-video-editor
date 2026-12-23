from pathlib import Path

from app.media.probe import MediaProbe, ProbedPacket, ProbedStream
from app.persistence.db import connect_database, get_tracks
from app.services.ingest import ingest_media


def _probe(path: Path) -> MediaProbe:
    return MediaProbe(
        path=path,
        duration_ms=90_000,
        streams=(
            ProbedStream(0, "video", "h264", 0, 90_000, "1/1000", ()),
            ProbedStream(
                1,
                "audio",
                "pcm_s16le",
                120,
                89_880,
                "1/48000",
                (ProbedPacket(1, 120, 100, 20),),
            ),
        ),
    )


def test_ingest_persists_metadata_and_pts(tmp_path: Path) -> None:
    media = tmp_path / "recording.mkv"
    media.write_bytes(b"fixture media")
    database = tmp_path / "studio.sqlite3"

    result = ingest_media(media, database, probe_function=_probe)

    assert not result.duplicate
    assert result.recording.duration_ms == 90_000
    assert [track.stream_index for track in result.tracks] == [0, 1]
    assert result.tracks[1].role == "audio-unmapped"
    connection = connect_database(database)
    try:
        pts = connection.execute("SELECT pts_ms, dts_ms FROM track_pts ORDER BY id").fetchall()
        assert [(row[0], row[1]) for row in pts] == [(120, 100)]
    finally:
        connection.close()


def test_ingest_same_file_is_duplicate_without_reprobing(tmp_path: Path) -> None:
    media = tmp_path / "recording.mp4"
    media.write_bytes(b"same bytes")
    database = tmp_path / "studio.sqlite3"
    calls = 0

    def probe(path: Path) -> MediaProbe:
        nonlocal calls
        calls += 1
        return _probe(path)

    first = ingest_media(media, database, probe_function=probe)
    second = ingest_media(media, database, probe_function=probe)

    assert first.recording.id == second.recording.id
    assert second.duplicate
    assert calls == 1


def test_track_query_is_stable_for_user_mapping(tmp_path: Path) -> None:
    media = tmp_path / "recording.mkv"
    media.write_bytes(b"mapping")
    database = tmp_path / "studio.sqlite3"

    result = ingest_media(media, database, probe_function=_probe)
    connection = connect_database(database)
    try:
        tracks = get_tracks(connection, result.recording.id)
    finally:
        connection.close()

    assert [(track.stream_index, track.codec_type) for track in tracks] == [(0, "video"), (1, "audio")]
