import hashlib
import importlib.util
import io
import os
import tempfile
import unittest
import zipfile
from pathlib import Path

TMP = tempfile.TemporaryDirectory()
os.environ["RELAY_DATA_DIR"] = str(Path(TMP.name) / "relay")
os.environ["RELAY_USER_TOKEN"] = "u" * 48
os.environ["RELAY_WORKER_TOKEN"] = "w" * 48
MODULE = Path(__file__).resolve().parents[1] / "app.py"
spec = importlib.util.spec_from_file_location("relay_app", MODULE)
relay = importlib.util.module_from_spec(spec)
spec.loader.exec_module(relay)

class RelayTests(unittest.TestCase):
    def test_valid_pptx_package(self):
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w") as archive:
            archive.writestr("ppt/presentation.xml", "<presentation/>")
        self.assertTrue(relay.valid_pptx(stream.getvalue()))

    def test_invalid_zip_rejected(self):
        self.assertFalse(relay.valid_pptx(b"not-a-pptx"))

    def test_database_initializes(self):
        with relay.connect() as conn:
            row = conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='jobs'").fetchone()
        self.assertIsNotNone(row)

    def test_separate_credentials_required(self):
        from fastapi import HTTPException
        with self.assertRaises(HTTPException):
            relay.user_auth("Bearer " + "w" * 48)
        with self.assertRaises(HTTPException):
            relay.worker_auth("Bearer " + "u" * 48)

    def test_api_does_not_expose_filesystem_root_in_public_job(self):
        sample = {"id": "abc", "filename": "lesson.pptx", "status": "QUEUED",
                  "progress": 0, "message": "", "created": 1, "updated": 1,
                  "owner": "secret", "payload": "private"}
        result = relay.public(sample)
        self.assertNotIn("owner", result)
        self.assertNotIn("payload", result)

if __name__ == "__main__":
    unittest.main()
