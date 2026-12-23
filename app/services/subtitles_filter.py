"""Quote subtitle paths for FFmpeg filtergraphs passed as argv."""

from pathlib import Path


def filter_fragment(path: Path) -> str:
    # Escape the option value first, then quote it for the filtergraph parser.
    filename = str(path).replace("\\", "/")
    option = filename.replace(":", r"\:").replace("'", r"\'")
    quoted = option.replace("'", r"'\''")
    return f"subtitles='{quoted}'"
