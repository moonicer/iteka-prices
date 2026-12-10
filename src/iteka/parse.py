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

The CLI that walks a day's pages and writes Parquet comes in the next step.
"""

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


def parse_card(card: Tag, position: int) -> Card:
    """Extract one Card from one card <div>.

    YOU write this. Run `uv run pytest tests/test_parse.py -x` after each
    field and make the tests pass one by one. Hints:
    - The addToCartButton block lives in an attribute:
      `card.select_one("[x-data*=addToCartButton]")["x-data"]` gives you the
      text; then `re.search(r"drugId:\\s*'(\\d+)'", text)`.
    - About 1 card in 50 is "На заказ" (on order) and has NO addToCartButton:
      select_one returns None. Then drug_id and price_kzt are None and
      on_order is True. Everything else is still on the card.
    - image_url: the `src` of the card's <img> (on-order cards have no
      drugImage, but every card has an <img>).
    - The drug link: `card.select_one("a[href*='/medicaments/']")`. The slug
      is the last part of its href. The name is the text of the link inside
      `div.font-bold` (the image link has no text).
    - Names contain double spaces and newlines: `" ".join(text.split())`.
    - The pharmacy count: look for a regex on the card's text, and note that
      "аптеке" (1) and "аптеках" (many) are different words.
    """
    raise NotImplementedError("parse_card: your turn")
