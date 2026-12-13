"""Tiny in-memory job queue."""

import threading
import uuid
from concurrent.futures import ThreadPoolExecutor

from clipper import ClipError, create_clip

_executor = ThreadPoolExecutor(max_workers=2)
_lock = threading.Lock()
_jobs = {}
MAX_JOBS = 200


def _trim():
    if len(_jobs) <= MAX_JOBS:
        return
    done = [k for k, v in _jobs.items() if v["status"] in ("done", "error")]
    for key in done[: len(_jobs) - MAX_JOBS]:
        _jobs.pop(key, None)


def _work(job_id, url, start, end):
    def progress(pct):
        with _lock:
            job = _jobs.get(job_id)
            if job:
                job["progress"] = int(pct)

    try:
        result = create_clip(url, start, end, progress)
        with _lock:
            job = _jobs.get(job_id)
            if job:
                job.update(status="done", progress=100, result=result)
    except ClipError as exc:
        with _lock:
            job = _jobs.get(job_id)
            if job:
                job.update(status="error", error=str(exc))
    except Exception as exc:  # noqa: BLE001
        with _lock:
            job = _jobs.get(job_id)
            if job:
                job.update(status="error", error="অপ্রত্যাশিত সমস্যা: %s" % str(exc)[:160])


def submit(url, start, end):
    job_id = uuid.uuid4().hex[:12]
    with _lock:
        _trim()
        _jobs[job_id] = {
            "id": job_id, "url": url, "start": start, "end": end,
            "status": "queued", "progress": 0, "error": None, "result": None,
        }
    _executor.submit(_work, job_id, url, start, end)
    return job_id


def get(job_id):
    with _lock:
        job = _jobs.get(job_id)
        return dict(job) if job else None
