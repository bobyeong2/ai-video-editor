import json
from pathlib import Path

from app.evaluation import evaluate_report


def test_matching_reassigns_and_ignores_unannotated_time(tmp_path: Path) -> None:
    def row(start: int, end: int) -> dict[str, int]:
        return {"start_ms": start, "end_ms": end}

    report, labels = tmp_path / "report.json", tmp_path / "labels.json"
    report.write_text(json.dumps(dict(source="vod", ranked=[row(0, 20), row(0, 10), row(22, 30)])))
    labels.write_text(json.dumps(dict(source="vod", **row(0, 20), highlights=[row(0, 10), row(10, 20)])))
    assert evaluate_report(report, labels) == dict(predictions=2, labels=2, matched=2,
                                                  precision=1, recall=1, meets_thresholds=True)
