"""Download product photos, each one once.

    data/images/{name in the URL}         the file, unchanged
    data/images/index/dt=D.jsonl          what was downloaded that day, with the
                                          drug, size, type and sha256

Where the URLs come from: `photo_url` in silver/drug_info. Products without a
real photo show one of the site's drawings; parse_pages.py leaves those out.

The photos belong to the site and the manufacturers. They are for analysis in
our private bucket: never in the repo, never republished.

The image host is another host, with its own robots.txt. It uses Cloudflare's
content signals: if one of them ever says "no", we stop downloading.

Run:  uv run python -m iteka.photos [--max 500]
"""

import argparse
import dataclasses
import hashlib
import json
import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

import duckdb

from iteka.config import load_settings
from iteka.fetch import (
    DisallowedByRobots,
    PageFailed,
    PoliteFetcher,
    StopScraping,
    exit_code,
)
from iteka.snapshot import KZ_TZ

log = logging.getLogger("iteka.photos")

HOST = "https://assets.i-teka.kz"


def signals_say_no(robots_txt: str) -> bool:
    """True if a Content-Signal rule (not a comment) refuses any use."""
    return bool(re.search(r"^\s*content-signal:.*=\s*no", robots_txt, re.I | re.M))


def wanted(data_dir: Path) -> list[tuple[str, str]]:
    """(url, drug) for photos we do not have yet; most widely sold drugs first."""
    files = [str(p) for p in data_dir.glob("silver/drug_info/dt=*/city=*/drug_info.parquet")]
    if not files:
        return []
    rows = duckdb.execute(
        """select photo_url, arg_max(drug_slug, offer_count) from read_parquet(?)
           where photo_url like ? group by 1 order by max(offer_count) desc nulls last, 1""",
        [files, f"{HOST}/%"],
    ).fetchall()
    return [(url, slug) for url, slug in rows if not file_for(data_dir, url).exists()]


def file_for(data_dir: Path, url: str) -> Path:
    # Only the last part of the path, so a strange URL cannot leave the folder.
    return data_dir / "images" / re.sub(r"[^\w.-]", "_", urlsplit(url).path.split("/")[-1])


def download(data_dir: Path, fetcher: PoliteFetcher, todo: list[tuple[str, str]], dt: str) -> int:
    index = data_dir / "images" / "index" / f"dt={dt}.jsonl"
    index.parent.mkdir(parents=True, exist_ok=True)
    saved = 0
    for url, slug in todo:
        try:
            reply = fetcher.get_response(url)
        except (PageFailed, DisallowedByRobots) as e:
            log.warning("skipping photo: %s", e)
            continue
        kind = reply.headers.get("content-type", "") if reply else ""
        if not kind.startswith("image/"):
            log.warning("not an image (%s): %s", kind or "404", url)
            continue
        path = file_for(data_dir, url)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_bytes(reply.content)
        tmp.replace(path)
        row = {"url": url, "drug_slug": slug, "file": path.name, "bytes": len(reply.content),
               "type": kind, "sha256": hashlib.sha256(reply.content).hexdigest(),
               "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        with index.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        saved += 1
    return saved


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--max", type=int, default=500, help="photos per run")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    s = load_settings()
    todo = wanted(s.data_dir)
    log.info("%d photo(s) to download, %d now", len(todo), min(len(todo), args.max))
    if not todo:
        return
    try:
        with PoliteFetcher(dataclasses.replace(s, base_url=HOST)) as f:
            if signals_say_no(f.robots_txt):
                log.warning("the image host's content signals now say no: not downloading")
                return
            dt = s.run_date or datetime.now(KZ_TZ).date().isoformat()
            log.info("saved %d photo(s)", download(s.data_dir, f, todo[: args.max], dt))
    except StopScraping as e:
        log.error("STOPPED: %s", e)
        raise SystemExit(exit_code(e))


if __name__ == "__main__":
    main()
