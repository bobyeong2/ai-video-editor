import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from filelock import FileLock

from app import web_media
from app.web_jobs import reconcile_interrupted
from app.web_media import publish, read


def test_recovery_leaves_live_worker_and_checkpoint_alone(tmp_path, monkeypatch):
    monkeypatch.setattr(web_media, "ROOT", tmp_path)
    path = tmp_path / "media/jobs/job"
    path.mkdir(parents=True)
    state = path / "state.json"
    publish(state, {"status":"running", "done":3})
    with FileLock(str(path / "worker.lock")):
        reconcile_interrupted()
        assert read(state)["status"] == "running"
    reconcile_interrupted()
    assert read(state) == {"status":"cancelled", "done":3, "reason":"worker_stopped"}


@pytest.mark.skipif(os.name != "nt", reason="Windows kernel job lifetime")
@pytest.mark.parametrize("force", [False, True])
def test_server_exit_stops_owned_worker(tmp_path, force):
    import win32api
    import win32event

    # Run the actual application lifespan against an isolated, empty job spool.
    program = """
import asyncio, os
from pathlib import Path
from app.web import app
async def main():
    import app.worker_lifecycle as lifecycle
    original = lifecycle.subprocess.Popen
    def capture(*args, **kwargs):
        process = original(*args, **kwargs)
        Path('worker').write_text(str(process.pid))
        return process
    lifecycle.subprocess.Popen = capture
    async with app.router.lifespan_context(app):
        Path('owner').write_text(str(os.getpid()))
        while not Path('stop').exists():
            await asyncio.sleep(.05)
asyncio.run(main())
"""
    env = {**os.environ, "STUDIO_EXTERNAL_WORKER":"0", "PYTHONPATH":str(Path.cwd())}
    task = tmp_path / "storage/web-media/sample/jobs/sample"
    task.mkdir(parents=True)
    publish(task / "state.json", {"status":"queued"})
    publish(task / "task.json", {"kind":"export"})
    (task / "cancel").touch()
    with subprocess.Popen([sys.executable, "-c", program], cwd=tmp_path, env=env) as server:
        try:
            deadline = time.monotonic() + 15
            while read(task / "state.json")["status"] != "cancelled":
                assert server.poll() is None and time.monotonic() < deadline
                time.sleep(.05)
            handle = win32api.OpenProcess(0x100000, False, int((tmp_path / "worker").read_text()))
            try:
                assert win32event.WaitForSingleObject(handle, 500) == win32event.WAIT_TIMEOUT
                if force:
                    os.kill(int((tmp_path / "owner").read_text()), 15)
                else:
                    (tmp_path / "stop").touch()
                server.wait(timeout=15)
                assert win32event.WaitForSingleObject(handle, 5000) == win32event.WAIT_OBJECT_0
            finally:
                handle.Close()
        finally:
            (tmp_path / "stop").touch()
