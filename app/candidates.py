"""Budgeted local shortlist from STEP 05 windows; never bridge coverage gaps."""

import json
from pathlib import Path


def track_max(window: dict, field: str) -> float | None:
    return max((track[field] for track in window["audio"].values()
                if track.get(field) is not None), default=None)


def shortlist(windows: list[dict], fraction: float = 0.2) -> dict:
    if not 0 <= fraction <= 1:
        raise ValueError("budget fraction must be between zero and one")
    windows = sorted(windows, key=lambda w: w["start_ms"])
    groups = []
    previous_end = -1
    for w in windows:
        start, end = w["start_ms"], w["end_ms"]
        if not 0 <= start < end or start < previous_end:
            raise ValueError("expected disjoint positive-length windows")
        if not groups or start != previous_end:
            groups.append([])
        groups[-1].append(w)
        previous_end = end
    budget = int(sum(w["end_ms"] - w["start_ms"] for w in windows) * fraction)
    seeds = []
    quiet = []
    overlooked = []
    for group_id, group in enumerate(groups):
        for w in group:
            level = track_max(w, "rms_norm")
            density = track_max(w, "vad_density_norm")
            visual = w.get("frame_change_norm")
            evidence = [(value, weight) for value, weight in
                        ((level, .15), (density, .10), (visual, .15)) if value is not None]
            score = (sum(v * k for v, k in evidence) / sum(k for _, k in evidence)
                     if evidence else 0)
            start, end = w["start_ms"], w["end_ms"]
            span = {"group": group_id, "start_ms": max(group[0]["start_ms"], start - 20000),
                    "end_ms": min(group[-1]["end_ms"], end + 15000), "score": score,
                    "peak_ms": start}
            is_seed = score >= .5 and any(v is not None and v > 0 for v in (level, density))
            # Speech in a relatively quiet window: retain for separate context review.
            is_quiet = level is not None and level <= .25 and (track_max(w, "vad_density") or 0) >= .5
            if is_seed:
                seeds.append(span)
            if is_quiet:
                quiet.append({**span, "reason": "quiet_speech"})
            # Below the highlight bar but not negligible either: the scoring heuristic is
            # not perfect, so surface these as a cheap way to catch what it likely missed.
            elif not is_seed and .3 <= score and any(v is not None and v > 0 for v in (level, density, visual)):
                overlooked.append({**span, "reason": "moderate_activity"})

    selected: list[dict] = []
    for seed in sorted(seeds, key=lambda s: (-s["score"], s["peak_ms"])):
        adjacent = [s for s in selected if s["group"] == seed["group"]
                    and s["start_ms"] <= seed["end_ms"] + 5000
                    and s["end_ms"] >= seed["start_ms"] - 5000]
        cluster = [seed, *adjacent]
        start = min(s["start_ms"] for s in cluster)
        end = max(s["end_ms"] for s in cluster)
        remaining = [s for s in selected if s not in adjacent]
        if end-start > 120000 or end-start + sum(s["end_ms"]-s["start_ms"] for s in remaining) > budget:
            continue
        peak = min(cluster, key=lambda s: (-s["score"], s["peak_ms"]))
        selected = [*remaining, {**peak, "start_ms": start, "end_ms": end}]
    return {"budget_ms": budget, "candidates": sorted(selected, key=lambda s: (-s["score"], s["peak_ms"])),
            "quiet_review": quiet,
            "overlooked_review": sorted(overlooked, key=lambda s: (-s["score"], s["peak_ms"]))[:30]}


def generate(signals: Path, output: Path, fraction: float) -> dict:
    data = json.loads(signals.read_text(encoding="utf-8"))
    report = {"source": data["source"], **shortlist(data["windows"], fraction)}
    payload = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8") as handle:
        handle.write(payload)
    return report
