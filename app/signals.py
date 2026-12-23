"""Five-second signal windows on the original recording timeline."""

import json
import wave
from pathlib import Path
from tempfile import NamedTemporaryFile

import av
import numpy as np
from faster_whisper.vad import get_speech_timestamps


def audio_features(path: Path, offset: int, windows: list[tuple[int, int]]) -> list[dict]:
    with wave.open(str(path), "rb") as wav:
        if (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) != (16000, 1, 2):
            raise ValueError(f"expected STEP 03 mono PCM16 16 kHz WAV: {path}")
        samples = np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2").astype("float32") / 32768
    speech = get_speech_timestamps(samples) if samples.size else []
    result = []
    for start, end in windows:
        left = (start - offset) * 16
        right = min((end - offset) * 16, samples.size)
        block = samples[left:right]
        active = sum(max(0, min(right, s["end"]) - max(left, s["start"])) for s in speech)
        result.append({"rms": float(np.sqrt(np.mean(block ** 2))) if block.size else None,
                       "vad_density": active / block.size if block.size else None})
    return result


def thumbnail(path: Path) -> np.ndarray:
    with av.open(str(path)) as image:
        frame = next(image.decode(video=0), None)
        if frame is None:
            raise ValueError(f"empty image: {path}")
        return frame.reformat(width=64, height=36, format="rgb24").to_ndarray().astype("float32")


def normalize(series: list[dict], field: str) -> None:
    """Clip relative scores to the manifest's 10th–90th percentile range."""
    values = [row[field] for row in series if row[field] is not None]
    if not values:
        return
    low, high = np.percentile(values, [10, 90])
    for row in series:
        value = row[field]
        if value is not None:
            row[field + "_norm"] = (float(np.clip((value-low)/(high-low), 0, 1))
                                    if high > low else float(value > high))


def extract(manifest: Path, output: Path) -> int:
    data = json.loads(manifest.read_text(encoding="utf-8"))
    root = manifest.resolve().parent

    def asset(name: str) -> Path:
        path = (root / name).resolve()
        if not path.is_relative_to(root):
            raise ValueError("asset outside manifest directory")
        return path

    rows = []
    track_rows: dict[str, list[dict]] = {}
    for chunk in data["segments"]:
        start, end = chunk["core_ms"]
        windows = [(t, min(t + 5000, end)) for t in range(start, end, 5000)]
        tracks = {}
        for track, name in chunk["audio"].items():
            features = audio_features(asset(name), chunk["extract_ms"][0], windows)
            tracks[track] = features
            track_rows.setdefault(track, []).extend(features)
        frames = {f["seek_ms"]: asset(f["path"]) for f in chunk["frames"]}
        previous = thumbnail(frames[start-5000]) if start-5000 in frames else None
        for i, (left, right) in enumerate(windows):
            current = thumbnail(frames[left]) if left in frames else None
            change = (float(np.abs(current - previous).mean() / 255)
                      if current is not None and previous is not None else None)
            rows.append({"start_ms": left, "end_ms": right, "frame_change": change,
                         "audio": {k: v[i] for k, v in tracks.items()}})
            previous = current
    normalize(rows, "frame_change")
    for series in track_rows.values():
        for field in ("rms", "vad_density"):
            normalize(series, field)
    if output.resolve() == manifest.resolve() or output.exists():
        raise FileExistsError(f"choose a new signals output: {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=output.parent, delete=False, mode="w", encoding="utf-8") as tmp:
        temp = Path(tmp.name)
    try:
        temp.write_text(json.dumps({"source": data["source"], "windows": rows},
                                   ensure_ascii=False, allow_nan=False), encoding="utf-8")
        temp.rename(output)
    finally:
        temp.unlink(missing_ok=True)
    return len(rows)
