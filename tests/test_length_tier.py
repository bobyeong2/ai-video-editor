"""Check length recommendations against score changes and source timeline boundaries."""

import pytest

from app.services.length_tier import recommend

MINUTE = 60_000


def clips(scores: list[int]) -> list[dict]:
    return [
        {"start_ms": i * MINUTE, "end_ms": (i + 1) * MINUTE, "score": score}
        for i, score in enumerate(scores)
    ]


def test_short_before_score_drop() -> None:
    ranked = clips([30] * 20 + [95] * 10)
    cuts = [30 * MINUTE, 20 * MINUTE, 1, 29 * MINUTE]
    result = recommend(ranked, cuts, 35 * MINUTE)

    assert result.tier == "short"
    assert result.target_ms == 10 * MINUTE
    assert result.highlight_count == 10
    assert result.activity_count == 2
    assert ranked[0]["score"] == 30


def test_long_with_gradual_decline() -> None:
    result = recommend(clips(list(range(95, 65, -1))), [], 40 * MINUTE)

    assert result.tier == "long"
    assert result.target_ms == 30 * MINUTE
    assert result.highlight_count == 30


def test_empty_ranking() -> None:
    result = recommend([], [100], 60 * MINUTE)

    assert result.tier == "short"
    assert result.target_ms == 8 * MINUTE
    assert result.clips == ()
    assert result.highlight_count == result.activity_count == 0
    assert "불확실" in result.reason


def test_very_short_source() -> None:
    result = recommend(clips([90]), [0, 5000], 5000)

    assert result.tier == "short"
    assert result.target_ms == 5000
    assert result.clips == ((0, 5000),)
    assert result.highlight_count == result.activity_count == 1
    assert "불확실" in result.reason


def test_overlap_does_not_extend_edit_or_repeat_cuts() -> None:
    ranked = clips([90] * 12)
    result = recommend(ranked + ranked, [1], 30 * MINUTE)

    assert result.tier == "short"
    assert result.target_ms == 12 * MINUTE
    assert result.highlight_count == len(result.clips) == 12
    assert result.activity_count == 1


def test_long_clip_is_trimmed_at_fifty_minutes() -> None:
    ranked = [{"start_ms": 0, "end_ms": 60 * MINUTE, "score": 90}]
    result = recommend(ranked, [1, 50 * MINUTE], 60 * MINUTE)

    assert result.tier == "long"
    assert result.target_ms == 50 * MINUTE
    assert result.clips == ((0, 50 * MINUTE),)
    assert result.highlight_count == result.activity_count == 1



def test_single_seventeen_minutes() -> None:
    ranked = [{"start_ms": 0, "end_ms": 17 * MINUTE, "score": 90}]
    result = recommend(ranked, [0, 15 * MINUTE], 17 * MINUTE)

    assert result.tier == "short"
    assert result.target_ms == 15 * MINUTE
    assert result.clips == ((0, 15 * MINUTE),)
    assert result.highlight_count == result.activity_count == 1


def test_merged_clips_keep_best_rank_and_trim_to_remaining_budget() -> None:
    ranked = [
        {"start_ms": start * MINUTE, "end_ms": end * MINUTE, "score": score}
        for start, end, score in [(0, 10, 99), (50, 60, 100), (45, 55, 98), (5, 45, 97)]
    ]
    result = recommend(ranked, [], 60 * MINUTE)
    assert result.clips == ((45 * MINUTE, 60 * MINUTE), (0, 35 * MINUTE))
    assert result.highlight_count == 2
    assert sum(end - start for start, end in result.clips) == result.target_ms


@pytest.mark.parametrize("start,end,score", [(-1, 1, 90), (2, 1, 90), (0, 1, -1), (0, 1, 101)])
def test_invalid_ranked_input(start: int, end: int, score: int) -> None:
    with pytest.raises(ValueError):
        recommend([{"start_ms": start, "end_ms": end, "score": score}], [], MINUTE)


@pytest.mark.parametrize("cuts,duration", [([-1], MINUTE), ([], -1)])
def test_negative_timeline(cuts: list[int], duration: int) -> None:
    with pytest.raises(ValueError):
        recommend([], cuts, duration)
