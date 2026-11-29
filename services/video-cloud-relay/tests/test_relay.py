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

    def test_runtime_config_rejects_invalid_upload_limits(self):
        old_max, old_chunk = relay.MAX_UPLOAD, relay.CHUNK_SIZE
        try:
            relay.MAX_UPLOAD, relay.CHUNK_SIZE = 100, 101
            with self.assertRaisesRegex(RuntimeError, "upload size"):
                relay.validate_runtime_config()
        finally:
            relay.MAX_UPLOAD, relay.CHUNK_SIZE = old_max, old_chunk

    def test_production_requires_separate_long_tokens(self):
        old_env, old_user, old_worker = relay.RELAY_ENV, relay.USER_TOKEN, relay.WORKER_TOKEN
        try:
            relay.RELAY_ENV = "production"
            relay.USER_TOKEN = "x" * 40
            relay.WORKER_TOKEN = "x" * 40
            with self.assertRaisesRegex(RuntimeError, "must be different"):
                relay.validate_runtime_config()
            relay.WORKER_TOKEN = "short"
            with self.assertRaisesRegex(RuntimeError, "at least 32"):
                relay.validate_runtime_config()
        finally:
            relay.RELAY_ENV, relay.USER_TOKEN, relay.WORKER_TOKEN = old_env, old_user, old_worker

    def test_health_and_readiness_routes_are_separate(self):
        paths = {route.path for route in relay.app.routes}
        self.assertIn("/health", paths)
        self.assertIn("/ready", paths)
        self.assertEqual(relay.health()["status"], "ok")
        self.assertEqual(relay.readiness()["status"], "ready")

    def test_chunk_stream_is_bounded_and_incrementally_hashed(self):
        import asyncio
        class FakeRequest:
            async def stream(self):
                yield b"abc"
                yield b"def"
        target = Path(TMP.name) / "bounded.part"
        size, digest = asyncio.run(relay.persist_bounded_chunk(
            FakeRequest(), target, 6, hashlib.sha256(b"abcdef").hexdigest()))
        self.assertEqual(size, 6)
        self.assertEqual(target.read_bytes(), b"abcdef")
        self.assertEqual(digest, hashlib.sha256(b"abcdef").hexdigest())

    def test_chunk_stream_rejects_oversize_and_cleans_temp_file(self):
        import asyncio
        from fastapi import HTTPException
        class FakeRequest:
            async def stream(self):
                yield b"1234"
                yield b"5678"
        folder = Path(TMP.name) / "bounded-failure"
        folder.mkdir(exist_ok=True)
        target = folder / "chunk.part"
        with self.assertRaises(HTTPException) as error:
            asyncio.run(relay.persist_bounded_chunk(
                FakeRequest(), target, 5, hashlib.sha256(b"12345").hexdigest()))
        self.assertEqual(error.exception.status_code, 413)
        self.assertFalse(target.exists())
        self.assertEqual(list(folder.iterdir()), [])
    def test_local_storage_readiness_requires_writable_directory(self):
        from storage import LocalPrivateStorage
        store = LocalPrivateStorage(Path(TMP.name) / "ready-store")
        self.assertTrue(store.check_ready())

    def test_s3_readiness_checks_bucket_access(self):
        from storage import S3PrivateStorage
        class FakeClient:
            def __init__(self):
                self.bucket = None
            def head_bucket(self, Bucket):
                self.bucket = Bucket
        store = S3PrivateStorage.__new__(S3PrivateStorage)
        store.bucket = "private-test-bucket"
        store.client = FakeClient()
        self.assertTrue(store.check_ready())
        self.assertEqual(store.client.bucket, "private-test-bucket")

    def test_s3_readiness_propagates_access_errors(self):
        from storage import S3PrivateStorage
        class FakeClient:
            def head_bucket(self, Bucket):
                raise PermissionError("access denied")
        store = S3PrivateStorage.__new__(S3PrivateStorage)
        store.bucket = "private-test-bucket"
        store.client = FakeClient()
        with self.assertRaises(PermissionError):
            store.check_ready()
    def test_late_heartbeat_preserves_deliverable(self):
        jid = "00000000-0000-0000-0000-000000000099"
        now = relay.time.time()
        with relay.connect() as c:
            c.execute("""INSERT INTO jobs(id,owner,filename,size_bytes,sha256,status,payload,
                worker_id,lease_id,lease_until,progress,created,updated,idempotency_key,artifact_name)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (jid,"owner","lesson.pptx",1,"0"*64,"DELIVERABLE_READY","{}",
                 "worker-a","lease-a",now+60,100,now,now,"terminal-heartbeat-test","delivery.zip"))
        try:
            relay.heartbeat(jid,"lease-a","worker-a",99,"late", "Bearer "+"w"*48)
            with relay.connect() as c:
                row = c.execute("SELECT status,progress FROM jobs WHERE id=?", (jid,)).fetchone()
                self.assertEqual((row["status"],row["progress"]),("DELIVERABLE_READY",100))
        finally:
            with relay.connect() as c:
                c.execute("DELETE FROM jobs WHERE id=?", (jid,))

    def test_create_job_idempotency_rejects_changed_payload(self):
        from fastapi import HTTPException
        from unittest.mock import patch
        body = relay.CreateJob(filename="lesson.pptx", size_bytes=123,
            sha256="a"*64, consent_to_relay_storage=True, tts_provider="local",
            narration={"a":1,"b":2}, alignment_decisions=[], storyboard=[],
            idempotency_key="create-idempotency-regression")
        token = "Bearer " + relay.USER_TOKEN
        try:
            with patch.object(relay, "MAX_ACTIVE", 100000):
                first = relay.create_job(body, token)
                same = body.model_copy(update={"narration":{"b":2,"a":1}})
                self.assertEqual(relay.create_job(same, token)["job_id"], first["job_id"])
                changed = body.model_copy(update={"tts_provider":"tencent"})
                with self.assertRaises(HTTPException) as error:
                    relay.create_job(changed, token)
                self.assertEqual(error.exception.status_code, 409)
        finally:
            with relay.connect() as c:
                c.execute("DELETE FROM jobs WHERE idempotency_key=?", (body.idempotency_key,))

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


    def test_chatgpt_action_routes_match_openapi_contract(self):
        paths = {route.path for route in relay.app.routes}
        self.assertIn("/v1/jobs", paths)
        self.assertIn("/v1/jobs/{job_id}/upload", paths)
        self.assertIn("/v1/jobs/{job_id}", paths)
        self.assertIn("/v1/jobs/{job_id}/artifacts", paths)
        self.assertIn("/v1/jobs/{job_id}/cancel", paths)

    def test_bundle_delivery_is_not_named_complete_or_qa_approved(self):
        source = MODULE.read_text(encoding="utf-8")
        self.assertIn("DELIVERABLE_READY", source)
        self.assertIn("relay does not certify pedagogical QA", source)

    def test_cancel_queued_job_only(self):
        owner = hashlib.sha256(relay.USER_TOKEN.encode()).hexdigest()
        jid = "00000000-0000-0000-0000-000000000004"
        now = relay.time.time()
        with relay.connect() as conn:
            conn.execute("""INSERT INTO jobs(id,owner,filename,size_bytes,sha256,status,payload,created,updated,idempotency_key)
                VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (jid,owner,"lesson.pptx",1,"0"*64,"QUEUED","{}",now,now,"cancel-queued-test"))
        result = relay.cancel_job(jid, "Bearer " + "u"*48)
        self.assertEqual(result["status"], "CANCELLED")
        with relay.connect() as conn:
            row = conn.execute("SELECT status FROM jobs WHERE id=?", (jid,)).fetchone()
        self.assertEqual(row["status"], "CANCELLED")


    def test_chunked_upload_routes_are_registered(self):
        paths = {route.path for route in relay.app.routes}
        self.assertIn("/v1/jobs/{job_id}/upload/status", paths)
        self.assertIn("/v1/jobs/{job_id}/upload/chunks/{chunk_index}", paths)
        self.assertIn("/v1/jobs/{job_id}/upload/complete", paths)

    def test_upload_chunks_table_is_created(self):
        with relay.connect() as conn:
            row = conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='upload_chunks'").fetchone()
        self.assertIsNotNone(row)

    def test_private_storage_rejects_path_traversal(self):
        from storage import LocalPrivateStorage
        store = LocalPrivateStorage(Path(TMP.name) / "private-store")
        with self.assertRaises(ValueError):
            store.path("../outside.txt")
        saved = store.put_bytes("job-a/source.pptx", b"test")
        self.assertEqual(saved.read_bytes(), b"test")


    def test_valid_pptx_file_checks_disk_archive(self):
        source = Path(TMP.name) / "valid-test.pptx"
        with zipfile.ZipFile(source, "w") as archive:
            archive.writestr("ppt/presentation.xml", "<presentation/>")
        self.assertTrue(relay.valid_pptx_file(source))

    def test_storage_put_file_is_atomic_and_preserves_bytes(self):
        from storage import LocalPrivateStorage
        store = LocalPrivateStorage(Path(TMP.name) / "stream-store")
        source = Path(TMP.name) / "stream-source.bin"
        expected = b"large-file-stream-test" * 1000
        source.write_bytes(expected)
        result = store.put_file("job-b/delivery.zip", source)
        self.assertEqual(result.read_bytes(), expected)


    def test_local_storage_streaming_reader_round_trip(self):
        from storage import LocalPrivateStorage
        store = LocalPrivateStorage(Path(TMP.name) / "round-trip-store")
        payload = b"streamed-object" * 4096
        store.put_bytes("job-c/source.pptx", payload)
        with store.open_reader("job-c/source.pptx") as reader:
            self.assertEqual(reader.read(), payload)
        self.assertTrue(store.exists("job-c/source.pptx"))

    def test_storage_backend_defaults_to_local(self):
        self.assertEqual(relay.STORAGE_BACKEND, "local")


    def test_binary_stream_is_bounded_and_closes_reader(self):
        payload = b"x" * (3 * 1024 * 1024 + 17)
        reader = io.BytesIO(payload)
        blocks = list(relay.stream_object(reader))
        self.assertEqual(b"".join(blocks), payload)
        self.assertTrue(all(len(block) <= 1024 * 1024 for block in blocks))
        self.assertTrue(reader.closed)

    def test_binary_stream_closes_on_early_exit(self):
        reader = io.BytesIO(b"x" * (2 * 1024 * 1024))
        stream = relay.stream_object(reader)
        next(stream)
        stream.close()
        self.assertTrue(reader.closed)

    def test_attachment_header_supports_chinese_filename(self):
        from urllib.parse import unquote
        filename = "并查集课堂课件.pptx"
        header = relay.attachment_header(filename)
        self.assertTrue(header.isascii())
        self.assertEqual(unquote(header.split("''", 1)[1]), filename)

    def test_container_defaults_to_non_root_production_with_readiness(self):
        dockerfile = (MODULE.parent / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn("USER 10001:10001", dockerfile)
        self.assertIn("RELAY_ENV=production", dockerfile)
        self.assertIn("HEALTHCHECK", dockerfile)
        self.assertIn("127.0.0.1:8080/ready", dockerfile)
        self.assertIn("chown 10001:10001 /data", dockerfile)

    def test_container_copies_storage_module(self):
        dockerfile = (MODULE.parent / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn("COPY app.py storage.py ./", dockerfile)


    def test_windows_worker_installer_files_exist(self):
        windows = MODULE.parent / "windows"
        for name in ("install-worker.ps1", "run-worker.ps1", "uninstall-worker.ps1", "README.md"):
            self.assertTrue((windows / name).is_file(), name)

    def test_windows_installer_enforces_https_and_secret_lengths(self):
        script = (MODULE.parent / "windows" / "install-worker.ps1").read_text(encoding="utf-8")
        self.assertIn("RELAY_URL", script)
        self.assertIn("https://", script)
        self.assertIn(".Length -lt 32", script)
        self.assertIn("icacls.exe", script)

    def test_worker_env_and_runtime_paths_are_gitignored(self):
        ignore = (MODULE.parent.parent.parent / ".gitignore").read_text(encoding="utf-8")
        self.assertIn("services/video-cloud-relay/worker.env", ignore)
        self.assertIn("services/video-cloud-relay/logs/", ignore)
        self.assertIn("services/video-cloud-relay/.venv-worker/", ignore)

    def test_worker_runner_uses_local_environment_file_and_https(self):
        script = (MODULE.parent / "windows" / "run-worker.ps1").read_text(encoding="utf-8")
        self.assertIn("worker.env", script)
        self.assertIn("RELAY_URL -notmatch '^https://'", script)
        self.assertIn("windows_worker.py", script)


    def test_late_worker_failure_does_not_downgrade_uploaded_artifact(self):
        job_id = "00000000-0000-0000-0000-000000000099"
        now = relay.time.time()
        with relay.connect() as conn:
            conn.execute("""INSERT INTO jobs(id,owner,filename,size_bytes,sha256,status,payload,
                worker_id,lease_id,lease_until,created,updated,idempotency_key,artifact_name,artifact_sha256)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (job_id,"owner","x.pptx",1,"0"*64,"DELIVERABLE_READY","{}",
                 "worker-a","lease-a",now+60,now,now,"late-failure-test","delivery.zip","1"*64))
        result = relay.fail_job(job_id, "lease-a", "worker-a", "late network exception",
                                "Bearer " + "w"*48)
        self.assertEqual(result["status"], "DELIVERABLE_READY")
        with relay.connect() as conn:
            row = conn.execute("SELECT status FROM jobs WHERE id=?", (job_id,)).fetchone()
        self.assertEqual(row["status"], "DELIVERABLE_READY")

if __name__ == "__main__":
    unittest.main()
