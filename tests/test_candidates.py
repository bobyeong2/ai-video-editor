from app.candidates import shortlist


def windows(hits: set[int], count: int = 30) -> list[dict]:
    return [{"start_ms": i*5000, "end_ms": (i+1)*5000,
             "audio": {"1": {"rms_norm": float(i in hits)}}} for i in range(count)]


def test_merge_clips_at_boundary_and_bridges_five_seconds() -> None:
    a, = shortlist(windows({0, 9}), 1)["candidates"]
    assert (a["start_ms"], a["end_ms"]) == (0, 65000)


def test_tied_peaks_earliest_first_under_budget() -> None:
    result = shortlist(windows({5, 20}), .3)
    a, = result["candidates"]
    assert a["peak_ms"] == 25000
    assert a["end_ms"] - a["start_ms"] <= result["budget_ms"]


def test_empty_and_oversize() -> None:
    assert shortlist([])["candidates"] == []
    assert shortlist(windows({5}), .1)["candidates"] == []


def test_quiet_route_and_missing_audio() -> None:
    rows = windows(set(), 2)
    rows[0]["audio"]["1"]["vad_density"] = .9
    rows[1].update(audio={}, frame_change_norm=1)
    result = shortlist(rows, 1)
    assert not result["candidates"]
    assert [s["peak_ms"] for s in result["quiet_review"]] == [0]
    assert [s["peak_ms"] for s in result["overlooked_review"]] == [5000]
    assert result["overlooked_review"][0]["reason"] == "moderate_activity"


def test_overlooked_excludes_seeds_and_quiet() -> None:
    rows = windows({5}, 10)
    rows[2]["audio"]["1"]["vad_density"] = .9
    rows[2]["audio"]["1"]["rms_norm"] = .2
    rows[7]["frame_change_norm"] = .6
    result = shortlist(rows, 1)
    overlooked_peaks = {s["peak_ms"] for s in result["overlooked_review"]}
    candidate_peaks = {s["peak_ms"] for s in result["candidates"]}
    quiet_peaks = {s["peak_ms"] for s in result["quiet_review"]}
    assert overlooked_peaks == {35000}
    assert overlooked_peaks.isdisjoint(candidate_peaks)
    assert overlooked_peaks.isdisjoint(quiet_peaks)


def test_overlooked_review_capped_at_thirty() -> None:
    rows = windows(set(), 50)
    for row in rows:
        row["frame_change_norm"] = .6
    result = shortlist(rows, 1)
    assert len(result["overlooked_review"]) == 30
