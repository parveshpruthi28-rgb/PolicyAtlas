from pathlib import Path
from urllib.parse import quote

import httpx

from app.config import Settings
from app.xlsx_parser import MIME_TYPE as XLSX_MIME


class StorageError(RuntimeError):
    pass


class FileStorage:
    def __init__(self, settings: Settings):
        self.settings = settings

    def _remote_headers(self) -> dict[str, str]:
        key = self.settings.supabase_server_key
        headers = {"apikey": key}
        # New sb_secret_ keys are not JWTs and must not be sent as bearer tokens.
        if not key.startswith("sb_secret_"):
            headers["Authorization"] = f"Bearer {key}"
        return headers

    def ensure_private_bucket(self, *, create: bool = False) -> dict:
        """Check storage configuration; provisioning is opt-in via the setup CLI."""
        base = self.settings.supabase_url.rstrip("/")
        bucket = self.settings.supabase_storage_bucket
        url = f"{base}/storage/v1/bucket/{quote(bucket, safe='')}"
        try:
            response = httpx.request("GET", url, headers=self._remote_headers(), timeout=30)
            payload = response.json()
            missing = response.status_code == 404 or (
                isinstance(payload, dict) and str(payload.get("statusCode")) == "404"
            )
            if missing and create:
                response = httpx.request(
                    "POST",
                    f"{base}/storage/v1/bucket",
                    headers=self._remote_headers(),
                    json={
                        "id": bucket,
                        "name": bucket,
                        "public": False,
                        "file_size_limit": self.settings.max_file_bytes,
                        "allowed_mime_types": ["application/pdf", XLSX_MIME],
                    },
                    timeout=30,
                )
                response.raise_for_status()
                # Inspect actual server state, including a bucket created concurrently.
                return self.ensure_private_bucket()
            response.raise_for_status()
            if missing:
                raise StorageError("PDF bucket is missing; run the setup command first")
            if not isinstance(payload, dict) or payload.get("public") is not False:
                raise StorageError("PDF bucket must be private; public PDF storage is refused")
            limit = payload.get("file_size_limit")
            if limit is not None and int(limit) < self.settings.max_file_bytes:
                raise StorageError("PDF bucket size limit is smaller than MAX_FILE_BYTES")
            mime_types = payload.get("allowed_mime_types")
            if (
                mime_types
                and "application/pdf" not in mime_types
                and "application/*" not in mime_types
            ):
                raise StorageError("PDF bucket does not allow application/pdf uploads")
            if create and mime_types and XLSX_MIME not in mime_types and "application/*" not in mime_types:
                updated = httpx.request("PUT", url, headers=self._remote_headers(),
                                        json={"public": False, "allowed_mime_types": [*mime_types, XLSX_MIME]}, timeout=30)
                updated.raise_for_status()
            return {"bucket": bucket, "private": True}
        except StorageError:
            raise
        except (httpx.HTTPError, ValueError, TypeError) as exc:
            raise StorageError(
                "Cannot verify PDF bucket; check the project URL and server secret key"
            ) from exc

    def _local_path(self, key: str) -> Path:
        root = self.settings.local_storage_dir.resolve()
        path = (root / key).resolve()
        if not path.is_relative_to(root):
            raise StorageError("Invalid storage key")
        return path

    def _remote(self, method: str, key: str, data: bytes | None = None) -> bytes:
        base = self.settings.supabase_url.rstrip("/")
        bucket = quote(self.settings.supabase_storage_bucket, safe="")
        route = "object/authenticated" if method == "GET" else "object"
        url = f"{base}/storage/v1/{route}/{bucket}/{quote(key, safe='/')}"
        headers = self._remote_headers()
        if data is not None:
            headers["Content-Type"] = XLSX_MIME if key.endswith(".xlsx") else "application/pdf"
            headers["x-upsert"] = "false"
        try:
            response = httpx.request(method, url, headers=headers, content=data, timeout=30)
            response.raise_for_status()
            return response.content
        except httpx.HTTPStatusError as exc:
            raise StorageError(self._remote_error(exc.response)) from exc
        except httpx.HTTPError as exc:
            # Never expose response bodies, credentials, or request URLs in API errors.
            raise StorageError(
                "Cannot connect to private file storage; check Supabase availability and the server connection"
            ) from exc

    @staticmethod
    def _remote_error(response: httpx.Response) -> str:
        """Classify provider failures without returning any provider-supplied text."""
        try:
            payload = response.json()
        except ValueError:
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        code = str(payload.get("code", payload.get("error", "")))
        status = str(payload.get("statusCode", response.status_code))
        message = str(payload.get("message", "")).lower()
        if code == "InvalidMimeType" or status == "415" or (
            response.status_code == 400 and "mime type" in message and "not supported" in message
        ):
            return (
                "Private file storage does not allow this file type; run the deployment setup command "
                "to enable PDF and XLSX uploads"
            )
        if response.status_code in (401, 403) or status in ("401", "403") or code in (
            "InvalidJWT", "AccessDenied", "Unauthorized",
        ):
            return (
                "Private file storage authorization failed; check the backend Supabase server secret "
                "key and project URL"
            )
        if code == "NoSuchBucket":
            return "Private file storage bucket is missing; run the deployment setup command"
        if response.status_code == 413 or status == "413" or code == "EntityTooLarge":
            return "Private file storage rejected the file size; check the bucket size limit"
        return f"Private file storage request failed (HTTP {response.status_code}); check Supabase storage configuration and availability"

    def put(self, key: str, data: bytes) -> None:
        if self.settings.file_storage == "supabase":
            self._remote("POST", key, data)
        else:
            try:
                path = self._local_path(key)
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open("xb") as stream:
                    stream.write(data)
            except OSError as exc:
                raise StorageError("Local PDF storage is unavailable") from exc

    def read(self, key: str) -> bytes:
        if self.settings.file_storage == "supabase":
            return self._remote("GET", key)
        try:
            return self._local_path(key).read_bytes()
        except OSError as exc:
            raise StorageError("Original PDF is unavailable") from exc

    def delete_many(self, keys: list[str]) -> None:
        """Remove only tracked objects, idempotently; never empty a shared bucket."""
        keys = sorted(set(keys))
        if self.settings.file_storage == "supabase":
            base = self.settings.supabase_url.rstrip("/")
            bucket = quote(self.settings.supabase_storage_bucket, safe="")
            try:
                for start in range(0, len(keys), 100):
                    response = httpx.request(
                        "DELETE", f"{base}/storage/v1/object/{bucket}",
                        headers=self._remote_headers(), json={"prefixes": keys[start:start + 100]},
                        timeout=30,
                    )
                    response.raise_for_status()
            except httpx.HTTPError as exc:
                raise StorageError("Private PDF deletion is unavailable") from exc
        else:
            # Validate every path before deleting any files.
            paths = [self._local_path(key) for key in keys]
            try:
                for path in paths:
                    path.unlink(missing_ok=True)
            except OSError as exc:
                raise StorageError("Local PDF deletion is unavailable") from exc
