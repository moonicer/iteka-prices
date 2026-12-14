"""Daily raw snapshot of i-teka category pages.

What it does:
1. Starts from one seed category and discovers categories breadth-first: every
   `/{city}/drug-categories/{slug}` link on a category's page 1 is queued.
   (The side menu shows only ~44 categories; parents such as
   "lekarstvennye-preparaty-i-bad" link to ~50 more, some nested deeper.)
2. For each category: fetches page 1, reads the last page number from the
   pagination, then fetches pages 2..N.
3. Saves each page as gzipped HTML, unchanged, under
   data/raw/dt=YYYY-MM-DD/city={city}/category={slug}/page={nnn}.html.gz
   and appends one line per page to a manifest.jsonl in the same day folder.

Design choices (why):
- Raw first, parse later ("bronze" layer). If the parser has a bug, we re-parse
  saved days instead of re-scraping, and we never lose a day of history.
- `dt=` folders (Hive-style partitions) let DuckDB/dbt read one day or all days
  with a glob, and make each day's data append-only and independent.
- One broken page (5xx/timeouts after retries) is skipped, not fatal: it is
  noted, retried once after a pause at the end, and listed in failed.jsonl.
  Only signs of being blocked (403, 429, CAPTCHA, many errors in a row) stop
  the run.
- Resumable: pages already on disk are skipped, so a crashed run can be
  restarted without re-fetching (less load on the site, less time).
- The site is live: prices and stock change while we crawl. So a day is not one
  instant: every page has its own fetched_at, and crawl.json says when the
  city's crawl began and ended and whether it has gaps. A drug missing from a
  day without a gap-free crawl.json was not seen; that is not "out of stock".
- Categories overlap (parents like "lekarstvennye-preparaty-i-bad" contain
  children). We accept duplicates in raw and deduplicate by drugId when
  parsing: raw data should mirror the site, not our assumptions.

Run:  uv run python -m iteka.snapshot [--max-categories N] [--max-pages N]
"""

import argparse
import gzip
import json
import logging
import os
import re
import time
import zlib
from collections import deque
from datetime import datetime, timedelta, timezone
from pathlib import Path

from iteka.config import Settings, load_settings
from iteka.fetch import DisallowedByRobots, PageFailed, PoliteFetcher, StopScraping

log = logging.getLogger("iteka.snapshot")

# Kazakhstan uses a single time zone, UTC+5. The partition date is the local
# date, so "the 8th" means the 8th in Astana, not in UTC.
KZ_TZ = timezone(timedelta(hours=5))

SEED_CATEGORY = "antibakterialjnye-preparaty-i-antibiotiki"
PAGE_PARAM = "GlossaryTnfull_page"

# Before retrying pages that failed, wait this long: an overloaded server
# usually recovers within minutes, and we don't want to hit it while it's down.
RETRY_PAUSE_S = 600


def category_slugs(html: str, city: str) -> list[str]:
    pattern = rf'href="/{re.escape(city)}/drug-categories/([a-z0-9-]+)"'
    return sorted(set(re.findall(pattern, html)))


FULL_PAGE = 30  # cards on a full category page
# The <div> of one drug card. Count these, not "addToCartButton(": cards of
# drugs that are only "На заказ" (on order) have no cart button and no price.
CARD_MARKER = "rounded-16 bg-dark-5 p-12"


def card_count(html: str) -> int:
    return html.count(CARD_MARKER)


def worth_fetching_last(prev_html: str | None) -> bool:
    """Should we fetch the last page the pagination lists?

    The site's pagination lists one page too many: on 2026-12-08/09 the last
    listed page was empty in every multi-page category (134 of 134). Every
    other page holds exactly 30 cards, except the real last one. So: fetch the
    listed last page only if the page before it was full (or unknown, because
    it failed). Skips about 70% of those empty requests and loses no cards in
    the saved days.
    """
    return prev_html is None or card_count(prev_html) >= FULL_PAGE


def last_page(html: str) -> int:
    pages = [int(n) for n in re.findall(rf"{PAGE_PARAM}=(\d+)", html)]
    return max(pages, default=1)


def category_url(city: str, slug: str, page: int) -> str:
    base = f"/{city}/drug-categories/{slug}"
    return base if page == 1 else f"{base}?{PAGE_PARAM}={page}"


def read_saved(path: Path) -> str | None:
    """HTML of a page already on disk, or None if it must be fetched.

    A power cut can leave a file empty or cut short. Trusting it would turn
    the crash into a permanent hole in that day, so treat it as not saved.
    """
    try:
        return gzip.decompress(path.read_bytes()).decode("utf-8") or None
    except FileNotFoundError:
        return None
    except (EOFError, OSError, UnicodeDecodeError, zlib.error) as e:
        log.warning("damaged file %s (%s): fetching it again", path, e)
        return None


def write_crawl_record(day_dir: Path, failed: int, categories: int) -> dict | None:
    """Write crawl.json: this city's crawl reached the end. Returns the record.

    Times come from the manifest, not from this process, so after a crash and
    a resume they still cover the whole crawl: a wide gap between started_at
    and finished_at shows that the day's prices are hours apart.
    """
    rows = [r for r in read_manifest(day_dir) if "category" in r]
    if not rows:
        return None
    times = [r["fetched_at"] for r in rows]
    record = {
        "started_at": min(times),
        "finished_at": max(times),
        "pages": len({r["path"] for r in rows}),
        "failed": failed,
        "categories": categories,
    }
    (day_dir / "crawl.json").write_text(json.dumps(record) + "\n", encoding="utf-8")
    return record


def read_manifest(day_dir: Path) -> list[dict]:
    """Rows of manifest.jsonl, skipping a line cut short by a crash."""
    path = day_dir / "manifest.jsonl"
    rows = []
    if path.exists():
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                if line.strip():
                    log.warning("unreadable line in %s, skipped", path)
    return rows


class Snapshot:
    def __init__(self, s: Settings, fetcher: PoliteFetcher) -> None:
        self.s = s
        self.f = fetcher
        self.dt = s.run_date or datetime.now(KZ_TZ).date().isoformat()
        self.day_dir = s.data_dir / "raw" / f"dt={self.dt}" / f"city={s.city}"
        self.day_dir.mkdir(parents=True, exist_ok=True)
        self.manifest = self.day_dir / "manifest.jsonl"
        self.saved = self.skipped = 0
        self.failed: list[tuple[str, int, str]] = []  # (slug, page, reason)

    def _path(self, slug: str, page: int) -> Path:
        return self.day_dir / f"category={slug}" / f"page={page:03d}.html.gz"

    def page(self, slug: str, page: int) -> str | None:
        """Return a category page's HTML, from disk if saved today, else from the site."""
        url = category_url(self.s.city, slug, page)
        return self.fetch_to(url, self._path(slug, page), {"category": slug, "page": page})

    def fetch_to(self, url: str, path: Path, meta: dict) -> str | None:
        """Fetch one URL and save it gzipped at `path`, unchanged; log it in the
        manifest with `meta`. Shared by every crawler, so all raw pages are
        saved, skipped and recorded the same way. Returns None on 404 or when
        the page kept failing (it is then listed in self.failed)."""
        saved = read_saved(path)
        if saved is not None:
            self.skipped += 1
            return saved

        try:
            html = self.f.get(url)
        except PageFailed as e:
            log.warning("skipping page: %s", e)
            label = meta.get("category") or meta.get("source", "?")
            self.failed.append((label, meta.get("page", 0), str(e)))
            return None
        if html is None:  # 404
            log.warning("404 %s", url)
            return None

        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")  # write-then-rename: no half-written files
        with tmp.open("wb") as fh:
            fh.write(gzip.compress(html.encode("utf-8")))
            fh.flush()
            os.fsync(fh.fileno())  # really on disk before it gets its final name
        tmp.replace(path)
        self._log_manifest(url, path, meta, len(html))
        self.saved += 1
        return html

    def _log_manifest(self, url: str, path: Path, meta: dict, n: int) -> None:
        row = {
            "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "url": self.s.base_url + url,
            **meta,
            "chars": n,
            "path": path.relative_to(self.s.data_dir).as_posix(),
        }
        # If a crash cut the last line short, start on a new line.
        cut = self.manifest.exists() and not self.manifest.read_bytes().endswith(b"\n")
        with self.manifest.open("a", encoding="utf-8") as fh:
            fh.write(("\n" if cut else "") + json.dumps(row, ensure_ascii=False) + "\n")

    def category(self, slug: str, max_pages: int | None) -> list[str]:
        """Save all pages of one category; return category links found on page 1.

        Page 1 doubles as a discovery source: parent categories list their
        subcategories there, so following those links finds nested categories
        that the site's side menu never shows (no extra requests needed).
        """
        first = self.page(slug, 1)
        if first is None:
            return []
        found = category_slugs(first, self.s.city)
        listed = last_page(first)
        n = min(listed, max_pages) if max_pages else listed
        log.info("category %s: %d page(s)", slug, n)
        prev = first
        for p in range(2, n + 1):
            if p == listed and not worth_fetching_last(prev):
                log.info("category %s: skipping listed last page %d "
                         "(page %d was not full)", slug, p, p - 1)
                break
            prev = self.page(slug, p)
        return found


def crawl(snap: Snapshot, queue: deque, seen: set, done: int, args) -> int:
    """Breadth-first: visit queued categories, queue newly found ones.

    A queue of categories to visit plus a set of everything already queued,
    so each category is crawled once even though every page links to dozens.
    Returns the updated count of categories done.
    """
    while queue:
        if args.max_categories and done >= args.max_categories:
            break
        slug = queue.popleft()
        done += 1
        log.info("[%d done, %d queued] %s", done, len(queue), slug)
        try:
            found = snap.category(slug, args.max_pages)
        except DisallowedByRobots as e:
            log.warning("robots.txt disallows %s, skipping", e)
            continue
        for new in found:
            if new not in seen:
                seen.add(new)
                queue.append(new)
    return done


def retry_failed(snap: Snapshot, seen: set, done: int, args) -> int:
    """Second chance for pages that failed in the first pass."""
    todo, snap.failed = snap.failed, []
    log.info("retrying %d failed page(s) in %ds", len(todo), args.retry_pause)
    time.sleep(args.retry_pause)
    queue: deque = deque()
    for slug, page, _ in todo:
        if page == 1:
            # Page 1 also tells us page count and subcategories: redo the
            # whole category (its other pages are on disk, so they're skipped).
            queue.append(slug)
        else:
            snap.page(slug, page)
    return crawl(snap, queue, seen, done, args)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--max-categories", type=int, help="limit for test runs")
    ap.add_argument("--max-pages", type=int, help="limit pages per category")
    ap.add_argument("--retry-pause", type=int, default=RETRY_PAUSE_S,
                    help="seconds to wait before retrying failed pages")
    args = ap.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    s = load_settings()

    with PoliteFetcher(s) as f:
        snap = Snapshot(s, f)
        queue = deque([SEED_CATEGORY])
        seen = {SEED_CATEGORY}
        try:
            done = crawl(snap, queue, seen, 0, args)
            if snap.failed:
                done = retry_failed(snap, seen, done, args)
            log.info("categories crawled: %d, discovered: %d", done, len(seen))
            (snap.day_dir / "categories.txt").write_text("\n".join(sorted(seen)) + "\n")
            if not (args.max_categories or args.max_pages):  # not for test runs
                write_crawl_record(snap.day_dir, len(snap.failed), done)
        except StopScraping as e:
            log.error("STOPPED: %s", e)
            raise SystemExit(2)
        finally:
            log.info("done: saved=%d skipped=%d failed=%d -> %s",
                     snap.saved, snap.skipped, len(snap.failed), snap.day_dir)
            # Pages still missing after the retry; overwritten each run, so it
            # always shows the current state. A rerun fetches just these.
            with (snap.day_dir / "failed.jsonl").open("w", encoding="utf-8") as fh:
                for slug, page, reason in snap.failed:
                    row = {"category": slug, "page": page, "reason": reason}
                    fh.write(json.dumps(row, ensure_ascii=False) + "\n")

    if snap.failed:
        raise SystemExit(1)  # finished, but with gaps: let the nightly job warn


if __name__ == "__main__":
    main()
