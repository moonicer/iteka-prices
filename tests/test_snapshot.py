import gzip
import json
from pathlib import Path

from iteka.config import Settings
from iteka.snapshot import (
    Snapshot, card_count, category_pages, category_url, last_page, listed_total,
    read_manifest, write_crawl_record,
)

FIXTURES = Path(__file__).parent / "fixtures"


def test_last_page_finds_max():
    html = '<a href="?GlossaryTnfull_page=2">2</a> <a href="?GlossaryTnfull_page=7">7</a>'
    assert last_page(html) == 7


def test_last_page_defaults_to_1_without_pagination():
    assert last_page("<html>no pager here</html>") == 1


CARD = '<div class="rounded-16 bg-dark-5 p-12">{}</div>'
WITH_PRICE = CARD.format("addToCartButton({drugId: '1', drugPrice: 100})")
ON_ORDER = CARD.format("На заказ")  # no cart button, no price


def fake_page(cards: int, last: int = 4, on_order: int = 0) -> str:
    """A category page with `cards` cards (of which `on_order` have no price)
    and pagination listing 1..last."""
    pager = " ".join(f'<a href="?GlossaryTnfull_page={n}">{n}</a>' for n in range(2, last + 1))
    return pager + WITH_PRICE * (cards - on_order) + ON_ORDER * on_order


FIRST = "first"  # the URL without a page parameter


class FakeFetcher:
    """Plays the site: page number in the URL -> HTML. Records every request."""

    def __init__(self, pages: dict) -> None:
        self.pages = pages
        self.requested: list = []

    def get(self, url: str) -> str:
        n = int(url.split("=")[-1]) if "=" in url else FIRST
        self.requested.append(n)
        return self.pages[n]


def crawl_one(tmp_path, pages: dict) -> list:
    f = FakeFetcher(pages)
    snap = Snapshot(Settings(data_dir=tmp_path), f)
    snap.category("test-category", max_pages=None)
    return f.requested


def test_site_counts_pages_from_zero(tmp_path):
    # 74 products: first page, then =1 and =2. The site also lists =3: empty.
    pages = {FIRST: fake_page(30, last=3), 1: fake_page(30), 2: fake_page(14)}
    assert crawl_one(tmp_path, pages) == [FIRST, 1, 2]


def test_category_urls():
    assert category_pages(1) == []
    assert category_pages(2) == [0]
    assert category_pages(4) == [0, 2, 3]
    base = "/astana/drug-categories/c"
    assert [category_url("astana", "c", p) for p in (1, 0, 2)] == [
        base, f"{base}?GlossaryTnfull_page=1", f"{base}?GlossaryTnfull_page=2"]


def test_total_from_a_real_title():
    html = gzip.decompress((FIXTURES / "category_antibiotics_p001.html.gz").read_bytes()).decode()
    assert listed_total(html) == 494
    assert listed_total("<title>No number</title>") is None


def test_warns_when_products_are_missing(tmp_path, caplog):
    title = "<title>Category (74) prices</title>"
    crawl_one(tmp_path, {FIRST: title + fake_page(30, last=2), 1: fake_page(14)})
    assert "saved 44 of 74" in caplog.text


def test_on_order_cards_count_as_cards(tmp_path):
    # "На заказ" cards have no price button; they are products all the same.
    title = "<title>Category (30) prices</title>"
    assert crawl_one(tmp_path, {FIRST: title + fake_page(30, last=1, on_order=12)}) == [FIRST]
    assert card_count(fake_page(30, on_order=12)) == 30


def test_single_page_category_asks_for_nothing_else(tmp_path):
    assert crawl_one(tmp_path, {FIRST: fake_page(5, last=1)}) == [FIRST]


# --- Resuming after a crash -------------------------------------------------

PAGES = {FIRST: fake_page(30, last=3), 1: fake_page(30), 2: fake_page(14)}


def snapshot(tmp_path, pages=PAGES):
    f = FakeFetcher(pages)
    return Snapshot(Settings(data_dir=tmp_path, run_date="2026-12-13"), f), f


def test_resume_fetches_only_missing_and_damaged_pages(tmp_path):
    snap, _ = snapshot(tmp_path)
    snap.category("c", None)
    snap._path("c", 1).write_bytes(b"")  # power cut: empty file
    whole = snap._path("c", 0).read_bytes()
    snap._path("c", 0).write_bytes(whole[: len(whole) // 2])  # cut short

    again, f = snapshot(tmp_path)
    again.category("c", None)
    assert f.requested == [FIRST, 1]
    assert again.skipped == 1  # the third page came from disk


def test_manifest_survives_a_line_cut_short(tmp_path):
    snap, _ = snapshot(tmp_path)
    snap.page("c", 1)
    with snap.manifest.open("a") as fh:
        fh.write('{"fetched_at": "2026-')  # crash in the middle of a write
    snap.page("c", 2)
    assert [r["page"] for r in read_manifest(snap.day_dir)] == [1, 2]


def test_run_date_fixes_the_folder_even_after_midnight(tmp_path):
    snap, _ = snapshot(tmp_path)
    assert snap.day_dir == tmp_path / "raw" / "dt=2026-12-13" / "city=astana"


def test_crawl_record_spans_the_whole_crawl(tmp_path):
    rows = [
        {"fetched_at": "2026-12-12T22:10:00+00:00", "category": "c", "path": "a"},
        {"fetched_at": "2026-12-13T05:00:00+00:00", "category": "c", "path": "b"},
        {"fetched_at": "2026-12-13T06:00:00+00:00", "source": "pharmacies", "path": "p"},
    ]
    (tmp_path / "manifest.jsonl").write_text("\n".join(map(json.dumps, rows)) + "\n")
    assert write_crawl_record(tmp_path, failed=0, categories=1) == {
        "started_at": "2026-12-12T22:10:00+00:00",
        "finished_at": "2026-12-13T05:00:00+00:00",
        "pages": 2, "failed": 0, "categories": 1, "cards": 0, "listed": 0,
    }
    assert (tmp_path / "crawl.json").exists()
