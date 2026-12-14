"""Parse drug pages and pharmacy lists into rows: the tables for maps and time
series. Same rules as parse.py: pure functions, HTML in, plain dicts out.

One drug page gives four tables:
- offers:  one row per pharmacy that sells the drug, with its price;
- history: the site's own weekly average prices, about 12 weeks;
- info:    active ingredient (МНН), form, dose, pack, photo URL, price range;
- leaflet: one row per section of the patient leaflet.
"""

import re
from datetime import datetime

from bs4 import BeautifulSoup, Tag

PARSER_VERSION = 1
PLACEHOLDERS = ("default_drugs", "/web/")  # drawn by the site, not a product photo

# "Характеристики" label on the page -> our column
FIELDS = {
    "МНН": "inn", "Форма выпуска": "form", "Дозировка": "dose",
    "Количество в упаковке": "pack", "Категория": "category",
    "Отпускается в аптеке": "dispensing",
}


def squash(text: str) -> str:
    return " ".join(text.split())


def number(text: str) -> int | None:
    """'2 330 ₸' -> 2330. The spaces are often thin spaces (U+2009)."""
    digits = re.sub(r"\D", "", text)
    return int(digits) if digits else None


def price_of(block: Tag) -> int | None:
    """The price is the only text in an offer that is a number and '₸'."""
    for s in block.stripped_strings:
        if re.fullmatch(r"[\d\s]+₸", s):
            return number(s)
    return None


def parse_pharmacy(block: Tag) -> dict:
    """Fields shared by the pharmacy list and the offers on a drug page."""
    link = block.select_one("a[href*='/apteka/']")
    route = block.select_one("[data-not-yandex-url]")
    point = route and re.search(r"daddr=(-?[\d.]+),(-?[\d.]+)", route["data-not-yandex-url"])
    updated = re.search(r"Обновлено:\s*([^<]+?)\s*$", "\n".join(block.stripped_strings), re.M)
    return {
        "pharmacy_id": block["data-apteka-id"],
        "slug": link["href"].rstrip("/").split("/")[-1],
        "name": squash(link.get("title") or link.get_text()),
        "address": squash(route["data-adress"]) if route and route.get("data-adress") else None,
        "lat": float(point[1]) if point else None,
        "lon": float(point[2]) if point else None,
        "updated_text": updated[1] if updated else None,
    }


def parse_pharmacy_list(html: str) -> list[dict]:
    soup = BeautifulSoup(html, "lxml")
    return [parse_pharmacy(b) for b in soup.select("[data-apteka-id]")]


def parse_offers(soup: BeautifulSoup) -> list[dict]:
    """`position` is the place on the page; the first 5 on page 1 are pinned."""
    return [
        {**parse_pharmacy(b), "position": n, "price_kzt": price_of(b)}
        for n, b in enumerate(soup.select("[data-apteka-id]"), start=1)
    ]


def parse_history(html: str) -> list[dict]:
    """The chartData script: dates as DD-MM-YYYY, one average per week."""
    block = re.search(r"chartData\s*=\s*\{(.*?)\}", html, re.S)
    if not block:
        return []

    def items(key: str) -> list[str]:
        found = re.search(rf"{key}:\s*\[([^\]]*)\]", block[1])
        return [x.strip(" \"'\n") for x in found[1].split(",")] if found and found[1].strip() else []

    def value(x: str) -> float | None:
        return float(x) if re.fullmatch(r"\d+(\.\d+)?", x) else None

    return [
        {"week": datetime.strptime(day, "%d-%m-%Y").date(), "avg_price": value(a),
         "popular_price": value(p)}
        for day, a, p in zip(items("labels"), items("avgPrices"), items("popularPrices"),
                             strict=True)
    ]


def parse_info(html: str, soup: BeautifulSoup) -> dict:
    info: dict = dict.fromkeys(FIELDS.values())
    strings = [squash(s) for s in soup.stripped_strings]
    for label, value in zip(strings, strings[1:]):
        key = FIELDS.get(label.rstrip(":"))
        if key and info[key] is None and value.rstrip(":") not in FIELDS:
            info[key] = value
    image = re.search(r'"@type":\s*"Product".*?"image":\s*"([^"]*)"', html, re.S)
    url = image[1] if image else None
    info["photo_url"] = url if url and not any(p in url for p in PLACEHOLDERS) else None
    for key, name in (("low_price", "lowPrice"), ("high_price", "highPrice"),
                      ("offer_count", "offerCount")):
        found = re.search(rf'"{name}":\s*"?(\d+)', html)
        info[key] = int(found[1]) if found else None
    return info


def parse_leaflet(soup: BeautifulSoup) -> list[dict]:
    """Each section is a title row followed by a div.instruction-content."""
    rows = []
    for n, body in enumerate(soup.select("div.instruction-content"), start=1):
        section = body.parent
        while section and not squash(section.get_text(" ")).replace(squash(body.get_text(" ")), "", 1):
            section = section.parent
        title = next((squash(s) for s in section.stripped_strings), "") if section else ""
        text = body.get_text("\n", strip=True)
        rows.append({"section": n, "title": title if title not in text else None, "text": text})
    return rows


def parse_drug_page(html: str) -> dict:
    soup = BeautifulSoup(html, "lxml")
    for tag in soup(["style", "svg"]):
        tag.decompose()
    return {"offers": parse_offers(soup), "history": parse_history(html),
            "info": parse_info(html, soup), "leaflet": parse_leaflet(soup)}
