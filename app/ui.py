"""Desktop editor for local Chzzk recordings and analysis reports."""

import json
from collections.abc import Callable
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event

from PySide6.QtCore import QSettings, QThread, Qt, QUrl, Signal
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QDoubleSpinBox, QFileDialog, QHBoxLayout, QLabel,
    QLineEdit, QMainWindow, QProgressBar, QPushButton, QSlider, QTabWidget,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from app.services.analysis import analyze
from app.services.export import export
from app.media.segments import run


class Worker(QThread):
    progress = Signal(int, int)
    ready = Signal(str)
    failed = Signal(str)

    def __init__(self, task: Callable, parent: QWidget):
        super().__init__(parent)
        self.task = task
        self.stop = Event()

    def run(self) -> None:
        try:
            result = self.task(self.stop, self.progress.emit)
            self.ready.emit(str(result))
        except Exception as error:
            self.failed.emit("분석 취소됨" if self.stop.is_set() else str(error))


class Studio(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("AI Game Highlight Studio")
        self.resize(1000, 740)
        self.settings = QSettings("AI Game Highlight Studio", "Desktop")
        self.worker: Worker | None = None
        self.data: dict = {}
        self.preview_dir = TemporaryDirectory()
        self.preview_offset = 0
        self.tabs = QTabWidget()
        self.setCentralWidget(self.tabs)
        inputs = self.tab("다시보기 입력")
        self.vod_url = QLineEdit()
        self.vod_url.setPlaceholderText("https://chzzk.naver.com/video/…")
        inputs.addWidget(self.vod_url)
        self.vod_cache = self.path_field(inputs, "VOD 저장 폴더", "dir")
        self.vod_cache.setText("storage/vod-cache")
        self.button(inputs, "공개 다시보기 가져오기 / 재시도", self.import_vod)
        self.button(inputs, "로컬 VOD 열기", self.pick_video)
        self.button(inputs, "분석 보고서 열기", self.pick_report)
        inputs.addStretch()
        analysis = self.tab("분석")
        self.signals_path = self.path_field(analysis, "신호 JSON", "json")
        self.manifest = self.path_field(analysis, "구간 manifest", "json")
        self.work = self.path_field(analysis, "체크포인트 폴더", "dir")
        self.work.setText(self.settings.value("work", "storage/gui-analysis", str))
        self.button(analysis, "분석 시작 / 재개", self.start_analysis)
        self.cancel = self.button(analysis, "분석 취소", self.cancel_analysis)
        self.cancel.setEnabled(False)
        self.bar = QProgressBar()
        analysis.addWidget(self.bar)
        analysis.addStretch()

        edit = self.tab("하이라이트")
        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.player.setAudioOutput(self.audio)
        screen = QVideoWidget()
        edit.addWidget(screen, 2)
        self.player.setVideoOutput(screen)
        self.seek = QSlider(Qt.Horizontal)
        self.seek.setRange(0, 0)
        self.seek.sliderMoved.connect(self.player.setPosition)
        self.player.durationChanged.connect(lambda duration: self.seek.setMaximum(duration))
        self.player.positionChanged.connect(self.seek.setValue)
        self.player.errorOccurred.connect(lambda *_: self.statusBar().showMessage(self.player.errorString()))
        edit.addWidget(self.seek)
        self.button(edit, "재생 / 일시정지", self.toggle_play)
        self.button(edit, "현재 후보 미리보기", self.preview)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["내보내기", "시작 (ms)", "끝 (ms)", "점수", "제목 / 근거"])
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.cellClicked.connect(self.seek_row)
        edit.addWidget(self.table)
        self.button(edit, "선택 구간 내보내기", self.start_export)
        prefs = self.tab("설정")
        prefs.addWidget(QLabel("로컬 후보 예산 (분석 시간 대비 %)"))
        self.budget = QDoubleSpinBox()
        self.budget.setRange(0, 100)
        self.budget.setValue(self.settings.value("budget", 20, float))
        self.budget.valueChanged.connect(lambda n: self.settings.setValue("budget", n))
        prefs.addWidget(self.budget)
        prefs.addStretch()

    def tab(self, name: str) -> QVBoxLayout:
        widget = QWidget()
        self.tabs.addTab(widget, name)
        return QVBoxLayout(widget)

    def button(self, layout, text: str, action: Callable) -> QPushButton:
        button = QPushButton(text)
        button.clicked.connect(action)
        layout.addWidget(button)
        return button

    def path_field(self, layout, label: str, kind: str) -> QLineEdit:
        row = QHBoxLayout()
        layout.addLayout(row)
        field = QLineEdit()
        row.addWidget(QLabel(label))
        row.addWidget(field)
        def browse() -> None:
            value = (QFileDialog.getExistingDirectory(self, label) if kind == "dir"
                     else QFileDialog.getOpenFileName(self, label, "", "JSON (*.json)")[0])
            if value:
                field.setText(value)
        self.button(row, "찾기", browse)
        return field

    def pick_video(self) -> None:
        value, _ = QFileDialog.getOpenFileName(self, "VOD 열기", "", "영상 (*.mp4 *.mkv)")
        if value:
            self.data = {}
            self.preview_offset = 0
            self.table.setRowCount(0)
            self.player.setSource(QUrl.fromLocalFile(value))
            self.tabs.setCurrentIndex(2)

    def import_vod(self) -> None:
        from app.vod.resolver import resolve_vod
        from app.vod.downloader import download_vod
        url = self.vod_url.text().strip()
        cache = Path(self.vod_cache.text())
        def fetch(stop, progress) -> Path:
            vod = resolve_vod(url)
            progress(1, 3)
            path = download_vod(vod, cache)
            progress(3, 3)
            return path
        def open_cached(value: str) -> None:
            self.data = {}
            self.preview_offset = 0
            self.table.setRowCount(0)
            self.player.setSource(QUrl.fromLocalFile(value))
            self.tabs.setCurrentIndex(2)
            self.statusBar().showMessage(f"다시보기 준비됨: {value}")
        self.start_task(fetch, open_cached, False)

    def pick_report(self) -> None:
        value, _ = QFileDialog.getOpenFileName(self, "보고서 열기", "", "JSON (*.json)")
        if value:
            self.load_report(value)

    def load_report(self, path: str) -> None:
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
            source = Path(data["source"]).resolve(strict=True)
            rows = [(str(h["start_ms"]), str(h["end_ms"]), str(round(h["score"], 3)),
                     " · ".join(filter(None, [h.get("title"), h.get("reason")])) or "로컬 후보")
                    for h in data["ranked"]]
        except (OSError, ValueError, KeyError, TypeError) as error:
            self.statusBar().showMessage(str(error))
            return
        self.data = data
        self.preview_offset = 0
        self.player.setSource(QUrl.fromLocalFile(str(source)))
        self.table.setRowCount(len(rows))
        for i, values in enumerate(rows):
            check = QCheckBox()
            check.setChecked(True)
            self.table.setCellWidget(i, 0, check)
            for j, value in enumerate(values, 1):
                item = QTableWidgetItem(value)
                if j > 2:
                    item.setFlags(item.flags() & ~Qt.ItemIsEditable)
                self.table.setItem(i, j, item)
        self.tabs.setCurrentIndex(2)
        self.statusBar().showMessage(f"후보 {len(rows)}개")

    def toggle_play(self) -> None:
        if self.player.isPlaying():
            self.player.pause()
        else:
            self.player.play()

    def seek_row(self, row: int, column: int) -> None:
        try:
            position = int(self.table.item(row, 1).text())
            if self.preview_offset and not self.preview_offset <= position < self.preview_offset + self.player.duration():
                self.player.setSource(QUrl.fromLocalFile(str(Path(self.data["source"]).resolve())))
                self.preview_offset = 0
            self.player.setPosition(position - self.preview_offset)
        except ValueError:
            self.statusBar().showMessage("시작 시각은 정수 밀리초로 입력하세요.")

    def preview(self) -> None:
        if not self.table.rowCount():
            return
        row = max(0, self.table.currentRow())
        try:
            start, end = (int(self.table.item(row, j).text()) for j in (1, 2))
            if not 0 <= start < end:
                raise ValueError("미리보기 범위를 확인하세요.")
        except ValueError as error:
            self.statusBar().showMessage(str(error))
            return
        from uuid import uuid4
        target = Path(self.preview_dir.name) / f"{uuid4().hex}.mp4"
        source = self.data["source"]
        def encode(stop, progress) -> Path:
            run(["ffmpeg", "-nostdin", "-v", "error", "-ss", str(start/1000), "-i", source,
                 "-t", str((end-start)/1000), "-map", "0:v:0", "-map", "0:a:0?",
                 "-vf", "scale=-2:480", "-c:v", "libx264", "-preset", "veryfast",
                 "-pix_fmt", "yuv420p", "-c:a", "aac", "-movflags", "+faststart", str(target)])
            return target
        def play(path: str) -> None:
            self.preview_offset = start
            self.player.setSource(QUrl.fromLocalFile(path))
            self.player.play()
            self.statusBar().showMessage("선택 구간 미리보기")
        self.start_task(encode, play, False)

    def start_task(self, task: Callable, ready: Callable, cancellable: bool) -> None:
        if self.worker is not None:
            self.statusBar().showMessage("진행 중인 작업이 있습니다.")
            return
        worker = Worker(task, self)
        self.worker = worker
        self.cancel.setEnabled(cancellable)
        self.bar.setRange(0, 0)
        worker.progress.connect(self.update_progress)
        worker.ready.connect(ready)
        worker.failed.connect(self.statusBar().showMessage)
        worker.finished.connect(self.task_finished)
        self.statusBar().showMessage("작업 중…")
        worker.start()

    def update_progress(self, done: int, total: int) -> None:
        self.bar.setRange(0, total)
        self.bar.setValue(done)

    def task_finished(self) -> None:
        self.cancel.setEnabled(False)
        if self.worker:
            self.worker.deleteLater()
        self.worker = None
        if self.bar.maximum() == 0:
            self.bar.setRange(0, 1)

    def cancel_analysis(self) -> None:
        if self.worker:
            self.worker.stop.set()
            self.statusBar().showMessage("분석 취소 요청됨")

    def start_analysis(self) -> None:
        paths = [Path(w.text()) for w in (self.signals_path, self.manifest, self.work)]
        fraction = self.budget.value()/100
        self.settings.setValue("work", str(paths[2]))
        self.start_task(lambda stop, progress: analyze(*paths, fraction, cancelled=stop, progress=progress),
                        self.load_report, True)

    def edited_report(self) -> dict:
        rows = []
        for i, original in enumerate(self.data.get("ranked", [])):
            if self.table.cellWidget(i, 0).isChecked():
                start, end = (int(self.table.item(i, j).text()) for j in (1, 2))
                if not 0 <= start < end:
                    raise ValueError("선택 구간의 시작과 끝을 확인하세요.")
                rows.append({**original, "start_ms": start, "end_ms": end})
        if not rows:
            raise ValueError("내보낼 후보를 선택하세요.")
        return {**self.data, "ranked": rows}

    def start_export(self) -> None:
        try:
            data = self.edited_report()
        except ValueError as error:
            self.statusBar().showMessage(str(error))
            return
        parent = QFileDialog.getExistingDirectory(self, "결과를 저장할 상위 폴더")
        if not parent:
            return
        from uuid import uuid4
        target = Path(parent) / f"highlight-{uuid4().hex[:12]}"
        def render(stop, progress) -> Path:
            with TemporaryDirectory() as temp:
                report = Path(temp) / "edited.json"
                report.write_text(json.dumps(data), encoding="utf-8")
                return export(report, target)
        self.start_task(render, self.statusBar().showMessage, False)

    def closeEvent(self, event) -> None:
        if self.worker is not None:
            event.ignore()
            self.statusBar().showMessage("작업 종료 후 창을 닫으세요.")
        else:
            self.player.stop()
            self.player.setSource(QUrl())
            super().closeEvent(event)


def launch(report: Path | None) -> int:
    app = QApplication([])
    window = Studio()
    if report:
        window.load_report(str(report))
    window.show()
    return app.exec()
