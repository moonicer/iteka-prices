import gzip
import json

import duckdb
import httpx
import pytest

from iteka.photos import download, file_for, signals_say_no, wanted
from iteka.tables import build_day
from tests.test_parse_pages import OFFER, PAGE

DT, CITY = "2026-12-15", "astana"
PHOTO = "https://assets.i-teka.kz/uploads/glossary/1.png"


def save(data_dir, name, html):
    path = data_dir / "raw" / f"dt={DT}" / f"city={CITY}" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(gzip.compress(html.encode()))


def test_all_tables_are_built_and_join(tmp_path):
    save(tmp_path, "pharmacies/page=001.html.gz", OFFER.format(id=5533, point="51.17,71.42"))
    save(tmp_path, "drugs/smekta/page=001.html.gz", PAGE)
    save(tmp_path, "drugs/smekta/page=002.html.gz", PAGE)
    stats = build_day(tmp_path, DT, CITY)
    assert stats == {"pages": 3, "bad_pages": 0, "pharmacies": 1, "offers": 2,
                     "history": 2, "drug_info": 1, "leaflets": 2}
    silver = (tmp_path / "silver").as_posix()
    assert duckdb.sql(f"""select o.price_kzt, p.lat from '{silver}/offers/*/*/*.parquet' o
        join '{silver}/pharmacies/*/*/*.parquet' p using (pharmacy_id) limit 1""").fetchall() == [
        (2400, 51.17)]


def test_many_broken_pages_fail_the_build(tmp_path):
    save(tmp_path, "pharmacies/page=001.html.gz", "<div data-apteka-id='1'>no link</div>")
    with pytest.raises(RuntimeError, match="layout changed"):
        build_day(tmp_path, DT, CITY)


class FakeFetcher:
    def get_response(self, url):
        kind = "image/png" if url == PHOTO else "text/html"
        return httpx.Response(200, content=b"bytes", headers={"content-type": kind})


def test_each_photo_is_downloaded_once(tmp_path):
    save(tmp_path, "drugs/smekta/page=001.html.gz", PAGE.replace("IMAGE", PHOTO))
    build_day(tmp_path, DT, CITY)
    assert wanted(tmp_path) == [(PHOTO, "smekta")]
    assert download(tmp_path, FakeFetcher(), wanted(tmp_path), DT) == 1
    assert wanted(tmp_path) == []
    row = json.loads((tmp_path / "images" / "index" / f"dt={DT}.jsonl").read_text())
    assert row["drug_slug"] == "smekta" and row["bytes"] == 5


def test_only_images_are_saved(tmp_path):
    assert download(tmp_path, FakeFetcher(), [("https://assets.i-teka.kz/a.png", "x")], DT) == 0


def test_photo_path_stays_in_its_folder(tmp_path):
    assert file_for(tmp_path, "https://h/..%2F..%2Fx.png").parent == tmp_path / "images"


def test_content_signals():
    assert not signals_say_no("# (b) If a content-signal = no, you may not\nUser-agent: *\n")
    assert signals_say_no("User-agent: *\nContent-Signal: search=yes, ai-train=no\n")
