"""Recommend an edit length from ranked highlights, counting overlapping footage once."""

from dataclasses import dataclass
from math import ceil
from typing import Literal

MINUTE = 60_000
MIN_SHORT = 8 * MINUTE
MAX_SHORT = 15 * MINUTE
MIN_LONG = 20 * MINUTE
MAX_LONG = 50 * MINUTE
DECLINE_LOOKAHEAD_RATIO = 0.25
DECLINE_THRESHOLD = 5


@dataclass(frozen=True)
class LengthRecommendation:
    tier: Literal["short", "long"]
    target_ms: int
    clips: tuple[tuple[int, int], ...]
    activity_count: int
    reason: str

    @property
    def highlight_count(self) -> int:
        return len(self.clips)


def _merge_selected(selected: list[tuple[int, int, float]]) -> tuple[tuple[int, int], ...]:
    """Keep the best rank of each overlapping group, leaving adjacent cuts separate."""
    groups: list[tuple[int, int, int]] = []
    for rank, (start, end, _) in sorted(enumerate(selected), key=lambda pair: pair[1][0]):
        if groups and start < groups[-1][2]:
            best, left, right = groups.pop()
            groups.append((min(best, rank), left, max(right, end)))
        else:
            groups.append((rank, start, end))
    return tuple((start, end) for _, start, end in sorted(groups))


def recommend(ranked: list[dict], activity_cuts: list[int], duration_ms: int) -> LengthRecommendation:
    if duration_ms < 0 or any(cut < 0 for cut in activity_cuts):
        raise ValueError("Duration and activity timestamps must be nonnegative")
    duration = duration_ms
    clips: list[tuple[int, int, float]] = []
    for item in sorted(ranked, key=lambda row: row["score"], reverse=True):
        start = item["start_ms"]
        if start < 0 or item["end_ms"] < start:
            raise ValueError("Expected 0 <= start_ms <= end_ms")
        if not 0 <= item["score"] <= 100:
            raise ValueError("Score must be between 0 and 100")
        end = min(duration, item["end_ms"])
        if start < end:
            clips.append((start, end, item["score"]))

    if not clips:
        return LengthRecommendation(
            "short", min(duration, MIN_SHORT), (), 0,
            "유효한 하이라이트가 없어 판단이 불확실합니다. 원본 길이 안에서 최대 8분을 권합니다.",
        )

    averages = [0.0]
    total = 0
    for i, (_, _, score) in enumerate(clips, 1):
        total += score
        averages.append(total / i)

    covered: list[tuple[int, int]] = []
    lengths = [0]
    for index, (start, end, score) in enumerate(clips):
        budget = MAX_LONG - lengths[-1]
        if end - start > budget:
            cutoff = start + budget
            for left, right in sorted(covered):
                if left >= cutoff:
                    break
                cutoff += max(0, right - max(start, left))
            end = min(end, cutoff)
            clips[index] = (start, end, score)

        remaining = []
        for left, right in covered:
            if right < start or end < left:
                remaining.append((left, right))
            else:
                start = min(start, left)
                end = max(end, right)
        remaining.append((start, end))
        covered = remaining
        lengths.append(sum(right - left for left, right in covered))
        if lengths[-1] >= MAX_LONG:
            break

    limit = min(lengths[-1], MAX_LONG)
    drop = 0.0
    for i, length in enumerate(lengths[1:], 1):
        if length < MIN_SHORT or length >= MAX_LONG:
            continue
        later = min(len(clips), i + ceil(i * DECLINE_LOOKAHEAD_RATIO))
        decline = averages[i] - averages[later]
        if decline >= DECLINE_THRESHOLD and decline > drop:
            limit = length
            drop = decline

    tier: Literal["short", "long"] = "long" if limit >= MIN_LONG else "short"
    ceiling = MAX_LONG if tier == "long" else MAX_SHORT
    count = max(i for i, length in enumerate(lengths) if length <= min(limit, ceiling))
    target = min(duration, max(MIN_SHORT, min(limit, ceiling)))
    if lengths[count] < target and count + 1 < len(lengths):
        start, end, score = clips[count]
        cutoff = start + target - lengths[count]
        cursor = start
        for left, right, _ in sorted(clips[:count]):
            if left >= cutoff:
                break
            cutoff += max(0, right - max(cursor, left))
            cursor = max(cursor, right)
        clips[count] = (start, min(end, cutoff), score)
        count += 1
    if duration < MIN_SHORT:
        reason = "원본이 8분보다 짧아 형식 판단이 불확실합니다. 원본 전체 길이를 권합니다."
    elif lengths[count] < MIN_SHORT:
        reason = "8분을 채울 하이라이트가 부족해 판단이 불확실합니다. 전후 맥락을 포함해 8분을 권합니다."
    elif drop:
        reason = f"상위 {limit / MINUTE:.1f}분 이후 누적 평균이 {drop:.1f}점 떨어져 그 전까지의 장면을 권합니다."
    elif tier == "long":
        reason = "20분 이상 하이라이트를 늘려도 누적 평균이 급락하지 않아 롱폼을 권합니다."
    else:
        reason = "하이라이트가 20분에 못 미쳐 상위 장면 위주의 숏폼을 권합니다."

    selected = _merge_selected(clips[:count])
    activities = sum(
        any(start <= cut < end for start, end in selected)
        for cut in activity_cuts
    )
    return LengthRecommendation(tier, target, selected, activities, reason)
