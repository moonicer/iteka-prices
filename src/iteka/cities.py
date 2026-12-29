"""Which cities to crawl tonight.

Astana is crawled every night. The other 24 cities each get one night a week,
four per night from Monday to Saturday. Sunday is the catch-up night: it crawls
the cities that missed their turn that week (for example because the VM was
down), and only Astana if nothing was missed.

Every other night has a catch-up too (`--catch-up`): after the night's cities
and the drug pages, nightly.sh crawls the cities that are overdue, so a
power cut costs a city a day or two, not a wait until Sunday.

A crawl day runs from 03:00 to 03:00 Kazakhstan time (`crawl_day`), not from
midnight: a night that runs late still belongs to the day it started, and a
retry at 01:00 finishes that day instead of starting the next one.

Why a rotation and not every city every night: at our polite pace (one
request at a time, about 4 s apart) Astana alone takes about 2h45m, so all 25
cities would take about 60 hours a night. Parallel requests are out: that is
exactly the load we promised not to put on the site. So the national picture
is a weekly series, with Astana as the daily one.

Why a fixed table and not "city number mod 7": the big cities are spread out
by hand (one per night), so no night is much longer than the others, and you
can read the plan at a glance.

The list matches the site's `citySelector(...)` (25 cities on 2026-12-09).
`tests/test_cities.py` checks the table against a saved page.

Run:  uv run python -m iteka.cities            (tonight's cities, KZ date)
      uv run python -m iteka.cities --dt 2026-12-20
      uv run python -m iteka.cities --catch-up    (overdue cities, after the drugs)
"""

import argparse
from datetime import date, datetime, timedelta
from pathlib import Path

CITIES = {  # URL slug -> name on the site
    "aktau": "Актау", "aktobe": "Актобе", "almaty-region": "Алматинская область",
    "almaty": "Алматы", "astana": "Астана", "atyrau": "Атырау", "balhash": "Балхаш",
    "zhezkazgan": "Жезказган", "zhetysay": "Жетысай", "karaganda": "Караганда",
    "kokshetau": "Кокшетау", "kostanay": "Костанай", "kyzylorda": "Кызылорда",
    "pavlodar": "Павлодар", "petropavlovsk": "Петропавловск", "satpayev": "Сатпаев",
    "semey": "Семей", "taldykorgan": "Талдыкорган", "taraz": "Тараз",
    "temirtau": "Темиртау", "turkestan": "Туркестан", "uralsk": "Уральск",
    "ustkamenogorsk": "Усть-Каменогорск", "shymkent": "Шымкент", "ekibastuz": "Экибастуз",
}

DAILY = ["astana"]

# ISO weekday (1 = Monday) -> cities crawled that night, after Astana.
# One big city per night first, then smaller ones. Sunday (7) is not here: see
# missed_cities.
WEEKLY = {
    1: ["almaty", "kyzylorda", "balhash", "zhetysay"],
    2: ["shymkent", "satpayev", "zhezkazgan", "ekibastuz"],
    3: ["karaganda", "temirtau", "turkestan", "almaty-region"],
    4: ["aktobe", "uralsk", "atyrau", "aktau"],
    5: ["pavlodar", "kostanay", "kokshetau", "petropavlovsk"],
    6: ["ustkamenogorsk", "taraz", "semey", "taldykorgan"],
}


CATCH_UP_DAY = 7
DAY_STARTS_AT = 3  # hour, Kazakhstan time; nightly.sh and drugs.sh use the same


def crawl_day(now: datetime) -> date:
    """The crawl day a Kazakhstan time belongs to: before 03:00 it is yesterday."""
    return (now - timedelta(hours=DAY_STARTS_AT)).date()


def missed_cities(day: date, data_dir: Path) -> list[str]:
    """Weekly cities with no finished crawl in the 6 days before `day`.

    Finished = snapshot.py wrote crawl.json. A crawl with a few failed pages
    counts: not worth a full new crawl. Today is left out on purpose, so the
    list stays the same if the catch-up night itself crashes and resumes.
    """
    week = [day - timedelta(days=n) for n in range(1, 7)]
    return [
        city for night in WEEKLY.values() for city in night
        if not any((data_dir / "raw" / f"dt={d}" / f"city={city}" / "crawl.json").exists()
                   for d in week)
    ]


def cities_for(day: date, data_dir: Path) -> list[str]:
    """Cities to crawl on a date, daily ones first."""
    if day.isoweekday() == CATCH_UP_DAY:
        return DAILY + missed_cities(day, data_dir)
    return DAILY + WEEKLY[day.isoweekday()]


def catch_up(day: date, data_dir: Path) -> list[str]:
    """Overdue cities to crawl after the night's cities and the drug pages.

    Overdue = no finished crawl in the 6 days before `day` (as on Sunday), and
    not one of the night's own cities. A city finished in today's catch-up
    stays listed, so a resumed catch-up uploads it too (nothing is fetched
    again).
    """
    tonight = set(cities_for(day, data_dir))
    return [c for c in missed_cities(day, data_dir) if c not in tonight]


def main() -> None:
    from iteka.config import load_settings
    from iteka.snapshot import KZ_TZ  # same "today" as the crawler

    ap = argparse.ArgumentParser(description="Print tonight's cities, space-separated")
    ap.add_argument("--dt", type=date.fromisoformat,
                    help="date (YYYY-MM-DD); default: today's crawl day in Kazakhstan")
    ap.add_argument("--catch-up", action="store_true", help="overdue cities instead")
    args = ap.parse_args()
    day = args.dt or crawl_day(datetime.now(KZ_TZ))
    pick = catch_up if args.catch_up else cities_for
    print(" ".join(pick(day, load_settings().data_dir)))


if __name__ == "__main__":
    main()
