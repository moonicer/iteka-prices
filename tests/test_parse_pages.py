"""Handmade pages with the structure of the real ones (see docs/recon.md)."""

from datetime import date

from iteka.parse_pages import parse_drug_page, parse_pharmacy_list

OFFER = """
<div data-apteka-id="{id}">
 <a href="/astana/apteka/salamat-{id}" title='Аптека "Salamat"'>Аптека</a>
 <div>Астана, пр. Абылай хана, 32</div>
 <div class="price"> 2 400 ₸ </div>
 <div><span>Обновлено: 30 мин. назад</span></div>
 <button data-adress="Астана, пр. Абылай хана, 32"
   data-not-yandex-url="https://www.google.com/maps?daddr={point}">Как добраться?</button>
</div>"""

PAGE = """
<script type="application/ld+json">{"@type": "Product", "name": "X",
 "image": "IMAGE", "offers": {"lowPrice": "250", "highPrice": "3500", "offerCount": "377"}}</script>
<div><span>Форма выпуска</span><span>порошок</span></div>
<div><span>МНН</span><span>Диосмектит</span></div>
<div><span>Отпускается в аптеке</span><span>Без рецепта</span></div>
<div><div><span>Показания</span></div><div class="instruction-content"><p>диарея</p></div></div>
<div><div><span>Противопоказания</span></div><div class="instruction-content">аллергия</div></div>
<script>var chartData = {labels: ["04-10-2026","11-10-2026"],
 avgPrices: [2658.43,null], popularPrices: [2750,2600] };</script>
""" + OFFER.format(id=5533, point="51.17,71.42")


def test_pharmacy_with_and_without_coordinates():
    a, b = parse_pharmacy_list(OFFER.format(id=1, point="51.17,71.42") + OFFER.format(id=2, point=","))
    assert (a["pharmacy_id"], a["lat"], a["lon"]) == ("1", 51.17, 71.42)
    assert a["name"] == 'Аптека "Salamat"' and a["updated_text"] == "30 мин. назад"
    assert b["lat"] is None and b["address"] == "Астана, пр. Абылай хана, 32"


def test_offer_price_is_not_confused_with_the_house_number():
    assert parse_drug_page(PAGE)["offers"][0]["price_kzt"] == 2400


def test_history_dates_are_day_first():
    history = parse_drug_page(PAGE)["history"]
    assert history[0] == {"week": date(2026, 10, 4), "avg_price": 2658.43, "popular_price": 2750.0}
    assert history[1]["avg_price"] is None


def test_info():
    info = parse_drug_page(PAGE.replace("IMAGE", "https://assets.i-teka.kz/uploads/glossary/1.png"))["info"]
    assert (info["inn"], info["form"], info["dispensing"]) == ("Диосмектит", "порошок", "Без рецепта")
    assert (info["low_price"], info["offer_count"]) == (250, 377)
    assert info["photo_url"].endswith("1.png") and info["dose"] is None


def test_the_sites_own_drawings_are_not_photos():
    for drawing in ("https://i-teka.kz/web/i2/mc.png", "https://i-teka.kz/x/default_drugs.svg"):
        assert parse_drug_page(PAGE.replace("IMAGE", drawing))["info"]["photo_url"] is None


def test_leaflet_sections_have_their_own_titles():
    assert [(s["title"], s["text"]) for s in parse_drug_page(PAGE)["leaflet"]] == [
        ("Показания", "диарея"), ("Противопоказания", "аллергия")]


def test_page_without_anything():
    assert parse_drug_page("<html></html>")["offers"] == []
