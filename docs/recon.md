# Recon: i-teka.kz (2026-12-08)

Goal: anyone (including future me) can rebuild the scraper from this page.

## 1. Rules

**Our approach (my words):** we fetch the raw HTML and keep its structure, so
the data can be re-parsed any time later; we scrape politely with a delay,
once each night at a fixed time.

robots.txt (checked 2026-12-08):
- Allowed for us: category pages (incl. `?GlossaryTnfull_page=N`), drug pages,
  pharmacy pages and the pharmacy list.
- Disallowed and relevant: search (`?searchstr=`, `?searchid=`, `?keywords=`),
  `*/drug-lazy-load-blocks/*`, cart and checkout, `/mobile/`, `/site/`.
- No `Crawl-delay`, no `Sitemap`.

Our policy (enforced in `config.py` / `fetch.py`):
- One request at a time, 4 s ± 1.5 s between the end of one response and the
  next request (floor of 2 s is enforced in code).
- Honest User-Agent with a link to this repo. No proxies, no IP rotation.
- 403, CAPTCHA, or a long `Retry-After` stop the run. We never work around a block.
- Runs once per night.

## 2. URL patterns

| Page | Pattern | Pagination |
|---|---|---|
| Category list | links in the menu of any category page | none |
| Category page | `/{city}/drug-categories/{slug}` | `?GlossaryTnfull_page=N`, last page = highest N in the pagination links (17 for antibiotics); see section 9 for the numbering |
| Drug page | `/{city}/medicaments/{slug}` | pharmacy list: `?page=N` (`<link rel="next">`) |
| Pharmacy list | `/{city}/spisokaptek` | `?page=N`; Astana: 708 pharmacies, 15 pages |
| Pharmacy page | `/{city}/apteka/{slug}` | none |

Cities: JSON inside `citySelector({...})` in `<body x-data>`, fields `id`, `name`,
`lat` (the URL slug, e.g. `astana`, `almaty`, `aktau`).

## 3. Where the data lives in the HTML

### Category page card (about 30 per page)
- Block: `x-data="addToCartButton({ drugId: '315845', drugName: '...',
  drugImage: '...', drugPrice: 204, city: 'astana', msId: '' })"`.
- Also in the card: link to the drug page, "По рецепту" badge,
  "В наличии в N аптеках" (pharmacy count), and the button text `~204₸`.

### Drug page
- JSON-LD `<script type="application/ld+json">` with `@type: Product` and
  `offers: AggregateOffer { lowPrice, highPrice, offerCount, priceCurrency: KZT }`.
- "Характеристики": форма выпуска, МНН, количество в упаковке, категория,
  дозировка, отпуск (по рецепту / без рецепта).
- Monthly summary ("Цена на ... (декабрь 2026)"): lowest, average, highest, most common.
- Per-pharmacy offers: one block per pharmacy with `data-apteka-id`, pharmacy
  link and name, status ("Открыто"), address, and price.
- Price history: `<script>` with `var chartData = { labels: [...],
  avgPrices: [...], popularPrices: [...] }`. 12 **weekly** points (about 3 months back).

## 4. Keys and joins
- Drug key: `drugId` (from `addToCartButton`). Backup: drug URL slug.
- Pharmacy key: `data-apteka-id`. Verified to be the same on the drug page and
  the pharmacy page (Salamat, ул. Нажимеденова 13 = 23799). Backup: pharmacy URL slug.
- City key: URL slug (`astana`).

## 5. Gotchas
- Prices contain `&thinsp;` (thin space, ` `) as thousands separator and a
  `₸` sign: strip all whitespace and non-digits before converting.
- `chartData` dates are `DD-MM-YYYY`: always parse with `%d-%m-%Y`.
- Button prices are approximate (`~204₸` on cards, `≈ 2 795 тг.` on the drug
  page = the average, not a specific pharmacy).
- `chartData` is the site's own weekly aggregate: store it separately
  (`source = site_chart`), never mix with our daily snapshots.
- Never use or store `ITEKA_TOKEN`; never touch cart, checkout or search.
- Server is slow (often 5 to 15 s per page); a full category crawl is about 1 hour.

## 6. First snapshot facts (dt=2026-12-08, Astana)
- 247 pages, 5,837 cards, **5,789 unique `drugId`s**; only 48 cards repeat
  across categories. So the parent category `lekarstvennye-preparaty-i-bad`
  (34 pages) does NOT contain its subcategories: they are separate lists.
- Every card had a numeric `drugPrice`. Range 10 to 2,800,000 KZT (median
  4,530); the top values are real oncology drugs and medical devices.

## 7. Drug page facts (2026-12-10, one page: ceftriaxone 1 g, drugId 4516)
- **The card price is not always the lowest price.** Card `drugPrice` 140,
  JSON-LD `lowPrice` 156 (`highPrice` 9550, `offerCount` 243). Treat the card
  price as the site's own approximate figure, not "the cheapest pharmacy".
- Pharmacy list: **20 pharmacies per page**, so 243 offers = 13 pages
  (`?page=2..13`, also `<link rel="next">`).
- A real photo URL is in the plain HTML
  (`assets.i-teka.kz/uploads/glossary/<hash>.png`), while every category card
  shows the placeholder `default_drugs.svg`.
- About 500 KB of HTML per page (about 60 KB gzipped).
- Cost from the 2026-12-09 cards: 16,598 page 1s, or 45,523 pages for every
  pharmacy of every drug. Median drug: 5 pharmacies; 1,133 drugs are in more
  than 200.

## 8. Pharmacy offers (2026-12-14, Смекта, 377 offers)
- The default order is `date1` (last updated): it reshuffles between requests,
  so `?page=1` and `?page=2` can overlap. `?sort=price1` is cheapest first,
  then `&page=N`. (The site's own links say `?sort=price1?page=2`.) Not
  disallowed by robots.txt.
- The first 5 offers on page 1 are pinned whatever the order; the other 15
  follow the sort.
- Each offer says how old its price is ("Обновлено: 5 мин. назад").
- The cheapest offers can be typing errors or a price per sachet: 250 to 300
  when the rest start at 2,100.
- A pharmacy page (`/apteka/{slug}`) shows only 10 popular drugs, without
  prices. Its full list is behind a search, which we do not use.

## 9. Category pages are numbered from zero (found 2026-12-14)
- No parameter = first page, `?GlossaryTnfull_page=1` = SECOND page, `=2` =
  third. The site's own links never use `=1`, and list one page too many.
- Until 2026-12-14 we followed the links, so **every multi-page category lacks
  its second page (up to 30 products) on dt 2026-12-08 to 2026-12-12**, in all
  cities. It cannot be recovered. About 30 categories looked like they had
  exactly 30 products; that was the visible sign.
- The page title has the real total ("(494) цены в аптеках"). The crawler now
  compares it with what it saved: `cards` and `listed` in `crawl.json`.

## 10. Text on drug pages
- The full patient leaflet is in the plain HTML for medicines: one
  `.instruction-content` block per section (indications, contraindications,
  dosage, side effects...). Other products usually have none.
- "Характеристики" has the form, МНН, pack size, category, dose, Rx status.

## 11. Open questions
- How the card `drugPrice` is computed (average, a default pharmacy, or
  stale?). Compare cards with JSON-LD across many drugs once drug pages are
  collected.
