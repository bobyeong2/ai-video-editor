import subprocess
from unittest.mock import Mock

from app.environment import inspect_tool, run_diagnostics


def test_inspect_tool_reports_missing_executable(monkeypatch) -> None:
    monkeypatch.setattr("app.environment.shutil.which", lambda _: None)

    result = inspect_tool("ffmpeg", ("-version",))

    assert not result.available
    assert "not found on PATH" in result.detail


def test_inspect_tool_runs_argument_list_without_shell(monkeypatch) -> None:
    monkeypatch.setattr("app.environment.shutil.which", lambda _: "C:\\tools\\ffmpeg.exe")
    run = Mock(return_value=subprocess.CompletedProcess([], 0, "ffmpeg version test\n", ""))
    monkeypatch.setattr("app.environment.subprocess.run", run)

    result = inspect_tool("ffmpeg", ("-version",))

    assert result.available
    assert result.detail == "ffmpeg version test"
    run.assert_called_once_with(
        ["C:\\tools\\ffmpeg.exe", "-version"],
        check=False,
        capture_output=True,
        text=True,
        timeout=10,
    )


def test_diagnostics_check_all_required_tools(monkeypatch) -> None:
    checked: list[str] = []

    def fake_inspect_tool(name: str, arguments: tuple[str, ...]):
        checked.append(name)
        return inspect_tool(name, arguments)

    monkeypatch.setattr("app.environment.inspect_tool", fake_inspect_tool)
    monkeypatch.setattr("app.environment.shutil.which", lambda _: None)

    results = run_diagnostics()

    assert checked == ["ffmpeg", "ffprobe", "nvidia-smi"]
    assert all(not result.available for result in results)
