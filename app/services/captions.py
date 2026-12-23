"""Build highlight captions: clip-relative ASS for burn-in, timeline-relative SRT for editors."""

from app.services.glossary import apply_corrections

MS_PER_CENTISECOND = 10
CENTISECONDS_PER_SECOND = 100
SECONDS_PER_MINUTE = 60
MINUTES_PER_HOUR = 60
MS_PER_HOUR = 3_600_000
MS_PER_MINUTE = 60_000
MS_PER_SECOND = 1_000

# ASS colours use &HAABBGGRR.
TRACK_COLOURS = ("&H00FFFFFF", "&H0066E6FF", "&H00FFDC80", "&H00B890FF")
ASS_STYLE = (
    "Style: Highlight{track},Malgun Gothic,86,{colour},&H00FFFFFF,&H00000000,"
    "&H80000000,-1,0,0,0,100,100,0,0,1,5,2,2,90,90,210,1"
)

ASS_HEADER = """[Script Info]
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
{styles}

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def _timestamp(ms: int) -> str:
    seconds, cs = divmod(ms // MS_PER_CENTISECOND, CENTISECONDS_PER_SECOND)
    minutes, seconds = divmod(seconds, SECONDS_PER_MINUTE)
    hours, minutes = divmod(minutes, MINUTES_PER_HOUR)
    return f"{hours}:{minutes:02}:{seconds:02}.{cs:02}"


def _escape_text(text: str) -> str:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    return normalized.replace("{", r"\{").replace("}", r"\}").replace("\n", r"\N")


def build_ass(
    utterances: list[dict],
    clip_start_ms: int,
    clip_end_ms: int,
    corrections: list[dict] | None = None,
) -> str:
    """Build ASS events with optional terminology corrections."""
    tracks = sorted({row.get("track", 0) for row in utterances})
    styles = "\n".join(
        ASS_STYLE.format(track=track, colour=TRACK_COLOURS[track % len(TRACK_COLOURS)])
        for track in tracks
    )
    lines = [ASS_HEADER.format(styles=styles)]
    for utterance in utterances:
        start_ms = utterance["start_ms"]
        end_ms = utterance["end_ms"]
        if end_ms < start_ms:
            raise ValueError("end_ms must be greater than or equal to start_ms")
        if not clip_start_ms <= start_ms < clip_end_ms:
            continue

        start = _timestamp(start_ms - clip_start_ms)
        end = _timestamp(min(end_ms, clip_end_ms) - clip_start_ms)
        text = utterance["text"]
        if corrections:
            text = apply_corrections(text, corrections)
        text = _escape_text(text)
        track = utterance.get("track", 0)
        lines.append(f"Dialogue: 0,{start},{end},Highlight{track},,0,0,0,,{text}\n")

    return "".join(lines)


def _srt_timestamp(ms: int) -> str:
    hours, remainder = divmod(ms, MS_PER_HOUR)
    minutes, remainder = divmod(remainder, MS_PER_MINUTE)
    seconds, millis = divmod(remainder, MS_PER_SECOND)
    return f"{hours:02}:{minutes:02}:{seconds:02},{millis:03}"


def build_srt(
    utterances: list[dict],
    edits: list[dict],
    corrections: list[dict] | None = None,
) -> str:
    """Build one SRT re-timed to the final compilation's timeline, for import into editors."""
    tracks = sorted({row.get("track", 0) for row in utterances})
    entries = []
    for edit in edits:
        clip_start_ms, clip_end_ms = edit["start_ms"], edit["end_ms"]
        offset = edit["timeline_start_ms"] - clip_start_ms
        for utterance in utterances:
            start_ms = utterance["start_ms"]
            end_ms = utterance["end_ms"]
            if end_ms < start_ms:
                raise ValueError("end_ms must be greater than or equal to start_ms")
            if not clip_start_ms <= start_ms < clip_end_ms:
                continue
            entries.append((start_ms + offset, min(end_ms, clip_end_ms) + offset, utterance))
    entries.sort(key=lambda entry: entry[0])

    lines = []
    for index, (start_ms, end_ms, utterance) in enumerate(entries, 1):
        text = utterance["text"]
        if corrections:
            text = apply_corrections(text, corrections)
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        if len(tracks) > 1:
            text = f"[트랙 {utterance.get('track', 0)}] {text}"
        lines.append(f"{index}\n{_srt_timestamp(start_ms)} --> {_srt_timestamp(end_ms)}\n{text}\n")
    return "\n".join(lines)
