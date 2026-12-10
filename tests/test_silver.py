"""Tests for silver.py with a fake parser, so they don't depend on parse_card.

The fake parser turns a page like "4516:140,315845:204" into Cards, which keeps
each test's input readable.
"""

import gzip
import json

import duckdb
import pyarrow.parquet as pq

from iteka.parse import PARSER_VERSION, Card
from iteka.silver import SCHEMA, build_day, build_rows

DT, CITY = "2026-12-09", "astana"


def fake_parse(html: str) -> list[Card]:
    cards = []
    for pos, item in enumerate(filter(None, html.split(",")), start=1):
        drug_id, price = item.split(":")
        cards.append(Card(pos, drug_id, f"drug-{drug_id}", f"Drug {drug_id}",
                          int(price), False, True, 5, "img.svg"))
    return cards


def make_day(data_dir, pages: dict[tuple[str, int], str], manifest: bool = True):
    """Write raw pages (and a manifest) the way snapshot.py does."""
    day = data_dir / "raw" / f"dt={DT}" / f"city={CITY}"
    lines = []
    for (category, page), html in pages.items():
        path = day / f"category={category}" / f"page={page:03d}.html.gz"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(gzip.compress(html.encode()))
        lines.append(json.dumps({
            "fetched_at": f"{DT}T22:0{page}:00+00:00",
            "path": path.relative_to(data_dir).as_posix(),
        }))
    if manifest:
        (day / "manifest.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return day


def test_rows_carry_their_origin(tmp_path):
    day = make_day(tmp_path, {("antibiotics", 1): "4516:140,315845:204",
                              ("antibiotics", 2): "338047:8000"})
    rows, stats = build_rows(day, tmp_path, parse=fake_parse)

    assert stats == {"pages": 2, "cards": 3, "empty_pages": 0, "no_fetch_time": 0}
    first = rows[0]
    assert (first["category"], first["page"], first["position"]) == ("antibiotics", 1, 1)
    assert (first["drug_id"], first["price_kzt"]) == ("4516", 140)
    assert first["raw_path"].endswith("category=antibiotics/page=001.html.gz")
    assert first["fetched_at"].isoformat() == f"{DT}T22:01:00+00:00"
    assert first["parser_version"] == PARSER_VERSION
    assert rows[2]["page"] == 2 and rows[2]["position"] == 1


def test_empty_page_and_missing_manifest_are_counted_not_fatal(tmp_path):
    day = make_day(tmp_path, {("a", 1): "1:10", ("a", 2): ""}, manifest=False)
    rows, stats = build_rows(day, tmp_path, parse=fake_parse)
    assert len(rows) == 1
    assert stats["empty_pages"] == 1
    assert stats["no_fetch_time"] == 2
    assert rows[0]["fetched_at"] is None


def test_parquet_has_the_fixed_schema_and_is_rebuilt_not_appended(tmp_path, monkeypatch):
    monkeypatch.setattr("iteka.silver.parse_category_page", fake_parse)
    monkeypatch.setattr("iteka.silver.build_rows.__defaults__", (fake_parse,))
    make_day(tmp_path, {("a", 1): "1:10,2:20", ("b", 1): "2:20"})

    out, stats = build_day(tmp_path, DT, CITY)
    out_again, _ = build_day(tmp_path, DT, CITY)  # same day twice

    table = pq.read_table(out)
    assert out == out_again
    assert table.schema.equals(SCHEMA)
    assert table.num_rows == 3  # not 6: re-running replaces the file
    assert stats["unique_drugs"] == 2  # drug 2 is in two categories
    assert not list(out.parent.glob("*.tmp"))


def test_duckdb_reads_dt_and_city_from_folder_names(tmp_path, monkeypatch):
    monkeypatch.setattr("iteka.silver.build_rows.__defaults__", (fake_parse,))
    make_day(tmp_path, {("a", 1): "1:10,2:20"})
    build_day(tmp_path, DT, CITY)

    glob = (tmp_path / "silver/cards/*/*/*.parquet").as_posix()
    rows = duckdb.sql(
        f"select dt, city, count(*) from read_parquet('{glob}', hive_partitioning=true) "
        "group by all"
    ).fetchall()
    assert [(str(dt), city, n) for dt, city, n in rows] == [(DT, CITY, 2)]
