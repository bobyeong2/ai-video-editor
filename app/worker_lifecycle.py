"""Own a local worker for the lifetime of an ASGI server process."""
import os
import signal
import subprocess
import sys
from contextlib import contextmanager
from uuid import uuid4


def windows_job(name: str):
    import win32job

    job = win32job.CreateJobObject(None, name)
    info_class = win32job.JobObjectExtendedLimitInformation
    limits = win32job.QueryInformationJobObject(job, info_class)
    limits["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    win32job.SetInformationJobObject(job, info_class, limits)
    return job


def join_server_job() -> None:
    name = os.environ.pop("STUDIO_WINDOWS_JOB", None)
    if name:
        import win32api
        import win32job

        job = win32job.OpenJobObject(win32job.JOB_OBJECT_ASSIGN_PROCESS, False, name)
        try:
            win32job.AssignProcessToJobObject(job, win32api.GetCurrentProcess())
        finally:
            job.Close()


@contextmanager
def managed_worker():
    from app.web_jobs import reconcile_interrupted

    reconcile_interrupted()
    env = os.environ.copy()
    job = None
    if os.name == "nt":
        name = "HighlightStudio-" + uuid4().hex
        job = windows_job(name)
        env["STUDIO_WINDOWS_JOB"] = name
    process = None
    try:
        process = subprocess.Popen([sys.executable, "-m", "app.web_jobs"], env=env,
                                   start_new_session=os.name != "nt")
        yield process
    finally:
        if job is not None:
            job.Close()
        elif process is not None:
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        if process is not None:
            process.wait(timeout=15)
        reconcile_interrupted()
