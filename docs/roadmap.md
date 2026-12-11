# Roadmap

Each step works on its own and ends with something running. "You" marks the
parts written by hand to learn them; the rest is scaffolding.

## Done

- **Recon** (`docs/recon.md`): where the data is, URL patterns, robots.txt rules.
- **Polite fetcher** (`fetch.py`): robots.txt, delay with jitter, honest
  User-Agent, retries; stops on block signals, skips pages that keep failing.
- **Category snapshot** (`snapshot.py`): every category page, raw gzipped HTML
  in `raw/dt=YYYY-MM-DD/city=astana/category=.../page=NNN.html.gz`.
- **S3 upload** (`storage.py`) to SeaweedFS on the data VM.
- **Nightly run** (`scripts/nightly.sh`, `deploy/systemd/`): 03:00 Kazakhstan
  time on the VM, crawl then upload. Collecting since 2026-12-08.
- **Cities** (`cities.py`): Astana every night; the other 24 cities once a
  week each, from 2026-12-12. All 25 nightly would take about 60 hours.
- **Pharmacy directory** (`pharmacies.py`): raw pages weekly per city.
- **Silver writer** (`silver.py`): a day of category pages to `cards.parquet`;
  waits for `parse_card`.

## Next

1. **Card parser** (`parse.py`): category pages to one row per card, written
   to `silver/cards/dt=.../city=.../cards.parquet`.
   *You:* the selectors for each field, against tests on a saved page.
2. **Pharmacy directory** (`/{city}/spisokaptek`, 15 pages, weekly): name,
   address, lat/lon, `data-apteka-id` into `silver/pharmacies/`. This is
   `dim_pharmacy`; the id is the same one drug pages use.
   *You:* the parser, same pattern as the card parser.
3. **Drug-page crawler** (`drugs.py`): after the category crawl, a nightly
   time budget (about 6 h, about 2,000 pages). Queue order: new drugs, then
   drugs whose card price changed, then the longest not visited. The queue is
   rebuilt each night from silver cards and the drug manifest, so there is no
   extra state to lose.
4. **Drug-page parser**: `drug_info` (МНН, form, dosage, Rx, photo URL),
   `drug_offers` (one row per pharmacy and price), `drug_chart` (the site's
   own weekly averages, kept separate). JSON-LD is parsed with `json.loads`.
   *You:* the parser, with fixtures and tests prepared.
5. **Watchlist**: every pharmacy page (`?page=N`) for about 200 popular drugs,
   weekly.
6. **Photos**: once per drug into `images/{drug_id}/`, after checking the
   robots.txt of `assets.i-teka.kz`. Kept private: they belong to the site.
7. **dbt + DuckDB**: staging, `fct_drug_daily`, `fct_offer_daily`,
   `dim_drug`, `dim_pharmacy`, price-change detection, dbt tests.
   *You:* the marts after the first staging model.
8. **Streamlit dashboard**, then **ML** (after 4 to 6 weeks of history), then
   the **LLM assistant** with FastAPI and Docker.

## VM housekeeping (later)

- Delete local raw HTML after a confirmed upload (drug pages add about
  120 MB a day).
- Alert when a night fails.
- Backups of the S3 data.

## Not collected, on purpose

- Doctors and clinics (`/doctors`, `/medcentry`): personal data about real
  people, and outside a price project.
- Search, cart, checkout, `drug-lazy-load-blocks`: disallowed by robots.txt.
