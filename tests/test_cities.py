import gzip
import html
import re
from collections import Counter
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


def test_astana_first_every_night():
    for day in range(1, 8):
        assert cities_for(day)[0] == "astana"
