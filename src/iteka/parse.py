"""Parse saved category pages into one row per drug card ("silver" layer).

Why it is built this way:
- Pure functions: HTML in, list of Card out. No files, no network, so tests
  run on saved pages in milliseconds and a parser bug never touches the site.
- One row per card, duplicates kept: about 1% of drugs appear in several
  categories. The parser records what the site showed; dbt deduplicates later.
- The card's `addToCartButton({...})` block is a JavaScript object, not JSON
  (unquoted keys, single quotes), so `json.loads` fails on it: read drugId and
  drugPrice with a regex. Everything else comes from the HTML via BeautifulSoup.
- PARSER_VERSION is stored on every row. When the parser changes, bump it and
  re-parse old days from raw: silver can always be rebuilt from bronze.

silver.py walks a day's pages with this parser and writes the Parquet file.
"""

import re
from dataclasses import dataclass

from bs4 import BeautifulSoup, Tag

PARSER_VERSION = 1

# Each drug card is a <div> with these classes (see docs/recon.md, section 3).
CARD_SELECTOR = "div.rounded-16.bg-dark-5.p-12"


@dataclass(frozen=True)
class Card:
    position: int  # 1-based place on the page (cards are sorted by the site)
    # drugId from addToCartButton; an id, so a string, not a number.
    # None for "На заказ" cards: they have no cart button at all.
    drug_id: str | None
    slug: str  # from the link /{city}/medicaments/{slug}; never missing
    name: str  # link text, whitespace collapsed to single spaces
    # drugPrice from addToCartButton (the site's "~" figure); None if on order.
    price_kzt: int | None
    on_order: bool  # True for "На заказ" cards (no button, no price)
    is_rx: bool  # True if the card has the "По рецепту" badge
    pharmacy_count: int  # from "В наличии в N аптеках" / "в 1 аптеке"
    image_url: str  # the card's <img src> (today always default_drugs.svg)


def parse_category_page(html: str) -> list[Card]:
    """Return every drug card on one category page, in page order.

    An empty list is a valid result: the last page of a category is sometimes
    empty (see the empty-page test).
    """
    soup = BeautifulSoup(html, "lxml")
    return [
        parse_card(tag, position)
        for position, tag in enumerate(soup.select(CARD_SELECTOR), start=1)
    ]


def _squash(text: str) -> str:
    """Collapse runs of spaces and newlines into single spaces."""
    return " ".join(text.split())


def parse_card(card: Tag, position: int) -> Card:
    """Extract one Card from one card <div>.

    Fails loudly (AttributeError/TypeError) if the link, image or pharmacy
    count is missing: those are on every card, so a miss means the site's
    layout changed and the night's silver build should stop, not write junk.
    """
    # "На заказ" cards have no cart button: no id, no price.
    button = card.select_one("[x-data*=addToCartButton]")
    js = button["x-data"] if button else ""
    drug_id = re.search(r"drugId:\s*'(\d+)'", js)
    price = re.search(r"drugPrice:\s*([\d.]+)", js)

    # The image link also points at /medicaments/ but has no text, so take
    # the one inside the bold title block.
    link = card.select_one("div.font-bold a[href*='/medicaments/']")
    text = _squash(card.get_text(" "))
    # "в 1 аптеке" / "в 178 аптеках": the common stem "аптек" matches both.
    count = re.search(r"в (\d+) аптек", text)

    return Card(
        position=position,
        drug_id=drug_id.group(1) if drug_id else None,
        slug=link["href"].rstrip("/").split("/")[-1],
        name=_squash(link.get_text()),
        price_kzt=int(float(price.group(1))) if price else None,
        on_order=button is None,
        is_rx="По рецепту" in text,
        pharmacy_count=int(count.group(1)),
        image_url=card.select_one("img")["src"],
    )
