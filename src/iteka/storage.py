"""Upload local snapshots to SeaweedFS (S3-compatible) on the data VM.

Why S3 instead of just a folder:
- One durable home for the data that the laptop, the VM and later DuckDB/dbt
  can all read the same way (`s3://bucket/iteka/raw/dt=.../...`).
- Object keys mirror the local layout under data/, so a path on disk and a key
  in the bucket always correspond: data/raw/dt=X/... -> iteka/raw/dt=X/...

Secrets: keys are read from s3.env (gitignored), never from code or CLI args.

Run:  uv run python -m iteka.storage upload [--dt YYYY-MM-DD] [--layer silver/cards]
      uv run python -m iteka.storage download --layer silver   (to the laptop)
      uv run python -m iteka.storage prune [--keep-days 7] [--dry-run]   (on the VM)
      uv run python -m iteka.storage selftest
"""

import argparse
import logging
import os
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError
from dotenv import load_dotenv

from iteka.config import load_settings

log = logging.getLogger("iteka.storage")

PREFIX = "iteka"  # one folder per site in the shared bucket
KZ_TZ = timezone(timedelta(hours=5))  # the crawlers' "today"


def client_and_bucket(env_file: str = "s3.env"):
    load_dotenv(env_file)
    client = boto3.client(
        "s3",
        endpoint_url=os.environ["S3_ENDPOINT"],
        aws_access_key_id=os.environ["S3_ACCESS_KEY"],
        aws_secret_access_key=os.environ["S3_SECRET_KEY"],
        region_name=os.environ.get("S3_REGION", "us-east-1"),
        # Recent boto3 adds extra checksum headers by default; some
        # S3-compatible servers reject them. Only send them when required.
        config=Config(
            request_checksum_calculation="when_required",
            response_checksum_validation="when_required",
            retries={"max_attempts": 3, "mode": "standard"},
        ),
    )
    return client, os.environ["S3_BUCKET"]


def key_for(path: Path, data_dir: Path) -> str:
    """data/raw/dt=X/a.html.gz -> iteka/raw/dt=X/a.html.gz"""
    return f"{PREFIX}/{path.relative_to(data_dir).as_posix()}"


def remote_size(client, bucket: str, key: str) -> int | None:
    try:
        return client.head_object(Bucket=bucket, Key=key)["ContentLength"]
    except ClientError as e:
        if e.response["Error"]["Code"] in ("404", "NoSuchKey", "NotFound"):
            return None
        raise


def upload_dir(local_dir: Path, data_dir: Path, force: bool = False) -> tuple[int, int]:
    """Upload every file under local_dir. Skips objects that already exist with
    the same size, so re-running is cheap (idempotent).

    force=True uploads everything: for rebuilt files (silver Parquet), where a
    new parser version can change the content without changing the size.
    """
    client, bucket = client_and_bucket()
    uploaded = skipped = 0
    for path in sorted(p for p in local_dir.rglob("*") if p.is_file()):
        if path.suffix == ".tmp":
            continue  # half-written file from a crashed run
        key = key_for(path, data_dir)
        size = path.stat().st_size
        # manifest.jsonl grows during a run, so size differs -> re-upload. Good.
        if not force and remote_size(client, bucket, key) == size:
            skipped += 1
            continue
        client.upload_file(str(path), bucket, key)
        uploaded += 1
    return uploaded, skipped


def download_dir(layer: str, data_dir: Path, client=None, bucket: str = "") -> tuple[int, int]:
    """Copy every object under iteka/{layer}/ to data/{layer}/. Skips files that
    are already here with the same size and date, so re-running is cheap.

    For analysis on the laptop: the VM uploads, the laptop downloads, and both
    have the same layout under data/.
    """
    if client is None:
        client, bucket = client_and_bucket()
    root = data_dir.resolve()
    got = skipped = 0
    for page in client.get_paginator("list_objects_v2").paginate(
            Bucket=bucket, Prefix=f"{PREFIX}/{layer.strip('/')}/"):
        for obj in page.get("Contents", []):
            path = (data_dir / obj["Key"].removeprefix(f"{PREFIX}/")).resolve()
            if not path.is_relative_to(root):
                raise ValueError(f"object key leaves the data folder: {obj['Key']}")
            if path.exists() and path.stat().st_size == obj["Size"] and \
                    path.stat().st_mtime >= obj["LastModified"].timestamp():
                skipped += 1
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(path.name + ".tmp")
            client.download_file(bucket, obj["Key"], str(tmp))
            tmp.replace(path)
            got += 1
    return got, skipped


def prune_raw(data_dir: Path, before: str, client=None, bucket: str = "",
              dry_run: bool = False) -> tuple[int, int]:
    """Delete local raw pages of days before `before` (YYYY-MM-DD) that are in S3.

    Why: each day's pages take about 270 MB on the VM, stored twice, because
    SeaweedFS keeps its copy on the same disk. S3 is the copy we keep; the
    crawler needs only today's pages, to resume after a crash.

    Only page=*.html.gz files go, and only when S3 has the same key with the
    same size. The small files stay (manifest.jsonl, crawl.json, failed.jsonl),
    and so do the folders: drugs.py reads the manifests to know when each drug
    was last visited, cities.py reads crawl.json to find missed cities, and
    nightly.sh looks for a pharmacies/ folder.

    To rebuild silver for an old day, download its raw pages first:
        uv run python -m iteka.storage download --layer raw/dt=2026-12-14
    """
    if client is None:
        client, bucket = client_and_bucket()
    deleted = kept = 0
    for day in sorted((data_dir / "raw").glob("dt=*")):
        if day.name.removeprefix("dt=") >= before:
            continue
        pages = [p for p in day.rglob("page=*.html.gz") if p.is_file()]
        if not pages:
            continue
        remote = {}
        for page in client.get_paginator("list_objects_v2").paginate(
                Bucket=bucket, Prefix=key_for(day, data_dir) + "/"):
            remote.update({o["Key"]: o["Size"] for o in page.get("Contents", [])})
        for path in pages:
            if remote.get(key_for(path, data_dir)) == path.stat().st_size:
                if not dry_run:
                    path.unlink()
                deleted += 1
            else:
                kept += 1
                log.warning("not in S3 (or different size), keeping %s", path)
    return deleted, kept


def selftest() -> None:
    """Write, read back and delete one small object."""
    client, bucket = client_and_bucket()
    key = f"{PREFIX}/_selftest/hello.txt"
    client.put_object(Bucket=bucket, Key=key, Body=b"hello")
    body = client.get_object(Bucket=bucket, Key=key)["Body"].read()
    client.delete_object(Bucket=bucket, Key=key)
    assert body == b"hello", body
    print(f"selftest OK: put/get/delete on s3://{bucket}/{key}")


def main() -> None:
    ap = argparse.ArgumentParser(description="Sync local snapshots to S3")
    sub = ap.add_subparsers(dest="cmd", required=True)
    up = sub.add_parser("upload")
    up.add_argument("--dt", help="only this day (YYYY-MM-DD); default: all days")
    up.add_argument("--layer", default="raw",
                    help="folder under data/: raw, silver/cards, ... (default: raw)")
    down = sub.add_parser("download")
    down.add_argument("--layer", default="silver", help="folder under data/ (default: silver)")
    prune = sub.add_parser("prune", help="delete local raw pages that are safe in S3")
    prune.add_argument("--keep-days", type=int, default=7,
                       help="keep the pages of the last N days (default: 7)")
    prune.add_argument("--dry-run", action="store_true", help="only count, delete nothing")
    sub.add_parser("selftest")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    if args.cmd == "selftest":
        selftest()
        return

    s = load_settings()
    if args.cmd == "download":
        got, skipped = download_dir(args.layer, s.data_dir)
        log.info("downloaded=%d skipped=%d into %s", got, skipped, s.data_dir / args.layer)
        return
    if args.cmd == "prune":
        before = (date.fromisoformat(s.run_date) if s.run_date else datetime.now(KZ_TZ).date()
                  ) - timedelta(days=args.keep_days)
        deleted, kept = prune_raw(s.data_dir, before.isoformat(), dry_run=args.dry_run)
        log.info("%s %d raw pages before %s, kept %d not yet in S3",
                 "would delete" if args.dry_run else "deleted", deleted, before, kept)
        return
    local = s.data_dir / args.layer / (f"dt={args.dt}" if args.dt else "")
    # Silver is rebuilt, so overwrite it. Raw pages and photos never change.
    uploaded, skipped = upload_dir(local, s.data_dir, force=args.layer.startswith("silver"))
    log.info("uploaded=%d skipped=%d from %s", uploaded, skipped, local)


if __name__ == "__main__":
    main()
