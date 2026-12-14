"""Build the "one trip" page: where to buy a whole list of medicines.

i-teka sorts one medicine by price OR by distance. This page takes a list and
finds the best trips: everything in one pharmacy, or two stops if the second
one saves enough. Price, distance and the extra stop are added up in tenge.

This module picks and cleans the offers; plan.js finds the trips and
finder.html shows them, in the browser, so your location and your list of
medicines stay on your computer. Only if you press "Use roads" does road.js
send your location and the shortlisted pharmacies to 2GIS.

Cleaning:
- one offer per pharmacy, the newest one;
- no coordinates, or more than 40 km from the middle of the city: left out
  (about 1 in 35 is wrong on the site);
- price below 40% or above 300% of the drug's median: left out, because it is
  usually a typing error or the price of one sachet. The page says how many.

Run:  uv run python -m iteka.finder        -> data/browse/finder.html
"""

import json
import logging
import math
from pathlib import Path
from statistics import median

import duckdb

from iteka.basket import BASKET
from iteka.config import load_settings

log = logging.getLogger("iteka.finder")

TEMPLATE = Path(__file__).with_name("finder.html")
SCRIPTS = [Path(__file__).with_name(name) for name in ("plan.js", "road.js")]
LOW, HIGH, MAX_KM = 0.4, 3.0, 40


def km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Straight-line distance; accurate enough inside one city."""
    return 111.32 * math.hypot(lat1 - lat2, (lon1 - lon2) * math.cos(math.radians(lat1)))


def clean(offers: list[dict]) -> tuple[list[dict], int]:
    """Usable offers of one drug, and how many had a suspicious price."""
    newest = {o["pharmacy_id"]: o for o in sorted(offers, key=lambda o: o["fetched_at"])
              if o["price_kzt"]}
    if not newest:
        return [], 0
    middle = median(o["price_kzt"] for o in newest.values())
    normal = [o for o in newest.values() if LOW * middle <= o["price_kzt"] <= HIGH * middle]
    placed = [o for o in normal if o["lat"] is not None and o["lon"] is not None]
    if placed:
        lat, lon = median(o["lat"] for o in placed), median(o["lon"] for o in placed)
        placed = [o for o in placed if km(lat, lon, o["lat"], o["lon"]) <= MAX_KM]
    return placed, len(newest) - len(normal)


def load(data_dir: Path, city: str, slugs: list[str]) -> tuple[list[dict], list[list]]:
    """Drugs, each with [pharmacy number, price] offers, and the pharmacies."""
    silver = data_dir / "silver"
    offers = sorted(str(p) for p in silver.glob(f"offers/dt=*/city={city}/offers.parquet"))
    cards = sorted(str(p) for p in silver.glob(f"cards/dt=*/city={city}/cards.parquet"))
    if not offers or not cards:
        return [], []
    names = dict(duckdb.execute("select slug, any_value(name) from read_parquet(?) group by 1",
                                [cards[-1]]).fetchall())
    drugs: list[dict] = []
    pharmacies: dict[str, tuple[int, list]] = {}  # id -> (number, fields)

    def number(o: dict) -> int:
        fields = [o["name"], o["address"], o["lat"], o["lon"], o["slug"]]
        return pharmacies.setdefault(o["pharmacy_id"], (len(pharmacies), fields))[0]

    for slug in slugs:
        # Only the newest day that has this drug: prices of two days don't mix.
        found = duckdb.execute(
            """select pharmacy_id, slug, name, address, lat, lon, price_kzt,
                      epoch_ms(fetched_at) as fetched_at  -- a number: no time zone data needed
               from read_parquet(?, hive_partitioning=true) where drug_slug = ?
               qualify dt = max(dt) over ()""", [offers, slug])
        columns = [c[0] for c in found.description]
        good, odd = clean([dict(zip(columns, row)) for row in found.fetchall()])
        if good:
            drugs.append({
                "slug": slug, "name": names.get(slug, slug), "odd": odd,
                "seen": max(o["fetched_at"] for o in good),  # ms since 1970, UTC
                "offers": [[number(o), o["price_kzt"]] for o in good]})
    return drugs, [fields for _, fields in pharmacies.values()]


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    s = load_settings()
    group_of = {slug: group for group, slugs in BASKET.items() for slug in slugs}
    drugs, pharmacies = load(s.data_dir, s.city, list(group_of))
    if not drugs:
        raise SystemExit("no offers yet: run iteka.drugs and iteka.tables first")
    for d in drugs:
        d["group"] = group_of[d["slug"]]
    data = json.dumps({"city": s.city, "drugs": drugs, "pharmacies": pharmacies},
                      ensure_ascii=False).replace("</", "<\\/")
    page = TEMPLATE.read_text(encoding="utf-8")
    page = page.replace("__SCRIPTS__", "\n".join(p.read_text(encoding="utf-8") for p in SCRIPTS))
    out = s.data_dir / "browse" / "finder.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(page.replace("__DATA__", data), encoding="utf-8")
    log.info("%s: %d drugs, %d offers", out, len(drugs), sum(len(d["offers"]) for d in drugs))


if __name__ == "__main__":
    main()
