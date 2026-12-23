import argparse
from collections.abc import Sequence
from pathlib import Path

import structlog

from app.config import load_settings
from app.media.segments import SegmentError, prepare_segments
from app.environment import CheckResult, run_diagnostics
from app.logging_config import configure_logging
from app.services.ingest import IngestError, ingest_media
from app.vod.downloader import VodDownloadError, download_vod
from app.vod.resolver import VodResolveError, resolve_vod


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ai-game-highlight-studio",
        description="Local-first Chzzk VOD game highlight analysis studio.",
    )
    parser.add_argument("--version", action="version", version="%(prog)s 0.1.0")
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("doctor", help="check required media tools and NVIDIA GPU")
    ingest_parser = subparsers.add_parser("ingest", help="probe and register a media file")
    ingest_parser.add_argument("media", type=Path, help="path to an MKV or MP4 recording")
    ingest_parser.add_argument(
        "--db",
        type=Path,
        default=Path("storage/studio.sqlite3"),
        help="SQLite database path (default: storage/studio.sqlite3)",
    )
    vod_parser = subparsers.add_parser("vod", help="download and ingest a public Chzzk VOD")
    vod_parser.add_argument("url", help="public Chzzk VOD URL")
    vod_parser.add_argument("--db", type=Path, default=Path("storage/studio.sqlite3"))
    vod_parser.add_argument("--cache-dir", type=Path, default=Path("storage/vod-cache"))
    segment = subparsers.add_parser("segment", help="extract local VOD analysis inputs")
    segment.add_argument("media", type=Path)
    segment.add_argument("--output", type=Path, required=True, help="new output directory")
    segment.add_argument("--index", type=int, help="extract only this zero-based segment")
    segment.add_argument("--audio", type=int, action="append", help="absolute audio stream index (repeatable)")
    stt = subparsers.add_parser("stt", help="transcribe segment WAVs locally in Korean")
    stt.add_argument("manifest", type=Path)
    stt.add_argument("--db", type=Path, default=Path("storage/studio.sqlite3"))
    stt.add_argument("--model", default="small")
    stt.add_argument("--device", choices=("auto", "cpu", "cuda"), default="auto")
    signals = subparsers.add_parser("signals", help="measure sound and frame changes per five seconds")
    signals.add_argument("manifest", type=Path)
    signals.add_argument("--output", type=Path, required=True)
    candidates = subparsers.add_parser("candidates", help="rank local highlight candidates")
    candidates.add_argument("signals", type=Path)
    candidates.add_argument("--output", type=Path, required=True)
    candidates.add_argument("--budget-fraction", type=float, default=0.2)
    review = subparsers.add_parser("review-clip", help="send one pre-trimmed MP4 candidate to Gemini")
    review.add_argument("clip", type=Path)
    review.add_argument("--start-ms", type=int, required=True)
    review.add_argument("--end-ms", type=int, required=True)
    review.add_argument("--model", required=True)
    review.add_argument("--budget-won", type=int, required=True)
    review.add_argument("--estimate-won", type=int, required=True)
    review.add_argument("--transcript", type=Path)
    review.add_argument("--allow-upload", action="store_true")
    analysis = subparsers.add_parser("analyze", help="resume local candidate ranking and hourly reporting")
    analysis.add_argument("signals", type=Path)
    analysis.add_argument("manifest", type=Path)
    analysis.add_argument("--work-dir", type=Path, required=True)
    analysis.add_argument("--budget-fraction", type=float, default=.2)
    render = subparsers.add_parser("export", help="render ranked intervals into clips and a final MP4")
    render.add_argument("report", type=Path)
    render.add_argument("--output", type=Path, required=True)
    render.add_argument("--rank", type=int, action="append", help="one-based rank (default: all)")
    render.add_argument("--audio", type=int, action="append", help="absolute stream index; repeat to mix")
    gui = subparsers.add_parser("gui", help="open the desktop highlight editor")
    gui.add_argument("--report", type=Path)
    evaluate = subparsers.add_parser("evaluate", help="Compare ranked highlights to human labels")
    evaluate.add_argument("report", type=Path)
    evaluate.add_argument("labels", type=Path)
    return parser


def _format_result(result: CheckResult) -> str:
    status = "OK" if result.available else "ERROR"
    return f"{status} {result.name}: {result.detail}"


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    settings = load_settings()
    configure_logging(settings.log_level)
    logger = structlog.get_logger(__name__)
    if args.command == "evaluate":
        import json
        from app.evaluation import evaluate_report

        try:
            result = evaluate_report(args.report, args.labels)
        except (OSError, ValueError) as error:
            logger.error("evaluation_failed", reason=str(error))
            return 1
        print(json.dumps(result, ensure_ascii=False))
        return 0

    if args.command == "gui":
        from app.ui import launch
        return launch(args.report)

    if args.command == "export":
        from app.services.export import export
        try:
            result = export(args.report, args.output, args.rank, args.audio)
        except (ValueError, KeyError, OSError) as error:
            logger.error("export_failed", reason=str(error))
            return 1
        logger.info("export_complete", path=str(result))
        return 0

    if args.command == "analyze":
        from app.services.analysis import analyze
        try:
            path = analyze(args.signals, args.manifest, args.work_dir, args.budget_fraction)
        except KeyboardInterrupt:
            return 130
        except (ValueError, KeyError, OSError, RuntimeError) as error:
            logger.error("analysis_failed", reason=str(error))
            return 1
        print(path)
        return 0

    if args.command == "review-clip":
        from threading import Event
        from google import genai
        from google.genai import errors, types
        import httpx
        from app.llm.provider import GeminiProvider

        if not args.allow_upload or not settings.llm_api_key:
            logger.error("review_requires_upload_consent_and_key")
            return 1
        try:
            import av
            with av.open(str(args.clip)) as media:
                if not media.streams.video or media.duration is None or abs(
                    media.duration / 1000 - (args.end_ms - args.start_ms)
                ) > 250:
                    raise ValueError("clip duration must match candidate bounds")
            context = args.transcript.read_text(encoding="utf-8") if args.transcript else ""
            with genai.Client(api_key=settings.llm_api_key.get_secret_value(),
                              http_options=types.HttpOptions(timeout=30000,
                                  retry_options=types.HttpRetryOptions(attempts=1))) as client:
                provider = GeminiProvider(client, args.model, args.budget_won, args.estimate_won)
                result = provider.review(args.clip, args.start_ms, args.end_ms, context, Event())
            print(result.model_dump_json(indent=2))
            return 0
        except (ValueError, OSError, RuntimeError, errors.APIError, httpx.HTTPError) as error:
            logger.error("review_failed", error_type=type(error).__name__)
            return 1

    if args.command == "candidates":
        from app.candidates import generate
        try:
            report = generate(args.signals, args.output, args.budget_fraction)
        except (ValueError, KeyError, OSError) as error:
            logger.error("candidates_failed", reason=str(error))
            return 1
        logger.info("candidates_ready", count=len(report["candidates"]), budget_ms=report["budget_ms"])
        return 0

    if args.command == "signals":
        from app.signals import extract
        try:
            count = extract(args.manifest, args.output)
        except (ValueError, OSError, RuntimeError, KeyError) as error:
            logger.error("signals_failed", reason=str(error))
            return 1
        logger.info("signals_ready", windows=count, output=str(args.output))
        return 0

    if args.command == "stt":
        import sqlite3
        from app.stt import Whisper, transcribe

        try:
            count = transcribe(args.manifest, args.db, Whisper(args.model, args.device))
        except (RuntimeError, ValueError, OSError, KeyError, sqlite3.Error) as error:
            logger.error("stt_failed", reason=str(error))
            return 1
        logger.info("stt_complete", utterances=count, database=str(args.db))
        return 0

    if args.command == "segment":
        try:
            manifest = prepare_segments(args.media, args.output, args.index, args.audio)
        except (SegmentError, OSError) as error:
            logger.error("segment_failed", reason=str(error))
            return 1
        logger.info("segments_ready", manifest=str(manifest))
        return 0

    if args.command == "doctor":
        results = run_diagnostics()
        for result in results:
            print(_format_result(result))
        healthy = all(result.available for result in results)
        logger.info("environment_diagnostic_complete", healthy=healthy)
        return 0 if healthy else 1

    if args.command == "ingest":
        try:
            result = ingest_media(args.media, args.db)
        except IngestError as error:
            logger.error("media_ingest_failed", error=str(error))
            print(f"ERROR ingest: {error}")
            return 1
        state = "DUPLICATE" if result.duplicate else "OK"
        print(f"{state} recording {result.recording.id}: {result.recording.path}")
        print(f"duration_ms={result.recording.duration_ms} fingerprint={result.recording.fingerprint}")
        for track in result.tracks:
            print(
                f"track stream={track.stream_index} type={track.codec_type} "
                f"role={track.role} codec={track.codec or 'unknown'}"
            )
        return 0

    if args.command == "vod":
        try:
            vod = resolve_vod(args.url)
            media_path = download_vod(vod, args.cache_dir)
            result = ingest_media(media_path, args.db)
        except (VodResolveError, VodDownloadError, IngestError) as error:
            logger.error("chzzk_vod_ingest_failed", error=str(error))
            print(f"ERROR vod: {error}")
            return 1
        state = "DUPLICATE" if result.duplicate else "OK"
        print(f"{state} VOD {vod.video_number}: {vod.title or '(untitled)'}")
        print(f"source={vod.source_url} media={result.recording.path}")
        for track in result.tracks:
            print(f"track stream={track.stream_index} type={track.codec_type} role={track.role}")
        return 0

    parser.error(f"unsupported command: {args.command}")
    return 2
