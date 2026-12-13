import os
import time
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel, Field

import jobs
from clipper import CLIP_DIR, MAX_DURATION, cleanup, meta

app = FastAPI(title="ClipBot")
STATIC = Path(__file__).parent / "static"

_hits = {}
RATE_LIMIT = 20
RATE_WINDOW = 3600


def _rate_ok(ip):
    now = time.time()
    hits = [t for t in _hits.get(ip, []) if now - t < RATE_WINDOW]
    if len(hits) >= RATE_LIMIT:
        _hits[ip] = hits
        return False
    hits.append(now)
    _hits[ip] = hits
    return True


class ClipRequest(BaseModel):
    url: str = Field(min_length=6)
    start: float = Field(ge=0)
    end: float = Field(gt=0)


@app.get("/", response_class=HTMLResponse)
def index():
    return (STATIC / "index.html").read_text(encoding="utf-8")


@app.get("/healthz")
def healthz():
    return {"ok": True}


@app.get("/api/meta")
def api_meta(url: str):
    try:
        return meta(url)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(400, "ভিডিওর তথ্য পাওয়া যায়নি: %s" % str(exc)[:160])


@app.post("/api/clip")
def api_clip(body: ClipRequest, request: Request):
    ip = request.client.host if request.client else "?"
    if not _rate_ok(ip):
        raise HTTPException(429, "ঘণ্টায় %d ক্লিপের সীমা শেষ।" % RATE_LIMIT)
    if body.end <= body.start:
        raise HTTPException(400, "শেষ সময় শুরুর পরে হতে হবে।")
    if body.end - body.start > MAX_DURATION:
        raise HTTPException(400, "সর্বোচ্চ %d সেকেন্ড।" % MAX_DURATION)
    cleanup()
    return {"job_id": jobs.submit(body.url, body.start, body.end)}


@app.get("/api/job/{job_id}")
def api_job(job_id: str):
    job = jobs.get(job_id)
    if not job:
        raise HTTPException(404, "জব পাওয়া যায়নি।")
    return {
        "status": job["status"],
        "progress": job["progress"],
        "error": job["error"],
        "download": "/api/file/%s" % job_id if job["status"] == "done" else None,
        "size": (job["result"] or {}).get("size") if job["result"] else None,
    }


@app.get("/api/file/{job_id}")
def api_file(job_id: str):
    job = jobs.get(job_id)
    if not job or job["status"] != "done":
        raise HTTPException(404, "ফাইল প্রস্তুত নয়।")
    path = Path(job["result"]["file"])
    if not path.exists():
        raise HTTPException(410, "ফাইল মুছে গেছে, আবার বানাও।")
    return FileResponse(
        path, media_type="video/mp4",
        filename="clip_%s_%s.mp4" % (int(job["start"]), int(job["end"])),
    )
