"""One page that shows what has been scraped so far: data/browse/overview.html.

Built from the silver tables on this machine, so download them first:
    uv run python -m iteka.storage download --layer silver
    uv run python -m iteka.overview

Three parts:
- totals: days, cities, rows in each table;
- coverage: which city was crawled on which day, and how many products;
- the 40-medicine basket in Astana: today's median price across pharmacies,
  the daily series we collected, and the site's own 12-week chart.

A local file, not a published page: it is scraped data, kept on our machines.
"""

import html
import json
import logging
from datetime import date
from pathlib import Path

import duckdb

from iteka.basket import BASKET
from iteka.cities import CITIES, DAILY, WEEKLY
from iteka.config import load_settings

log = logging.getLogger(__name__)


def table(data_dir: Path, name: str) -> str:
    glob = (data_dir / "silver" / name / "*" / "*" / "*.parquet").as_posix()
    return f"read_parquet('{glob}', hive_partitioning = true, union_by_name = true)"


def load(data_dir: Path) -> dict:
    db = duckdb.connect()
    for name in ("cards", "offers", "pharmacies", "history"):
        db.execute(f"create view {name} as select * from {table(data_dir, name)}")

    def rows(sql: str, *args) -> list[tuple]:
        return db.execute(sql, list(args)).fetchall()

    totals = {
        "days": rows("select count(distinct dt) from cards")[0][0],
        "first": str(rows("select min(dt) from cards")[0][0]),
        "last": str(rows("select max(dt) from cards")[0][0]),
        "cities": rows("select count(distinct city) from cards")[0][0],
        "cards": rows("select count(*) from cards")[0][0],
        "products": rows("select count(distinct slug) from cards")[0][0],
        "offers": rows("select count(*) from offers")[0][0],
        "offer_days": rows("select count(distinct dt) from offers")[0][0],
        "pharmacies": rows("select count(distinct (city, pharmacy_id)) from pharmacies")[0][0],
        "located": rows("""select count(distinct (city, pharmacy_id)) from pharmacies
                           where lat is not null""")[0][0],
        "history_drugs": rows("select count(distinct drug_slug) from history")[0][0],
    }
    coverage = {(city, str(dt)): n for city, dt, n in
                rows("select city, dt, count(*) from cards group by all")}
    dates = [str(d) for (d,) in rows("select distinct dt from cards order by 1")]

    slugs = [s for group in BASKET.values() for s in group]
    names = dict(rows("""select slug, arg_max(name, dt) from cards
                         where city = 'astana' and slug in (select unnest(?)) group by 1""", slugs))
    daily: dict[str, list] = {}
    for slug, dt, median, low, shops in rows(
            # Cheapest leaves out prices under 0.4x the median, like finder.py:
            # those are usually a single blister or sachet listed as a pack.
            """with o as (
                   select drug_slug, dt, pharmacy_id, price_kzt,
                          median(price_kzt) over (partition by drug_slug, dt) as median
                   from offers where city = 'astana' and price_kzt is not null
                     and drug_slug in (select unnest(?)))
               select drug_slug, dt, any_value(median),
                      min(price_kzt) filter (where price_kzt >= 0.4 * median),
                      count(distinct pharmacy_id)
               from o group by 1, 2 order by 1, 2""", slugs):
        daily.setdefault(slug, []).append((str(dt), float(median), int(low), int(shops)))
    weekly: dict[str, list] = {}
    for slug, week, avg in rows(
            """select drug_slug, week, arg_max(avg_price, dt) from history
               where city = 'astana' and drug_slug in (select unnest(?))
               group by 1, 2 order by 1, 2""", slugs):
        if avg is not None:
            weekly.setdefault(slug, []).append((str(week), float(avg)))
    return {"totals": totals, "coverage": coverage, "dates": dates,
            "names": names, "daily": daily, "weekly": weekly}


def money(x: float) -> str:
    return f"{x:,.0f}".replace(",", " ") + " ₸"


def spark(points: list[tuple[str, float]], w: int = 140, h: int = 34) -> str:
    """A small line chart; each point has a hover title with its date and price."""
    if len(points) < 2:
        return '<span class="mut">not enough days yet</span>'
    ys = [p for _, p in points]
    # The y range is at least 20% of the average price, so a 1% change looks
    # small; scaling to min..max would make it fill the whole chart.
    mid = (min(ys) + max(ys)) / 2
    span = max(max(ys) - min(ys), 0.2 * sum(ys) / len(ys), 1)
    lo = mid - span / 2
    xy = [(4 + i * (w - 8) / (len(points) - 1), h - 5 - (y - lo) / span * (h - 10))
          for i, y in enumerate(ys)]
    path = " ".join(f"{'M' if i == 0 else 'L'}{x:.1f},{y:.1f}" for i, (x, y) in enumerate(xy))
    dots = "".join(
        f'<circle cx="{x:.1f}" cy="{y:.1f}" r="6" class="hit"><title>{d}: {money(p)}</title></circle>'
        f'<circle cx="{x:.1f}" cy="{y:.1f}" r="2" class="dot"/>'
        for (x, y), (d, p) in zip(xy, points, strict=True))
    return (f'<svg width="{w}" height="{h}" viewBox="0 0 {w} {h}" role="img" '
            f'aria-label="from {money(ys[0])} to {money(ys[-1])}"><path d="{path}"/>{dots}</svg>')


def render(data: dict) -> str:
    t, dates = data["totals"], data["dates"]
    tiles = [
        (t["days"], f"days scraped, {t['first']} to {t['last']}"),
        (t["cities"], "cities, Astana daily and the rest weekly"),
        (f"{t['cards']:,}", f"product prices ({t['products']:,} different products)"),
        (f"{t['offers']:,}", f"pharmacy prices for medicines, {t['offer_days']} days"),
        (f"{t['located']:,} / {t['pharmacies']:,}", "pharmacies with a map location"),
        (f"{t['history_drugs']:,}", "medicines with the site's 12-week price chart"),
    ]
    tiles_html = "".join(f'<div class="tile"><b>{v}</b><span>{html.escape(k)}</span></div>'
                         for v, k in tiles)

    order = DAILY + [c for night in WEEKLY.values() for c in night]
    head = "".join(f"<th>{date.fromisoformat(d):%d %b}<br><small>{date.fromisoformat(d):%a}</small></th>"
                   for d in dates)
    body = ""
    for city in order:
        cells = ""
        for d in dates:
            n = data["coverage"].get((city, d))
            cells += (f'<td class="yes" title="{CITIES[city]}, {d}: {n:,} products">{n / 1000:.1f}k</td>'
                      if n else f'<td class="no" title="{CITIES[city]}, {d}: not scraped">·</td>')
        body += f"<tr><th>{html.escape(CITIES[city])}</th>{cells}</tr>"

    basket = ""
    for group, slugs in BASKET.items():
        basket += f'<tr class="grp"><th colspan="7">{html.escape(group.capitalize())}</th></tr>'
        for slug in slugs:
            days = data["daily"].get(slug, [])
            name = html.escape(data["names"].get(slug, slug))
            if not days:
                basket += f'<tr><td>{name}</td><td colspan="6" class="mut">no pharmacy prices yet</td></tr>'
                continue
            last, first = days[-1], days[0]
            change = (last[1] - first[1]) / first[1] * 100
            cls = "up" if change > 0.5 else "down" if change < -0.5 else "mut"
            basket += (
                f'<tr><td>{name}</td><td class="n">{money(last[1])}</td>'
                f'<td class="n">{money(last[2])}</td><td class="n">{last[3]}</td>'
                f'<td class="n {cls}">{change:+.1f}%</td>'
                f'<td>{spark([(d, m) for d, m, _, _ in days])}</td>'
                f'<td>{spark(data["weekly"].get(slug, []))}</td></tr>')

    return TEMPLATE.format(tiles=tiles_html, head=head, body=body, basket=basket,
                           last=html.escape(t["last"]), meta=json.dumps(t))


TEMPLATE = """<!DOCTYPE html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>iteka: what we scraped</title>
<style>
:root{{color-scheme:light dark;--bg:#fff;--fg:#1b1f23;--mut:#667079;--line:#e1e5e8;--head:#f5f7f8;
--yes:#d6e6f7;--yesfg:#0b3d6e;--acc:#0b5cad;--up:#b3261e;--down:#0b6e4f}}
@media(prefers-color-scheme:dark){{:root{{--bg:#15181b;--fg:#e6e9eb;--mut:#98a2aa;--line:#2b3136;
--head:#1d2125;--yes:#1d3a5a;--yesfg:#cfe3fa;--acc:#82b8f2;--up:#ff9a8f;--down:#6fd3ac}}}}
*{{box-sizing:border-box}}body{{margin:0;padding:24px;background:var(--bg);color:var(--fg);
font:14px/1.45 system-ui,sans-serif;max-width:1400px}}
h1{{font-size:22px;margin:0 0 4px}}h2{{font-size:17px;margin:32px 0 6px}}p{{margin:0 0 12px;color:var(--mut)}}
a{{color:var(--acc)}}.mut{{color:var(--mut)}}
.tiles{{display:grid;grid-template-columns:repeat(auto-fill,minmax(200px,1fr));gap:12px;margin:16px 0}}
.tile{{border:1px solid var(--line);border-radius:8px;padding:12px 14px}}
.tile b{{display:block;font-size:22px;font-variant-numeric:tabular-nums}}.tile span{{color:var(--mut)}}
.wrap{{overflow:auto;border:1px solid var(--line);border-radius:8px}}
table{{border-collapse:collapse}}th,td{{padding:5px 8px;border-bottom:1px solid var(--line);text-align:left}}
thead th{{position:sticky;top:0;background:var(--head);font-weight:600;white-space:nowrap;font-size:12px}}
.cov td{{text-align:center;font-size:12px;font-variant-numeric:tabular-nums;min-width:48px;
border-left:2px solid var(--bg)}}
.cov td.yes{{background:var(--yes);color:var(--yesfg)}}.cov td.no{{color:var(--mut)}}
.cov tbody th{{white-space:nowrap;font-weight:500}}
.bk{{width:100%}}.bk .n{{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}}
.bk tr.grp th{{background:var(--head);padding-top:10px}}
.up{{color:var(--up);font-weight:600}}.down{{color:var(--down);font-weight:600}}
svg path{{fill:none;stroke:var(--acc);stroke-width:2;stroke-linejoin:round}}
svg .dot{{fill:var(--acc);pointer-events:none}}svg .hit{{fill:transparent;cursor:default}}
svg .hit:hover+.dot{{r:4}}
</style>
<h1>What we scraped from i-teka.kz</h1>
<p>Built from the silver tables up to {last}. Hover over a cell or a chart point for details.
Also: <a href="finder.html">shopping-list finder</a> · <a href="map.html">pharmacy map</a> (may be older).</p>
<div class="tiles">{tiles}</div>

<h2>Coverage: products saved per city and day</h2>
<p>Astana every day, every other city once a week. A dot means not scraped that day
(16 Dec: power cut; before 12 Dec: only Astana).</p>
<div class="wrap"><table class="cov"><thead><tr><th>City</th>{head}</tr></thead><tbody>{body}</tbody></table></div>

<h2>The 40-medicine basket in Astana</h2>
<p>Prices from every pharmacy that sells it. Change = median price on the last day vs the first day
we collected. Our series is daily from 14 Dec; the site's chart is the weekly average it shows.</p>
<div class="wrap"><table class="bk"><thead><tr><th>Medicine</th><th>Median price</th><th>Cheapest</th>
<th>Pharmacies</th><th>Change</th><th>Our daily median</th><th>Site's 12-week chart</th></tr></thead>
<tbody>{basket}</tbody></table></div>
<script type="application/json" id="totals">{meta}</script>
"""


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    data_dir = load_settings().data_dir
    out = data_dir / "browse" / "overview.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render(load(data_dir)), encoding="utf-8")
    log.info("wrote %s", out)


if __name__ == "__main__":
    main()
