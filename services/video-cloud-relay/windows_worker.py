import hashlib
import json
import os
import sys
import time
import threading
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile
from pathlib import Path

RELAY = os.environ["RELAY_URL"].rstrip("/")
WORKER_TOKEN = os.environ["RELAY_WORKER_TOKEN"]
WORKER_ID = os.environ.get("VIDEO_WORKER_ID", "windows-video-worker-01")
LOCAL = os.environ.get("VIDEO_LOCAL_BRIDGE_URL", "http://127.0.0.1:8765").rstrip("/")
LOCAL_TOKEN = os.environ["VIDEO_LOCAL_BRIDGE_TOKEN"]
POLL_SECONDS = int(os.environ.get("VIDEO_WORKER_POLL_SECONDS", "8"))
ROOT = Path(os.environ.get("VIDEO_WORKER_WORKDIR", "./worker-data")).resolve()
ROOT.mkdir(parents=True, exist_ok=True)

def request(url, token, method="GET", data=None, content_type="application/json", timeout=120):
    headers = {"Authorization": "Bearer " + token}
    body = data
    if isinstance(data, (dict, list)):
        body = json.dumps(data).encode()
        headers["Content-Type"] = "application/json"
    elif body is not None:
        headers["Content-Type"] = content_type
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return response.read(), response.headers

def json_request(url, token, method="GET", data=None, timeout=120):
    raw, _ = request(url, token, method, data, timeout=timeout)
    return json.loads(raw.decode("utf-8")) if raw else {}

def wait_job(job_id, terminal, timeout=7200):
    end = time.time() + timeout
    while time.time() < end:
        state = json_request(LOCAL + "/v1/jobs/" + job_id, LOCAL_TOKEN)
        if state.get("status") in terminal:
            return state
        time.sleep(3)
    raise TimeoutError("Local video engine job timed out")

def process(job):
    jid, lease = job["job_id"], job["lease_id"]
    payload = job["payload"]
    lease_query = urllib.parse.urlencode({"lease_id": lease, "worker_id": WORKER_ID})
    stop_heartbeat = threading.Event()
    lease_lost = threading.Event()

    def heartbeat_loop():
        while not stop_heartbeat.wait(45):
            try:
                json_request(RELAY + "/v1/worker/jobs/" + jid + "/heartbeat?" + lease_query +
                             "&progress=50&message=Rendering",
                             WORKER_TOKEN, method="POST", data={})
            except Exception as exc:
                print("Lease heartbeat failed:", repr(exc), file=sys.stderr)
                lease_lost.set()
                return

    heartbeat_thread = threading.Thread(target=heartbeat_loop, daemon=True)
    heartbeat_thread.start()
    try:
        # Renew immediately so large source downloads do not consume the initial lease window.
        json_request(RELAY + "/v1/worker/jobs/" + jid + "/heartbeat?" + lease_query +
                     "&progress=1&message=Worker%20started",
                     WORKER_TOKEN, method="POST", data={})
        source_url = RELAY + job["download_path"] + "?" + lease_query
        raw, _ = request(source_url, WORKER_TOKEN)
        local_upload_url = LOCAL + "/v1/uploads?" + urllib.parse.urlencode({"filename": job["filename"]})
        upload_result, _ = request(local_upload_url, LOCAL_TOKEN, "POST", raw,
                                   "application/vnd.openxmlformats-officedocument.presentationml.presentation", timeout=600)
        upload_id = json.loads(upload_result.decode())["upload_id"]

        prepared = json_request(LOCAL + "/v1/jobs/prepare", LOCAL_TOKEN, "POST", {
            "upload_id": upload_id,
            "narration": payload["narration"],
            "tts_provider": payload.get("tts_provider", "local")
        })
        prep_state = wait_job(prepared["job_id"], {"PREPARE_COMPLETE", "INCOMPLETE"})
        if prep_state["status"] != "PREPARE_COMPLETE":
            raise RuntimeError("Local Prepare failed")
        if lease_lost.is_set():
            raise RuntimeError("Worker lease lost; refusing to continue")

        rendered = json_request(LOCAL + "/v1/jobs/render", LOCAL_TOKEN, "POST", {
            "prepare_job_id": prepared["job_id"],
            "alignment_decisions": payload["alignment_decisions"],
            "storyboard": payload["storyboard"]
        })
        render_state = wait_job(rendered["job_id"], {"COMPLETE", "QA_PASSED_REVIEW_REQUIRED",
                                                       "APPROVED", "RENDERED_UNVERIFIED", "INCOMPLETE"})
        if render_state["status"] not in ("COMPLETE", "QA_PASSED_REVIEW_REQUIRED", "APPROVED", "RENDERED_UNVERIFIED"):
            raise RuntimeError("Local Render failed")
        if lease_lost.is_set():
            raise RuntimeError("Worker lease lost; refusing artifact upload")

        rows = json_request(LOCAL + "/v1/jobs/" + rendered["job_id"] + "/artifacts", LOCAL_TOKEN)["artifacts"]
        bundle = ROOT / (jid + ".zip")
        with zipfile.ZipFile(bundle, "w", zipfile.ZIP_DEFLATED) as z:
            for row in rows:
                data, _ = request(LOCAL + row["download"], LOCAL_TOKEN, timeout=900)
                z.writestr(row["name"], data)
        digest = hashlib.sha256(bundle.read_bytes()).hexdigest()
        artifact_url = RELAY + "/v1/worker/jobs/" + jid + "/artifact?" + lease_query + "&sha256=" + digest
        request(artifact_url, WORKER_TOKEN, "PUT", bundle.read_bytes(), "application/zip", timeout=1800)
        json_request(RELAY + "/v1/worker/jobs/" + jid + "/complete?" + lease_query, WORKER_TOKEN, "POST", {})
        print("Completed job", jid, "bundle", bundle)
    except Exception as exc:
        if not lease_lost.is_set():
            try:
                reason = urllib.parse.quote(type(exc).__name__ + ": " + str(exc)[:160])
                json_request(RELAY + "/v1/worker/jobs/" + jid + "/fail?" + lease_query +
                             "&reason=" + reason, WORKER_TOKEN, method="POST", data={})
            except Exception as report_exc:
                print("Could not report failed job:", repr(report_exc), file=sys.stderr)
        raise
    finally:
        stop_heartbeat.set()
        heartbeat_thread.join(timeout=2)

def main():
    while True:
        try:
            result = json_request(RELAY + "/v1/worker/jobs/claim?" +
                                  urllib.parse.urlencode({"worker_id": WORKER_ID}), WORKER_TOKEN, method="POST", data={})
            job = result.get("job")
            if not job:
                time.sleep(POLL_SECONDS)
                continue
            try:
                process(job)
            except Exception as exc:
                print("Job failed:", job.get("job_id"), repr(exc), file=sys.stderr)
                # No blind automatic retry: lease expiry and operator inspection govern recovery.
        except Exception as exc:
            print("Relay polling error:", repr(exc), file=sys.stderr)
            time.sleep(POLL_SECONDS)

if __name__ == "__main__":
    main()
