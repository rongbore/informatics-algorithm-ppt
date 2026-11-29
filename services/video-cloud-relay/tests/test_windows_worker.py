import hashlib
import importlib.util
import io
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


if __name__ == "__main__":
    unittest.main()
