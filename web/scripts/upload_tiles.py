"""Uploads web/tiles-build/*.pmtiles to R2 under tiles/ (served to the map by functions/tiles/[[path]].ts).
Skips a file whose size and checksum already match what is in R2."""
import hashlib
import os
import sys
from pathlib import Path

import boto3

src = Path(sys.argv[1] if len(sys.argv) > 1 else "web/tiles-build")
s3 = boto3.client("s3", endpoint_url=f"https://{os.environ['R2_ACCOUNT_ID'].strip()}.r2.cloudflarestorage.com",
                  aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"].strip(),
                  aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"].strip(), region_name="auto")
bucket = os.environ["R2_BUCKET"].strip()
for f in sorted(src.glob("*.pmtiles")):
    data = f.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    key = f"tiles/{f.name}"
    try:
        head = s3.head_object(Bucket=bucket, Key=key)
        if head.get("Metadata", {}).get("sha256") == digest:
            print(f"{key}: unchanged")
            continue
    except s3.exceptions.ClientError:
        pass
    s3.put_object(Bucket=bucket, Key=key, Body=data, ContentType="application/octet-stream", Metadata={"sha256": digest})
    print(f"{key}: uploaded {len(data) / 1e6:.1f} MB")
