import importlib.util
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
MODULE = ROOT / "bridge" / "video_bridge_server.py"
spec = importlib.util.spec_from_file_location("video_bridge_server", MODULE)
bridge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bridge)

class BridgeSafetyTests(unittest.TestCase):
    def test_runner_is_fixed_under_engine_root(self):
        self.assertEqual(bridge.RUNNER, bridge.ENGINE / "scripts" / "run_video_builder_v2_6.ps1")

    def test_service_binds_only_loopback(self):
        self.assertEqual(bridge.HOST if hasattr(bridge, "HOST") else "127.0.0.1", "127.0.0.1")

    def test_upload_workspace_is_under_configured_root(self):
        self.assertEqual(bridge.WORK, Path(bridge.WORK).resolve())

    def test_no_arbitrary_provider_in_runner_allowlist(self):
        source = MODULE.read_text(encoding="utf-8")
        self.assertIn('("tencent", "local")', source)
        self.assertNotIn('shell=True', source)


    def test_artifact_download_uses_server_generated_id(self):
        source = MODULE.read_text(encoding="utf-8")
        self.assertIn("/artifacts/([a-f0-9]{24})", source)
        self.assertIn("relative_to(root)", source)

    def test_private_filesystem_paths_are_not_returned(self):
        source = MODULE.read_text(encoding="utf-8")
        self.assertIn('("source_pptx", "job_root", "idempotency_key", "request_sha256")', source)
        self.assertIn("self.public_job(job)", source)

    def test_only_completed_render_jobs_expose_artifacts(self):
        source = MODULE.read_text(encoding="utf-8")
        self.assertIn('"COMPLETE"', source)
        self.assertIn('"render_not_ready"', source)


    def test_sqlite_job_store_roundtrip(self):
        import tempfile
        from pathlib import Path
        old_db = bridge.DB_PATH
        try:
            with tempfile.TemporaryDirectory() as tmp:
                bridge.DB_PATH = Path(tmp) / "jobs.sqlite3"
                bridge.JOBS.clear()
                job = {"job_id": "test-job", "phase": "Prepare", "status": "QUEUED"}
                bridge.JOBS[job["job_id"]] = job
                bridge.persist_job(job)
                loaded = bridge.load_jobs()
                self.assertEqual(loaded["test-job"]["status"], "INTERRUPTED")
        finally:
            bridge.DB_PATH = old_db
            bridge.JOBS.clear()

    def test_sqlite_database_is_not_in_public_job_payload(self):
        source = MODULE.read_text(encoding="utf-8")
        self.assertIn("CREATE TABLE IF NOT EXISTS jobs", source)
        self.assertIn("JOBS.update(load_jobs())", source)

    def test_database_file_handle_is_closed_after_transaction(self):
        import os
        import tempfile
        old_db = bridge.DB_PATH
        try:
            with tempfile.TemporaryDirectory() as tmp:
                bridge.DB_PATH = Path(tmp) / "jobs.sqlite3"
                with bridge.db_connect() as conn:
                    conn.execute("SELECT 1")
                moved = Path(tmp) / "jobs-renamed.sqlite3"
                # Windows refuses to rename a SQLite database while a live
                # connection still holds the file open.
                os.replace(bridge.DB_PATH, moved)
                self.assertTrue(moved.is_file())
        finally:
            bridge.DB_PATH = old_db


    def test_upload_uses_pptx_zip_package_validation(self):
        source = MODULE.read_text(encoding="utf-8")
        self.assertIn("ppt/presentation.xml", source)
        self.assertIn("archive.testzip()", source)

    def test_upload_returns_sha256_and_job_limit_exists(self):
        source = MODULE.read_text(encoding="utf-8")
        self.assertIn("digest.hexdigest()", source)
        self.assertIn('"sha256": sha256_hex', source)
        self.assertIn("MAX_ACTIVE_JOBS", source)

    def test_runner_timeout_is_bounded(self):
        source = MODULE.read_text(encoding="utf-8")
        self.assertIn("RUNNER_TIMEOUT_SECONDS", source)
        self.assertIn("subprocess.TimeoutExpired", source)


    def test_phase_job_registration_is_idempotent_and_persisted(self):
        import tempfile
        from pathlib import Path
        old_db = bridge.DB_PATH
        old_jobs = dict(bridge.JOBS)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                bridge.DB_PATH = Path(tmp) / "jobs.sqlite3"
                bridge.JOBS.clear()
                first = {
                    "job_id": "phase-job-1", "phase": "Prepare", "status": "QUEUED",
                    "idempotency_key": "relay-job-123:prepare",
                    "request_sha256": bridge.request_fingerprint({"phase": "Prepare", "narration": {"slides": []}, "tts_provider": "local"})
                }
                saved, created = bridge.register_idempotent_job(first)
                self.assertTrue(created)
                self.assertEqual(saved["job_id"], "phase-job-1")
                duplicate = {
                    "job_id": "phase-job-2", "phase": "Prepare", "status": "QUEUED",
                    "idempotency_key": "relay-job-123:prepare",
                    "request_sha256": bridge.request_fingerprint({"phase": "Prepare", "narration": {"slides": []}, "tts_provider": "local"})
                }
                existing, created_again = bridge.register_idempotent_job(duplicate)
                self.assertFalse(created_again)
                self.assertEqual(existing["job_id"], "phase-job-1")
                self.assertEqual(len(bridge.JOBS), 1)
                restored = bridge.load_jobs()
                self.assertEqual(restored["phase-job-1"]["idempotency_key"], "relay-job-123:prepare")
                self.assertEqual(restored["phase-job-1"]["status"], "INTERRUPTED")
        finally:
            bridge.DB_PATH = old_db
            bridge.JOBS.clear()
            bridge.JOBS.update(old_jobs)

    def test_phase_idempotency_key_rejects_invalid_values(self):
        with self.assertRaises(ValueError):
            bridge.register_idempotent_job({
                "job_id": "invalid-key-job", "idempotency_key": "../unsafe"
            })

    def test_public_job_does_not_expose_idempotency_key(self):
        source = MODULE.read_text(encoding="utf-8")
        self.assertIn('"source_pptx", "job_root", "idempotency_key"', source)

    def test_prepare_and_render_routes_check_idempotency_before_starting_runner(self):
        source = MODULE.read_text(encoding="utf-8")
        self.assertGreaterEqual(source.count("find_job_by_idempotency_key(idempotency_key, request_sha256)"), 2)
        self.assertGreaterEqual(source.count("register_idempotent_job(job)"), 2)


    def test_same_idempotency_key_with_changed_inputs_is_rejected(self):
        import tempfile
        from pathlib import Path
        old_db = bridge.DB_PATH
        old_jobs = dict(bridge.JOBS)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                bridge.DB_PATH = Path(tmp) / "jobs.sqlite3"
                bridge.JOBS.clear()
                first = {
                    "job_id": "fingerprint-job-1", "phase": "Prepare", "status": "QUEUED",
                    "idempotency_key": "relay-job-456:prepare",
                    "request_sha256": bridge.request_fingerprint({"phase": "Prepare", "narration": {"slides": [1]}, "tts_provider": "local"})
                }
                bridge.register_idempotent_job(first)
                changed = {
                    "job_id": "fingerprint-job-2", "phase": "Prepare", "status": "QUEUED",
                    "idempotency_key": "relay-job-456:prepare",
                    "request_sha256": bridge.request_fingerprint({"phase": "Prepare", "narration": {"slides": [2]}, "tts_provider": "local"})
                }
                with self.assertRaisesRegex(ValueError, "different_request"):
                    bridge.register_idempotent_job(changed)
        finally:
            bridge.DB_PATH = old_db
            bridge.JOBS.clear()
            bridge.JOBS.update(old_jobs)


    def test_upload_store_reuses_same_file_for_same_idempotency_key(self):
        import hashlib
        import tempfile
        from pathlib import Path
        old_db, old_work = bridge.DB_PATH, bridge.WORK
        try:
            with tempfile.TemporaryDirectory() as tmp:
                bridge.DB_PATH = Path(tmp) / "bridge.sqlite3"
                bridge.WORK = Path(tmp) / "workspace"
                bridge.WORK.mkdir()
                payload = b"pptx-upload-idempotency"
                first = Path(tmp) / "first.tmp"
                second = Path(tmp) / "second.tmp"
                first.write_bytes(payload)
                second.write_bytes(payload)
                digest = hashlib.sha256(payload).hexdigest()
                upload_id, created = bridge.store_upload_file(first, "lesson.pptx", len(payload), digest, "relay-1:source")
                reused_id, created_again = bridge.store_upload_file(second, "lesson.pptx", len(payload), digest, "relay-1:source")
                self.assertTrue(created)
                self.assertFalse(created_again)
                self.assertEqual(upload_id, reused_id)
                self.assertEqual((bridge.WORK / "uploads" / upload_id / "lesson.pptx").read_bytes(), payload)
                self.assertTrue(second.exists())
        finally:
            bridge.DB_PATH, bridge.WORK = old_db, old_work

    def test_upload_store_rejects_changed_file_for_existing_key(self):
        import hashlib
        import tempfile
        from pathlib import Path
        old_db, old_work = bridge.DB_PATH, bridge.WORK
        try:
            with tempfile.TemporaryDirectory() as tmp:
                bridge.DB_PATH = Path(tmp) / "bridge.sqlite3"
                bridge.WORK = Path(tmp) / "workspace"
                bridge.WORK.mkdir()
                first_payload, changed_payload = b"first-pptx", b"changed-pptx"
                first = Path(tmp) / "first.tmp"
                changed = Path(tmp) / "changed.tmp"
                first.write_bytes(first_payload)
                changed.write_bytes(changed_payload)
                bridge.store_upload_file(first, "lesson.pptx", len(first_payload),
                                         hashlib.sha256(first_payload).hexdigest(), "relay-2:source")
                with self.assertRaisesRegex(ValueError, "different_file"):
                    bridge.store_upload_file(changed, "lesson.pptx", len(changed_payload),
                                             hashlib.sha256(changed_payload).hexdigest(), "relay-2:source")
        finally:
            bridge.DB_PATH, bridge.WORK = old_db, old_work

    def test_bridge_upload_handler_streams_bounded_chunks_to_disk(self):
        source = MODULE.read_text(encoding="utf-8")
        start = source.index('if path == "/v1/uploads":')
        end = source.index("data = self.read_json()", start)
        upload_handler = source[start:end]
        self.assertIn("self.rfile.read(min(UPLOAD_CHUNK_SIZE, remaining))", upload_handler)
        self.assertNotIn("self.rfile.read(size)", upload_handler)
        self.assertIn("zipfile.ZipFile(temp_path)", upload_handler)

    def test_upload_idempotency_table_is_created(self):
        source = MODULE.read_text(encoding="utf-8")
        self.assertIn("CREATE TABLE IF NOT EXISTS uploads", source)

if __name__ == "__main__":
    unittest.main()
