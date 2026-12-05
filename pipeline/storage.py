"""Raw-file archive. Cloudflare R2 in production (S3-compatible); a local folder for development."""
from __future__ import annotations

import hashlib
import os
from datetime import datetime, timezone
from pathlib import Path


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def object_key(source_id: str, dataset: str, digest: str, ext: str) -> str:
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    return f"raw/{source_id}/{dataset}/{day}_{digest[:12]}.{ext.lstrip('.')}"


class Archive:
    """put(key, bytes) -> key. Picks R2 when R2_* env vars are set, else ./data/raw."""

    def __init__(self) -> None:
        self.bucket = os.environ.get("R2_BUCKET")
        if self.bucket and os.environ.get("R2_ACCOUNT_ID"):
            import boto3

            self.s3 = boto3.client(
                "s3",
                endpoint_url=f"https://{os.environ['R2_ACCOUNT_ID']}.r2.cloudflarestorage.com",
                aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"],
                aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"],
                region_name="auto",
            )
            self.local = None
        else:
            self.s3 = None
            self.local = Path(os.environ.get("RAW_DIR", "data/raw"))

    def put(self, key: str, data: bytes) -> str:
        if self.s3:
            self.s3.put_object(Bucket=self.bucket, Key=key, Body=data)
        else:
            path = self.local / key
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        return key
