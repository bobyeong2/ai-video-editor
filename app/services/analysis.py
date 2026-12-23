"""Single-worker, resumable analysis from STEP 05 signals."""

import hashlib
import json
import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from threading import Event

import structlog
from filelock import FileLock

from app.candidates import shortlist
from app.llm.provider import Provider


class AnalysisError(RuntimeError):
    pass


def key(*parts: object) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()


def hourly(duration: int, windows: list[dict], ranked: list[dict]) -> list[dict]:
    hours = []
    for start in range(0, duration, 3600000):
        end = min(start + 3600000, duration)
        covered = sum(max(0, min(end, w["end_ms"]) - max(start, w["start_ms"])) for w in windows)
        matches = [i for i, h in enumerate(ranked, 1) if h["start_ms"] < end and h["end_ms"] > start]
        hours.append({"start_ms": start, "end_ms": end, "observed_ms": covered,
                      "ranks": matches, "status": "unobserved" if not covered else
                      ("partial" if covered < end-start else "observed")})
    return hours


def analyze(signals: Path, manifest: Path, directory: Path, fraction: float = .2, *,
            provider: Provider | None = None, model: str = "", clips: Path | None = None,
            cancelled: Event | None = None,
            progress: Callable[[int, int], None] | None = None) -> Path:
    stop = cancelled or Event()
    raw = signals.read_bytes()
    data = json.loads(raw)
    meta = json.loads(manifest.read_bytes())
    if data["source"] != meta["source"]:
        raise AnalysisError("manifest and signals refer to different sources")
    if provider and (not model or clips is None):
        raise AnalysisError("review needs a model identifier and candidate clip directory")
    directory.mkdir(parents=True, exist_ok=True)
    fingerprint = key("signals-v1", hashlib.sha256(raw).hexdigest())
    job = key("analysis-v1", fingerprint, fraction, meta["duration_ms"], model, bool(provider))
    report_path = directory / f"{job}.json"
    with FileLock(str(directory / "worker.lock"), timeout=0), closing(
        sqlite3.connect(directory / "checkpoint.sqlite3")
    ) as db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS cache (id TEXT PRIMARY KEY, payload TEXT);
            CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, state TEXT, done INTEGER, total INTEGER);
        """)
        def state(status: str, done: int, total: int) -> None:
            db.execute("INSERT OR REPLACE INTO jobs VALUES (?,?,?,?)", (job, status, done, total))
            db.commit()
            structlog.get_logger().info("analysis_progress", job=job, state=status, done=done, total=total)
            if progress is not None:
                progress(done, total)

        def checkpoint(cache_id: str, work: Callable[[], dict], external: bool = False) -> dict:
            if stop.is_set():
                raise AnalysisError("cancelled")
            row = db.execute("SELECT payload FROM cache WHERE id=?", (cache_id,)).fetchone()
            if row:
                if row[0] is None:
                    raise AnalysisError(f"remote outcome unknown; reconcile checkpoint {cache_id}")
                return json.loads(row[0])
            if external:
                db.execute("INSERT INTO cache VALUES (?,NULL)", (cache_id,))
                db.commit()
            value = work()
            db.execute("INSERT OR REPLACE INTO cache VALUES (?,?)", (cache_id, json.dumps(value)))
            db.commit()
            return value

        done, total = 0, 2
        state("RUNNING", done, total)
        try:
            plan = checkpoint(key(fingerprint, fraction, "candidates-v1"),
                              lambda: shortlist(data["windows"], fraction))
            candidates = plan["candidates"]
            ranked = []
            summaries = []
            total += len(candidates) if provider else 0
            done += 1
            state("RUNNING", done, total)
            if provider is not None and clips is not None:
                for candidate in candidates:
                    start, end = candidate["start_ms"], candidate["end_ms"]
                    clip = clips / f"{start}-{end}.mp4"
                    with clip.open("rb") as handle:
                        digest = hashlib.file_digest(handle, "sha256").hexdigest()
                    review = checkpoint(key("review-v1", model, data["source"], start, end, digest),
                        lambda: provider.review(clip, start, end, "", stop).model_dump(), external=True)
                    ranked.extend(review["highlights"])
                    summaries.append({"start_ms": start, "end_ms": end, "summary": review["summary"]})
                    done += 1
                    state("RUNNING", done, total)
            else:
                ranked = candidates.copy()
            if stop.is_set():
                raise AnalysisError("cancelled")
            ranked.sort(key=lambda h: (-h["score"], h["start_ms"], h["end_ms"]))
            hours = hourly(meta["duration_ms"], data["windows"], ranked)
            for hour in hours:
                hour["summaries"] = [s for s in summaries if s["start_ms"] < hour["end_ms"]
                                     and s["end_ms"] > hour["start_ms"]]
            report = {"source": data["source"], "mode": "reviewed" if provider else "local_candidates",
                      "ranked": ranked, "hours": hours, "budget_ms": plan["budget_ms"]}
            temporary = report_path.with_suffix(".tmp")
            temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            temporary.replace(report_path)
            state("SUCCEEDED", total, total)
            return report_path
        except (KeyboardInterrupt, Exception) as exc:
            state("CANCELLED" if stop.is_set() or isinstance(exc, KeyboardInterrupt) else "FAILED", done, total)
            raise
