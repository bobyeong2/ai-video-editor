"""Local transcription of STEP 03 manifests, in original VOD milliseconds."""

import json
import os
import sqlite3
import sysconfig
from contextlib import closing
from functools import cache
from pathlib import Path
from typing import Protocol

import structlog


class Provider(Protocol):
    def recognize(self, wav: Path) -> list[tuple[float, float, str]]: ...


@cache
def _load_windows_cublas() -> tuple:
    """Keep the venv's NVIDIA DLLs loaded for CTranslate2's delayed library lookup."""
    import ctypes

    directory = Path(sysconfig.get_path("platlib")) / "nvidia" / "cublas" / "bin"
    if not directory.is_dir():
        return ()  # Allow an existing system CUDA installation.
    return tuple(ctypes.WinDLL(str(directory / name))
                 for name in ("cublasLt64_12.dll", "cublas64_12.dll"))


_HOTWORDS_LIMIT = 200


class Whisper:
    def __init__(self, name: str, device: str, hotwords: str | list[str] | None = None) -> None:
        self.name = name
        self.device = device
        self.model = None
        words = [hotwords] if isinstance(hotwords, str) else hotwords or []
        self.hotwords = tuple(dict.fromkeys(word.strip() for word in words if word.strip()))

    def _hints(self) -> str:
        # Reserve space for configured hints, then fit whole replacements in file order.
        hints = os.getenv("STUDIO_STT_HOTWORDS", "").strip()[:_HOTWORDS_LIMIT]
        for word in self.hotwords:
            separator = ", " if hints else ""
            if len(hints) + len(separator) + len(word) <= _HOTWORDS_LIMIT:
                hints += separator + word
        return hints

    def recognize(self, wav: Path) -> list[tuple[float, float, str]]:
        from faster_whisper import WhisperModel

        try:
            if self.model is None:
                if os.name == "nt" and self.device != "cpu":
                    _load_windows_cublas()
                self.model = WhisperModel(self.name, device=self.device,
                                          compute_type="int8" if self.device == "cpu" else "default")
            hints = self._hints()
            segments, _ = self.model.transcribe(str(wav), language="ko", vad_filter=True,
                                                 **({"hotwords": hints} if hints else {}))
            return [(s.start, s.end, s.text.strip()) for s in segments]
        except (RuntimeError, OSError):
            if self.device != "auto":
                raise
            structlog.get_logger().warning("stt_retry_cpu")
            self.device, self.model = "cpu", None
            return self.recognize(wav)


def transcribe(manifest: Path, database: Path, provider: Provider) -> int:
    data = json.loads(manifest.read_text(encoding="utf-8"))
    source = data["source"]
    database.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with closing(sqlite3.connect(database)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS segment_transcripts (
            source TEXT NOT NULL, chunk INTEGER NOT NULL, track INTEGER NOT NULL,
            start_ms INTEGER NOT NULL, end_ms INTEGER NOT NULL, text TEXT NOT NULL)""")
        for chunk in data["segments"]:
            core_start, core_end = chunk["core_ms"]
            offset, limit = chunk["extract_ms"]
            for track, filename in chunk["audio"].items():
                wav = (manifest.parent / filename).resolve(strict=True)
                if not wav.is_relative_to(manifest.parent.resolve()):
                    raise ValueError("audio path outside manifest directory")
                key = (source, chunk["index"], int(track))
                db.execute("DELETE FROM segment_transcripts WHERE source=? AND chunk=? AND track=?", key)
                for first, last, text in provider.recognize(wav):
                    start = max(offset, offset + round(first * 1000))
                    end = min(limit, offset + round(last * 1000))
                    if text and start < end and core_start <= (start + end) // 2 < core_end:
                        db.execute("INSERT INTO segment_transcripts VALUES (?,?,?,?,?,?)",
                                   (*key, start, end, text))
                        count += 1
    return count
