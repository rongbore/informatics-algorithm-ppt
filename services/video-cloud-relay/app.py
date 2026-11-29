import hashlib
import hmac
import io
import json
import os
import re
import secrets
import sqlite3
import time
import tempfile
import uuid
import zipfile
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import StreamingResponse
from storage import LocalPrivateStorage, S3PrivateStorage
from pydantic import BaseModel, Field

DATA = Path(os.environ.get("RELAY_DATA_DIR", "./relay-data")).resolve()
DB = DATA / "relay.sqlite3"
USER_TOKEN = os.environ.get("RELAY_USER_TOKEN", "")
WORKER_TOKEN = os.environ.get("RELAY_WORKER_TOKEN", "")
MAX_UPLOAD = int(os.environ.get("RELAY_MAX_UPLOAD_BYTES", "524288000"))
MAX_ACTIVE = int(os.environ.get("RELAY_MAX_ACTIVE_JOBS", "2"))
CHUNK_SIZE = int(os.environ.get("RELAY_UPLOAD_CHUNK_BYTES", str(8 * 1024 * 1024)))
STORAGE_BACKEND = os.environ.get("RELAY_STORAGE_BACKEND", "local").lower()
RELAY_ENV = os.environ.get("RELAY_ENV", "development").strip().lower()
if STORAGE_BACKEND == "s3":
    STORAGE = S3PrivateStorage(
        bucket=os.environ["RELAY_S3_BUCKET"],
        endpoint_url=os.environ.get("RELAY_S3_ENDPOINT_URL") or None,
        region=os.environ.get("RELAY_S3_REGION") or None,
        prefix=os.environ.get("RELAY_S3_PREFIX", "video-lessons"),
    )
elif STORAGE_BACKEND == "local":
    STORAGE = LocalPrivateStorage(DATA / "private-objects")
else:
    raise RuntimeError("RELAY_STORAGE_BACKEND must be local or s3")
STAGING = DATA / "upload-staging"
LEASE_SECONDS = int(os.environ.get("RELAY_JOB_LEASE_SECONDS", "180"))
ID_RE = re.compile(r"^[a-f0-9-]{36}$")

app = FastAPI(title="Interactive Lesson Video Cloud Relay", version="0.1.0")


def validate_runtime_config():
    """Fail closed on unsafe or unusable runtime settings."""
    if RELAY_ENV not in ("development", "test", "production"):
        raise RuntimeError("RELAY_ENV must be development, test or production")
    if MAX_UPLOAD <= 0 or CHUNK_SIZE <= 0 or CHUNK_SIZE > MAX_UPLOAD:
        raise RuntimeError("upload size and chunk size configuration is invalid")
    if MAX_ACTIVE <= 0 or LEASE_SECONDS <= 0:
        raise RuntimeError("job concurrency and lease configuration must be positive")
    if STORAGE_BACKEND not in ("local", "s3"):
        raise RuntimeError("unsupported storage backend")
    if RELAY_ENV == "production":
        if len(USER_TOKEN) < 32 or len(WORKER_TOKEN) < 32:
            raise RuntimeError("production user and worker tokens must each contain at least 32 characters")
        if hmac.compare_digest(USER_TOKEN, WORKER_TOKEN):
            raise RuntimeError("production user and worker tokens must be different")
        if STORAGE_BACKEND == "s3" and not getattr(STORAGE, "bucket", ""):
            raise RuntimeError("production S3 storage requires a bucket")
    return True


@app.on_event("startup")
def enforce_runtime_config():
    validate_runtime_config()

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
    c.execute("""CREATE TABLE IF NOT EXISTS upload_chunks(
      job_id TEXT NOT NULL, chunk_index INTEGER NOT NULL, size_bytes INTEGER NOT NULL,
      sha256 TEXT NOT NULL, PRIMARY KEY(job_id,chunk_index))""")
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
    """Backward-compatible in-memory validator for small payloads and legacy tests."""
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            return "ppt/presentation.xml" in set(archive.namelist()) and archive.testzip() is None
    except (zipfile.BadZipFile, OSError):
        return False

def valid_pptx_file(path: Path):
    try:
        with zipfile.ZipFile(path) as z:
            names = set(z.namelist())
            return "ppt/presentation.xml" in names and z.testzip() is None
    except (zipfile.BadZipFile, OSError):
        return False

def stream_object(reader):
    """Read bounded binary blocks and release the storage reader."""
    try:
        while True:
            block = reader.read(1024 * 1024)
            if not block:
                break
            yield block
    finally:
        reader.close()

def attachment_header(filename: str):
    return "attachment; filename*=UTF-8''" + quote(filename, safe="")

async def persist_bounded_chunk(request: Request, target: Path, expected_size: int, expected_sha256: str):
    """Stream a chunk to disk with a hard byte ceiling and incremental digest."""
    fd, temp_name = tempfile.mkstemp(prefix=".chunk-", suffix=".tmp", dir=str(target.parent))
    digest = hashlib.sha256()
    size = 0
    try:
        with os.fdopen(fd, "wb") as output:
            async for block in request.stream():
                if not block:
                    continue
                size += len(block)
                if size > expected_size:
                    raise HTTPException(413, "chunk_too_large")
                digest.update(block)
                output.write(block)
            output.flush()
            os.fsync(output.fileno())
        if size != expected_size:
            raise HTTPException(400, "chunk_size_mismatch")
        actual = digest.hexdigest()
        if not hmac.compare_digest(actual, expected_sha256):
            raise HTTPException(400, "chunk_integrity_mismatch")
        os.replace(temp_name, target)
        return size, actual
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)

@app.get("/health")
def health():
    """Liveness only: confirms the process can answer HTTP requests."""
    return {"status": "ok", "service": "video-cloud-relay"}


@app.get("/ready")
def readiness():
    """Readiness check for deployment probes; never exposes secrets or paths."""
    try:
        validate_runtime_config()
        with connect() as c:
            c.execute("SELECT 1").fetchone()
        if not STORAGE.check_ready():
            raise RuntimeError("object storage is unavailable")
    except Exception:
        raise HTTPException(503, "service_not_ready")
    return {"status": "ready", "service": "video-cloud-relay"}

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
        c.execute("BEGIN IMMEDIATE")
        existing = c.execute("SELECT * FROM jobs WHERE owner=? AND idempotency_key=?",
                              (hashlib.sha256(USER_TOKEN.encode()).hexdigest(), body.idempotency_key)).fetchone()
        if existing:
            if json.loads(existing["payload"]) != body.model_dump(mode="json"):
                raise HTTPException(409, "idempotency_key_payload_mismatch")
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
        STORAGE.put_bytes(f"{job_id}/source.pptx", raw)
        c.execute("UPDATE jobs SET status='QUEUED',updated=? WHERE id=?", (time.time(), job_id))
    return {"job_id": job_id, "status": "QUEUED"}

@app.get("/v1/jobs/{job_id}/upload/status")
def upload_status(job_id: str, authorization: str | None = Header(default=None)):
    user_auth(authorization)
    if not ID_RE.fullmatch(job_id):
        raise HTTPException(404, "job_not_found")
    owner = hashlib.sha256(USER_TOKEN.encode()).hexdigest()
    with connect() as c:
        row = c.execute("SELECT size_bytes,status FROM jobs WHERE id=? AND owner=?", (job_id, owner)).fetchone()
        if not row:
            raise HTTPException(404, "job_not_found")
        chunks = c.execute("SELECT chunk_index,size_bytes,sha256 FROM upload_chunks WHERE job_id=? ORDER BY chunk_index", (job_id,)).fetchall()
    return {"job_id": job_id, "status": row["status"], "chunk_size_bytes": CHUNK_SIZE,
            "expected_chunks": (row["size_bytes"] + CHUNK_SIZE - 1) // CHUNK_SIZE,
            "received_chunks": [{"index": x["chunk_index"], "size_bytes": x["size_bytes"], "sha256": x["sha256"]} for x in chunks]}

@app.put("/v1/jobs/{job_id}/upload/chunks/{chunk_index}")
async def upload_chunk(job_id: str, chunk_index: int, request: Request,
                       x_chunk_sha256: str = Header(),
                       authorization: str | None = Header(default=None)):
    user_auth(authorization)
    if not ID_RE.fullmatch(job_id):
        raise HTTPException(404, "job_not_found")
    owner = hashlib.sha256(USER_TOKEN.encode()).hexdigest()
    with connect() as c:
        row = c.execute("SELECT size_bytes,status FROM jobs WHERE id=? AND owner=?", (job_id, owner)).fetchone()
        if not row:
            raise HTTPException(404, "job_not_found")
        if row["status"] != "AWAITING_UPLOAD":
            raise HTTPException(409, "upload_not_expected")
        total = (row["size_bytes"] + CHUNK_SIZE - 1) // CHUNK_SIZE
        if chunk_index < 0 or chunk_index >= total:
            raise HTTPException(400, "invalid_chunk_index")
        expected_size = min(CHUNK_SIZE, row["size_bytes"] - chunk_index * CHUNK_SIZE)
    folder = STAGING / job_id
    folder.mkdir(parents=True, exist_ok=True)
    final_path = folder / f"{chunk_index}.part"
    size, digest = await persist_bounded_chunk(request, final_path, expected_size, x_chunk_sha256)
    with connect() as c:
        c.execute("INSERT INTO upload_chunks(job_id,chunk_index,size_bytes,sha256) VALUES(?,?,?,?) ON CONFLICT(job_id,chunk_index) DO UPDATE SET size_bytes=excluded.size_bytes,sha256=excluded.sha256",
                  (job_id, chunk_index, size, digest))
    return {"job_id": job_id, "chunk_index": chunk_index, "size_bytes": size, "sha256": digest}

@app.post("/v1/jobs/{job_id}/upload/complete")
def complete_chunked_upload(job_id: str, authorization: str | None = Header(default=None)):
    user_auth(authorization)
    if not ID_RE.fullmatch(job_id):
        raise HTTPException(404, "job_not_found")
    owner = hashlib.sha256(USER_TOKEN.encode()).hexdigest()
    with connect() as c:
        c.execute("BEGIN IMMEDIATE")
        row = c.execute("SELECT * FROM jobs WHERE id=? AND owner=?", (job_id, owner)).fetchone()
        if not row:
            raise HTTPException(404, "job_not_found")
        if row["status"] != "AWAITING_UPLOAD":
            raise HTTPException(409, "upload_not_expected")
        total = (row["size_bytes"] + CHUNK_SIZE - 1) // CHUNK_SIZE
        chunks = c.execute("SELECT chunk_index,size_bytes,sha256 FROM upload_chunks WHERE job_id=? ORDER BY chunk_index", (job_id,)).fetchall()
        if len(chunks) != total or [x["chunk_index"] for x in chunks] != list(range(total)):
            raise HTTPException(409, "upload_chunks_incomplete")
        folder = STAGING / job_id
        fd, temp_name = tempfile.mkstemp(prefix="assemble-", dir=str(DATA))
        digest = hashlib.sha256()
        size = 0
        try:
            with os.fdopen(fd, "wb") as assembled:
                for index, chunk in enumerate(chunks):
                    part = folder / f"{index}.part"
                    if not part.is_file():
                        raise HTTPException(409, "upload_chunk_missing")
                    chunk_hash = hashlib.sha256()
                    chunk_size = 0
                    with part.open("rb") as source:
                        while True:
                            block = source.read(1024 * 1024)
                            if not block:
                                break
                            assembled.write(block)
                            digest.update(block)
                            chunk_hash.update(block)
                            chunk_size += len(block)
                    if chunk_size != chunk["size_bytes"] or not hmac.compare_digest(chunk_hash.hexdigest(), chunk["sha256"]):
                        raise HTTPException(400, "stored_chunk_integrity_mismatch")
                    size += chunk_size
                assembled.flush()
                os.fsync(assembled.fileno())
            temp_path = Path(temp_name)
            if size != row["size_bytes"] or not hmac.compare_digest(digest.hexdigest(), row["sha256"]):
                raise HTTPException(400, "upload_integrity_mismatch")
            if not valid_pptx_file(temp_path):
                raise HTTPException(400, "invalid_pptx_package")
            STORAGE.put_file(f"{job_id}/source.pptx", temp_path)
        finally:
            if os.path.exists(temp_name):
                os.unlink(temp_name)
        c.execute("UPDATE jobs SET status='QUEUED',updated=? WHERE id=?", (time.time(), job_id))
        c.execute("DELETE FROM upload_chunks WHERE job_id=?", (job_id,))
    for part in (STAGING / job_id).glob("*"):
        part.unlink(missing_ok=True)
    (STAGING / job_id).rmdir()
    return {"job_id": job_id, "status": "QUEUED", "sha256": digest.hexdigest()}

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
    reader = STORAGE.open_reader(f"{job_id}/source.pptx")
    return StreamingResponse(stream_object(reader),
        media_type="application/vnd.openxmlformats-officedocument.presentationml.presentation",
        headers={"Content-Disposition": attachment_header(row["filename"])})

@app.post("/v1/worker/jobs/{job_id}/heartbeat")
def heartbeat(job_id: str, lease_id: str, worker_id: str, progress: int = 0, message: str = "",
              authorization: str | None = Header(default=None)):
    worker_auth(authorization)
    if not 0 <= progress <= 99:
        raise HTTPException(400, "invalid_progress")
    with connect() as c:
        c.execute("BEGIN IMMEDIATE")
        row = worker_job(c, job_id, lease_id, worker_id)
        if row["status"] == "DELIVERABLE_READY":
            return {"ok": True, "lease_seconds": LEASE_SECONDS, "status": "DELIVERABLE_READY"}
        if row["status"] not in ("CLAIMED", "RUNNING"):
            raise HTTPException(409, "job_not_active")
        if progress < row["progress"]:
            return {"ok": True, "lease_seconds": LEASE_SECONDS, "status": row["status"]}
        c.execute("UPDATE jobs SET status='RUNNING',progress=?,message=?,lease_until=?,updated=? WHERE id=?",
                  (progress, message[:240], time.time()+LEASE_SECONDS, time.time(), job_id))
    return {"ok": True, "lease_seconds": LEASE_SECONDS}

@app.put("/v1/worker/jobs/{job_id}/artifact")
async def upload_artifact(job_id: str, lease_id: str, worker_id: str, request: Request,
                          sha256: str, authorization: str | None = Header(default=None)):
    worker_auth(authorization)
    DATA.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix="artifact-", dir=str(DATA))
    digest = hashlib.sha256()
    size = 0
    try:
        with os.fdopen(fd, "wb") as target:
            async for block in request.stream():
                if not block:
                    continue
                size += len(block)
                if size > 2 * 1024 * 1024 * 1024:
                    raise HTTPException(413, "invalid_artifact_size")
                digest.update(block)
                target.write(block)
            target.flush()
            os.fsync(target.fileno())
        if size == 0:
            raise HTTPException(413, "invalid_artifact_size")
        if not hmac.compare_digest(digest.hexdigest(), sha256):
            raise HTTPException(400, "artifact_integrity_mismatch")
        temp_path = Path(temp_name)
        try:
            with zipfile.ZipFile(temp_path) as archive:
                if archive.testzip() is not None:
                    raise HTTPException(400, "artifact_archive_corrupt")
        except zipfile.BadZipFile:
            raise HTTPException(400, "artifact_must_be_zip_bundle")
        with connect() as c:
            worker_job(c, job_id, lease_id, worker_id)
            STORAGE.put_file(f"{job_id}/delivery.zip", temp_path)
            c.execute("UPDATE jobs SET status='DELIVERABLE_READY',progress=100,message='Artifact uploaded; QA requires review',artifact_name='delivery.zip',artifact_sha256=?,updated=? WHERE id=?",
                      (sha256, time.time(), job_id))
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)
    return {"job_id": job_id, "status": "QA_PENDING_REVIEW", "sha256": sha256}

@app.post("/v1/worker/jobs/{job_id}/fail")
def fail_job(job_id: str, lease_id: str, worker_id: str, reason: str = "worker_failed",
             authorization: str | None = Header(default=None)):
    worker_auth(authorization)
    with connect() as c:
        row = worker_job(c, job_id, lease_id, worker_id)
        # A stored artifact is already deliverable; a late failure report must not downgrade it.
        if row["artifact_name"] or row["status"] == "DELIVERABLE_READY":
            return {"job_id": job_id, "status": "DELIVERABLE_READY",
                    "message": "artifact already stored; pedagogical QA remains pending"}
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
    reader = STORAGE.open_reader(f"{job_id}/{row['artifact_name']}")
    return StreamingResponse(stream_object(reader), media_type="application/zip",
        headers={"Content-Disposition": attachment_header(f"video-job-{job_id}.zip")})
