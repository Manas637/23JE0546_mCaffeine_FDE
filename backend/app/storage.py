import os
import re
import uuid
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from app.config import get_settings
from app.logging_config import logger


class StorageError(Exception):
    """Raised when object storage operations fail."""


class SupabaseStorageClient:
    """Stores and retrieves original PO PDFs in a private Supabase Storage bucket."""

    def __init__(self) -> None:
        self.settings = get_settings()

    @property
    def is_configured(self) -> bool:
        return bool(
            self.settings.supabase_url.strip()
            and self.settings.supabase_service_role_key.strip()
            and self.settings.supabase_storage_bucket.strip()
        )

    def _headers(self) -> dict[str, str]:
        key = self.settings.supabase_service_role_key.strip()
        return {
            "Authorization": f"Bearer {key}",
            "apikey": key,
        }

    def _base_url(self) -> str:
        raw = self.settings.supabase_url.strip()
        parts = urlsplit(raw)
        if not parts.scheme or not parts.netloc:
            raise StorageError("Invalid SUPABASE_URL: expected https://<project-ref>.supabase.co")
        origin = f"{parts.scheme}://{parts.netloc}"
        if parts.path and parts.path != "/":
            logger.warning(
                "SUPABASE_URL included path %r; stripping path so Storage API uses project origin %s.",
                parts.path,
                origin,
            )
        return origin

    def _bucket(self) -> str:
        return self.settings.supabase_storage_bucket.strip()

    @staticmethod
    def build_object_key(user_id: str, filename: str) -> str:
        safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", os.path.basename(filename or "po.pdf"))
        if not safe_name.lower().endswith(".pdf"):
            safe_name += ".pdf"
        return f"pos/{user_id}/{uuid.uuid4()}_{safe_name}"

    def _local_test_path(self, object_key: str) -> Path:
        root = Path(__file__).resolve().parent.parent / ".test_storage"
        target = (root / object_key).resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        return target

    def upload_pdf(self, object_key: str, content: bytes) -> str:
        if self.settings.testing:
            path = self._local_test_path(object_key)
            path.write_bytes(content)
            return object_key

        if not self.is_configured:
            raise StorageError(
                "Object storage is not configured. Set SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY."
            )

        url = f"{self._base_url()}/storage/v1/object/{self._bucket()}/{object_key}"
        headers = {
            **self._headers(),
            "Content-Type": "application/pdf",
            "x-upsert": "false",
        }
        try:
            with httpx.Client(timeout=20.0) as client:
                resp = client.post(url, headers=headers, content=content)
            if resp.status_code not in (200, 201):
                logger.error(
                    "Supabase Storage upload failed: status=%s body=%s",
                    resp.status_code,
                    resp.text[:300],
                )
                raise StorageError("Failed to upload PDF to object storage.")
            return object_key
        except httpx.HTTPError as exc:
            logger.error("Supabase Storage network error on upload: %s", exc)
            raise StorageError("Could not reach object storage service.") from exc

    def create_signed_url(self, object_key: str, expires_in: int = 300) -> str | None:
        if self.settings.testing or not self.is_configured:
            return None

        url = f"{self._base_url()}/storage/v1/object/sign/{self._bucket()}/{object_key}"
        headers = {**self._headers(), "Content-Type": "application/json"}
        try:
            with httpx.Client(timeout=15.0) as client:
                resp = client.post(url, headers=headers, json={"expiresIn": expires_in})
            if resp.status_code != 200:
                logger.error(
                    "Supabase Storage signed URL failed: status=%s body=%s",
                    resp.status_code,
                    resp.text[:300],
                )
                return None
            data = resp.json()
            signed_path = data.get("signedURL") or data.get("signedUrl")
            if not signed_path:
                return None
            if signed_path.startswith("http"):
                return signed_path
            base_url = self._base_url()
            if signed_path.startswith("/storage/v1"):
                return f"{base_url}{signed_path}"
            if not signed_path.startswith("/"):
                signed_path = "/" + signed_path
            return f"{base_url}/storage/v1{signed_path}"
        except httpx.HTTPError as exc:
            logger.error("Supabase Storage network error on sign: %s", exc)
            return None

    def download_pdf(self, object_key: str) -> bytes:
        if self.settings.testing:
            path = self._local_test_path(object_key)
            if not path.exists():
                raise StorageError("Stored PDF not found.")
            return path.read_bytes()

        if not self.is_configured:
            raise StorageError("Object storage is not configured.")

        url = f"{self._base_url()}/storage/v1/object/{self._bucket()}/{object_key}"
        try:
            with httpx.Client(timeout=20.0) as client:
                resp = client.get(url, headers=self._headers())
            if resp.status_code != 200:
                logger.error(
                    "Supabase Storage download failed: status=%s body=%s",
                    resp.status_code,
                    resp.text[:300],
                )
                raise StorageError("Failed to retrieve PDF from object storage.")
            return resp.content
        except httpx.HTTPError as exc:
            logger.error("Supabase Storage network error on download: %s", exc)
            raise StorageError("Could not reach object storage service.") from exc

    def delete_pdf(self, object_key: str) -> None:
        if self.settings.testing:
            path = self._local_test_path(object_key)
            if path.exists():
                path.unlink()
            return

        if not self.is_configured:
            return

        url = f"{self._base_url()}/storage/v1/object/{self._bucket()}/{object_key}"
        try:
            with httpx.Client(timeout=15.0) as client:
                resp = client.delete(url, headers=self._headers())
            if resp.status_code not in (200, 204, 404):
                logger.warning(
                    "Supabase Storage delete returned status=%s body=%s",
                    resp.status_code,
                    resp.text[:200],
                )
        except httpx.HTTPError as exc:
            logger.warning("Supabase Storage network error on delete: %s", exc)


storage_client = SupabaseStorageClient()
