from datetime import date, datetime, time

from iteka.config import Settings
from iteka.drugs import (
    MEDICINE,
    build_queue,
    crawl,
    drug_url,
    last_page,
    last_visits,
    stop_time,
)
from iteka.snapshot import KZ_TZ, Snapshot

DT = "2026-12-15"


class FakeSite:
    """slug -> number of pharmacy pages; an unknown slug is a 404."""

    def __init__(self, pages: dict[str, int]) -> None:
        self.pages, self.requested = pages, []

    def get(self, url: str) -> str | None:
        slug = url.split("/medicaments/")[1].split("?")[0]
        self.requested.append((slug, int(url.split("page=")[1]) if "page=" in url else 1))
        if slug not in self.pages:
            return None
        # The site's own links really look like this: "?sort=price1?page=2".
        return "page" + "".join(f'<a href="/astana/medicaments/{slug}?sort=price1?page={n}">'
                                for n in range(2, self.pages[slug] + 1))


def run(tmp_path, pages, queue, max_pages=100, out_of_time=lambda: False, first_visit=frozenset(),
        basket=frozenset()):
    site = FakeSite(pages)
    snap = Snapshot(Settings(data_dir=tmp_path, run_date=DT), site)
    crawl(snap, "astana", queue, max_pages, out_of_time, first_visit, basket)
    return site.requested


def test_urls():
    assert drug_url("astana", "smekta", 1) == "/astana/medicaments/smekta?sort=price1"
    assert drug_url("astana", "smekta", 2) == "/astana/medicaments/smekta?sort=price1&page=2"


def test_last_page_ignores_other_drugs():
    html = ('<a href="/astana/medicaments/smekta?sort=price1?page=3">'
            '<a href="/astana/medicaments/other?page=19">')
    assert last_page(html, "smekta") == 3
    assert last_page("", "smekta") == 1


def test_queue_popular_then_started_today_then_longest_waiting():
    ranked = ["top", "a", "b", "c", "d"]
    visits = {"top": "2026-12-14", "a": "2026-12-14", "b": DT, "c": "2026-12-01"}
    assert build_queue(ranked, visits, DT, popular=1) == ["top", "b", "d", "c", "a"]


def test_at_most_three_pages_per_drug(tmp_path):
    assert run(tmp_path, {"big": 19, "small": 1}, ["big", "small"]) == [
        ("big", 1), ("big", 2), ("big", 3), ("small", 1)]


def test_budget_is_per_day_across_restarts(tmp_path):
    pages = {"a": 1, "b": 1, "c": 1, "d": 1}
    assert run(tmp_path, pages, list("abcd"), max_pages=2) == [("a", 1), ("b", 1)]
    assert run(tmp_path, pages, list("abcd"), max_pages=2) == []
    assert run(tmp_path, pages, list("abcd"), max_pages=3) == [("c", 1)]


def test_stops_when_out_of_time(tmp_path):
    assert run(tmp_path, {"a": 1}, ["a"], out_of_time=lambda: True) == []


def test_a_drug_that_is_gone_counts_as_visited(tmp_path):
    run(tmp_path, {"a": 1}, ["gone", "a"])
    assert last_visits(tmp_path, "astana") == {"gone": DT, "a": DT}


def test_medicines_go_before_other_products_that_waited_as_long():
    ranked = ["shampoo", "pill", "syrup"]
    assert build_queue(ranked, {}, DT, popular=0, first_of_all={"pill", "syrup"}) == [
        "pill", "syrup", "shampoo"]
    assert MEDICINE.search("preparaty-pri-zabolevaniyah-gorla")
    assert MEDICINE.search("antibakterialjnye-preparaty-i-antibiotiki")
    assert not MEDICINE.search("tovary-po-uhodu-dlya-volos")


def test_first_visit_takes_one_page(tmp_path):
    assert run(tmp_path, {"new": 5, "known": 2}, ["new", "known"], first_visit={"new"}) == [
        ("new", 1), ("known", 1), ("known", 2)]


def test_basket_drugs_get_every_page(tmp_path):
    assert len(run(tmp_path, {"smekta": 19}, ["smekta"], basket={"smekta"})) == 19


def test_visits_before_today_ignore_today(tmp_path):
    run(tmp_path, {"a": 1}, ["a"])
    assert last_visits(tmp_path, "astana", before=DT) == {}


def test_drug_run_stops_before_the_next_crawl_day():
    day = date(2026, 12, 29)
    assert stop_time(day, time(2, 45)) == datetime(2026, 12, 30, 2, 45, tzinfo=KZ_TZ)
    assert stop_time(day, time(23, 30)) == datetime(2026, 12, 29, 23, 30, tzinfo=KZ_TZ)
