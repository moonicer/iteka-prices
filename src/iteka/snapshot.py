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
- Resumable: pages already on disk are skipped, so a crashed run can be
  restarted without re-fetching (less load on the site, less time).
- Categories overlap (parents like "lekarstvennye-preparaty-i-bad" contain
  children). We accept duplicates in raw and deduplicate by drugId when
  parsing: raw data should mirror the site, not our assumptions.

Run:  uv run python -m iteka.snapshot [--max-categories N] [--max-pages N]
"""

import argparse
import gzip
import json
import logging
import re
from collections import deque
from datetime import datetime, timedelta, timezone
from pathlib import Path

from iteka.config import Settings, load_settings
from iteka.fetch import DisallowedByRobots, PoliteFetcher, StopScraping

log = logging.getLogger("iteka.snapshot")

# Kazakhstan uses a single time zone, UTC+5. The partition date is the local
# date, so "the 8th" means the 8th in Astana, not in UTC.
KZ_TZ = timezone(timedelta(hours=5))

SEED_CATEGORY = "antibakterialjnye-preparaty-i-antibiotiki"
PAGE_PARAM = "GlossaryTnfull_page"


def category_slugs(html: str, city: str) -> list[str]:
    pattern = rf'href="/{re.escape(city)}/drug-categories/([a-z0-9-]+)"'
    return sorted(set(re.findall(pattern, html)))


def last_page(html: str) -> int:
    pages = [int(n) for n in re.findall(rf"{PAGE_PARAM}=(\d+)", html)]
    return max(pages, default=1)


def category_url(city: str, slug: str, page: int) -> str:
    base = f"/{city}/drug-categories/{slug}"
    return base if page == 1 else f"{base}?{PAGE_PARAM}={page}"


class Snapshot:
    def __init__(self, s: Settings, fetcher: PoliteFetcher) -> None:
        self.s = s
        self.f = fetcher
        self.dt = datetime.now(KZ_TZ).date().isoformat()
        self.day_dir = s.data_dir / "raw" / f"dt={self.dt}" / f"city={s.city}"
        self.day_dir.mkdir(parents=True, exist_ok=True)
        self.manifest = self.day_dir / "manifest.jsonl"
        self.saved = self.skipped = 0

    def _path(self, slug: str, page: int) -> Path:
        return self.day_dir / f"category={slug}" / f"page={page:03d}.html.gz"

    def page(self, slug: str, page: int) -> str | None:
        """Return the page's HTML, from disk if saved today, else from the site."""
        path = self._path(slug, page)
        if path.exists():
            self.skipped += 1
            return gzip.decompress(path.read_bytes()).decode("utf-8")

        url = category_url(self.s.city, slug, page)
        html = self.f.get(url)
        if html is None:  # 404
            log.warning("404 %s", url)
            return None

        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")  # write-then-rename: no half-written files
        tmp.write_bytes(gzip.compress(html.encode("utf-8")))
        tmp.replace(path)
        self._log_manifest(url, path, slug, page, len(html))
        self.saved += 1
        return html

    def _log_manifest(self, url: str, path: Path, slug: str, page: int, n: int) -> None:
        row = {
            "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "url": self.s.base_url + url,
            "category": slug,
            "page": page,
            "chars": n,
            "path": path.relative_to(self.s.data_dir).as_posix(),
        }
        with self.manifest.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")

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
        n = last_page(first)
        if max_pages:
            n = min(n, max_pages)
        log.info("category %s: %d page(s)", slug, n)
        for p in range(2, n + 1):
            self.page(slug, p)
        return found


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--max-categories", type=int, help="limit for test runs")
    ap.add_argument("--max-pages", type=int, help="limit pages per category")
    args = ap.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    s = load_settings()

    with PoliteFetcher(s) as f:
        snap = Snapshot(s, f)
        # Breadth-first discovery: a queue of categories to visit and a set of
        # everything already queued, so each category is crawled exactly once
        # even though every page links to dozens of others.
        queue = deque([SEED_CATEGORY])
        seen = {SEED_CATEGORY}
        done = 0

        try:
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
            log.info("categories crawled: %d, discovered: %d", done, len(seen))
            (snap.day_dir / "categories.txt").write_text("\n".join(sorted(seen)) + "\n")
        except StopScraping as e:
            log.error("STOPPED: %s", e)
            raise SystemExit(2)
        finally:
            log.info("done: saved=%d skipped=%d -> %s", snap.saved, snap.skipped, snap.day_dir)


if __name__ == "__main__":
    main()
