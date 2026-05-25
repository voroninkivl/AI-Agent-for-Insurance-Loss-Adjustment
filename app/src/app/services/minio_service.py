from __future__ import annotations

import hashlib
from pathlib import Path

from src.app.core.config import settings


class MinioService:
    def __init__(self) -> None:
        import boto3
        from botocore.client import Config

        self.client = boto3.client(
            "s3",
            endpoint_url=settings.minio_endpoint,
            aws_access_key_id=settings.minio_access_key,
            aws_secret_access_key=settings.minio_secret_key,
            use_ssl=settings.minio_secure,
            config=Config(
                signature_version="s3v4",
                s3={"addressing_style": "path"},
                proxies={},
            ),
            region_name="us-east-1",
        )

    def ensure_bucket(self, bucket_name: str | None = None) -> None:
        from botocore.exceptions import ClientError

        bucket = bucket_name or settings.minio_bucket

        try:
            self.client.head_bucket(Bucket=bucket)
        except ClientError as exc:
            status_code = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
            error_code = exc.response.get("Error", {}).get("Code")
            if status_code in {404, 403} or error_code in {"404", "NoSuchBucket", "NotFound"}:
                self.client.create_bucket(Bucket=bucket)
                return
            raise
        except Exception:
            self.client.create_bucket(Bucket=bucket)

    def upload_file(self, local_path: Path, object_key: str, bucket_name: str | None = None) -> str:
        bucket = bucket_name or settings.minio_bucket
        checksum = self.compute_checksum(local_path)
        self.ensure_bucket(bucket)
        with local_path.open("rb") as fh:
            self.client.put_object(
                Bucket=bucket,
                Key=object_key,
                Body=fh.read(),
                ContentType="text/plain; charset=utf-8",
                Metadata={"sha256": checksum},
            )
        return checksum

    def upload_bytes(
        self,
        *,
        data: bytes,
        object_key: str,
        content_type: str = "application/octet-stream",
        bucket_name: str | None = None,
    ) -> str:
        bucket = bucket_name or settings.minio_bucket
        checksum = hashlib.sha256(data).hexdigest()
        self.ensure_bucket(bucket)
        self.client.put_object(
            Bucket=bucket,
            Key=object_key,
            Body=data,
            ContentType=content_type,
            Metadata={"sha256": checksum},
        )
        return checksum

    def upload_file_if_missing(self, local_path: Path, object_key: str) -> str:
        return self.upload_file(local_path=local_path, object_key=object_key)

    def read_bytes(self, bucket: str, key: str) -> bytes:
        return self.client.get_object(Bucket=bucket, Key=key)["Body"].read()

    def read_object(self, bucket: str, key: str) -> tuple[bytes, str | None]:
        response = self.client.get_object(Bucket=bucket, Key=key)
        return response["Body"].read(), response.get("ContentType")

    def read_text(self, bucket: str, key: str) -> str:
        body = self.client.get_object(Bucket=bucket, Key=key)["Body"].read()
        return body.decode("utf-8")

    @staticmethod
    def compute_checksum(local_path: Path) -> str:
        sha = hashlib.sha256()
        sha.update(local_path.read_bytes())
        return sha.hexdigest()
