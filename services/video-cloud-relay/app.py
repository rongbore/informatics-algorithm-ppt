import hashlib
import hmac
import io
import json
import os
import re
import secrets
import sqlite3
import time
import uuid
import zipfile
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

DATA = Path(os.environ.get("RELAY_DATA_DIR", "./relay-data")).resolve()
DB = DATA / "relay.sqlite3"
USER_TOKEN = os.environ.get("RELAY_USER_TOKEN", "")
WORKER_TOKEN = os.environ.get("RELAY_WORKER_TOKEN", "")
MAX_UPLOAD = int(os.environ.get("RELAY_MAX_UPLOAD_BYTES", "524288000"))
MAX_ACTIVE = int(os.environ.get("RELAY_MAX_ACTIVE_JOBS", "2"))
LEASE_SECONDS = int(os.environ.get("RELAY_JOB_LEASE_SECONDS", "180"))
ID_RE = re.compile(r"^[a-f0-9-]{36}$")

app = FastAPI(title="Interactive Lesson Video Cloud Relay", version="0.1.0")

class CreateJob(BaseModel):
    filename: str = Field(pattern=r"^[^/\\]+\.pptx$", max_length=180)
    size_bytes: int = Field(gt=0, le=524288000)
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    consent_to_relay_storage: bool
    tts_provider: str = "local"
    narration: dict[str, Any]
    alignment_decisions: dict[str, Any] | list[Any]
    storyboard: dict[str, Any] | list[Any]
    idempotency_key: str = Field(min_length=16, max_length=128)

def connect():
    DATA.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(DB, timeout=20)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("""CREATE TABLE IF NOT EXISTS jobs(
      id TEXT PRIMARY KEY, owner TEXT NOT NULL, filename TEXT NOT NULL,
      size_bytes INTEGER NOT NULL, sha256 TEXT NOT NULL, status TEXT NOT NULL,
      payload TEXT NOT NULL, worker_id TEXT, lease_id TEXT, lease_until REAL,
      progress INTEGER NOT NULL DEFAULT 0, message TEXT NOT NULL DEFAULT '',
      created REAL NOT NULL, updated REAL NOT NULL, idempotency_key TEXT NOT NULL,
      artifact_name TEXT, artifact_sha256 TEXT,
      UNIQUE(owner,idempotency_key))""")
    return c

def require_token(header: str | None, expected: str):
    if not expected or not header or not header.startswith("Bearer "):
        raise HTTPException(401, "unauthorized")
    supplied = header[7:]
    if not hmac.compare_digest(supplied, expected):
        raise HTTPException(401, "unauthorized")

def user_auth(authorization: str | None):
    require_token(authorization, USER_TOKEN)

def worker_auth(authorization: str | None):
    require_token(authorization, WORKER_TOKEN)

def public(row):
    return {"job_id": row["id"], "filename": row["filename"], "status": row["status"],
            "progress_percent": row["progress"], "message": row["message"],
            "created_at": row["created"], "updated_at": row["updated"]}

def valid_pptx(raw: bytes):
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            names = set(z.namelist())
            return "ppt/presentation.xml" in names and z.testzip() is None
    except (zipfile.BadZipFile, OSError):
        return False

@app.get("/health")
def health():
    return {"status": "ok", "service": "video-cloud-relay"}

@app.post("/v1/jobs", status_code=201)
def create_job(body: CreateJob, authorization: str | None = Header(default=None)):
    user_auth(authorization)
    if body.consent_to_relay_storage is not True:
        raise HTTPException(400, "explicit_storage_consent_required")
    if body.tts_provider not in ("local", "tencent"):
        raise HTTPException(400, "unsupported_tts_provider")
    if body.size_bytes > MAX_UPLOAD:
        raise HTTPException(413, "upload_too_large")
    with connect() as c:
        existing = c.execute("SELECT * FROM jobs WHERE owner=? AND idempotency_key=?",
                              (hashlib.sha256(USER_TOKEN.encode()).hexdigest(), body.idempotency_key)).fetchone()
        if existing:
            return {"job_id": existing["id"], "status": existing["status"], "upload_path": f"/v1/jobs/{existing['id']}/upload"}
        active = c.execute("SELECT COUNT(*) n FROM jobs WHERE status IN ('AWAITING_UPLOAD','QUEUED','CLAIMED','RUNNING')").fetchone()["n"]
        if active >= MAX_ACTIVE:
            raise HTTPException(429, "active_job_limit_reached")
        jid = str(uuid.uuid4())
        now = time.time()
        owner = hashlib.sha256(USER_TOKEN.encode()).hexdigest()
        c.execute("""INSERT INTO jobs(id,owner,filename,size_bytes,sha256,status,payload,created,updated,idempotency_key)
                     VALUES(?,?,?,?,?,'AWAITING_UPLOAD',?,?,?,?)""",
                  (jid, owner, body.filename, body.size_bytes, body.sha256,
                   body.model_dump_json(), now, now, body.idempotency_key))
    return {"job_id": jid, "status": "AWAITING_UPLOAD", "upload_path": f"/v1/jobs/{jid}/upload"}

@app.put("/v1/jobs/{job_id}/upload")
async def upload_pptx(job_id: str, request: Request, authorization: str | None = Header(default=None)):
    user_auth(authorization)
    if not ID_RE.fullmatch(job_id):
        raise HTTPException(404, "job_not_found")
    raw = await request.body()
    if len(raw) > MAX_UPLOAD or not valid_pptx(raw):
        raise HTTPException(400, "invalid_pptx_package")
    digest = hashlib.sha256(raw).hexdigest()
    with connect() as c:
        row = c.execute("SELECT * FROM jobs WHERE id=? AND owner=?",
                        (job_id, hashlib.sha256(USER_TOKEN.encode()).hexdigest())).fetchone()
        if not row:
            raise HTTPException(404, "job_not_found")
        if row["status"] != "AWAITING_UPLOAD":
            raise HTTPException(409, "upload_not_expected")
        if len(raw) != row["size_bytes"] or not hmac.compare_digest(digest, row["sha256"]):
            raise HTTPException(400, "upload_integrity_mismatch")
        folder = DATA / "objects" / job_id
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "source.pptx").write_bytes(raw)
        c.execute("UPDATE jobs SET status='QUEUED',updated=? WHERE id=?", (time.time(), job_id))
    return {"job_id": job_id, "status": "QUEUED"}

@app.post("/v1/worker/jobs/claim")
def claim_job(worker_id: str, authorization: str | None = Header(default=None)):
    worker_auth(authorization)
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,80}", worker_id):
        raise HTTPException(400, "invalid_worker_id")
    now = time.time()
    with connect() as c:
        c.execute("BEGIN IMMEDIATE")
        c.execute("UPDATE jobs SET status='INTERRUPTED',message='Worker lease expired during active execution; inspect local output before retry',updated=? WHERE status='RUNNING' AND lease_until<?", (now, now))
        row = c.execute("SELECT * FROM jobs WHERE status='QUEUED' OR (status='CLAIMED' AND lease_until<?) ORDER BY created LIMIT 1", (now,)).fetchone()
        if not row:
            return {"job": None}
        lease = str(uuid.uuid4())
        c.execute("UPDATE jobs SET status='CLAIMED',worker_id=?,lease_id=?,lease_until=?,updated=? WHERE id=?",
                  (worker_id, lease, now + LEASE_SECONDS, now, row["id"]))
        return {"job": {"job_id": row["id"], "lease_id": lease, "lease_expires_at": now + LEASE_SECONDS,
                        "filename": row["filename"], "download_path": f"/v1/worker/jobs/{row['id']}/source",
                        "payload": json.loads(row["payload"])}}

def worker_job(c, job_id, lease_id, worker_id):
    row = c.execute("SELECT * FROM jobs WHERE id=? AND worker_id=? AND lease_id=?",
                    (job_id, worker_id, lease_id)).fetchone()
    if not row or row["lease_until"] is None or row["lease_until"] < time.time():
        raise HTTPException(409, "invalid_or_expired_lease")
    return row

@app.get("/v1/worker/jobs/{job_id}/source")
def worker_source(job_id: str, lease_id: str, worker_id: str, authorization: str | None = Header(default=None)):
    worker_auth(authorization)
    with connect() as c:
        row = worker_job(c, job_id, lease_id, worker_id)
    return FileResponse(DATA / "objects" / job_id / "source.pptx",
                        media_type="application/vnd.openxmlformats-officedocument.presentationml.presentation",
                        filename=row["filename"])

@app.post("/v1/worker/jobs/{job_id}/heartbeat")
def heartbeat(job_id: str, lease_id: str, worker_id: str, progress: int = 0, message: str = "",
              authorization: str | None = Header(default=None)):
    worker_auth(authorization)
    if not 0 <= progress <= 99:
        raise HTTPException(400, "invalid_progress")
    with connect() as c:
        worker_job(c, job_id, lease_id, worker_id)
        c.execute("UPDATE jobs SET status='RUNNING',progress=?,message=?,lease_until=?,updated=? WHERE id=?",
                  (progress, message[:240], time.time()+LEASE_SECONDS, time.time(), job_id))
    return {"ok": True, "lease_seconds": LEASE_SECONDS}

@app.put("/v1/worker/jobs/{job_id}/artifact")
async def upload_artifact(job_id: str, lease_id: str, worker_id: str, request: Request,
                          sha256: str, authorization: str | None = Header(default=None)):
    worker_auth(authorization)
    raw = await request.body()
    if not raw or len(raw) > 2 * 1024 * 1024 * 1024:
        raise HTTPException(413, "invalid_artifact_size")
    if not hmac.compare_digest(hashlib.sha256(raw).hexdigest(), sha256):
        raise HTTPException(400, "artifact_integrity_mismatch")
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            if z.testzip() is not None:
                raise HTTPException(400, "artifact_archive_corrupt")
    except zipfile.BadZipFile:
        raise HTTPException(400, "artifact_must_be_zip_bundle")
    with connect() as c:
        worker_job(c, job_id, lease_id, worker_id)
        folder = DATA / "objects" / job_id
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "delivery.zip").write_bytes(raw)
        c.execute("UPDATE jobs SET status='DELIVERABLE_READY',progress=100,message='Artifact uploaded; QA requires review',artifact_name='delivery.zip',artifact_sha256=?,updated=? WHERE id=?",
                  (sha256, time.time(), job_id))
    return {"job_id": job_id, "status": "QA_PENDING_REVIEW", "sha256": sha256}


@app.post("/v1/worker/jobs/{job_id}/fail")
def fail_job(job_id: str, lease_id: str, worker_id: str, reason: str = "worker_failed",
             authorization: str | None = Header(default=None)):
    worker_auth(authorization)
    with connect() as c:
        worker_job(c, job_id, lease_id, worker_id)
        c.execute("UPDATE jobs SET status='FAILED',message=?,updated=? WHERE id=?",
                  (reason[:240], time.time(), job_id))
    return {"job_id": job_id, "status": "FAILED"}

@app.post("/v1/worker/jobs/{job_id}/complete")
def complete_job(job_id: str, lease_id: str, worker_id: str, authorization: str | None = Header(default=None)):
    worker_auth(authorization)
    with connect() as c:
        worker_job(c, job_id, lease_id, worker_id)
        row = c.execute("SELECT artifact_name FROM jobs WHERE id=?", (job_id,)).fetchone()
        if not row["artifact_name"]:
            raise HTTPException(409, "artifact_required")
        c.execute("UPDATE jobs SET status='DELIVERABLE_READY',progress=100,message='Artifact uploaded; relay does not certify pedagogical QA',updated=? WHERE id=?",
                  (time.time(), job_id))
    return {"job_id": job_id, "status": "COMPLETE"}

@app.post("/v1/jobs/{job_id}/cancel")
def cancel_job(job_id: str, authorization: str | None = Header(default=None)):
    user_auth(authorization)
    owner = hashlib.sha256(USER_TOKEN.encode()).hexdigest()
    with connect() as c:
        c.execute("BEGIN IMMEDIATE")
        row = c.execute("SELECT status FROM jobs WHERE id=? AND owner=?", (job_id, owner)).fetchone()
        if not row:
            raise HTTPException(404, "job_not_found")
        if row["status"] not in ("AWAITING_UPLOAD", "QUEUED"):
            raise HTTPException(409, "job_already_claimed_or_terminal; active worker cancellation is not supported")
        c.execute("UPDATE jobs SET status='CANCELLED',message='Cancelled by user',updated=? WHERE id=?", (time.time(), job_id))
    return {"job_id": job_id, "status": "CANCELLED"}
@app.get("/v1/jobs/{job_id}")
def get_job(job_id: str, authorization: str | None = Header(default=None)):
    user_auth(authorization)
    with connect() as c:
        row = c.execute("SELECT * FROM jobs WHERE id=? AND owner=?",
                        (job_id, hashlib.sha256(USER_TOKEN.encode()).hexdigest())).fetchone()
    if not row:
        raise HTTPException(404, "job_not_found")
    return public(row)

@app.get("/v1/jobs/{job_id}/artifacts")
def get_artifact(job_id: str, authorization: str | None = Header(default=None)):
    user_auth(authorization)
    with connect() as c:
        row = c.execute("SELECT * FROM jobs WHERE id=? AND owner=?",
                        (job_id, hashlib.sha256(USER_TOKEN.encode()).hexdigest())).fetchone()
    if not row:
        raise HTTPException(404, "job_not_found")
    if row["status"] != "DELIVERABLE_READY" or not row["artifact_name"]:
        raise HTTPException(409, "artifacts_not_ready")
    path = DATA / "objects" / job_id / row["artifact_name"]
    return FileResponse(path, media_type="application/zip", filename=f"video-job-{job_id}.zip")
