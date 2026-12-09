# Recon: i-teka.kz (2026-12-08)

> Write each section in your own words. Bullet notes are fine.
> Goal: anyone (including future you) can rebuild the scraper from this page.

## 1. Rules (robots.txt)
- Allowed:
- Disallowed (relevant to us):
- Crawl-delay / sitemap:
- Our policy (delay, User-Agent, schedule):

## 2. URL patterns
| Page | Pattern | Pagination |
|---|---|---|
| Category list | | |
| Category page | | |
| Drug page | | |
| Pharmacy list | | |
| Pharmacy page | | |

Cities: where the list comes from:

## 3. Where the data lives in the HTML
### Category page card
- Selector / block:
- Fields:

### Drug page
- JSON-LD (`AggregateOffer`):
- "Характеристики":
- Monthly price summary (min/avg/max/mode):
- Per-pharmacy offers (`data-apteka-id` blocks):
- Price history (`chartData` script):

## 4. Keys and joins
- drug key:
- pharmacy key (verified: same id on drug page and pharmacy page):
- backup keys (URL slugs):

## 5. Gotchas
- Price formatting (`&thinsp;`, `₸`):
- Date format in `chartData`:
- Approximate prices on buttons (`~`, `≈`):
- Things to never touch (`ITEKA_TOKEN`, cart, search):

## 6. Open questions
-
