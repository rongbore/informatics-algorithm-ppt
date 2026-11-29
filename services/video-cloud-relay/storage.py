import os
import tempfile
from pathlib import Path
from typing import BinaryIO

class LocalPrivateStorage:
    """Development storage adapter. Keep its root on a private persistent volume."""
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.root, 0o700)
        except OSError:
            pass

    def _path(self, key: str) -> Path:
        if not key or key.startswith("/") or ".." in Path(key).parts:
            raise ValueError("invalid storage key")
        target = (self.root / key).resolve()
        if self.root not in target.parents:
            raise ValueError("storage key escapes root")
        return target

    def path(self, key: str) -> Path:
        """Compatibility alias for existing local-storage callers."""
        return self._path(key)

    def put_bytes(self, key: str, data: bytes):
        return self.put_fileobj(key, __import__("io").BytesIO(data))

    def put_file(self, key: str, source: Path):
        with source.open("rb") as handle:
            return self.put_fileobj(key, handle)

    def put_fileobj(self, key: str, source: BinaryIO):
        target = self._path(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(prefix=".upload-", dir=str(target.parent))
        try:
            with os.fdopen(fd, "wb") as dst:
                while True:
                    block = source.read(1024 * 1024)
                    if not block:
                        break
                    dst.write(block)
                dst.flush()
                os.fsync(dst.fileno())
            os.replace(temp_name, target)
            try:
                os.chmod(target, 0o600)
            except OSError:
                pass
        finally:
            if os.path.exists(temp_name):
                os.unlink(temp_name)
        return target

    def open_reader(self, key: str):
        return self._path(key).open("rb")

    def exists(self, key: str) -> bool:
        return self._path(key).is_file()

    def check_ready(self) -> bool:
        return self.root.is_dir() and os.access(self.root, os.W_OK)


class S3PrivateStorage:
    """S3-compatible private bucket adapter. Never enables public ACLs."""
    def __init__(self, bucket: str, endpoint_url: str | None, region: str | None, prefix: str = ""):
        try:
            import boto3
        except ImportError as exc:
            raise RuntimeError("boto3 is required when RELAY_STORAGE_BACKEND=s3") from exc
        self.bucket = bucket
        self.prefix = prefix.strip("/")
        self.client = boto3.client("s3", endpoint_url=endpoint_url, region_name=region)

    def _key(self, key: str) -> str:
        if not key or key.startswith("/") or ".." in Path(key).parts:
            raise ValueError("invalid storage key")
        return f"{self.prefix}/{key}" if self.prefix else key

    def put_bytes(self, key: str, data: bytes):
        import io
        self.client.upload_fileobj(io.BytesIO(data), self.bucket, self._key(key),
                                   ExtraArgs={"ServerSideEncryption": os.environ.get("RELAY_S3_SSE", "AES256")})
        return key

    def put_file(self, key: str, source: Path):
        with source.open("rb") as handle:
            return self.put_fileobj(key, handle)

    def put_fileobj(self, key: str, source: BinaryIO):
        self.client.upload_fileobj(source, self.bucket, self._key(key),
                                   ExtraArgs={"ServerSideEncryption": os.environ.get("RELAY_S3_SSE", "AES256")})
        return key

    def open_reader(self, key: str):
        return self.client.get_object(Bucket=self.bucket, Key=self._key(key))["Body"]

    def check_ready(self) -> bool:
        """Verify the configured bucket is reachable with current credentials."""
        self.client.head_bucket(Bucket=self.bucket)
        return True

    def exists(self, key: str) -> bool:
        try:
            self.client.head_object(Bucket=self.bucket, Key=self._key(key))
            return True
        except self.client.exceptions.ClientError as exc:
            if exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode") == 404:
                return False
            raise
