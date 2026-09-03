#!/usr/bin/env python3
"""Inspect or apply browser-upload CORS rules on Cloudflare R2 buckets.

Usage:
    python scripts/configure_r2_cors.py --check
    python scripts/configure_r2_cors.py --apply --origins https://parame.harshalsp.com,http://localhost:3000
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any


def build_cors_policy(origins: list[str], *, allow_put: bool) -> dict[str, Any]:
    methods = ["GET", "HEAD"]
    if allow_put:
        methods.extend(["PUT", "POST"])
    return {
        "CORSRules": [
            {
                "AllowedOrigins": origins,
                "AllowedMethods": methods,
                "AllowedHeaders": ["Content-Type", "Authorization", "Content-Length", "ETag"],
                "ExposeHeaders": ["ETag", "Content-Length"],
                "MaxAgeSeconds": 3600,
            }
        ]
    }


def _create_r2_client() -> Any:
    import boto3
    from botocore.config import Config

    endpoint = os.environ.get("R2_ENDPOINT", "").strip()
    key_id = os.environ.get("R2_ACCESS_KEY_ID", "").strip()
    secret = os.environ.get("R2_SECRET_ACCESS_KEY", "").strip()
    if not (endpoint and key_id and secret):
        raise SystemExit("ERROR: R2_ENDPOINT, R2_ACCESS_KEY_ID, and R2_SECRET_ACCESS_KEY must be set.")
    return boto3.client(
        "s3",
        endpoint_url=endpoint,
        aws_access_key_id=key_id,
        aws_secret_access_key=secret,
        region_name="auto",
        config=Config(signature_version="s3v4"),
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Check or apply Cloudflare R2 CORS rules for ParaMe.")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="Print current CORS policies for R2 buckets.")
    mode.add_argument("--apply", action="store_true", help="Apply recommended CORS policies to R2 buckets.")
    parser.add_argument(
        "--origins",
        default="https://parame.harshalsp.com,http://localhost:3000",
        help="Comma-separated list of allowed origins.",
    )
    args = parser.parse_args()

    origins = [o.strip() for o in args.origins.split(",") if o.strip()]
    if not origins:
        raise SystemExit("ERROR: At least one origin must be provided.")

    private_bucket = os.environ.get("R2_PRIVATE_BUCKET", "parame-private").strip() or "parame-private"
    public_bucket = os.environ.get("R2_PUBLIC_BUCKET", "parame-public").strip() or "parame-public"
    client = _create_r2_client()

    if args.check:
        from botocore.exceptions import ClientError

        for bucket in (private_bucket, public_bucket):
            try:
                resp = client.get_bucket_cors(Bucket=bucket)
                print(f"=== {bucket} ===")
                print(json.dumps(resp.get("CORSRules", []), indent=2))
            except ClientError as exc:
                code = exc.response.get("Error", {}).get("Code", "Unknown")
                print(f"=== {bucket} ===\nNO CORS ({code})", file=sys.stderr)
        return 0

    private_policy = build_cors_policy(origins, allow_put=True)
    public_policy = build_cors_policy(origins, allow_put=False)

    client.put_bucket_cors(Bucket=private_bucket, CORSConfiguration=private_policy)
    print(f"Applied PUT/GET/HEAD CORS policy to {private_bucket} for origins: {origins}")

    client.put_bucket_cors(Bucket=public_bucket, CORSConfiguration=public_policy)
    print(f"Applied GET/HEAD CORS policy to {public_bucket} for origins: {origins}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
