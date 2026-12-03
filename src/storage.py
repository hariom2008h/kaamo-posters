"""SSRF-safe storage layer for provider input photos and private poster outputs."""

from __future__ import annotations

import os
import re
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Optional

import httpx

from src.errors import ErrorCode, PosterError

# Strictly allow only Supabase Storage paths owned by the requesting provider (prevents SSRF)
_SAFE_PROVIDER_ID_RE = re.compile(r"^[a-zA-Z0-9_\-]{3,64}$")
_SAFE_EXT_RE = re.compile(r"\.(jpg|jpeg|png)$", re.IGNORECASE)


def validate_provider_photo_path(photo_path: str, provider_id: str) -> str:
    """Ensure photoPath belongs strictly to providerId and is not a URL or traversal path."""
    if not _SAFE_PROVIDER_ID_RE.match(provider_id):
        raise PosterError(ErrorCode.PHOTO_PATH_FORBIDDEN, "Invalid providerId format.")
    if not photo_path or "://" in photo_path or ".." in photo_path or photo_path.startswith("/"):
        raise PosterError(ErrorCode.PHOTO_PATH_FORBIDDEN, "Arbitrary URLs or traversal paths are forbidden.")
    if not _SAFE_EXT_RE.search(photo_path):
        raise PosterError(ErrorCode.PHOTO_PATH_FORBIDDEN, "Photo must be .jpg, .jpeg, or .png.")

    # Must match provider-photos/<provider_id>.<ext> OR provider-photos/<provider_id>/<file>.<ext>
    prefix_flat = f"provider-photos/{provider_id}."
    prefix_dir = f"provider-photos/{provider_id}/"
    if not (photo_path.startswith(prefix_flat) or photo_path.startswith(prefix_dir)):
        raise PosterError(
            ErrorCode.PHOTO_PATH_FORBIDDEN,
            "photoPath does not belong to the requesting providerId.",
        )
    return photo_path


class StorageBackend(ABC):
    @abstractmethod
    def fetch_input_photo(self, photo_path: str) -> bytes:
        ...

    @abstractmethod
    def delete_input_photo(self, photo_path: str) -> None:
        ...

    @abstractmethod
    def upload_poster(self, output_path: str, data: bytes, content_type: str = "image/png") -> str:
        """Upload poster and return a signed (or local) download URL."""
        ...


class LocalStorageBackend(StorageBackend):
    """Filesystem-backed storage for local dev and automated tests."""

    def __init__(self, root_dir: Path) -> None:
        self.root_dir = root_dir.resolve()
        self.inputs_dir = self.root_dir / "inputs"
        self.outputs_dir = self.root_dir / "outputs"
        self.inputs_dir.mkdir(parents=True, exist_ok=True)
        self.outputs_dir.mkdir(parents=True, exist_ok=True)

    def _input_file(self, photo_path: str) -> Path:
        p = (self.inputs_dir / photo_path).resolve()
        if not str(p).startswith(str(self.inputs_dir)):
            raise PosterError(ErrorCode.PHOTO_PATH_FORBIDDEN, "Path escapes storage root.")
        return p

    def fetch_input_photo(self, photo_path: str) -> bytes:
        p = self._input_file(photo_path)
        if not p.exists():
            raise PosterError(ErrorCode.PHOTO_INVALID, "Input photo not found in storage.")
        return p.read_bytes()

    def delete_input_photo(self, photo_path: str) -> None:
        p = self._input_file(photo_path)
        if p.exists():
            p.unlink()

    def upload_poster(self, output_path: str, data: bytes, content_type: str = "image/png") -> str:
        dest = (self.outputs_dir / output_path).resolve()
        if not str(dest).startswith(str(self.outputs_dir)):
            raise PosterError(ErrorCode.RENDER_FAILED, "Invalid output path.")
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        return f"file://{dest}"


class SupabaseStorageBackend(StorageBackend):
    """Production Supabase Storage client using service-role key and short-lived signed URLs."""

    def __init__(
        self,
        supabase_url: Optional[str] = None,
        service_role_key: Optional[str] = None,
        input_bucket: str = "poster-inputs",
        output_bucket: str = "posters",
        signed_url_ttl: int = 3600,
    ) -> None:
        self.base_url = (supabase_url or os.environ["SUPABASE_URL"]).rstrip("/")
        self.key = service_role_key or os.environ["SUPABASE_SERVICE_ROLE_KEY"]
        self.input_bucket = input_bucket
        self.output_bucket = output_bucket
        self.signed_url_ttl = signed_url_ttl
        self._headers = {"Authorization": f"Bearer {self.key}", "apikey": self.key}

    def fetch_input_photo(self, photo_path: str) -> bytes:
        # Request short-lived signed URL (60s) and fetch bytes
        sign_ep = f"{self.base_url}/storage/v1/object/sign/{self.input_bucket}/{photo_path}"
        with httpx.Client(timeout=20.0) as client:
            r = client.post(sign_ep, headers=self._headers, json={"expiresIn": 60})
            if r.status_code != 200:
                raise PosterError(ErrorCode.PHOTO_INVALID, f"Could not sign input photo ({r.status_code}).")
            signed = r.json().get("signedURL")
            if not signed:
                raise PosterError(ErrorCode.PHOTO_INVALID, "Missing signedURL from storage.")
            download_url = f"{self.base_url}/storage/v1{signed}" if signed.startswith("/") else signed
            img_resp = client.get(download_url)
            if img_resp.status_code != 200:
                raise PosterError(ErrorCode.PHOTO_INVALID, "Failed to download input photo.")
            return img_resp.content

    def delete_input_photo(self, photo_path: str) -> None:
        del_ep = f"{self.base_url}/storage/v1/object/{self.input_bucket}"
        with httpx.Client(timeout=15.0) as client:
            client.request("DELETE", del_ep, headers=self._headers, json={"prefixes": [photo_path]})

    def upload_poster(self, output_path: str, data: bytes, content_type: str = "image/png") -> str:
        up_ep = f"{self.base_url}/storage/v1/object/{self.output_bucket}/{output_path}"
        headers = {**self._headers, "Content-Type": content_type, "x-upsert": "true"}
        with httpx.Client(timeout=30.0) as client:
            r = client.post(up_ep, headers=headers, content=data)
            if r.status_code not in (200, 201):
                raise PosterError(ErrorCode.RENDER_FAILED, f"Failed to upload poster ({r.status_code}).")
            sign_ep = f"{self.base_url}/storage/v1/object/sign/{self.output_bucket}/{output_path}"
            sr = client.post(sign_ep, headers=self._headers, json={"expiresIn": self.signed_url_ttl})
            sr.raise_for_status()
            signed = sr.json()["signedURL"]
            return f"{self.base_url}/storage/v1{signed}" if signed.startswith("/") else signed
