import hashlib
import importlib.util
import io
import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch

MODULE = Path(__file__).resolve().parents[1] / "windows_worker.py"
WORKDIR = tempfile.TemporaryDirectory(prefix="worker-test-")
os.environ.setdefault("RELAY_URL", "https://relay.invalid")
os.environ.setdefault("RELAY_WORKER_TOKEN", "r" * 48)
os.environ.setdefault("VIDEO_LOCAL_BRIDGE_URL", "http://127.0.0.1:8765")
os.environ.setdefault("VIDEO_LOCAL_BRIDGE_TOKEN", "l" * 48)
os.environ["VIDEO_WORKER_WORKDIR"] = WORKDIR.name
spec = importlib.util.spec_from_file_location("windows_worker_under_test", MODULE)
worker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(worker)


class CaptureHandler(BaseHTTPRequestHandler):
    received = b""
    headers_seen = {}

    def do_PUT(self):
        length = int(self.headers["Content-Length"])
        type(self).received = self.rfile.read(length)
        type(self).headers_seen = dict(self.headers)
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"ok":true}')

    def log_message(self, *_args):
        pass


class WorkerStreamingTests(unittest.TestCase):
    @classmethod
    def tearDownClass(cls):
        WORKDIR.cleanup()

    def test_worker_process_lifecycle_and_source_integrity(self):
        import zipfile
        from urllib.parse import urlsplit, parse_qs
        source = b"synthetic source fixture"
        jid = "test-job"
        job = {"job_id": jid, "lease_id": "lease", "filename": "lesson.pptx",
               "download_path": "/source", "payload": {
                   "size_bytes": len(source), "sha256": hashlib.sha256(source).hexdigest(),
                   "narration": {}, "alignment_decisions": [], "storyboard": [],
                   "tts_provider": "local"}}
        calls = []
        delivered = []

        def download(url, token, destination, **kwargs):
            Path(destination).write_bytes(source if "/source?" in url else b"QA fixture")

        def upload(url, token, path, content_type, **kwargs):
            parsed = urlsplit(url)
            if parsed.path == "/v1/uploads":
                self.assertEqual(Path(path).read_bytes(), source)
                self.assertEqual(parse_qs(parsed.query)["idempotency_key"], [jid+":source"])
                return b'{"upload_id":"up"}', {}
            self.assertTrue(parsed.path.endswith("/artifact"))
            self.assertEqual(parse_qs(parsed.query)["sha256"], [worker.sha256_file(path)])
            with zipfile.ZipFile(path) as archive:
                self.assertEqual(archive.read("qa.json"), b"QA fixture")
                self.assertEqual(archive.read("lesson.mp4"), b"QA fixture")
                report = json.loads(archive.read("worker_video_qa.json"))
                self.assertEqual(report["pedagogical_qa"], "REVIEW_REQUIRED")
                self.assertTrue(report["videos"][0]["analysis"]["decode_passed"])
            delivered.append(True)
            return b'{}', {}

        def api(url, token, method="GET", data=None, **kwargs):
            path = urlsplit(url).path
            calls.append(path)
            if path.endswith("/heartbeat") or path.endswith("/complete") or path.endswith("/fail"):
                return {}
            if path.endswith("/prepare"):
                self.assertEqual(data["idempotency_key"], jid+":prepare")
                return {"job_id":"prep"}
            if path.endswith("/render"):
                self.assertEqual(data["idempotency_key"], jid+":render")
                return {"job_id":"render"}
            if path.endswith("/artifacts"):
                return {"artifacts":[{"name":"qa.json","download":"/qa"}, {"name":"lesson.mp4","download":"/video"}]}
            if path.endswith("/prep"):
                return {"status":"PREPARE_COMPLETE"}
            if path.endswith("/render") and method == "GET":
                return {"status":"RENDERED_UNVERIFIED"}
            raise AssertionError(path)

        def dispatch(url, token, method="GET", data=None, **kwargs):
            if urlsplit(url).path == "/v1/jobs/render" and method == "GET":
                return {"status":"RENDERED_UNVERIFIED"}
            return api(url, token, method, data, **kwargs)

        with patch.object(worker, "download_to_file", side_effect=download), \
             patch.object(worker, "upload_file", side_effect=upload), \
             patch.object(worker, "json_request", side_effect=dispatch), \
             patch.object(worker, "probe_video", return_value={}), \
             patch.object(worker, "analyze_video_quality", return_value={"decode_passed":True}), \
             patch.object(worker, "measure_audio_loudness", return_value={"review_required":False}), \
             patch.object(worker, "HEARTBEAT_SECONDS", 3600):
            worker.process(job)
            self.assertEqual(delivered, [True])
            self.assertTrue(any(x.endswith("/complete") for x in calls))
            self.assertFalse(any(x.endswith("/fail") for x in calls))
            calls.clear()
            job["payload"]["sha256"] = "0"*64
            with self.assertRaisesRegex(RuntimeError, "SHA-256 mismatch"):
                worker.process(job)
            self.assertEqual(delivered, [True])
            self.assertTrue(any(x.endswith("/fail") for x in calls))
            self.assertFalse(any(x.endswith("/prepare") for x in calls))
        self.assertEqual(list(worker.ROOT.glob("video-job-*")), [])

    def test_delivery_manifest_requires_mp4(self):
        with self.assertRaisesRegex(RuntimeError, "missing MP4"):
            worker.validate_delivery_manifest([{"name":"qa.json"}])
        self.assertIn("lesson.mp4", worker.validate_delivery_manifest(
            [{"name":"lesson.mp4"}, {"name":"qa.json"}]))

    def test_delivery_manifest_rejects_duplicate_names(self):
        with self.assertRaisesRegex(RuntimeError, "Duplicate"):
            worker.validate_delivery_manifest(
                [{"name":"lesson.mp4"}, {"name":"LESSON.MP4"}])

    def test_probe_video_rejects_missing_audio_and_wrong_resolution(self):
        from types import SimpleNamespace
        metadata = {"format":{"duration":"12.5"}, "streams":[
            {"codec_type":"video","width":1920,"height":1080},
            {"codec_type":"audio"}]}
        with patch.object(worker.shutil, "which", return_value="ffprobe"), \
             patch.object(worker.subprocess, "run") as run:
            run.side_effect = lambda *a, **k: SimpleNamespace(stdout=json.dumps(metadata))
            self.assertEqual(worker.probe_video(Path("fixture.mp4"))["duration_seconds"], 12.5)
            metadata["streams"].pop()
            with self.assertRaisesRegex(RuntimeError, "missing audio"):
                worker.probe_video(Path("fixture.mp4"))
            metadata["streams"][0]["width"] = 1280
            with self.assertRaisesRegex(RuntimeError, "1920x1080"):
                worker.probe_video(Path("fixture.mp4"))

    def test_probe_video_requires_ffprobe(self):
        with patch.dict(worker.os.environ, {"VIDEO_FFPROBE_PATH":""}), \
             patch.object(worker.shutil, "which", return_value=None):
            with self.assertRaisesRegex(RuntimeError, "FFprobe is required"):
                worker.probe_video(Path("fixture.mp4"))

    def test_ffmpeg_analysis_flags_black_and_silent_intervals(self):
        from types import SimpleNamespace
        log = ("black_start:1 black_end:4 black_duration:3\n"
               "silence_start: 8\nsilence_end: 14 | silence_duration: 6\n")
        with patch.dict(worker.os.environ, {"VIDEO_FFMPEG_PATH":""}), \
             patch.object(worker.shutil, "which", return_value="ffmpeg"), \
             patch.object(worker.subprocess, "run", return_value=SimpleNamespace(stderr=log)):
            result = worker.analyze_video_quality(Path("fixture.mp4"))
        self.assertTrue(result["decode_passed"])
        self.assertTrue(result["review_required"])
        self.assertEqual(result["black_intervals"][0]["duration"], 3)
        self.assertEqual(result["silent_intervals"][0]["duration"], 6)

    def test_ffmpeg_analysis_rejects_decode_failure(self):
        with patch.dict(worker.os.environ, {"VIDEO_FFMPEG_PATH":""}), \
             patch.object(worker.shutil, "which", return_value="ffmpeg"), \
             patch.object(worker.subprocess, "run", side_effect=worker.subprocess.CalledProcessError(1, "ffmpeg")):
            with self.assertRaisesRegex(RuntimeError, "full decode failed"):
                worker.analyze_video_quality(Path("fixture.mp4"))

    def test_loudness_measurement_flags_low_volume_and_high_peak(self):
        from types import SimpleNamespace
        log = json.dumps({"input_i":"-23.2","input_tp":"-0.4","input_lra":"4.0"})
        with patch.dict(worker.os.environ, {"VIDEO_FFMPEG_PATH":""}), \
             patch.object(worker.shutil, "which", return_value="ffmpeg"), \
             patch.object(worker.subprocess, "run", return_value=SimpleNamespace(stderr=log)):
            report = worker.measure_audio_loudness(Path("fixture.mp4"))
        self.assertEqual(report["integrated_lufs"], -23.2)
        self.assertEqual(report["review_flags"], ["loudness_low", "true_peak_high"])

    def test_loudness_measurement_handles_silent_audio(self):
        from types import SimpleNamespace
        log = json.dumps({"input_i":"-inf","input_tp":"-inf","input_lra":"0.0"})
        with patch.dict(worker.os.environ, {"VIDEO_FFMPEG_PATH":""}), \
             patch.object(worker.shutil, "which", return_value="ffmpeg"), \
             patch.object(worker.subprocess, "run", return_value=SimpleNamespace(stderr=log)):
            report = worker.measure_audio_loudness(Path("fixture.mp4"))
        self.assertIsNone(report["integrated_lufs"])
        self.assertIn("audio_level_unmeasurable", report["review_flags"])
        json.dumps(report, allow_nan=False)

    def test_relay_url_requires_https(self):
        for url in ("http://relay.example.com", "relay.example.com", "ftp://relay.example.com"):
            with self.assertRaises(ValueError):
                worker.validate_relay_url(url)

    def test_relay_url_rejects_embedded_credentials_query_and_fragment(self):
        for url in (
            "https://user:pass@relay.example.com",
            "https://relay.example.com?token=secret",
            "https://relay.example.com/#fragment",
        ):
            with self.assertRaises(ValueError):
                worker.validate_relay_url(url)

    def test_relay_url_accepts_https_base_path(self):
        self.assertEqual(worker.validate_relay_url("https://relay.example.com/api/"),
                         "https://relay.example.com/api")

    def test_wait_job_aborts_immediately_when_lease_is_lost(self):
        event = threading.Event()
        event.set()
        with self.assertRaisesRegex(RuntimeError, "lease lost"):
            worker.wait_job("local-job", {"COMPLETE"}, timeout=10, abort_event=event)
    def test_download_to_file_reads_in_bounded_chunks(self):
        payload = b"lesson-pptx" * 500000

        class FakeResponse:
            headers = {}
            def __init__(self):
                self.stream = io.BytesIO(payload)
                self.max_read = 0
            def __enter__(self):
                return self
            def __exit__(self, *_args):
                return False
            def read(self, size=-1):
                self.max_read = max(self.max_read, size)
                return self.stream.read(size)

        fake = FakeResponse()
        destination = Path(WORKDIR.name) / "downloaded.pptx"
        with patch.object(worker.urllib.request, "urlopen", return_value=fake):
            worker.download_to_file("https://relay.invalid/source", "token", destination)
        self.assertEqual(destination.read_bytes(), payload)
        self.assertLessEqual(fake.max_read, worker.CHUNK_SIZE)

    def test_upload_file_streams_exact_bytes_and_auth_headers(self):
        payload = b"large-render-output" * 100000
        source = Path(WORKDIR.name) / "upload.zip"
        source.write_bytes(payload)
        server = HTTPServer(("127.0.0.1", 0), CaptureHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = "http://127.0.0.1:" + str(server.server_port) + "/artifact?job=abc"
            body, _ = worker.upload_file(url, "secret-token", source, "application/zip", method="PUT")
            self.assertEqual(body, b'{"ok":true}')
            self.assertEqual(CaptureHandler.received, payload)
            self.assertEqual(CaptureHandler.headers_seen["Authorization"], "Bearer secret-token")
            self.assertEqual(CaptureHandler.headers_seen["Content-Type"], "application/zip")
            self.assertEqual(CaptureHandler.headers_seen["Content-Length"], str(len(payload)))
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_sha256_file_matches_standard_digest(self):
        payload = b"sha-check" * 400000
        source = Path(WORKDIR.name) / "digest.bin"
        source.write_bytes(payload)
        self.assertEqual(worker.sha256_file(source), hashlib.sha256(payload).hexdigest())

    def test_archive_name_rejects_path_traversal(self):
        for name in ("../escape.mp4", "/root.mp4", "folder/../../escape.mp4"):
            with self.assertRaises(ValueError):
                worker.safe_archive_name(name)

    def test_archive_name_normalizes_windows_separators(self):
        self.assertEqual(worker.safe_archive_name("video\\lesson.mp4"), "video/lesson.mp4")



    def test_local_bridge_url_rejects_non_loopback_hosts(self):
        for url in ("http://192.0.2.10:8765", "https://bridge.example.com", "http://user:pass@127.0.0.1:8765"):
            with self.assertRaises(ValueError):
                worker.validate_local_bridge_url(url)

    def test_local_bridge_url_accepts_loopback_addresses(self):
        self.assertEqual(worker.validate_local_bridge_url("http://127.0.0.1:8765/"), "http://127.0.0.1:8765")
        self.assertEqual(worker.validate_local_bridge_url("http://localhost:8765"), "http://localhost:8765")
        self.assertEqual(worker.validate_local_bridge_url("http://[::1]:8765"), "http://[::1]:8765")

    def test_bridge_health_requires_authenticated_ready_runner(self):
        class FakeResponse:
            def __init__(self, value):
                self.value = value
            def __enter__(self):
                return self
            def __exit__(self, *_args):
                return False
            def read(self):
                return json.dumps(self.value).encode("utf-8")

        captured = {}
        def fake_urlopen(req, timeout=0):
            captured["url"] = req.full_url
            captured["authorization"] = req.get_header("Authorization")
            captured["timeout"] = timeout
            return FakeResponse({"status": "ok", "runner_exists": True, "bind": "127.0.0.1"})

        with patch.object(worker.urllib.request, "urlopen", side_effect=fake_urlopen):
            with patch.object(worker, "LOCAL", "http://127.0.0.1:8765"):
                health = worker.check_bridge_ready(timeout=3)
        self.assertEqual(health["status"], "ok")
        self.assertEqual(captured["url"], "http://127.0.0.1:8765/health")
        self.assertEqual(captured["authorization"], "Bearer " + worker.LOCAL_TOKEN)
        self.assertEqual(captured["timeout"], 3)

    def test_bridge_health_rejects_missing_runner(self):
        class FakeResponse:
            def __enter__(self):
                return self
            def __exit__(self, *_args):
                return False
            def read(self):
                return b'{"status":"ok","runner_exists":false,"bind":"127.0.0.1"}'

        with patch.object(worker.urllib.request, "urlopen", return_value=FakeResponse()):
            with patch.object(worker, "LOCAL", "http://127.0.0.1:8765"):
                with self.assertRaisesRegex(RuntimeError, "runner is missing"):
                    worker.check_bridge_ready()

    def test_bridge_health_rejects_unexpected_bind(self):
        class FakeResponse:
            def __enter__(self):
                return self
            def __exit__(self, *_args):
                return False
            def read(self):
                return b'{"status":"ok","runner_exists":true,"bind":"0.0.0.0"}'

        with patch.object(worker.urllib.request, "urlopen", return_value=FakeResponse()):
            with patch.object(worker, "LOCAL", "http://127.0.0.1:8765"):
                with self.assertRaisesRegex(RuntimeError, "unexpected network bind"):
                    worker.check_bridge_ready()

    def test_progress_reporter_is_monotonic_and_thread_safe_snapshot(self):
        reporter = worker.ProgressReporter(5, "Downloading")
        self.assertEqual(reporter.snapshot(), (5, "Downloading"))
        self.assertEqual(reporter.set(3, "Late update"), (5, "Late update"))
        self.assertEqual(reporter.set(40, "Rendering"), (40, "Rendering"))
        self.assertEqual(reporter.set(120, "Finalizing"), (99, "Finalizing"))
        self.assertEqual(reporter.set(-10, "Clamped"), (99, "Clamped"))
        self.assertEqual(reporter.snapshot()[0], 99)

    def test_progress_reporter_limits_message_length(self):
        reporter = worker.ProgressReporter()
        reporter.set(10, "x" * 400)
        self.assertEqual(len(reporter.snapshot()[1]), 240)

    def test_worker_heartbeat_interval_is_not_too_frequent(self):
        self.assertGreaterEqual(worker.HEARTBEAT_SECONDS, 5)

    def test_worker_progress_reports_distinct_production_stages(self):
        source = MODULE.read_text(encoding="utf-8")
        for stage in (
            "Downloading PowerPoint",
            "Uploading PowerPoint to local engine",
            "Preparing narration and storyboard",
            "Starting video rendering",
            "Rendering slides, narration and animations",
            "Collecting video and QA artifacts",
            "Verifying and uploading video bundle",
            "Video bundle uploaded; finalizing delivery",
        ):
            self.assertIn(stage, source)


    def test_worker_uses_stable_phase_idempotency_keys(self):
        source = MODULE.read_text(encoding="utf-8")
        self.assertIn('"idempotency_key": jid + ":prepare"', source)
        self.assertIn('"idempotency_key": jid + ":render"', source)

    def test_worker_treats_interrupted_local_jobs_as_terminal(self):
        source = MODULE.read_text(encoding="utf-8")
        self.assertIn('"PREPARE_COMPLETE", "INCOMPLETE", "INTERRUPTED"', source)
        self.assertIn('"RENDERED_UNVERIFIED", "INCOMPLETE", "INTERRUPTED"', source)


    def test_worker_uses_stable_source_upload_idempotency_key(self):
        source = MODULE.read_text(encoding="utf-8")
        self.assertIn('"idempotency_key": jid + ":source"', source)

if __name__ == "__main__":
    unittest.main()
