import pytest

from app.cli import main


def test_help_lists_doctor_command(capsys) -> None:
    with pytest.raises(SystemExit) as exc_info:
        main(["--help"])

    assert exc_info.value.code == 0
    assert "doctor" in capsys.readouterr().out


def test_doctor_returns_failure_when_a_dependency_is_missing(monkeypatch, capsys) -> None:
    monkeypatch.setattr(
        "app.cli.run_diagnostics",
        lambda: [
            type("Result", (), {"name": "ffmpeg", "available": False, "detail": "not found"})()
        ],
    )

    assert main(["doctor"]) == 1
    assert "ERROR ffmpeg: not found" in capsys.readouterr().out


def test_ingest_help_lists_media_argument(capsys) -> None:
    with pytest.raises(SystemExit) as exc_info:
        main(["ingest", "--help"])

    assert exc_info.value.code == 0
    assert "media" in capsys.readouterr().out


def test_vod_help_lists_chzzk_url(capsys) -> None:
    with pytest.raises(SystemExit) as exc_info:
        main(["vod", "--help"])

    assert exc_info.value.code == 0
    assert "Chzzk" in capsys.readouterr().out
