"""Evaluate one fully annotated VOD interval using one-to-one IoU matching."""

import json
from pathlib import Path

Interval = tuple[int, int]


def interval(row: object) -> Interval:
    if not isinstance(row, dict):
        raise ValueError("expected an interval object")
    start, end = row.get("start_ms"), row.get("end_ms")
    if type(start) is not int or type(end) is not int or not 0 <= start < end:
        raise ValueError("expected 0 <= start_ms < end_ms in integer milliseconds")
    return start, end


def overlaps(a: Interval, b: Interval) -> bool:
    intersection = min(a[1], b[1]) - max(a[0], b[0])
    union = max(a[1], b[1]) - min(a[0], b[0])
    return intersection * 10 >= union * 3


def evaluate_report(report_path: Path, labels_path: Path) -> dict[str, int | float | bool | None]:
    report, labels = (json.loads(path.read_text(encoding="utf-8-sig"))
                      for path in (report_path, labels_path))
    if not isinstance(report, dict) or not isinstance(labels, dict):
        raise ValueError("expected report and labels objects")
    if not report.get("source") or report["source"] != labels.get("source"):
        raise ValueError("report and labels must identify the same source")
    if not isinstance(report.get("ranked"), list) or not isinstance(labels.get("highlights"), list):
        raise ValueError("expected ranked and highlights arrays")
    start, end = interval(labels)
    truth = [interval(row) for row in labels["highlights"]]
    if any(a < start or b > end for a, b in truth):
        raise ValueError("label outside annotated interval")
    predicted = [(max(a, start), min(b, end)) for a, b in map(interval, report["ranked"])
                 if a < end and b > start]
    edges = [[j for j, label in enumerate(truth) if overlaps(candidate, label)]
             for candidate in predicted]
    owner: dict[int, int] = {}

    def assign(candidate: int, visited: set[int]) -> bool:
        for label in edges[candidate]:
            if label in visited:
                continue
            visited.add(label)
            if label not in owner or assign(owner[label], visited):
                owner[label] = candidate
                return True
        return False

    matched = sum(assign(i, set()) for i in range(len(predicted)))
    precision = matched / len(predicted) if predicted else None
    recall = matched / len(truth) if truth else None
    return dict(predictions=len(predicted), labels=len(truth), matched=matched,
                precision=precision, recall=recall,
                meets_thresholds=precision is not None and recall is not None
                and precision >= 0.70 and recall >= 0.85)
