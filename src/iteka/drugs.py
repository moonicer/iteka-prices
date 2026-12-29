"""Daily raw crawl of drug pages: which pharmacy sells a drug, at what price.

    data/raw/dt=YYYY-MM-DD/city={city}/drugs/{slug}/page={nnn}.html.gz

Category cards have one price per drug. Drug pages have one price per pharmacy,
which is what "cheapest near me" needs. Join to pharmacies on `data-apteka-id`.

Choices (why), measured on 2026-12-14 for Astana:
- Sorted by price, cheapest first (`?sort=price1`, the site's own sort menu).
  The default order is "last updated", which reshuffles while we page through
  it, so pages 1 and 2 overlap. The first 5 offers on page 1 are pinned by the
  site whatever the order: do not read "first" as "cheapest".
- At most 3 pages (60 pharmacies) per drug. That is every pharmacy for 81% of
  drugs and the cheapest 60 for the rest: 26,166 pages instead of 45,296.
- A page budget per day, not a time budget: pages already on disk count, so a
  crash and a resume cannot add up to more than one day's load on the site.
- A fixed basket of 40 common medicines (basket.py) gets every pharmacy, every
  day: maps and "best price near me" need the dear pharmacies too.
- Every page also has the patient leaflet, the active ingredient (МНН), the
  photo URL and 12 weeks of prices. The assistant needs those for all medicines
  soon, more than it needs every price. So the first visit to a drug takes one
  page only, and medicines go before shampoo and wheelchairs.
- Queue: the drugs sold in most pharmacies every day, then the ones not visited
  for longest. It is rebuilt from the silver cards and the manifests on every
  start, so there is no queue to lose or repair.

Run:  uv run python -m iteka.drugs [--max-pages 2100] [--until 02:45]
"""

import argparse
import logging
import re
from collections.abc import Callable
from datetime import date, datetime, time, timedelta
from pathlib import Path

import duckdb

from iteka.basket import SLUGS as BASKET
from iteka.config import load_settings
from iteka.fetch import PoliteFetcher, StopScraping, exit_code
from iteka.snapshot import KZ_TZ, Snapshot, read_manifest

log = logging.getLogger("iteka.drugs")

POPULAR = 200  # drugs visited every day
PAGES_PER_DRUG = 3
SOURCE = "drugs"


def drug_url(city: str, slug: str, page: int) -> str:
    base = f"/{city}/medicaments/{slug}?sort=price1"
    return base if page == 1 else f"{base}&page={page}"


def last_page(html: str, slug: str) -> int:
    """Highest page number among links to this drug's own pharmacy list."""
    pattern = rf'/medicaments/{re.escape(slug)}\?[^"\s]*page=(\d+)'
    return max((int(n) for n in re.findall(pattern, html)), default=1)


def by_popularity(data_dir: Path, city: str) -> list[str]:
    """Slugs from the newest silver cards, sold in most pharmacies first."""
    files = sorted(data_dir.glob(f"silver/cards/dt=*/city={city}/cards.parquet"))
    if not files:
        raise FileNotFoundError(f"no silver cards for {city}: run iteka.silver first")
    rows = duckdb.execute(
        "select slug from read_parquet(?) group by slug order by max(pharmacy_count) desc, slug",
        [str(files[-1])],
    ).fetchall()
    return [slug for (slug,) in rows]


# Categories of medicines, by words in their slug. Rough on purpose: it only
# decides who goes first; everything else is visited too, later.
MEDICINE = re.compile(
    r"preparat|lekarstv|protivo|sredstva-(lech|pri-|ot-(migreni|kashlya))|kashlya|anestetiki"
    r"|immun|probiotik|uspokoiteljnye|obezboliv|bakteriofag|dermatolog"
)


def medicines(data_dir: Path, city: str) -> set[str]:
    """Slugs from the newest silver cards that are prescription drugs or sit in
    a medicine category."""
    files = sorted(data_dir.glob(f"silver/cards/dt=*/city={city}/cards.parquet"))
    rows = duckdb.execute("select distinct slug, category, is_rx from read_parquet(?)",
                          [str(files[-1])]).fetchall()
    return {slug for slug, category, is_rx in rows if is_rx or MEDICINE.search(category)}


def last_visits(data_dir: Path, city: str, before: str = "9999") -> dict[str, str]:
    """slug -> the last day (dt) we asked for its page, among days < `before`."""
    visits: dict[str, str] = {}
    for day in sorted(data_dir.glob(f"raw/dt=*/city={city}")):
        dt = day.parent.name.removeprefix("dt=")
        if dt >= before:
            continue
        for row in read_manifest(day):
            if row.get("source") == SOURCE:
                visits[row["slug"]] = dt
    return visits


def build_queue(ranked: list[str], visits: dict[str, str], today: str,
                popular: int = POPULAR, first_of_all: set[str] = frozenset()) -> list[str]:
    """Today's order. `ranked` is most popular first; drugs in `first_of_all`
    go before others that have waited equally long.

    Drugs already visited today come before new ones: after a crash, this
    completes a drug that has only some of its pages. Saved pages cost nothing.
    """
    first, rest = ranked[:popular], ranked[popular:]
    started = [s for s in rest if visits.get(s) == today]
    # sorted() keeps the popularity order among drugs with the same last visit;
    # "" (never visited) sorts before any date.
    waiting = sorted((s for s in rest if visits.get(s) != today), 
                     key=lambda s: (visits.get(s, ""), s not in first_of_all))
    return first + started + waiting


def crawl(snap: Snapshot, city: str, queue: list[str], max_pages: int,
          out_of_time: Callable[[], bool], first_visit: set[str] = frozenset(),
          basket: set[str] = frozenset()) -> int:
    """Visit drugs in order until the page budget or the time is used up. Drugs
    in `first_visit` get one page, those in `basket` all of them. Returns the
    number of drugs visited."""
    root = snap.day_dir / SOURCE
    used = len(list(root.glob("*/page=*.html.gz")))  # by an earlier start today

    def get(slug: str, page: int) -> str | None:
        nonlocal used
        url, path = drug_url(city, slug, page), root / slug / f"page={page:03d}.html.gz"
        meta = {"source": SOURCE, "slug": slug, "page": page}
        before, failed = snap.saved, len(snap.failed)
        html = snap.fetch_to(url, path, meta)
        used += snap.saved - before
        if html is None and len(snap.failed) == failed:
            # 404: the drug is gone. Note the visit, or it would be "never
            # visited", and so first in the queue, every day.
            used += 1
            snap._log_manifest(url, path, {**meta, "missing": True}, 0)
        return html

    for done, slug in enumerate(queue):
        if used >= max_pages or out_of_time():
            log.info("stopping: %d of %d pages used", used, max_pages)
            return done
        first = get(slug, 1)
        if first is None:
            continue
        last = last_page(first, slug)
        if slug not in basket:
            last = min(last, 1 if slug in first_visit else PAGES_PER_DRUG)
        for page in range(2, last + 1):
            get(slug, page)
        if done % 50 == 0:
            log.info("%d drugs, %d of %d pages", done + 1, used, max_pages)
    return len(queue)


def stop_time(day: date, until: time) -> datetime:
    """When the drug run of a crawl day stops. A crawl day runs 03:00 to 03:00
    (iteka.cities.crawl_day), so a time before 03:00 is the next morning."""
    if until.hour < 3:
        day += timedelta(days=1)
    return datetime.combine(day, until, tzinfo=KZ_TZ)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--max-pages", type=int, default=2100, help="page budget for the day")
    ap.add_argument("--until", type=time.fromisoformat, default=time(23, 30),
                    help="stop at this time in Kazakhstan (default 23:30)")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # 2,100 lines a day
    s = load_settings()

    with PoliteFetcher(s) as f:
        snap = Snapshot(s, f)
        stop_at = stop_time(date.fromisoformat(snap.dt), args.until)
        ranked = by_popularity(s.data_dir, s.city)
        ranked = [*BASKET, *(slug for slug in ranked if slug not in set(BASKET))]
        queue = build_queue(ranked, last_visits(s.data_dir, s.city), snap.dt,
                            first_of_all=medicines(s.data_dir, s.city))
        # Before today, so that a resume after a crash decides the same way.
        known = last_visits(s.data_dir, s.city, before=snap.dt)
        first_visit = set(ranked[POPULAR:]) - set(known)
        log.info("%d drugs, %d never visited", len(ranked), len(first_visit))
        try:
            n = crawl(snap, s.city, queue, args.max_pages,
                      lambda: datetime.now(KZ_TZ) >= stop_at, first_visit, set(BASKET))
        except StopScraping as e:
            log.error("STOPPED: %s", e)
            raise SystemExit(exit_code(e))
        finally:
            log.info("done: saved=%d skipped=%d failed=%d",
                     snap.saved, snap.skipped, len(snap.failed))
    log.info("drugs visited: %d", n)
    if snap.failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
