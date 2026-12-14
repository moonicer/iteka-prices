import shutil
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from iteka.basket import SLUGS
from iteka.finder import clean, km, load
from iteka.silver import write_parquet
from iteka.tables import build_day
from tests.test_parse_pages import PAGE
from tests.test_tables_photos import CITY, DT, save

NOW = datetime(2026, 12, 15, 10)


def offer(pid, price, lat=51.15, lon=71.43, minutes=0):
    return {"pharmacy_id": pid, "price_kzt": price, "lat": lat, "lon": lon,
            "fetched_at": NOW + timedelta(minutes=minutes)}


def test_basket_is_40_different_medicines():
    assert len(SLUGS) == len(set(SLUGS)) == 40


def test_distance():
    assert abs(km(51.0, 71.0, 52.0, 71.0) - 111.32) < 0.01
    assert 69 < km(51.15, 71.0, 51.15, 72.0) < 71  # a degree of longitude is shorter here


def test_newest_offer_of_a_pharmacy_wins():
    good, _ = clean([offer("a", 2500, minutes=5), offer("a", 2400)])
    assert [o["price_kzt"] for o in good] == [2500]


def test_typing_errors_are_left_out_and_counted():
    good, odd = clean([offer("a", 2400), offer("b", 2500), offer("c", 2600),
                       offer("d", 250), offer("e", 25000)])
    assert [o["pharmacy_id"] for o in good] == ["a", "b", "c"] and odd == 2


def test_pharmacies_without_a_believable_place_are_left_out():
    good, odd = clean([offer("a", 2400), offer("b", 2500), offer("c", 2500),
                       offer("none", 2400, lat=None, lon=None), offer("far", 2400, lat=52.0)])
    assert [o["pharmacy_id"] for o in good] == ["a", "b", "c"] and odd == 0


def test_no_offers():
    assert clean([offer("a", None)]) == ([], 0)


def test_load_joins_names_and_offers(tmp_path):
    save(tmp_path, "drugs/smekta/page=001.html.gz", PAGE)
    (tmp_path / "raw" / f"dt={DT}" / f"city={CITY}" / "manifest.jsonl").write_text(
        '{"fetched_at": "2026-12-15T05:00:00+00:00", "path": "raw/dt=%s/city=%s/drugs/smekta/'
        'page=001.html.gz"}\n' % (DT, CITY))
    build_day(tmp_path, DT, CITY)
    write_parquet([{"slug": "smekta", "name": "Смекта"}],
                  tmp_path / "silver" / "cards" / f"dt={DT}" / f"city={CITY}" / "cards.parquet")
    [drug], [pharmacy] = load(tmp_path, CITY, ["smekta", "not-sold"])
    assert drug["name"] == "Смекта" and drug["seen"] == 1797310800000
    assert drug["offers"] == [[0, 2400]] and pharmacy[2:4] == [51.17, 71.42]


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node.js")
def test_trip_planner():
    script = Path(__file__).with_name("plan.test.js")
    done = subprocess.run(["node", "--test", str(script)], capture_output=True, text=True,
                          encoding="utf-8")
    assert done.returncode == 0, done.stdout
