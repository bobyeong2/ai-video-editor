import shutil
import subprocess
from dataclasses import dataclass


@dataclass(frozen=True)
class CheckResult:
    name: str
    available: bool
    detail: str


def inspect_tool(name: str, arguments: tuple[str, ...]) -> CheckResult:
    executable = shutil.which(name)
    if executable is None:
        return CheckResult(name, False, "not found on PATH")

    try:
        result = subprocess.run(
            [executable, *arguments],
            check=False,
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return CheckResult(name, False, f"could not run: {error}")

    output = result.stdout.strip() or result.stderr.strip()
    detail = output.splitlines()[0] if output else f"exited with code {result.returncode}"
    if result.returncode != 0:
        return CheckResult(name, False, f"{detail} (exit code {result.returncode})")
    return CheckResult(name, True, detail)


def run_diagnostics() -> list[CheckResult]:
    return [
        inspect_tool("ffmpeg", ("-version",)),
        inspect_tool("ffprobe", ("-version",)),
        inspect_tool(
            "nvidia-smi",
            ("--query-gpu=name,memory.total", "--format=csv,noheader"),
        ),
    ]
