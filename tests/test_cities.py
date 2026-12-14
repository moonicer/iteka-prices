import gzip
import html
import re
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

from iteka.cities import CITIES, DAILY, WEEKLY, cities_for

FIXTURE = Path(__file__).parent / "fixtures" / "category_antibiotics_p001.html.gz"


def site_cities() -> dict[str, str]:
    """slug -> name from the citySelector({...}) block of a saved page."""
    page = html.unescape(gzip.decompress(FIXTURE.read_bytes()).decode("utf-8"))
    start = page.find("citySelector(")
    block = page[start:page.find("})", start)]
    return {slug: name for name, slug in re.findall(r"'name':'([^']+)'.*?'lat':'([^']+)'", block)}


def test_city_list_matches_the_site():
    assert CITIES == site_cities()


def test_every_city_is_crawled_exactly_once_a_week_or_daily():
    weekly = Counter(c for night in WEEKLY.values() for c in night)
    assert all(n == 1 for n in weekly.values()), "a city is scheduled twice"
    assert set(weekly) | set(DAILY) == set(CITIES)
    assert not set(weekly) & set(DAILY)


MONDAY, SUNDAY = date(2026, 12, 14), date(2026, 12, 20)


def finish(data_dir, day, city):
    d = data_dir / "raw" / f"dt={day}" / f"city={city}"
    d.mkdir(parents=True)
    (d / "crawl.json").write_text("{}")


def test_monday_to_saturday_is_balanced_and_starts_with_astana(tmp_path):
    for n in range(6):
        cities = cities_for(MONDAY + timedelta(days=n), tmp_path)
        assert cities[0] == "astana" and len(cities) == 5


def test_sunday_is_only_astana_when_nothing_was_missed(tmp_path):
    for weekday, cities in WEEKLY.items():
        for city in cities:
            finish(tmp_path, MONDAY + timedelta(days=weekday - 1), city)
    assert cities_for(SUNDAY, tmp_path) == ["astana"]


def test_sunday_catches_up_cities_that_did_not_finish(tmp_path):
    for weekday, cities in WEEKLY.items():
        for city in cities:
            if city != "taraz":
                finish(tmp_path, MONDAY + timedelta(days=weekday - 1), city)
    # Taraz: a crawl that crashed (folder, no crawl.json) and one from last week.
    (tmp_path / "raw" / "dt=2026-12-19" / "city=taraz").mkdir()
    finish(tmp_path, SUNDAY - timedelta(days=8), "taraz")
    assert cities_for(SUNDAY, tmp_path) == ["astana", "taraz"]
    # Finished today: still listed, so a resumed night uploads it too.
    finish(tmp_path, SUNDAY, "taraz")
    assert cities_for(SUNDAY, tmp_path) == ["astana", "taraz"]
