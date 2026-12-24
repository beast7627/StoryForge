import subprocess
import tempfile
import time
from pathlib import Path

from app.database.models import JobStatus


def versioned_name(name: str, job_id: str) -> str:
    path = Path(name)
    return f"{path.stem[:80]}-{job_id}{path.suffix}"


def run_media_process(args, db, job, timeout, *, cwd=None):
    """Run FFmpeg without blocking on an unread output pipe."""
    deadline = time.monotonic() + timeout
    with tempfile.TemporaryFile() as stderr:
        with subprocess.Popen(
            [args[0], "-nostdin", "-loglevel", "error", *args[1:]],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=stderr, cwd=cwd,
        ) as process:
            try:
                while True:
                    db.refresh(job, ["cancel_requested"])
                    if job.cancel_requested:
                        job.status = JobStatus.CANCELLED
                        job.message = "Cancelled by user"
                        db.commit()
                        return False
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError("FFmpeg timed out")
                    try:
                        process.wait(timeout=min(0.5, remaining))
                    except subprocess.TimeoutExpired:
                        continue
                    if process.returncode:
                        stderr.seek(max(0, stderr.tell() - 2000))
                        raise RuntimeError(stderr.read().decode(errors="replace") or "FFmpeg failed")
                    return True
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait()
