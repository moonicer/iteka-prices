"""Weekly raw snapshot of the pharmacy directory (/{city}/spisokaptek).

    data/raw/dt=YYYY-MM-DD/city={city}/pharmacies/page={nnn}.html.gz

What it is for: the `dim_pharmacy` table (name, address, lat/lon, id). The id
on these pages (`data-apteka-id`) is the same one drug pages use for each
pharmacy's offer, so prices join straight onto pharmacies.

Why weekly: pharmacies open and close slowly, and it is 15 pages (708
pharmacies in Astana, 48 per page). Run on its own command, so nightly.sh
decides when (Mondays), and a failure here never stops the price crawl.

Same rules as the category crawl: robots.txt, delay, honest User-Agent; it
reuses Snapshot.fetch_to, so pages are saved and logged in the same
manifest.jsonl, and a rerun on the same day skips pages already on disk.

Run:  uv run python -m iteka.pharmacies [--max-pages N]
"""

import argparse
import logging
import re

from iteka.config import load_settings
from iteka.fetch import PoliteFetcher, StopScraping, exit_code
from iteka.snapshot import Snapshot

log = logging.getLogger("iteka.pharmacies")


def list_url(city: str, page: int) -> str:
    base = f"/{city}/spisokaptek"
    return base if page == 1 else f"{base}?page={page}"


def last_page(html: str, city: str) -> int:
    """Highest ?page=N among links to this list (not other links with page=)."""
    pattern = rf"/{re.escape(city)}/spisokaptek\?page=(\d+)"
    return max((int(n) for n in re.findall(pattern, html)), default=1)


def crawl(snap: Snapshot, city: str, max_pages: int | None = None) -> int:
    """Save every page of the pharmacy list; return how many pages it has."""
    pages_dir = snap.day_dir / "pharmacies"

    def get(page: int) -> str | None:
        return snap.fetch_to(list_url(city, page), pages_dir / f"page={page:03d}.html.gz",
                             {"source": "pharmacies", "page": page})

    first = get(1)
    if first is None:
        return 0
    n = last_page(first, city)
    if max_pages:
        n = min(n, max_pages)
    log.info("pharmacy list: %d page(s)", n)
    for page in range(2, n + 1):
        get(page)
    return n


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--max-pages", type=int, help="limit for test runs")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    s = load_settings()

    with PoliteFetcher(s) as f:
        snap = Snapshot(s, f)
        try:
            n = crawl(snap, s.city, args.max_pages)
        except StopScraping as e:
            log.error("STOPPED: %s", e)
            raise SystemExit(exit_code(e))
    log.info("done: pages=%d saved=%d skipped=%d failed=%d",
             n, snap.saved, snap.skipped, len(snap.failed))
    if snap.failed or n == 0:
        raise SystemExit(1)  # gaps: a rerun the same day fetches only the missing pages


if __name__ == "__main__":
    main()
