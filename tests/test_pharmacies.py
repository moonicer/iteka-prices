import gzip
import json

from iteka.config import Settings
from iteka.fetch import PageFailed
from iteka.pharmacies import crawl, last_page, list_url
from iteka.snapshot import Snapshot


def fake_list(last: int) -> str:
    links = " ".join(f'<a href="/astana/spisokaptek?page={n}">{n}</a>' for n in range(2, last + 1))
    # Other links with "page=" (like map widgets) must not count as pages.
    return links + ' <a href="/astana/apteka/x?LoaderDoctor_page=99">doc</a>'


class FakeFetcher:
    def __init__(self, pages: dict[int, str], fail: set[int] = frozenset()) -> None:
        self.pages, self.fail = pages, fail
        self.requested: list[str] = []

    def get(self, url: str) -> str:
        self.requested.append(url)
        n = int(url.split("=")[-1]) if "?page=" in url else 1
        if n in self.fail:
            raise PageFailed(url)
        return self.pages[n]


def test_list_url():
    assert list_url("astana", 1) == "/astana/spisokaptek"
    assert list_url("astana", 3) == "/astana/spisokaptek?page=3"


def test_last_page_ignores_other_page_params():
    assert last_page(fake_list(15), "astana") == 15
    assert last_page("<html>no pager</html>", "astana") == 1


def test_saves_every_page_with_its_manifest_row(tmp_path):
    f = FakeFetcher({n: fake_list(3) for n in (1, 2, 3)})
    snap = Snapshot(Settings(data_dir=tmp_path), f)

    assert crawl(snap, "astana") == 3
    assert f.requested == ["/astana/spisokaptek", "/astana/spisokaptek?page=2",
                           "/astana/spisokaptek?page=3"]
    saved = sorted((snap.day_dir / "pharmacies").glob("page=*.html.gz"))
    assert [p.name for p in saved] == ["page=001.html.gz", "page=002.html.gz", "page=003.html.gz"]
    assert gzip.decompress(saved[0].read_bytes()).decode() == fake_list(3)
    rows = [json.loads(line) for line in (snap.day_dir / "manifest.jsonl").read_text().splitlines()]
    assert [(r["source"], r["page"]) for r in rows] == [("pharmacies", 1), ("pharmacies", 2),
                                                        ("pharmacies", 3)]


def test_rerun_same_day_fetches_only_missing_pages(tmp_path):
    pages = {n: fake_list(3) for n in (1, 2, 3)}
    first = Snapshot(Settings(data_dir=tmp_path), FakeFetcher(pages, fail={2}))
    crawl(first, "astana")
    assert first.failed and first.failed[0][:2] == ("pharmacies", 2)

    f = FakeFetcher(pages)
    crawl(Snapshot(Settings(data_dir=tmp_path), f), "astana")
    assert f.requested == ["/astana/spisokaptek?page=2"]  # 1 and 3 are on disk
