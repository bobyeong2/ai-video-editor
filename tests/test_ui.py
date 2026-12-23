import json
from pathlib import Path
from time import monotonic

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from app import ui


def test_editor_and_worker_cancel_resume(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    window = ui.Studio()
    source = tmp_path / "sample.mp4"
    source.touch()
    report = tmp_path / "report.json"
    report.write_text(json.dumps({"source": str(source), "ranked": [
        {"start_ms": 0, "end_ms": 500, "score": .7}]}))
    window.load_report(str(report))
    assert window.table.rowCount() == 1
    window.table.item(0, 2).setText("420")
    assert window.edited_report()["ranked"][0]["end_ms"] == 420
    assert json.loads(report.read_text())["ranked"][0]["end_ms"] == 500
    calls = []
    def analyze(*args, cancelled, progress):
        calls.append(args)
        progress(1, 2)
        if len(calls) == 1:
            if not cancelled.wait(4):
                raise AssertionError("UI did not deliver cancellation")
            raise RuntimeError("cancelled")
        return report
    monkeypatch.setattr(ui, "analyze", analyze)
    def drain() -> None:
        end = monotonic() + 6
        while window.worker is not None and monotonic() < end:
            app.processEvents()
        assert window.worker is None
    window.start_analysis()
    QTimer.singleShot(30, window.cancel.click)
    drain()
    assert "취소" in window.statusBar().currentMessage()
    window.start_analysis()
    drain()
    assert calls[0] == calls[1]
    assert window.tabs.currentIndex() == 2
    window.close()
