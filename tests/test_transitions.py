"""Check activity boundaries and clip-local fade timing."""

import pytest

from app.services.transitions import fade_filters


def clip(start_ms: int, end_ms: int) -> dict[str, int]:
    return {"start_ms": start_ms, "end_ms": end_ms}


def test_cuts_inside_clips_keep_hard_cut() -> None:
    edits = [clip(0, 1000), clip(2000, 3000)]
    assert fade_filters(edits, [500, 2500]) == ["", ""]


@pytest.mark.parametrize("cut", [5500, 6000, 7000])
def test_transition_includes_both_endpoints(cut: int) -> None:
    edits = [clip(1000, 5500), clip(7000, 9000)]
    assert fade_filters(edits, [9500, cut, 100]) == [
        "fade=t=out:st=4.2:d=0.3",
        "fade=t=in:st=0:d=0.3",
    ]


def test_only_selected_boundaries_fade() -> None:
    edits = [clip(0, 1000), clip(2000, 3000), clip(4000, 5000), clip(6000, 7000)]
    assert fade_filters(edits, [3500, 1500], fade_ms=200) == [
        "fade=t=out:st=0.8:d=0.2",
        "fade=t=in:st=0:d=0.2,fade=t=out:st=0.8:d=0.2",
        "fade=t=in:st=0:d=0.2",
        "",
    ]


def test_reverse_source_order_preserves_edit_order() -> None:
    edits = [clip(5000, 7000), clip(0, 1000)]
    assert fade_filters(edits, [3000]) == [
        "fade=t=out:st=1.7:d=0.3",
        "fade=t=in:st=0:d=0.3",
    ]


def test_short_clips_each_use_half_their_length() -> None:
    edits = [clip(0, 201), clip(500, 600)]
    assert fade_filters(edits, [400]) == [
        "fade=t=out:st=0.1005:d=0.1005",
        "fade=t=in:st=0:d=0.05",
    ]


def test_two_fades_do_not_overlap_on_short_clip() -> None:
    edits = [clip(0, 400), clip(400, 800), clip(800, 1200)]
    assert fade_filters(edits, [400, 800]) == [
        "fade=t=out:st=0.1:d=0.3",
        "fade=t=in:st=0:d=0.2,fade=t=out:st=0.2:d=0.2",
        "fade=t=in:st=0:d=0.3",
    ]


def test_no_boundary() -> None:
    assert fade_filters([], [500]) == []
    assert fade_filters([clip(0, 1000)], [500]) == [""]
