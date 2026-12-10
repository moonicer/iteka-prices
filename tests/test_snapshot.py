import gzip
from pathlib import Path

from iteka.config import Settings
from iteka.snapshot import Snapshot, last_page, worth_fetching_last

FIXTURES = Path(__file__).parent / "fixtures"


def test_last_page_finds_max():
    html = '<a href="?GlossaryTnfull_page=2">2</a> <a href="?GlossaryTnfull_page=7">7</a>'
    assert last_page(html) == 7


def test_last_page_defaults_to_1_without_pagination():
    assert last_page("<html>no pager here</html>") == 1


def fake_page(cards: int, last: int = 4) -> str:
    """A category page with `cards` cards and pagination listing 1..last."""
    pager = " ".join(f'<a href="?GlossaryTnfull_page={n}">{n}</a>' for n in range(2, last + 1))
    return pager + " addToCartButton(" * cards


class FakeFetcher:
    """Plays the site: page number -> HTML. Records every URL requested."""

    def __init__(self, pages: dict[int, str]) -> None:
        self.pages = pages
        self.requested: list[int] = []

    def get(self, url: str) -> str:
        n = int(url.split("=")[-1]) if "=" in url else 1
        self.requested.append(n)
        return self.pages[n]


def crawl_one(tmp_path, pages: dict[int, str]) -> list[int]:
    f = FakeFetcher(pages)
    snap = Snapshot(Settings(data_dir=tmp_path), f)
    snap.category("test-category", max_pages=None)
    return f.requested


def test_real_full_page_means_fetch_last():
    html = gzip.decompress((FIXTURES / "category_antibiotics_p001.html.gz").read_bytes()).decode()
    assert worth_fetching_last(html)  # 30 cards


def test_unknown_previous_page_means_fetch_last():
    assert worth_fetching_last(None)  # it failed: don't guess, fetch


def test_skips_listed_last_page_after_a_short_page(tmp_path):
    # Like antibiotics on 2026-12-09: page 3 has 14 cards, page 4 is listed but empty.
    pages = {1: fake_page(30), 2: fake_page(30), 3: fake_page(14), 4: fake_page(0)}
    assert crawl_one(tmp_path, pages) == [1, 2, 3]


def test_short_page_in_the_middle_does_not_stop_the_crawl(tmp_path):
    # Middle pages are often short (27, 28, 29 cards); only the LAST is judged.
    pages = {1: fake_page(27), 2: fake_page(29), 3: fake_page(30), 4: fake_page(12)}
    assert crawl_one(tmp_path, pages) == [1, 2, 3, 4]


def test_single_page_category_never_asks_for_page_2(tmp_path):
    assert crawl_one(tmp_path, {1: fake_page(5, last=1)}) == [1]
