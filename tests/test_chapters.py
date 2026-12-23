from app.services.chapters import outline
from app.services.chapters import activity_boundaries
from app.services.chapters import performance_cues
from app.services.export import episode_boundaries


def test_song_transitions_override_equal_splits():
    rows = [{"start_ms":start,"end_ms":start+1000,"text":text} for start,text in [
        (120000,"그 노래 좋더라"),(660000,"한 곡 불러볼게요"),(899000,"노래는 여기까지")]]
    cuts = performance_cues(rows)
    assert cuts == [660000,900000]
    assert episode_boundaries(1500000,15,cuts,[]) == cuts
    assert episode_boundaries(1800000,15,[],[891000]) == [891000]


def test_supported_song_onset_and_uncertain_tail():
    rows = [{"start_ms":20000, "end_ms":21000, "text":"한 곡 불러볼게요"},
            {"start_ms":80000, "end_ms":81000, "text":"노래는 여기까지"}]
    windows = [{"start_ms":at, "audio":{"0":{"rms_norm":float(at >= 25000),
                                            "vad_density":float(at < 25000)}}}
               for at in range(0, 100000, 5000)]
    assert activity_boundaries(rows, windows, [], 100000) == [25000, 87000]
    assert activity_boundaries(rows, [], [], 100000) == [14000, 87000]


def test_declared_matches_keep_between_game_talk():
    rows = [{"start_ms":t,"text":line} for t,line in [
        (1000,"오늘 이야기"), (9000,"밴픽 시작"), (15000,"이번 판 끝"),
        (19000,"픽창 떴다"), (33000,"후기")]]
    chapters = outline(rows,[5000,30000],40000)
    assert [c["kind"] for c in chapters] == [
        "저챗","게임 전 토크","게임 1","게임 1 끝 토크","게임 2","마무리 저챗"]
    assert all(a["end_ms"] == b["start_ms"] for a,b in zip(chapters,chapters[1:]))


def test_context_without_motion_edges():
    rows = [{"start_ms":at,"end_ms":at+900,"text":text} for at,text in [
        (0,"영화 이야기"),(20000,"다음 질문 볼게요"),(22000,"저녁 메뉴는요"),
        (40000,"밴픽 시작"),(70000,"라인전 시작"),(90000,"한타 열자"),
        (110000,"이번 판 끝"),(120000,"후기")]]
    chapters = outline(rows,[],130000)
    assert [c["start_ms"] for c in chapters] == [0,20000,40000,70000,90000,110000]
    assert [c["title"] for c in chapters[2:5]] == ["밴픽","라인전","교전"]
    assert all(a["end_ms"] == b["start_ms"] for a,b in zip(chapters,chapters[1:]))
    assert outline([],[],130000) == []
