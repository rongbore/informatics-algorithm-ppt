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


    def test_expired_worker_lease_is_rejected(self):
        from fastapi import HTTPException
        now = relay.time.time()
        with relay.connect() as conn:
            conn.execute("""INSERT INTO jobs(id,owner,filename,size_bytes,sha256,status,payload,
                worker_id,lease_id,lease_until,created,updated,idempotency_key)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                ("00000000-0000-0000-0000-000000000001","owner","x.pptx",1,"0"*64,
                 "CLAIMED","{}", "worker-a","lease-a",now-10,now,now,"lease-test-expired"))
            with self.assertRaises(HTTPException):
                relay.worker_job(conn, "00000000-0000-0000-0000-000000000001", "lease-a", "worker-a")

    def test_worker_lease_must_match_worker_and_lease_id(self):
        from fastapi import HTTPException
        now = relay.time.time()
        with relay.connect() as conn:
            conn.execute("""INSERT INTO jobs(id,owner,filename,size_bytes,sha256,status,payload,
                worker_id,lease_id,lease_until,created,updated,idempotency_key)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                ("00000000-0000-0000-0000-000000000002","owner","x.pptx",1,"0"*64,
                 "CLAIMED","{}", "worker-a","lease-a",now+60,now,now,"lease-test-valid"))
            row = relay.worker_job(conn, "00000000-0000-0000-0000-000000000002", "lease-a", "worker-a")
            self.assertEqual(row["worker_id"], "worker-a")
            with self.assertRaises(HTTPException):
                relay.worker_job(conn, "00000000-0000-0000-0000-000000000002", "wrong-lease", "worker-a")


    def test_expired_running_job_becomes_interrupted_not_requeued(self):
        now = relay.time.time()
        job_id = "00000000-0000-0000-0000-000000000003"
        with relay.connect() as conn:
            conn.execute("""INSERT INTO jobs(id,owner,filename,size_bytes,sha256,status,payload,
                worker_id,lease_id,lease_until,created,updated,idempotency_key)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (job_id,"owner","x.pptx",1,"0"*64,"RUNNING","{}",
                 "worker-a","lease-a",now-20,now,now,"expired-running-test"))
        result = relay.claim_job("worker-b", "Bearer " + "w"*48)
        self.assertIsNone(result["job"])
        with relay.connect() as conn:
            row = conn.execute("SELECT status FROM jobs WHERE id=?", (job_id,)).fetchone()
        self.assertEqual(row["status"], "INTERRUPTED")

    def test_failed_worker_job_endpoint_is_registered(self):
        paths = {route.path for route in relay.app.routes}
        self.assertIn("/v1/worker/jobs/{job_id}/fail", paths)


if __name__ == "__main__":
    unittest.main()
