"""Tests for the card parser, on real pages saved on 2026-12-09.

Expected values were read from the raw HTML by hand, independently of the
parser, so the tests check the parser against the site, not against itself.

Fixtures (tests/fixtures/):
- category_antibiotics_p001: 30 cards, all prescription (Rx)
- category_kosmetika_p001:   30 cards, none prescription
- category_antibiotics_p002: 30 cards, 3 of them "На заказ" (no price)
- category_antibiotics_p017: the empty last page of a category (0 cards)
"""

import gzip
from pathlib import Path

import pytest

from iteka.parse import Card, parse_category_page

FIXTURES = Path(__file__).parent / "fixtures"
PLACEHOLDER = "https://assets.i-teka.kz/web/img/default_drugs.svg"


def load(name: str) -> str:
    return gzip.decompress((FIXTURES / f"{name}.html.gz").read_bytes()).decode("utf-8")


@pytest.fixture(scope="module")
def antibiotics() -> list[Card]:
    return parse_category_page(load("category_antibiotics_p001"))


@pytest.fixture(scope="module")
def kosmetika() -> list[Card]:
    return parse_category_page(load("category_kosmetika_p001"))


def test_finds_all_30_cards_in_page_order(antibiotics):
    assert len(antibiotics) == 30
    assert [c.position for c in antibiotics] == list(range(1, 31))


def test_first_card_all_fields(antibiotics):
    assert antibiotics[0] == Card(
        position=1,
        drug_id="315845",
        slug="ceftriakson-poroshok-dlya-injekciy-1-gr-10",
        name="Цефтриаксон порошок для инъекций 1 гр № 10",  # site has 2 spaces before №
        price_kzt=204,
        on_order=False,
        is_rx=True,
        pharmacy_count=178,
        image_url=PLACEHOLDER,
    )


def test_ceftriaxone_single_ampoule(antibiotics):
    c = antibiotics[1]
    assert (c.drug_id, c.price_kzt, c.pharmacy_count) == ("4516", 140, 249)


def test_pharmacy_count_singular_form(antibiotics):
    # "В наличии в 1 аптеке": singular, not "аптеках"
    c = antibiotics[2]
    assert c.drug_id == "338047"
    assert c.pharmacy_count == 1
    assert c.price_kzt == 8000


def test_no_rx_badge_means_not_rx(kosmetika):
    assert len(kosmetika) == 30
    assert not any(c.is_rx for c in kosmetika)


def test_latin_and_brackets_in_name(kosmetika):
    c = kosmetika[1]
    assert c.drug_id == "343702"
    assert c.name == "Nuxe (Нюкс) Very Rose гель очищающий смягчающий 150 мл"
    assert c.price_kzt == 6750
    assert c.pharmacy_count == 7


def test_on_order_card_has_no_id_or_price_but_everything_else():
    cards = parse_category_page(load("category_antibiotics_p002"))
    assert len(cards) == 30
    assert [c.position for c in cards if c.on_order] == [2, 20, 21]
    assert cards[1] == Card(
        position=2,
        drug_id=None,
        slug="auroksetil-tabletki-500-mg-10",
        name="Ауроксетил таблетки 500 мг № 10",
        price_kzt=None,
        on_order=True,
        is_rx=True,
        pharmacy_count=1,
        image_url=PLACEHOLDER,
    )
    assert all(c.drug_id and c.price_kzt for c in cards if not c.on_order)


def test_every_card_is_sane(antibiotics, kosmetika):
    for c in antibiotics + kosmetika:
        assert not c.on_order  # these two pages have no on-order cards
        assert c.drug_id.isdigit()
        assert c.price_kzt > 0
        assert c.pharmacy_count >= 1
        assert c.name and "  " not in c.name and c.name == c.name.strip()
        assert c.slug and "/" not in c.slug
    ids = [c.drug_id for c in antibiotics]
    assert len(ids) == len(set(ids)), "a drug appears twice on one page"


def test_empty_last_page_gives_no_cards():
    assert parse_category_page(load("category_antibiotics_p017")) == []
