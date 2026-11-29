#!/usr/bin/env python3
"""Experimental authenticated loopback adapter for the V2.6 PowerShell runner."""
import json, os, re, secrets, sqlite3, subprocess, threading, uuid, zipfile, hashlib, io, shutil, tempfile
from contextlib import contextmanager
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs, unquote

ENGINE = Path(os.environ.get("VIDEO_ENGINE_ROOT", Path(__file__).resolve().parents[1])).resolve()
RUNNER = ENGINE / "scripts" / "run_video_builder_v2_6.ps1"
WORK = Path(os.environ.get("VIDEO_BRIDGE_WORKDIR", ENGINE / "bridge_workspace")).resolve()
TOKEN = os.environ.get("VIDEO_BRIDGE_TOKEN", "")
PORT = int(os.environ.get("VIDEO_BRIDGE_PORT", "8765"))
DB_PATH = Path(os.environ.get("VIDEO_BRIDGE_DB", WORK / "bridge_jobs.sqlite3")).resolve()
MAX_UPLOAD = 500 * 1024 * 1024
UPLOAD_CHUNK_SIZE = 1024 * 1024
MAX_ACTIVE_JOBS = 2
RUNNER_TIMEOUT_SECONDS = int(os.environ.get('VIDEO_BRIDGE_TIMEOUT_SECONDS', '7200'))
JOBS = {}
LOCK = threading.Lock()

@contextmanager
def db_connect():
    """Yield a transaction-scoped SQLite connection and always close its file handle.

    sqlite3.Connection's built-in context manager commits/rolls back, but does
    not close the connection. On Windows that leaves the database locked and
    prevents TemporaryDirectory cleanup or workspace replacement.
    """
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=15)
    try:
        conn.execute("CREATE TABLE IF NOT EXISTS jobs (job_id TEXT PRIMARY KEY, payload TEXT NOT NULL, updated_at TEXT NOT NULL)")
        conn.execute("""CREATE TABLE IF NOT EXISTS uploads (
            idempotency_key TEXT PRIMARY KEY, upload_id TEXT NOT NULL,
            sha256 TEXT NOT NULL, filename TEXT NOT NULL, size_bytes INTEGER NOT NULL
        )""")
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def store_upload_file(source_path, filename, size_bytes, sha256_hex, idempotency_key):
    """Atomically store one upload per key; repeated identical uploads reuse the ID."""
    key = idempotency_key or ("legacy:" + uuid.uuid4().hex)
    if not re.fullmatch(r"[A-Za-z0-9._:-]{1,160}", key):
        raise ValueError("invalid_upload_idempotency_key")
    with db_connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT upload_id,sha256,filename,size_bytes FROM uploads WHERE idempotency_key=?",
            (key,)
        ).fetchone()
        if row:
            if row[1] != sha256_hex or row[2] != filename or row[3] != size_bytes:
                raise ValueError("upload_idempotency_key_reused_with_different_file")
            return row[0], False
        upload_id = str(uuid.uuid4())
        folder = WORK / "uploads" / upload_id
        folder.mkdir(parents=True, exist_ok=False)
        target = folder / filename
        try:
            os.replace(source_path, target)
            conn.execute(
                "INSERT INTO uploads(idempotency_key,upload_id,sha256,filename,size_bytes) VALUES(?,?,?,?,?)",
                (key, upload_id, sha256_hex, filename, size_bytes)
            )
        except Exception:
            shutil.rmtree(folder, ignore_errors=True)
            raise
        return upload_id, True

def persist_job(job):
    payload = json.dumps(job, ensure_ascii=False)
    with db_connect() as conn:
        conn.execute("INSERT INTO jobs(job_id,payload,updated_at) VALUES(?,?,?) ON CONFLICT(job_id) DO UPDATE SET payload=excluded.payload, updated_at=excluded.updated_at", (job["job_id"], payload, utcnow()))

def load_jobs():
    with db_connect() as conn:
        rows = conn.execute("SELECT payload FROM jobs").fetchall()
    restored = {}
    for (payload,) in rows:
        try:
            item = json.loads(payload)
            if isinstance(item, dict) and item.get("job_id"):
                if item.get("status") in ("QUEUED", "IN_PROGRESS"):
                    item["status"] = "INTERRUPTED"
                    item["recovery_note"] = "Bridge restarted during execution; inspect output before retry."
                restored[item["job_id"]] = item
        except (ValueError, TypeError):
            continue
    return restored

def update_job(job_id, **changes):
    with LOCK:
        item = JOBS.get(job_id)
        if item is None:
            return
        item.update(changes)
        snapshot = dict(item)
    persist_job(snapshot)



def request_fingerprint(value):
    canonical = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def find_job_by_idempotency_key(key, request_sha256):
    """Return an existing durable job only when a repeated key has identical inputs."""
    if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9._:-]{1,160}", key):
        raise ValueError("idempotency_key must contain 1-160 safe characters")
    with LOCK:
        for item in JOBS.values():
            if item.get("idempotency_key") == key:
                if not secrets.compare_digest(item.get("request_sha256", ""), request_sha256):
                    raise ValueError("idempotency_key_reused_with_different_request")
                return dict(item)
    return None


def register_idempotent_job(job):
    """Atomically register one durable job per idempotency key and request fingerprint."""
    key = job.get("idempotency_key", "")
    request_sha256 = job.get("request_sha256", "")
    if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9._:-]{1,160}", key):
        raise ValueError("idempotency_key must contain 1-160 safe characters")
    if not re.fullmatch(r"[a-f0-9]{64}", request_sha256):
        raise ValueError("request_sha256 must be a SHA-256 hex digest")
    with LOCK:
        for item in JOBS.values():
            if item.get("idempotency_key") == key:
                if not secrets.compare_digest(item.get("request_sha256", ""), request_sha256):
                    raise ValueError("idempotency_key_reused_with_different_request")
                return dict(item), False
        JOBS[job["job_id"]] = job
        try:
            persist_job(dict(job))
        except Exception:
            JOBS.pop(job["job_id"], None)
            raise
        return dict(job), True

def utcnow():
    return datetime.now(timezone.utc).isoformat()

def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")

def execute(job_id, phase, args, output_dir):
    update_job(job_id, status="IN_PROGRESS", started_at=utcnow())
    try:
        output_dir.mkdir(parents=True, exist_ok=True)
        proc = subprocess.Popen(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(RUNNER)] + args,
            cwd=str(ENGINE), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace")
        try:
            log, _ = proc.communicate(timeout=RUNNER_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            proc.kill()
            log, _ = proc.communicate()
            (output_dir / "bridge_runner.log").write_text(log[-200000:], encoding="utf-8")
            update_job(job_id, status="INCOMPLETE", error="runner_timeout", exit_code=-9, finished_at=utcnow())
            return
        (output_dir / "bridge_runner.log").write_text(log[-200000:], encoding="utf-8")
        if proc.returncode != 0:
            status = "INCOMPLETE"
        elif phase == "Prepare":
            status = "PREPARE_COMPLETE"
        else:
            manifest = output_dir / "delivery_manifest.json"
            try:
                status = json.loads(manifest.read_text(encoding="utf-8-sig")).get("status", "RENDERED_UNVERIFIED")
            except Exception:
                status = "RENDERED_UNVERIFIED"
        update_job(job_id, status=status, exit_code=proc.returncode, finished_at=utcnow())
    except Exception as exc:
        update_job(job_id, status="INCOMPLETE", error=str(exc), finished_at=utcnow())

class API(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        print("%s %s" % (self.log_date_time_string(), fmt % args))

    def reply(self, code, value):
        raw = json.dumps(value, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def auth(self):
        return bool(TOKEN) and secrets.compare_digest(self.headers.get("Authorization", ""), "Bearer " + TOKEN)

    def read_json(self, limit=2 * 1024 * 1024):
        size = int(self.headers.get("Content-Length", "0"))
        if size < 0 or size > limit:
            raise ValueError("request body too large")
        return json.loads(self.rfile.read(size).decode("utf-8"))


    def public_job(self, job):
        return {k: v for k, v in job.items() if k not in ("source_pptx", "job_root", "idempotency_key", "request_sha256")}

    def artifact_rows(self, job):
        import hashlib
        root = (Path(job["job_root"]) / "output").resolve()
        allowed = {".mp4", ".srt", ".csv", ".json", ".txt", ".zip", ".md"}
        rows = []
        for item in root.rglob("*"):
            if not item.is_file() or item.is_symlink() or item.suffix.lower() not in allowed:
                continue
            resolved = item.resolve()
            try:
                rel = resolved.relative_to(root).as_posix()
            except ValueError:
                continue
            if "bridge_runner.log" in rel:
                continue
            aid = hashlib.sha256(rel.encode("utf-8")).hexdigest()[:24]
            rows.append({"artifact_id": aid, "name": item.name, "relative_path": rel,
                         "bytes": item.stat().st_size, "download": "/v1/jobs/" + job["job_id"] + "/artifacts/" + aid})
        return rows

    def do_GET(self):
        if not self.auth():
            return self.reply(401, {"error": "unauthorized"})
        path = urlparse(self.path).path
        if path == "/health":
            return self.reply(200, {"status": "ok", "runner_exists": RUNNER.is_file(), "bind": "127.0.0.1"})
        if path == "/v1/jobs":
            with LOCK:
                return self.reply(200, {"jobs": [self.public_job(x) for x in JOBS.values()]})
        artifact_match = re.fullmatch(r"/v1/jobs/([a-f0-9-]{36})/artifacts/([a-f0-9]{24})", path)
        if artifact_match:
            with LOCK:
                job = JOBS.get(artifact_match.group(1))
            if not job or job.get("phase") != "Render" or job.get("status") not in ("COMPLETE", "QA_PASSED_REVIEW_REQUIRED", "APPROVED", "RENDERED_UNVERIFIED"):
                return self.reply(409, {"error": "render_not_ready"})
            row = next((x for x in self.artifact_rows(job) if x["artifact_id"] == artifact_match.group(2)), None)
            if not row:
                return self.reply(404, {"error": "artifact_not_found"})
            root = (Path(job["job_root"]) / "output").resolve()
            target = (root / row["relative_path"]).resolve()
            try:
                target.relative_to(root)
            except ValueError:
                return self.reply(403, {"error": "invalid_artifact_path"})
            if not target.is_file() or target.is_symlink():
                return self.reply(404, {"error": "artifact_not_found"})
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(target.stat().st_size))
            self.send_header("Content-Disposition", 'attachment; filename="' + target.name.replace('"', '') + '"')
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            with target.open("rb") as stream:
                while True:
                    chunk = stream.read(1024 * 1024)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
            return
        match = re.fullmatch(r"/v1/jobs/([a-f0-9-]{36})(/artifacts)?", path)
        if match:
            with LOCK:
                job = JOBS.get(match.group(1))
            if not job:
                return self.reply(404, {"error": "job_not_found"})
            if match.group(2):
                if job.get("phase") != "Render" or job.get("status") not in ("QA_PASSED_REVIEW_REQUIRED", "APPROVED", "RENDERED_UNVERIFIED"):
                    return self.reply(409, {"error": "render_not_ready"})
                return self.reply(200, {"artifacts": self.artifact_rows(job)})
            return self.reply(200, self.public_job(job))
        return self.reply(404, {"error": "not_found"})

    def do_POST(self):
        if not self.auth():
            return self.reply(401, {"error": "unauthorized"})
        path = urlparse(self.path).path
        try:
            if path == "/v1/uploads":
                query = parse_qs(urlparse(self.path).query)
                filename = unquote(query.get("filename", [""])[0])
                idempotency_key = query.get("idempotency_key", [""])[0]
                size = int(self.headers.get("Content-Length", "0"))
                if Path(filename).name != filename or not filename.lower().endswith(".pptx"):
                    return self.reply(400, {"error": "filename_must_be_plain_pptx_basename"})
                if size <= 0 or size > MAX_UPLOAD:
                    return self.reply(413, {"error": "invalid_upload_size"})

                staging = WORK / "upload-staging"
                staging.mkdir(parents=True, exist_ok=True)
                fd, temp_name = tempfile.mkstemp(prefix="pptx-upload-", suffix=".tmp", dir=str(staging))
                temp_path = Path(temp_name)
                digest = hashlib.sha256()
                remaining = size
                try:
                    with os.fdopen(fd, "wb") as target:
                        while remaining:
                            block = self.rfile.read(min(UPLOAD_CHUNK_SIZE, remaining))
                            if not block:
                                raise ValueError("upload_body_truncated")
                            target.write(block)
                            digest.update(block)
                            remaining -= len(block)
                        target.flush()
                        os.fsync(target.fileno())

                    try:
                        with zipfile.ZipFile(temp_path) as archive:
                            if "ppt/presentation.xml" not in archive.namelist() or archive.testzip() is not None:
                                return self.reply(400, {"error": "pptx_package_invalid"})
                    except (zipfile.BadZipFile, OSError):
                        return self.reply(400, {"error": "pptx_package_invalid"})

                    sha256_hex = digest.hexdigest()
                    upload_id, created = store_upload_file(
                        temp_path, filename, size, sha256_hex, idempotency_key
                    )
                    return self.reply(201 if created else 200, {
                        "upload_id": upload_id, "filename": filename,
                        "bytes": size, "sha256": sha256_hex, "reused": not created
                    })
                finally:
                    if temp_path.exists():
                        temp_path.unlink()


            data = self.read_json()
            if path == "/v1/jobs/prepare":
                idempotency_key = data.get("idempotency_key", "")
                prepare_request = {
                    "phase": "Prepare", "narration": data.get("narration"),
                    "tts_provider": data.get("tts_provider", "local")
                }
                request_sha256 = request_fingerprint(prepare_request)
                existing = find_job_by_idempotency_key(idempotency_key, request_sha256)
                if existing:
                    return self.reply(200, self.public_job(existing))
                upload_id = data.get("upload_id", "")
                if not re.fullmatch(r"[a-f0-9-]{36}", upload_id):
                    return self.reply(400, {"error": "invalid_upload_id"})
                found = list((WORK / "uploads" / upload_id).glob("*.pptx"))
                if len(found) != 1:
                    return self.reply(404, {"error": "upload_not_found"})
                narration = data.get("narration")
                if not isinstance(narration, dict) or not isinstance(narration.get("slides"), list):
                    return self.reply(400, {"error": "narration_requires_slides_array"})
                with LOCK:
                    active = sum(1 for item in JOBS.values() if item.get("status") in ("QUEUED", "IN_PROGRESS"))
                if active >= MAX_ACTIVE_JOBS:
                    return self.reply(429, {"error": "active_job_limit_reached"})
                provider = data.get("tts_provider", "local")
                if provider not in ("tencent", "local"):
                    return self.reply(400, {"error": "provider_must_be_tencent_or_local"})
                job_id = str(uuid.uuid4())
                job_root = WORK / "jobs" / job_id
                output = job_root / "output"
                output.mkdir(parents=True, exist_ok=False)
                narration_file = job_root / "narration_events.json"
                write_json(narration_file, narration)
                args = ["-Phase", "Prepare", "-Pptx", str(found[0]), "-OutputDir", str(output),
                        "-NarrationJson", str(narration_file), "-TtsProvider", provider]
                job = {"job_id": job_id, "phase": "Prepare", "status": "QUEUED",
                       "created_at": utcnow(), "source_pptx": str(found[0]), "job_root": str(job_root),
                       "idempotency_key": idempotency_key, "request_sha256": request_sha256}
                registered, created = register_idempotent_job(job)
                if not created:
                    shutil.rmtree(job_root, ignore_errors=True)
                    return self.reply(200, self.public_job(registered))
                threading.Thread(target=execute, args=(job_id, "Prepare", args, output), daemon=True).start()
                return self.reply(202, self.public_job(registered))

            if path == "/v1/jobs/render":
                idempotency_key = data.get("idempotency_key", "")
                render_request = {
                    "phase": "Render", "prepare_job_id": data.get("prepare_job_id"),
                    "alignment_decisions": data.get("alignment_decisions"),
                    "storyboard": data.get("storyboard")
                }
                request_sha256 = request_fingerprint(render_request)
                existing = find_job_by_idempotency_key(idempotency_key, request_sha256)
                if existing:
                    return self.reply(200, self.public_job(existing))
                previous_id = data.get("prepare_job_id", "")
                with LOCK:
                    previous = JOBS.get(previous_id)
                if not previous or previous.get("status") != "PREPARE_COMPLETE":
                    return self.reply(409, {"error": "prepare_job_not_ready"})
                decisions = data.get("alignment_decisions")
                storyboard = data.get("storyboard")
                if not isinstance(decisions, (dict, list)) or not isinstance(storyboard, (dict, list)):
                    return self.reply(400, {"error": "alignment_decisions_and_storyboard_required"})
                job_root = Path(previous["job_root"]).resolve()
                build = job_root / "output" / "build" / "v2_6"
                build.mkdir(parents=True, exist_ok=True)
                dfile, sfile = build / "bridge_alignment_decisions.json", build / "bridge_storyboard.json"
                job_id = str(uuid.uuid4())
                args = ["-Phase", "Render", "-Pptx", previous["source_pptx"],
                        "-OutputDir", str(job_root / "output"),
                        "-AlignmentDecisions", str(dfile), "-StoryboardJson", str(sfile)]
                job = {"job_id": job_id, "phase": "Render", "status": "QUEUED",
                       "created_at": utcnow(), "source_pptx": previous["source_pptx"], "job_root": str(job_root),
                       "idempotency_key": idempotency_key, "request_sha256": request_sha256}
                registered, created = register_idempotent_job(job)
                if not created:
                    return self.reply(200, self.public_job(registered))
                try:
                    write_json(dfile, decisions)
                    write_json(sfile, storyboard)
                except Exception as exc:
                    update_job(job_id, status="INCOMPLETE", error="phase_input_write_failed: " + str(exc)[:240])
                    raise
                threading.Thread(target=execute, args=(job_id, "Render", args, job_root / "output"), daemon=True).start()
                return self.reply(202, self.public_job(registered))
        except (ValueError, json.JSONDecodeError) as exc:
            return self.reply(400, {"error": str(exc)})
        return self.reply(404, {"error": "not_found"})

if __name__ == "__main__":
    if len(TOKEN) < 32:
        raise SystemExit("VIDEO_BRIDGE_TOKEN must contain at least 32 characters.")
    if not RUNNER.is_file():
        raise SystemExit("V2.6 runner missing: " + str(RUNNER))
    WORK.mkdir(parents=True, exist_ok=True)
    JOBS.update(load_jobs())
    print("Restored", len(JOBS), "job records from SQLite.")
    print("Local bridge: http://127.0.0.1:" + str(PORT))
    ThreadingHTTPServer(("127.0.0.1", PORT), API).serve_forever()
