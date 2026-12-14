"""Build the silver tables behind the maps and time series, for one day.

    raw/dt=D/city=C/pharmacies/page=*.gz  -> silver/pharmacies/dt=D/city=C/
    raw/dt=D/city=C/drugs/{slug}/page=*   -> silver/offers, history, drug_info,
                                             leaflets (same folders)

Like silver.py: rebuilt from raw at any time, never edited, each row carries
fetched_at and the parser version. A page that cannot be parsed is counted and
skipped here, because one odd page among 2,000 must not cost the other 1,999;
more than 5% of them fails the build: then the site's layout has changed.

Run:  uv run python -m iteka.tables [--dt YYYY-MM-DD]
"""

import argparse
import logging
from datetime import datetime
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from iteka.config import load_settings
from iteka.parse_pages import PARSER_VERSION, parse_drug_page, parse_pharmacy_list
from iteka.silver import fetch_times
from iteka.snapshot import KZ_TZ, read_saved

log = logging.getLogger("iteka.tables")

TEXT, INT, REAL = pa.string(), pa.int64(), pa.float64()
ORIGIN = [("fetched_at", pa.timestamp("ms", tz="UTC")), ("parser_version", pa.int16())]
PHARMACY = [("pharmacy_id", TEXT), ("slug", TEXT), ("name", TEXT), ("address", TEXT),
            ("lat", REAL), ("lon", REAL), ("updated_text", TEXT)]
SCHEMAS = {
    "pharmacies": pa.schema([*PHARMACY, *ORIGIN]),
    "offers": pa.schema([("drug_slug", TEXT), ("page", pa.int16()), ("position", pa.int16()),
                         ("price_kzt", INT), *PHARMACY, *ORIGIN]),
    "history": pa.schema([("drug_slug", TEXT), ("week", pa.date32()), ("avg_price", REAL),
                          ("popular_price", REAL), *ORIGIN]),
    "drug_info": pa.schema([("drug_slug", TEXT), ("inn", TEXT), ("form", TEXT), ("dose", TEXT),
                            ("pack", TEXT), ("category", TEXT), ("dispensing", TEXT),
                            ("photo_url", TEXT), ("low_price", INT), ("high_price", INT),
                            ("offer_count", INT), *ORIGIN]),
    "leaflets": pa.schema([("drug_slug", TEXT), ("section", pa.int16()), ("title", TEXT),
                           ("text", TEXT), *ORIGIN]),
}


def build_rows(day_dir: Path, data_dir: Path) -> tuple[dict[str, list[dict]], int, int]:
    """All rows of one day and city, plus (pages read, pages that failed)."""
    times = fetch_times(day_dir)
    rows: dict[str, list[dict]] = {name: [] for name in SCHEMAS}
    pages = bad = 0

    def add(table: str, path: Path, items: list[dict], **keys) -> None:
        origin = {"fetched_at": times.get(path.relative_to(data_dir).as_posix()),
                  "parser_version": PARSER_VERSION}
        rows[table] += [{**keys, **item, **origin} for item in items]

    for path in sorted(day_dir.glob("pharmacies/page=*.html.gz")) + sorted(
            day_dir.glob("drugs/*/page=*.html.gz")):
        pages += 1
        try:
            html = read_saved(path) or ""
            if path.parent.name == "pharmacies":
                add("pharmacies", path, parse_pharmacy_list(html))
                continue
            page = int(path.name.removeprefix("page=").split(".")[0])
            slug, parsed = path.parent.name, parse_drug_page(html)
        except Exception as e:
            bad += 1
            log.warning("cannot parse %s: %s: %s", path, type(e).__name__, e)
            continue
        add("offers", path, parsed["offers"], drug_slug=slug, page=page)
        if page == 1:  # the same on every page of a drug
            add("history", path, parsed["history"], drug_slug=slug)
            add("drug_info", path, [parsed["info"]], drug_slug=slug)
            add("leaflets", path, parsed["leaflet"], drug_slug=slug)
    return rows, pages, bad


def build_day(data_dir: Path, dt: str, city: str) -> dict[str, int]:
    rows, pages, bad = build_rows(data_dir / "raw" / f"dt={dt}" / f"city={city}", data_dir)
    if bad > 0.05 * pages:
        raise RuntimeError(f"{bad} of {pages} pages could not be parsed: layout changed?")
    for name, items in rows.items():
        if not items:
            continue
        out = data_dir / "silver" / name / f"dt={dt}" / f"city={city}" / f"{name}.parquet"
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_suffix(".tmp")
        pq.write_table(pa.Table.from_pylist(items, schema=SCHEMAS[name]), tmp, compression="zstd")
        tmp.replace(out)
    return {"pages": pages, "bad_pages": bad, **{name: len(r) for name, r in rows.items()}}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dt", help="day to build (YYYY-MM-DD); default: today in KZ")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    s = load_settings()
    dt = args.dt or s.run_date or datetime.now(KZ_TZ).date().isoformat()
    log.info("%s %s: %s", dt, s.city, build_day(s.data_dir, dt, s.city))


if __name__ == "__main__":
    main()
