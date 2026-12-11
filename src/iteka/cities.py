"""Which cities to crawl tonight.

Astana is crawled every night. The other 24 cities each get one night a week.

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
      uv run python -m iteka.cities --weekday 1
"""

import argparse
from datetime import datetime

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
# One big city per night first, then smaller ones.
WEEKLY = {
    1: ["almaty", "balhash", "zhetysay"],
    2: ["shymkent", "satpayev", "zhezkazgan", "ekibastuz"],
    3: ["karaganda", "temirtau", "turkestan", "almaty-region"],
    4: ["aktobe", "uralsk", "atyrau", "aktau"],
    5: ["pavlodar", "kostanay", "kokshetau", "petropavlovsk"],
    6: ["ustkamenogorsk", "semey", "taldykorgan"],
    7: ["taraz", "kyzylorda"],
}


def cities_for(weekday: int) -> list[str]:
    """Cities to crawl on an ISO weekday (1 = Monday), daily ones first."""
    return DAILY + WEEKLY[weekday]


def main() -> None:
    from iteka.snapshot import KZ_TZ  # same "today" as the crawler

    ap = argparse.ArgumentParser(description="Print tonight's cities, space-separated")
    ap.add_argument("--weekday", type=int, choices=range(1, 8),
                    help="ISO weekday (1 = Monday); default: today in Kazakhstan")
    args = ap.parse_args()
    print(" ".join(cities_for(args.weekday or datetime.now(KZ_TZ).isoweekday())))


if __name__ == "__main__":
    main()
