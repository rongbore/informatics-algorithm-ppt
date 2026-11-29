#!/usr/bin/env python3
"""Loopback-only authenticated bridge for the V2.6 PowerShell video runner.

This service deliberately binds to 127.0.0.1. It is not an internet-facing
ChatGPT connector; remote access requires a separately reviewed secure gateway.
"""
from __future__ import annotations
import json, os, re, secrets, subprocess, threading, uuid
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs, unquote

ENGINE = Path(os.environ.get("VIDEO_ENGINE_ROOT", Path(__file__).resolve().parents[1])).resolve()
RUNNER = ENGINE / "scripts" / "run_video_builder_v2_6.ps1"
WORK = Path(os.environ.get("VIDEO_BRIDGE_WORKDIR", ENGINE / "bridge_workspace")).resolve()
TOKEN = os.environ.get("VIDEO_BRIDGE_TOKEN", "")
HOST = "127.0.0.1"
PORT = int(os.environ.get("VIDEO_BRIDGE_PORT", "8765"))
MAX_UPLOAD = 500 * 1024 * 1024
JOBS: dict[str, dict] = {}
LOCK = threading.Lock()

def now():
    return datetime.now(timezone.utc).isoformat()

def inside(path: Path, root: Path) -> bool:
    try: path.resolve().relative_to(root.resolve()); return True
    except ValueError: return False

def write_json(path: Path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")

def run_job(job_id: str, args: list[str], output_dir: Path):
    with LOCK:
        JOBS[job_id]["status"] = "IN_PROGRESS"
        JOBS[job_id]["started_at"] = now()
    try:
        proc = subprocess.Popen(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(RUNNER), *args],
            cwd=str(ENGINE), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace"
        )
        output, _ = proc.communicate()
        (output_dir / "bridge_runner.log").write_text(output[-200000:], encoding="utf-8")
        manifest = output_dir / "delivery_manifest.json"
        status = "INCOMPLETE"
        if proc.returncode == 0 and manifest.exists():
            try:
                data = json.loads(manifest.read_text(encoding="utf-8-sig"))
                status = data.get("status", "RENDERED_UNVERIFIED")
            except Exception: status = "RENDERED_UNVERIFIED"
        with LOCK:
            JOBS[job_id].update(status=status, exit_code=proc.returncode,
                                finished_at=now(), log_file=str(manifest if manifest.exists() else output_dir / "bridge_runner.log"))
    except Exception as exc:
        with LOCK: JOBS[job_id].update(status="INCOMPLETE", error=str(exc), finished_at=now())

class Handler(BaseHTTPRequestHandler):
    server_version = "LessonVideoBridge/0.1"
    def log_message(self, fmt, *args):
        # Do not log Authorization headers or request bodies.
        print("%s %s" % (self.log_date_time_string(), fmt % args))

    def send_json(self, code, data):
        raw = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw))); self.send_header("Cache-Control", "no-store")
        self.end_headers(); self.wfile.write(raw)

    def body(self, limit=2*1024*1024):
        n = int(self.headers.get("Content-Length", "0"))
        if n < 0 or n > limit: raise ValueError("request body exceeds limit")
        return self.rfile.read(n)

    def authorized(self):
        if not TOKEN: return False
        supplied = self.headers.get("Authorization", "")
        return secrets.compare_digest(supplied, "Bearer " + TOKEN)

    def do_GET(self):
        if not self.authorized(): return self.send_json(401, {"error":"unauthorized"})
        path = urlparse(self.path).path
        if path == "/health":
            return self.send_json(200, {"status":"ok","engine_root":str(ENGINE),"runner_exists":RUNNER.is_file(),"mode":"loopback_only"})
        m = re.fullmatch(r"/v1/jobs/([a-f0-9-]{36})", path)
        if m:
            with LOCK: job = JOBS.get(m.group(1))
            return self.send_json(200, job) if job else self.send_json(404, {"error":"job_not_found"})
        if path == "/v1/jobs":
            with LOCK: return self.send_json(200, {"jobs":list(JOBS.values())})
        return self.send_json(404, {"error":"not_found"})

    def do_POST(self):
        if not self.authorized(): return self.send_json(401, {"error":"unauthorized"})
        path = urlparse(self.path).path
        try:
            if path == "/v1/uploads":
                qs = parse_qs(urlparse(self.path).query)
                filename = unquote(qs.get("filename", [""])[0])
                if not filename.lower().endswith(".pptx") or Path(filename).name != filename:
                    return self.send_json(400, {"error":"filename must be a plain .pptx basename"})
                size = int(self.headers.get("Content-Length", "0"))
                if size <= 0 or size > MAX_UPLOAD: return self.send_json(413, {"error":"invalid upload size"})
                data = self.rfile.read(size)
                if len(data) != size or not data.startswith(b"PK"):
                    return self.send_json(400, {"error":"invalid PPTX upload"})
                upload_id = str(uuid.uuid4()); folder = WORK / "uploads" / upload_id
                folder.mkdir(parents=True, exist_ok=False); dest = folder / filename
                dest.write_bytes(data)
                return self.send_json(201, {"upload_id":upload_id,"filename":filename,"bytes":len(data),"stored":True})
            payload = json.loads(self.body().decode("utf-8"))
            if path == "/v1/jobs/prepare":
                upload_id = payload.get("upload_id","")
                if not re.fullmatch(r"[a-f0-9-]{36}", upload_id): return self.send_json(400, {"error":"invalid_upload_id"})
                matches = list((WORK/"uploads"/upload_id).glob("*.pptx"))
                if len(matches) != 1: return self.send_json(404, {"error":"upload_not_found"})
                narration = payload.get("narration")
                if not isinstance(narration, dict) or not isinstance(narration.get("slides"), list):
                    return self.send_json(400, {"error":"narration must contain a slides array"})
                provider = payload.get("tts_provider", "tencent")
                if provider not in ("tencent","local"): return self.send_json(400, {"error":"only guarded tencent or local providers are allowed"})
                job_id = str(uuid.uuid4()); out = WORK / "jobs" / job_id
                out.mkdir(parents=True, exist_ok=False); narration_file = out / "narration_events.json"
                write_json(narration_file, narration)
                job = {"job_id":job_id,"phase":"Prepare","status":"QUEUED","created_at":now(),"output_dir":str(out)}
                with LOCK: JOBS[job_id] = job
                args = ["-Phase","Prepare","-Pptx",str(matches[0]),"-OutputDir",str(out/"output"),
                        "-NarrationJson",str(narration_file),"-TtsProvider",provider]
                threading.Thread(target=run_job,args=(job_id,args,out/"output"),daemon=True).start()
                return self.send_json(202, job)
            if path == "/v1/jobs/render":
                job_id = payload.get("job_id","")
                if not re.fullmatch(r"[a-f0-9-]{36}", job_id): return self.send_json(400, {"error":"invalid_job_id"})
                with LOCK: previous = JOBS.get(job_id)
                if not previous or previous.get("phase") != "Prepare" or previous.get("status") != "PREPARE_COMPLETE":
                    return self.send_json(409, {"error":"prepare_job_not_ready","detail":"Prepare must finish before Render."})
                out = Path(previous["output_dir"]).resolve()
                decisions = payload.get("alignment_decisions"); storyboard = payload.get("storyboard")
                if not isinstance(decisions, (dict,list)) or not isinstance(storyboard, (dict,list)):
                    return self.send_json(400, {"error":"alignment_decisions and storyboard must be JSON objects or arrays"})
                build = out / "output" / "build" / "v2_6"; build.mkdir(parents=True, exist_ok=True)
                dfile, sfile = build/"bridge_alignment_decisions.json", build/"bridge_storyboard.json"
                write_json(dfile, decisions); write_json(sfile, storyboard)
                new_id = str(uuid.uuid4())
                job = {"job_id":new_id,"phase":"Render","status":"QUEUED","created_at":now(),"output_dir":str(out)}
                with LOCK: JOBS[new_id] = job
                args = ["-Phase","Render","-Pptx",str(next((WORK/"uploads").glob("*/"+Path(previous.get("source_filename","")).name), Path(""))),
                        "-OutputDir",str(out/"output"),"-AlignmentDecisions",str(dfile),"-StoryboardJson",str(sfile)]
                # Resolve the original PPTX from the Prepare job's persisted metadata.
                source = previous.get("source_pptx")
                if not source or not Path(source).is_file():
                    with LOCK: JOBS[new_id].update(status="INCOMPLETE",error="source_pptx_missing")
                    return self.send_json(409, {"error":"source_pptx_missing"})
                args[args.index("-Pptx")+1] = source
                threading.Thread(target=run_job,args=(new_id,args,out/"output"),daemon=True).start()
                return self.send_json(202, job)
        except (ValueError, json.JSONDecodeError) as exc:
            return self.send_json(400, {"error":str(exc)})
        return self.send_json(404, {"error":"not_found"})

if __name__ == "__main__":
    if not TOKEN or len(TOKEN) < 32:
        raise SystemExit("Set VIDEO_BRIDGE_TOKEN to a random secret of at least 32 characters.")
    if not RUNNER.is_file(): raise SystemExit(f"V2.6 runner not found: {RUNNER}")
    WORK.mkdir(parents=True, exist_ok=True)
    print(f"Lesson Video Bridge listening on http://{HOST}:{PORT}")
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
