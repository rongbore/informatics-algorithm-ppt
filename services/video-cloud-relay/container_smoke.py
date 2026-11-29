"""Exercise the actual HTTP relay inside its production container, without TTS."""
import hashlib
import io
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile

BASE = os.environ.get("SMOKE_URL", "http://127.0.0.1:18080")
USER = os.environ["RELAY_USER_TOKEN"]
WORKER = os.environ["RELAY_WORKER_TOKEN"]


def call(path, token=None, method="GET", body=None, expected=200, headers=None):
    headers = dict(headers or {})
    if token:
        headers["Authorization"] = "Bearer " + token
    if isinstance(body, dict):
        headers["Content-Type"] = "application/json"
        body = json.dumps(body).encode()
    request = urllib.request.Request(BASE + path, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            assert response.status == expected, (path, response.status)
            return response.read()
    except urllib.error.HTTPError as error:
        if error.code != expected:
            raise
        return error.read()


def obj(*args, **kwargs):
    return json.loads(call(*args, **kwargs))


def archive(name, data):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as z:
        z.writestr(name, data)
    return stream.getvalue()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def main():
    deadline = time.monotonic() + 60
    while True:
        try:
            assert obj("/ready")["status"] == "ready"
            break
        except (OSError, AssertionError):
            if time.monotonic() >= deadline:
                raise
            time.sleep(2)

    source = archive("ppt/presentation.xml", "<presentation/>")
    body = dict(filename="lesson.pptx", size_bytes=len(source),
                sha256=digest(source), consent_to_relay_storage=True,
                tts_provider="local", narration={}, alignment_decisions=[],
                storyboard=[], idempotency_key="container-smoke-test-001")
    call("/v1/jobs", WORKER, "POST", body, expected=401)
    job = obj("/v1/jobs", USER, "POST", body, expected=201)
    jid = job["job_id"]
    path = "/v1/jobs/" + jid
    assert obj("/v1/jobs", USER, "POST", body, expected=201)["job_id"] == jid
    call("/v1/jobs", USER, "POST", dict(body, filename="other.pptx"), expected=409)

    status = obj(path + "/upload/status", USER)
    chunk_size = status["chunk_size_bytes"]
    for index, start in enumerate(range(0, len(source), chunk_size)):
        chunk = source[start:start + chunk_size]
        call(path + "/upload/chunks/" + str(index), USER, "PUT", chunk,
             headers={"X-Chunk-SHA256": digest(chunk)})
    assert obj(path + "/upload/complete", USER, "POST", {})["status"] == "QUEUED"

    worker_id = "container-smoke-worker"
    claim = obj("/v1/worker/jobs/claim?worker_id=" + worker_id, WORKER, "POST", {})["job"]
    assert claim["job_id"] == jid
    query = urllib.parse.urlencode(dict(worker_id=worker_id, lease_id=claim["lease_id"]))
    worker_path = "/v1/worker/jobs/" + jid
    assert call(worker_path + "/source?" + query, WORKER) == source
    obj(worker_path + "/heartbeat?" + query + "&progress=45", WORKER, "POST", {})
    # A synthetic ZIP verifies transport, not MP4 rendering or pedagogical QA.
    bundle = archive("smoke.txt", "transport fixture only")
    call(worker_path + "/artifact?" + query + "&sha256=" + digest(bundle),
         WORKER, "PUT", bundle)
    obj(worker_path + "/heartbeat?" + query + "&progress=99", WORKER, "POST", {})
    obj(worker_path + "/complete?" + query, WORKER, "POST", {})
    assert obj(path, USER)["status"] == "DELIVERABLE_READY"
    assert call(path + "/artifacts", USER) == bundle
    print("Relay container HTTP lifecycle passed; no real rendering or TTS was performed.")


if __name__ == "__main__":
    main()
