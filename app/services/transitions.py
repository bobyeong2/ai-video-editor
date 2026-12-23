"""Build clip-local video fades for activity changes."""

from bisect import bisect_left
from itertools import pairwise

DEFAULT_FADE_MS = 300
MS_PER_SECOND = 1_000


def fade_filters(
    edits: list[dict],
    activity_cuts: list[int],
    fade_ms: int = DEFAULT_FADE_MS,
) -> list[str]:
    """Fade both sides when a cut falls between source endpoints, inclusive."""
    if len(edits) <= 1 or not activity_cuts or fade_ms <= 0:
        return [""] * len(edits)

    cuts = sorted(activity_cuts)
    transitions = [False]
    for current, following in pairwise(edits):
        lower, upper = sorted((current["end_ms"], following["start_ms"]))
        index = bisect_left(cuts, lower)
        transitions.append(index < len(cuts) and cuts[index] <= upper)
    transitions.append(False)

    filters = []
    for index, edit in enumerate(edits):
        length_ms = edit["end_ms"] - edit["start_ms"]
        if transitions[index] and transitions[index + 1]:
            duration_ms = min(fade_ms, length_ms / 2)
        else:
            duration_ms = length_ms / 2 if fade_ms > length_ms else fade_ms
        duration = duration_ms / MS_PER_SECOND
        parts = []
        if transitions[index]:
            parts.append(f"fade=t=in:st=0:d={duration}")
        if transitions[index + 1]:
            start = (length_ms - duration_ms) / MS_PER_SECOND
            parts.append(f"fade=t=out:st={start}:d={duration}")
        filters.append(",".join(parts))
    return filters
