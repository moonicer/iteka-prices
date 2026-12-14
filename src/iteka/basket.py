"""The 40 medicines whose price we collect in EVERY pharmacy, every day.

For all other drugs we keep the cheapest 60 pharmacies. That would be unfair
for maps ("which district pays more") and for "best price near me": the
pharmacy around the corner is often not among the cheapest 60.

Fixed by hand, not "the top 40 of today": an index compares the same basket
over time. Chosen on 2026-12-14 from drugs sold in 310 to 378 of Astana's
pharmacies, common ones from each group. It is not medical advice. If you must
change it, add at the end and note the date; do not replace.
"""

BASKET = {
    "pain and fever": [
        "nayz-tabletki-100-mg-20", "ketorol-tabletki-10-mg-20", "novigan-neo-tabletki-400-mg-20",
        "paracetamol-tabletki-500-mg-10", "no-shpa-tabletki-40-mg-24",
    ],
    "cold and flu": [
        "teraflyu-ot-grippa-i-prostudy-limon-poroshok-10", "ingavirin-kapsuly-90-mg-7",
        "otrivin-sprey-0-1-10-ml", "sinupret-drazhe-50", "tanfleks-sprey-0-15-30-ml",
        "ambrobene-sirop-15-mg-5-ml-100-ml", "grammidin-neo-tabletki-18",
    ],
    "heart and blood pressure": [
        "konkor-tabletki-5-mg-30", "kardiomagnil-tabletki-75-mg-30", "enam-tabletki-10-mg-30",
        "prestarium-tabletki-5-mg-30", "valjsakor-tabletki-80-mg-28", "trigrim-tabletki-5-mg-30",
    ],
    "diabetes and thyroid": [
        "siofor-tabletki-1000-mg-60", "forsiga-tabletki-10-mg-28", "dzhardins-tabletki-10-mg-30",
        "l-tiroksin-tabletki-50-mkg-50",
    ],
    "stomach": [
        "smekta-poroshok-3-gr-10", "omez-kapsuly-20-mg-30", "kreon-10000-kapsuly-150-mg-20",
        "mezim-forte-tabletki-20", "enterosgelj-pasta-dlya-priema-vnutrj-225-gr",
        "ursosan-kapsuly-250-mg-100",
    ],
    "allergy and asthma": [
        "suprastin-tabletki-25-mg-20", "cetrin-tabletki-10-mg-20", "zodak-kapli-10-mg-ml-20-ml",
        "berodual-n-aerozolj-200-doz-10-ml",
    ],
    "antibiotics": [
        "augmentin-tabletki-875-mg-125-mg-14", "sumamed-tabletki-500-mg-3",
        "flemoksin-solyutab-tabletki-500-mg-20",
    ],
    "children": [
        "viferon-1-suppozitorii-150-000-me-10", "espumizan-l-dlya-detey-kapli-30-ml",
        "ibufen-d-forte-suspenziya-dlya-priema-vnutrj-200-mg-5-ml-100-ml",
    ],
    "eyes and skin": ["bepanten-krem-5-30-gr", "chistaya-sleza-kapli-glaznye-10-ml"],
}
SLUGS = [slug for group in BASKET.values() for slug in group]
