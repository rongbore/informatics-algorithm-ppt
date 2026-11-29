import hashlib
import http.client
import json
import os
import sys
import math
import subprocess
import shutil
import tempfile
import time
import threading
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath

RELAY = os.environ["RELAY_URL"].rstrip("/")
WORKER_TOKEN = os.environ["RELAY_WORKER_TOKEN"]
WORKER_ID = os.environ.get("VIDEO_WORKER_ID", "windows-video-worker-01")
LOCAL = os.environ.get("VIDEO_LOCAL_BRIDGE_URL", "http://127.0.0.1:8765").rstrip("/")
LOCAL_TOKEN = os.environ["VIDEO_LOCAL_BRIDGE_TOKEN"]
POLL_SECONDS = int(os.environ.get("VIDEO_WORKER_POLL_SECONDS", "8"))
ROOT = Path(os.environ.get("VIDEO_WORKER_WORKDIR", "./worker-data")).resolve()
ROOT.mkdir(parents=True, exist_ok=True)
CHUNK_SIZE = 1024 * 1024
HEARTBEAT_SECONDS = max(5, int(os.environ.get("VIDEO_WORKER_HEARTBEAT_SECONDS", "30")))


def validate_relay_url(url=RELAY):
    """Never send the worker bearer token to an unencrypted relay endpoint."""
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        raise ValueError("RELAY_URL must be an absolute HTTPS URL")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("RELAY_URL must not contain credentials, query parameters or fragments")
    try:
        _ = parsed.port
    except ValueError as exc:
        raise ValueError("RELAY_URL contains an invalid port") from exc
    return url.rstrip("/")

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


def download_to_file(url, token, destination, timeout=900):
    """Download a response to disk in bounded blocks instead of buffering it in RAM."""
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + token})
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with urllib.request.urlopen(req, timeout=timeout) as response:
        with destination.open("wb") as output:
            while True:
                block = response.read(CHUNK_SIZE)
                if not block:
                    break
                output.write(block)
    return destination


def upload_file(url, token, source, content_type, method="PUT", timeout=1800):
    """Upload a file with Content-Length using bounded reads and HTTP(S)."""
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("File upload URL must be an absolute HTTP(S) URL")
    source = Path(source)
    length = source.stat().st_size
    target = urllib.parse.urlunsplit(("", "", parsed.path or "/", parsed.query, ""))
    connection_type = http.client.HTTPSConnection if parsed.scheme == "https" else http.client.HTTPConnection
    connection = connection_type(parsed.hostname, parsed.port, timeout=timeout)
    try:
        connection.putrequest(method, target)
        connection.putheader("Authorization", "Bearer " + token)
        connection.putheader("Content-Type", content_type)
        connection.putheader("Content-Length", str(length))
        connection.putheader("Connection", "close")
        connection.endheaders()
        with source.open("rb") as stream:
            while True:
                block = stream.read(CHUNK_SIZE)
                if not block:
                    break
                connection.send(block)
        response = connection.getresponse()
        body = response.read()
        if response.status < 200 or response.status >= 300:
            raise urllib.error.HTTPError(url, response.status, response.reason, response.headers, None)
        return body, response.headers
    finally:
        connection.close()


def sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        while True:
            block = stream.read(CHUNK_SIZE)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def safe_archive_name(name):
    """Reject absolute or traversal paths before adding a bridge artifact to ZIP."""
    normalized = str(name).replace("\\", "/")
    path = PurePosixPath(normalized)
    if not normalized or path.is_absolute() or any(part in ("", ".", "..") for part in path.parts):
        raise ValueError("Unsafe artifact name in local bridge response")
    return path.as_posix()



def probe_video(path):
    """Fail closed when a delivery is missing readable 1080p video or audio."""
    executable = os.environ.get("VIDEO_FFPROBE_PATH") or shutil.which("ffprobe")
    if not executable:
        raise RuntimeError("FFprobe is required for video delivery")
    try:
        result = subprocess.run(
            [executable, "-v", "error", "-show_format", "-show_streams",
             "-of", "json", str(path)],
            capture_output=True, text=True, timeout=60, check=True)
        metadata = json.loads(result.stdout)
        streams = metadata.get("streams", [])
        video = [x for x in streams if x.get("codec_type") == "video"
                 and not x.get("disposition", {}).get("attached_pic", 0)]
        audio = [x for x in streams if x.get("codec_type") == "audio"]
        duration = float(metadata.get("format", {}).get("duration", 0))
    except (OSError, subprocess.SubprocessError, ValueError, TypeError) as exc:
        raise RuntimeError("FFprobe could not inspect video") from exc
    if not video or not any(x.get("width") == 1920 and x.get("height") == 1080 for x in video):
        raise RuntimeError("Delivery video must contain a 1920x1080 stream")
    if not audio:
        raise RuntimeError("Delivery video is missing audio")
    if not math.isfinite(duration) or duration <= 0:
        raise RuntimeError("Delivery video has invalid duration")
    return {"width": 1920, "height": 1080, "duration_seconds": duration,
            "audio_tracks": len(audio)}


def analyze_video_quality(path):
    """Decode the primary video/audio streams and flag black/silent intervals."""
    import re
    executable = os.environ.get("VIDEO_FFMPEG_PATH") or shutil.which("ffmpeg")
    if not executable:
        raise RuntimeError("FFmpeg is required for video quality checks")
    try:
        result = subprocess.run(
            [executable, "-nostdin", "-hide_banner", "-nostats", "-loglevel", "info",
             "-xerror", "-i", str(path), "-map", "0:V:0", "-map", "0:a:0",
             "-vf", "blackdetect=d=2:pix_th=0.10",
             "-af", "silencedetect=n=-45dB:d=5", "-f", "null", "-"],
            capture_output=True, text=True, errors="replace", timeout=7200, check=True)
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError("FFmpeg full decode failed or timed out") from exc
    black = []
    silence = []
    silence_start = None
    number = r"(-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)"
    for line in result.stderr.splitlines():
        match = re.search(r"black_start:" + number + r"\s+black_end:" + number + r"\s+black_duration:" + number, line)
        if match:
            black.append(dict(start=float(match[1]), end=float(match[2]), duration=float(match[3])))
        match = re.search(r"silence_start:\s*" + number, line)
        if match:
            silence_start = float(match[1])
        match = re.search(r"silence_end:\s*" + number + r"\s*\|\s*silence_duration:\s*" + number, line)
        if match:
            end, duration = float(match[1]), float(match[2])
            silence.append(dict(start=silence_start if silence_start is not None else end-duration,
                                end=end, duration=duration))
            silence_start = None
    return {"decode_passed": True, "black_intervals": black, "silent_intervals": silence,
            "unclosed_silence_start": silence_start,
            "review_required": bool(black or silence or silence_start is not None),
            "thresholds": {"black_min_seconds": 2, "silence_min_seconds": 5, "silence_db": -45}}


def measure_audio_loudness(path):
    """Measure integrated loudness, true peak and loudness range without altering audio."""
    executable = os.environ.get("VIDEO_FFMPEG_PATH") or shutil.which("ffmpeg")
    if not executable:
        raise RuntimeError("FFmpeg is required for audio loudness checks")
    try:
        result = subprocess.run(
            [executable, "-nostdin", "-hide_banner", "-nostats", "-v", "info",
             "-xerror", "-i", str(path), "-map", "0:a:0", "-vn",
             "-af", "loudnorm=I=-16:TP=-1:LRA=11:print_format=json",
             "-f", "null", "-"], capture_output=True, text=True,
            errors="replace", timeout=7200, check=True)
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError("FFmpeg loudness measurement failed") from exc
    # FFmpeg writes the loudnorm JSON block to stderr after processing.
    import re
    measured = None
    for block in reversed(re.findall(r"\{[^{}]*\}", result.stderr)):
        try:
            candidate = json.loads(block)
        except ValueError:
            continue
        if all(key in candidate for key in ("input_i", "input_tp", "input_lra")):
            measured = candidate
            break
    if measured is None:
        raise RuntimeError("FFmpeg loudness measurement missing")
    values = {}
    for field, key in (("integrated_lufs", "input_i"),
                       ("true_peak_dbtp", "input_tp"), ("range_lu", "input_lra")):
        try:
            value = float(measured[key])
        except (ValueError, TypeError) as exc:
            raise RuntimeError("Invalid FFmpeg loudness measurement") from exc
        values[field] = value if math.isfinite(value) else None
    flags = []
    level = values["integrated_lufs"]
    peak = values["true_peak_dbtp"]
    if level is None or peak is None:
        flags.append("audio_level_unmeasurable")
    if level is not None and level < -19:
        flags.append("loudness_low")
    if level is not None and level > -13:
        flags.append("loudness_high")
    if peak is not None and peak > -1:
        flags.append("true_peak_high")
    return {**values, "target_lufs": -16, "target_peak_dbtp": -1,
            "review_flags": flags, "review_required": bool(flags)}


def validate_delivery_manifest(rows):
    """Require an MP4 entry and unique artifact names before packaging."""
    if not isinstance(rows, list) or not rows:
        raise RuntimeError("Empty delivery manifest")
    names = set()
    video_found = False
    for row in rows:
        name = safe_archive_name(row["name"])
        folded = name.casefold()
        if folded in names:
            raise RuntimeError("Duplicate delivery artifact name")
        names.add(folded)
        if folded.endswith(".mp4"):
            video_found = True
    if not video_found:
        raise RuntimeError("Delivery manifest is missing MP4")
    return names


def validate_local_bridge_url(url=LOCAL):
    """Only send the local bridge token to a loopback address."""
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("VIDEO_LOCAL_BRIDGE_URL must be an absolute HTTP(S) loopback URL")
    if parsed.username or parsed.password:
        raise ValueError("VIDEO_LOCAL_BRIDGE_URL must not contain embedded credentials")
    host = parsed.hostname.lower()
    is_loopback = host == "localhost"
    if not is_loopback:
        try:
            import ipaddress
            is_loopback = ipaddress.ip_address(host).is_loopback
        except ValueError:
            is_loopback = False
    if not is_loopback:
        raise ValueError("VIDEO_LOCAL_BRIDGE_URL must resolve directly to localhost or a loopback IP")
    return url.rstrip("/")


def check_bridge_ready(timeout=5):
    """Authenticate to the local bridge and ensure the rendering runner exists."""
    base = validate_local_bridge_url()
    req = urllib.request.Request(
        base + "/health",
        headers={"Authorization": "Bearer " + LOCAL_TOKEN},
        method="GET"
    )
    with urllib.request.urlopen(req, timeout=timeout) as response:
        health = json.loads(response.read().decode("utf-8"))
    if health.get("status") != "ok":
        raise RuntimeError("Local video bridge health check did not return status=ok")
    if health.get("runner_exists") is not True:
        raise RuntimeError("Local video engine runner is missing; refusing to claim video jobs")
    if health.get("bind") != "127.0.0.1":
        raise RuntimeError("Local video bridge reports an unexpected network bind")
    return health

def wait_job(job_id, terminal, timeout=7200, abort_event=None):
    end = time.time() + timeout
    while time.time() < end:
        if abort_event is not None and abort_event.is_set():
            raise RuntimeError("Worker lease lost while waiting for local video job")
        state = json_request(LOCAL + "/v1/jobs/" + job_id, LOCAL_TOKEN)
        if abort_event is not None and abort_event.is_set():
            raise RuntimeError("Worker lease lost while waiting for local video job")
        if state.get("status") in terminal:
            return state
        time.sleep(3)
    raise TimeoutError("Local video engine job timed out")



class ProgressReporter:
    """Thread-safe, monotonic stage progress shared by the job and lease heartbeat."""
    def __init__(self, progress=0, message="Waiting"):
        self._lock = threading.Lock()
        self._progress = max(0, min(99, int(progress)))
        self._message = str(message)[:240]

    def set(self, progress, message):
        with self._lock:
            value = max(self._progress, min(99, max(0, int(progress))))
            self._progress = value
            self._message = str(message)[:240]
            return self._progress, self._message

    def snapshot(self):
        with self._lock:
            return self._progress, self._message


def process(job):
    jid, lease = job["job_id"], job["lease_id"]
    payload = job["payload"]
    lease_query = urllib.parse.urlencode({"lease_id": lease, "worker_id": WORKER_ID})
    stop_heartbeat = threading.Event()
    lease_lost = threading.Event()
    progress = ProgressReporter(1, "Worker started")

    def send_heartbeat():
        value, message = progress.snapshot()
        query = (RELAY + "/v1/worker/jobs/" + jid + "/heartbeat?" + lease_query +
                 "&progress=" + str(value) + "&message=" + urllib.parse.quote(message))
        json_request(query, WORKER_TOKEN, method="POST", data={})

    def update_progress(value, message):
        progress.set(value, message)
        if lease_lost.is_set():
            raise RuntimeError("Worker lease lost; refusing to continue")
        try:
            send_heartbeat()
        except Exception as exc:
            lease_lost.set()
            raise RuntimeError("Worker lease heartbeat failed") from exc

    def heartbeat_loop():
        while not stop_heartbeat.wait(HEARTBEAT_SECONDS):
            try:
                send_heartbeat()
            except Exception as exc:
                print("Lease heartbeat failed:", repr(exc), file=sys.stderr)
                lease_lost.set()
                return

    # Keep the lease alive throughout long phases; initial renewal is inside the guarded block.
    heartbeat_thread = threading.Thread(target=heartbeat_loop, daemon=True)
    heartbeat_thread.start()
    try:
        send_heartbeat()
        with tempfile.TemporaryDirectory(prefix="video-job-", dir=str(ROOT)) as temp_dir:
            work = Path(temp_dir)
            source_path = work / "source.pptx"
            update_progress(5, "Downloading PowerPoint")
            source_url = RELAY + job["download_path"] + "?" + lease_query
            download_to_file(source_url, WORKER_TOKEN, source_path, timeout=900)
            if source_path.stat().st_size != payload["size_bytes"]:
                raise RuntimeError("Downloaded PowerPoint size mismatch")
            if sha256_file(source_path) != payload["sha256"]:
                raise RuntimeError("Downloaded PowerPoint SHA-256 mismatch")

            update_progress(12, "Uploading PowerPoint to local engine")
            local_upload_url = LOCAL + "/v1/uploads?" + urllib.parse.urlencode({
                "filename": job["filename"],
                "idempotency_key": jid + ":source"
            })
            upload_result, _ = upload_file(
                local_upload_url, LOCAL_TOKEN, source_path,
                "application/vnd.openxmlformats-officedocument.presentationml.presentation",
                method="POST", timeout=900
            )
            upload_id = json.loads(upload_result.decode("utf-8"))["upload_id"]

            update_progress(20, "Preparing narration and storyboard")
            prepared = json_request(LOCAL + "/v1/jobs/prepare", LOCAL_TOKEN, "POST", {
                "upload_id": upload_id,
                "narration": payload["narration"],
                "tts_provider": payload.get("tts_provider", "local"),
                "idempotency_key": jid + ":prepare"
            })
            prep_state = wait_job(prepared["job_id"], {"PREPARE_COMPLETE", "INCOMPLETE", "INTERRUPTED"}, abort_event=lease_lost)
            if prep_state["status"] != "PREPARE_COMPLETE":
                raise RuntimeError("Local Prepare failed")
            update_progress(35, "Preparation complete")

            update_progress(40, "Starting video rendering")
            rendered = json_request(LOCAL + "/v1/jobs/render", LOCAL_TOKEN, "POST", {
                "prepare_job_id": prepared["job_id"],
                "alignment_decisions": payload["alignment_decisions"],
                "storyboard": payload["storyboard"],
                "idempotency_key": jid + ":render"
            })
            update_progress(45, "Rendering slides, narration and animations")
            render_state = wait_job(rendered["job_id"], {
                "COMPLETE", "QA_PASSED_REVIEW_REQUIRED", "APPROVED",
                "RENDERED_UNVERIFIED", "INCOMPLETE", "INTERRUPTED"
            }, abort_event=lease_lost)
            if render_state["status"] not in (
                "COMPLETE", "QA_PASSED_REVIEW_REQUIRED", "APPROVED", "RENDERED_UNVERIFIED"
            ):
                raise RuntimeError("Local Render failed")
            update_progress(75, "Video rendering complete")

            update_progress(80, "Collecting video and QA artifacts")
            rows = json_request(
                LOCAL + "/v1/jobs/" + rendered["job_id"] + "/artifacts", LOCAL_TOKEN
            )["artifacts"]
            names = validate_delivery_manifest(rows)
            quality_reports = []
            if "worker_video_qa.json" in names:
                raise RuntimeError("Reserved delivery artifact name")
            bundle = work / (jid + ".zip")
            with zipfile.ZipFile(bundle, "w", zipfile.ZIP_DEFLATED) as archive:
                for index, row in enumerate(rows):
                    if lease_lost.is_set():
                        raise RuntimeError("Worker lease lost; refusing artifact packaging")
                    artifact_path = work / ("artifact-" + str(index) + ".bin")
                    download_to_file(LOCAL + row["download"], LOCAL_TOKEN, artifact_path, timeout=900)
                    if artifact_path.stat().st_size == 0:
                        raise RuntimeError("Empty delivery artifact")
                    if row["name"].lower().endswith(".mp4"):
                        quality_reports.append({"name": row["name"],
                                                "metadata": probe_video(artifact_path),
                                                "analysis": analyze_video_quality(artifact_path),
                                                "loudness": measure_audio_loudness(artifact_path)})
                    archive.write(artifact_path, arcname=safe_archive_name(row["name"]))
                    artifact_path.unlink()
                archive.writestr("worker_video_qa.json", json.dumps({
                    "videos": quality_reports, "pedagogical_qa": "REVIEW_REQUIRED"
                }, ensure_ascii=False, indent=2))

            update_progress(90, "Verifying and uploading video bundle")
            digest = sha256_file(bundle)
            artifact_url = (
                RELAY + "/v1/worker/jobs/" + jid + "/artifact?" + lease_query + "&sha256=" + digest
            )
            upload_file(artifact_url, WORKER_TOKEN, bundle, "application/zip", method="PUT", timeout=1800)
            update_progress(99, "Video bundle uploaded; finalizing delivery")
            json_request(
                RELAY + "/v1/worker/jobs/" + jid + "/complete?" + lease_query,
                WORKER_TOKEN, "POST", {}
            )
            print("Completed job", jid, "bundle uploaded; temporary files cleaned")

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
    validate_relay_url()
    validate_local_bridge_url()
    while True:
        try:
            try:
                check_bridge_ready()
            except Exception as exc:
                print("Local video bridge is not ready; no jobs will be claimed:", repr(exc), file=sys.stderr)
                time.sleep(max(POLL_SECONDS, 15))
                continue

            result = json_request(RELAY + "/v1/worker/jobs/claim?" +
                                  urllib.parse.urlencode({"worker_id": WORKER_ID}),
                                  WORKER_TOKEN, method="POST", data={})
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
