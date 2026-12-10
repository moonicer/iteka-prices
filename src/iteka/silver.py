"""Build the "silver" cards table for one day: raw category pages -> Parquet.

    data/raw/dt=D/city=C/category=S/page=NNN.html.gz      (bronze, never changes)
 -> data/silver/cards/dt=D/city=C/cards.parquet           (one row per card)

Why it is built this way:
- Silver is rebuilt from bronze, never edited: running this twice for the same
  day gives the same file, so a parser fix is "bump PARSER_VERSION, re-run".
- A fixed pyarrow schema, not "whatever pandas guesses": types are part of the
  contract with DuckDB/dbt, and a wrong type should fail here, not later.
- Each row carries where it came from (category, page, position, raw_path,
  fetched_at) so any odd value can be traced back to the exact HTML.
- `dt` and `city` are NOT columns in the file: they are in the folder names
  (Hive partitioning), and DuckDB adds them back with hive_partitioning=true.
- Write to a temp file, then rename: a crash never leaves half a Parquet file.

Run:  uv run python -m iteka.silver [--dt YYYY-MM-DD]      (default: today, KZ)
"""

import argparse
import gzip
import json
import logging
from collections.abc import Callable
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from iteka.config import load_settings
from iteka.parse import PARSER_VERSION, Card, parse_category_page

log = logging.getLogger("iteka.silver")

SCHEMA = pa.schema([
    ("category", pa.string()),
    ("page", pa.int16()),
    ("position", pa.int16()),
    ("drug_id", pa.string()),  # null for "На заказ" cards; slug is always set
    ("slug", pa.string()),
    ("name", pa.string()),
    ("price_kzt", pa.int64()),  # null for "На заказ" cards
    ("on_order", pa.bool_()),
    ("is_rx", pa.bool_()),
    ("pharmacy_count", pa.int32()),
    ("image_url", pa.string()),
    # ms, not s: Parquet has no seconds unit, so "s" would be read back as ms.
    ("fetched_at", pa.timestamp("ms", tz="UTC")),
    ("raw_path", pa.string()),
    ("parser_version", pa.int16()),
])


def fetch_times(day_dir: Path) -> dict[str, datetime]:
    """raw_path -> fetched_at, from the day's manifest.jsonl.

    A page re-fetched after a crash appears twice; the last line wins, which
    is the copy on disk.
    """
    times: dict[str, datetime] = {}
    manifest = day_dir / "manifest.jsonl"
    if manifest.exists():
        for line in manifest.read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            times[row["path"]] = datetime.fromisoformat(row["fetched_at"])
    return times


def page_files(day_dir: Path) -> list[Path]:
    return sorted(day_dir.glob("category=*/page=*.html.gz"))


def build_rows(
    day_dir: Path,
    data_dir: Path,
    parse: Callable[[str], list[Card]] = parse_category_page,
) -> tuple[list[dict], dict[str, int]]:
    """Parse every category page of one day/city. Returns rows and counters.

    `parse` is a parameter so tests can pass a fake parser.
    """
    times = fetch_times(day_dir)
    rows: list[dict] = []
    stats = {"pages": 0, "cards": 0, "empty_pages": 0, "no_fetch_time": 0}
    for path in page_files(day_dir):
        raw_path = path.relative_to(data_dir).as_posix()
        category = path.parent.name.removeprefix("category=")
        page = int(path.name.removeprefix("page=").split(".")[0])
        cards = parse(gzip.decompress(path.read_bytes()).decode("utf-8"))
        stats["pages"] += 1
        stats["cards"] += len(cards)
        if not cards:
            stats["empty_pages"] += 1
        fetched_at = times.get(raw_path)
        if fetched_at is None:
            stats["no_fetch_time"] += 1
        for card in cards:
            rows.append({
                "category": category,
                "page": page,
                **asdict(card),
                "fetched_at": fetched_at,
                "raw_path": raw_path,
                "parser_version": PARSER_VERSION,
            })
    return rows, stats


def write_parquet(rows: list[dict], out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    table = pa.Table.from_pylist(rows, schema=SCHEMA)
    tmp = out.with_suffix(".tmp")
    pq.write_table(table, tmp, compression="zstd")
    tmp.replace(out)


def build_day(data_dir: Path, dt: str, city: str) -> tuple[Path, dict[str, int]]:
    day_dir = data_dir / "raw" / f"dt={dt}" / f"city={city}"
    if not day_dir.is_dir():
        raise FileNotFoundError(f"no raw data for {day_dir}")
    rows, stats = build_rows(day_dir, data_dir)
    out = data_dir / "silver" / "cards" / f"dt={dt}" / f"city={city}" / "cards.parquet"
    write_parquet(rows, out)
    stats["unique_drugs"] = len({r["slug"] for r in rows})
    stats["on_order"] = sum(r["on_order"] for r in rows)
    return out, stats


def main() -> None:
    from iteka.snapshot import KZ_TZ  # same "today" as the crawler

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dt", help="day to build (YYYY-MM-DD); default: today in KZ")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    s = load_settings()
    dt = args.dt or datetime.now(KZ_TZ).date().isoformat()
    out, stats = build_day(s.data_dir, dt, s.city)
    log.info("wrote %s: %s", out, stats)
    if stats["no_fetch_time"]:
        log.warning("%d page(s) missing from manifest.jsonl", stats["no_fetch_time"])


if __name__ == "__main__":
    main()
