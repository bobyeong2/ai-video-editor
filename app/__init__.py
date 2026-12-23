"""AI Game Highlight Studio application package."""

import os
import shutil
from pathlib import Path


def _include_winget_media_tools() -> None:
    """Expose the installed Windows media tools to this process and its children."""
    local = os.environ.get("LOCALAPPDATA")
    if os.name != "nt" or not local or (shutil.which("ffmpeg") and shutil.which("ffprobe")):
        return
    packages = Path(local) / "Microsoft/WinGet/Packages"
    candidates = packages.glob("Gyan.FFmpeg_*/ffmpeg-*/bin/ffmpeg.exe")
    for executable in sorted(candidates, reverse=True):
        if executable.is_file() and executable.with_name("ffprobe.exe").is_file():
            os.environ["PATH"] = os.pathsep.join(filter(None, (
                os.environ.get("PATH"), str(executable.parent))))
            return


_include_winget_media_tools()

