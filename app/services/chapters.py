"""Local transcript-based chapter proposals on the original VOD clock."""
import re
from bisect import bisect_left
from collections import Counter


def performance_cues(rows: list[dict]) -> list[int]:
    """Explicit spoken performance transitions; ordinary mentions are not boundaries."""
    singing = False
    cuts = []
    for row in sorted(rows, key=lambda r:r["start_ms"]):
        text = re.sub(r"\s+", "", row["text"])
        if not singing and re.search(r"(노래|한곡|이곡)(를|을)?(한곡)?(불러볼|부를게|부르겠|시작할)", text):
            cuts.append(row["start_ms"])
            singing = True
        elif singing and re.search(r"(노래|곡)(는|가|이)?(여기까지|끝났|끝입니다)|다시(저챗|게임|잡담)(으로|할)",text):
            cuts.append(row["end_ms"])
            singing = False
    return cuts


def activity_boundaries(rows: list[dict], windows: list[dict], edges: list[int],
                        duration: int) -> list[int]:
    """Resolve narrative cues against the original five-second signal clock."""
    rows = sorted(rows, key=lambda row: row["start_ms"])
    chapters = outline(rows, edges, duration)
    cuts = set(edges)
    clock = [window["start_ms"] for window in windows]

    def resolve(at: int, entering: bool, song: bool) -> int:
        # Prefer a nearby change supported by a second modality; otherwise
        # include the lead-in or tail instead of clipping the activity itself.
        for i in sorted(range(max(1, bisect_left(clock, at - 10000)),
                              bisect_left(clock, at + 10001)), key=lambda n: abs(clock[n] - at)):
            current, previous = windows[i], windows[i - 1]
            if song:
                for track, features in current.get("audio", {}).items():
                    old = previous.get("audio", {}).get(track, {})
                    if all(abs((features.get(key) or 0) - (old.get(key) or 0)) >= 0.35
                           and features.get(key) is not None and old.get(key) is not None
                           for key in ("rms_norm", "vad_density")):
                        return clock[i]
            elif (current.get("frame_change_norm") or 0) >= 0.8:
                return clock[i]
        return at + (-6000 if entering else 6000)

    for index, at in enumerate(performance_cues(rows)):
        cuts.add(resolve(at, index % 2 == 0, True))
    for previous, chapter in zip(chapters, chapters[1:]):
        at = chapter["start_ms"]
        if at in edges:
            continue
        if chapter.get("cue"):
            cuts.add(at)
            continue
        if previous["kind"] == chapter["kind"]:
            nearby = [row for row in rows if abs(row["start_ms"] - at) <= 15000]
            # Prefer an actual pause between utterances over the minute bucket.
            pauses = [right["start_ms"] for left, right in zip(nearby, nearby[1:])
                      if right["start_ms"] - left["end_ms"] >= 500]
            cuts.add(min(pauses, key=lambda t: abs(t-at)) if pauses else
                     next((row["end_ms"] for row in nearby if row["end_ms"] >= at), at))
        else:
            entering = bool(re.fullmatch(r"게임 \d+", chapter["kind"]))
            cuts.add(resolve(at, entering, False))
    return sorted(at for at in cuts if 0 < at < duration)


def topics(rows: list[dict], start: int, end: int, label: str) -> list[dict]:
    if start >= end:
        return []
    chapters = []
    minute: dict[int, list[str]] = {}
    for row in rows:
        if start <= row["start_ms"] < end:
            minute.setdefault((row["start_ms"] - start) // 60000, []).append(row["text"])
    tokens = {i: Counter(re.findall(r"[가-힣a-zA-Z]{2,}", " ".join(lines))) for i, lines in minute.items()}
    boundaries = [start]
    for i in sorted(tokens):
        at = start + i * 60000
        if at - boundaries[-1] < 120000 or end - at < 120000:
            continue
        before = tokens.get(i-2, Counter()) + tokens.get(i-1, Counter())
        after = tokens[i] + tokens.get(i+1, Counter())
        if min(len(before), len(after)) < 8:
            continue
        similarity = sum((before & after).values()) / min(before.total(), after.total())
        # Require vocabulary to persist on each side; sparse unrelated chatter
        # alone would otherwise create a new chapter every two minutes.
        sustained = (tokens.get(i-2, Counter()).keys() & tokens.get(i-1, Counter()).keys()
                     and tokens[i].keys() & tokens.get(i+1, Counter()).keys())
        if sustained and similarity < 0.12:
            boundaries.append(at)
    cues = {}
    section = [r for r in rows if start <= r["start_ms"] < end]
    for idx,row in enumerate(section):
        at = row["start_ms"]
        if at <= start or not re.search(r"다른\s*(얘기|이야기|주제)|다음\s*(사연|질문|주제)|얘기[는 ]*그만",row["text"]):
            continue
        if idx + 1 < len(section) and at - max((b for b in [*boundaries,*cues] if b <= at),default=start) >= 15000:
            cues[at] = row["text"].strip()
    boundaries = sorted(set(boundaries) | cues.keys())
    for left, right in zip(boundaries, [*boundaries[1:], end]):
        lines = [r["text"].strip() for r in rows if left <= r["start_ms"] < right]
        words = Counter(re.findall(r"[가-힣A-Za-z]{2,}", " ".join(lines)))
        keywords = [word for word,count in words.most_common() if count >= 2
                    and word not in {"진짜","근데","그냥","이거","저는","지금","그래서","너무"}][:3]
        caption = " · ".join(keywords) or max(lines[:20], key=len, default="")
        chapters.append({"start_ms":left, "end_ms":right, "kind":label,
                         "title":caption[:75] or "대사 근거 없음", "cue":left in cues,
                         "evidence":cues.get(left,"전사 기반 추정")})
    return chapters


def outline(rows: list[dict], cuts: list[int], duration: int) -> list[dict]:
    rows = sorted(rows,key=lambda r:r["start_ms"])
    known = len(cuts) == 2
    if not known and not rows:
        return []
    first, last = cuts if known else (0,duration)
    result = topics(rows, 0, first, "저챗")
    cursor, match = first, 0
    playing = False
    for row in rows:
        at = row["start_ms"]
        if not first <= at < last:
            continue
        speech = row["text"].replace(" ", "")
        if not playing and re.search(r"밴픽(시작|들어)|픽창(떴|열)|경기시작|게임시작합니다", speech):
            label = "게임 전 토크" if not match else f"게임 {match} 끝 토크"
            result.extend(topics(rows,cursor,at,label))
            cursor, match, playing = at, match+1, True
        elif playing and re.search(r"게임끝났|이번판끝|이번경기종료|게임종료", speech):
            result.append({"start_ms":cursor,"end_ms":at,"kind":f"게임 {match}","title":"전사 기준 시작·종료 추정"})
            cursor, playing = at, False
    label = f"게임 {match}" if playing else (f"게임 {match} 끝 토크" if match else "게임플레이 · 경기 경계 미확인")
    if playing:
        result.append({"start_ms":cursor,"end_ms":last,"kind":label,"title":"자동 추정 · 화면 확인 필요"})
    else:
        result.extend(topics(rows,cursor,last,label if known or match else "대화 · 방송 유형 미확인"))
    chapters = []
    for chapter in result:
        if not re.fullmatch(r"게임 \d+",chapter["kind"]):
            chapters.append(chapter)
            continue
        left, right = chapter["start_ms"], chapter["end_ms"]
        phase = chapter
        for row in rows:
            at = row["start_ms"]
            if not left <= at < right:
                continue
            speech = re.sub(r"\s+","",row["text"])
            title = next((name for name,pattern in GAME_PHASES if pattern.search(speech)),None)
            if not title or title == phase["title"]:
                continue
            if at > phase["start_ms"]:
                chapters.append({**phase,"end_ms":at})
            phase = {**chapter,"start_ms":at,"title":title,"cue":True,"evidence":row["text"]}
        chapters.append(phase)
    return chapters + topics(rows, last, duration, "마무리 저챗")


GAME_PHASES = (
    ("밴픽", re.compile(r"밴픽(시작|들어)|픽창(떴|열)")),
    ("라인전", re.compile(r"라인전(시작|들어)|라인으로(가자|갑시다)")),
    ("교전", re.compile(r"한타(시작|열자|하자)|싸움(걸자|열자)")),
    ("오브젝트", re.compile(r"(바론|드래곤|용)(치자|먹자|가자)")),
)
