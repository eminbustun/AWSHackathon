"""Object-store adapters for the tools that read uploads and hand out export links."""

from __future__ import annotations

import json
import uuid
from typing import Any, Protocol

from common.llm import ImageData

MAX_IMAGE_BYTES = 3_700_000  # Bedrock image input limit is about 3.75 MB per image

_FORMATS = {"png": "png", "jpg": "jpeg", "jpeg": "jpeg", "gif": "gif", "webp": "webp"}


def upload_prefix(patient_id: str) -> str:
    """Uploads are namespaced per patient. The policy hook rejects any key outside this prefix."""
    return f"uploads/{patient_id}/"


class ImageStore(Protocol):
    def get(self, key: str) -> ImageData: ...


class Exporter(Protocol):
    def store(self, patient_id: str, payload: dict[str, Any]) -> str:
        """Persist the export and return a download link valid for 15 minutes."""
        ...


class PdfRenderer(Protocol):
    def render(self, patient_id: str, summary: dict[str, Any]) -> str | None:
        """Render a summary to PDF and return its S3 key."""
        ...


class S3ImageStore:
    def __init__(self, bucket: str, region: str, boto_session: Any | None = None):
        import boto3

        session = boto_session or boto3.Session(region_name=region)
        self._s3 = session.client("s3", region_name=region)
        self._bucket = bucket

    def get(self, key: str) -> ImageData:
        obj = self._s3.get_object(Bucket=self._bucket, Key=key)
        if obj["ContentLength"] > MAX_IMAGE_BYTES:
            raise ValueError("image too large")
        ext = key.rsplit(".", 1)[-1].lower()
        if ext not in _FORMATS:
            raise ValueError(f"unsupported image type: {ext!r}")
        return ImageData(format=_FORMATS[ext], data=obj["Body"].read())


class S3Exporter:
    def __init__(self, bucket: str, region: str, ttl_s: int = 900, boto_session: Any | None = None):
        import boto3

        session = boto_session or boto3.Session(region_name=region)
        self._s3 = session.client("s3", region_name=region)
        self._bucket = bucket
        self._ttl = ttl_s

    def store(self, patient_id: str, payload: dict[str, Any]) -> str:
        key = f"exports/{patient_id}/{uuid.uuid4().hex}.json"
        self._s3.put_object(
            Bucket=self._bucket,
            Key=key,
            Body=json.dumps(payload, ensure_ascii=False).encode(),
            ContentType="application/json",
            ServerSideEncryption="AES256",
        )
        return self._s3.generate_presigned_url(
            "get_object", Params={"Bucket": self._bucket, "Key": key}, ExpiresIn=self._ttl
        )


class MemoryImageStore:
    def __init__(self) -> None:
        self.objects: dict[str, ImageData] = {}

    def get(self, key: str) -> ImageData:
        return self.objects[key]


class MemoryExporter:
    def __init__(self) -> None:
        self.exports: dict[str, dict[str, Any]] = {}

    def store(self, patient_id: str, payload: dict[str, Any]) -> str:
        url = f"memory://exports/{patient_id}/{uuid.uuid4().hex}"
        self.exports[url] = payload
        return url
