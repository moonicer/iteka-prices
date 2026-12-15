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
  time on the VM, crawl then upload. Collecting since 2026-12-08. A night cut
  off by a reboot resumes at the next boot (2026-12-13 was lost before this).
- **Cities** (`cities.py`): Astana every night; the other 24 cities once a
  week each, four a night Monday to Saturday. Sunday catches up cities that
  were missed. All 25 nightly would take about 60 hours.
- **Pharmacy directory** (`pharmacies.py`): raw pages weekly per city.
- **Card parser** (`parse.py`) and **silver writer** (`silver.py`): a day of
  category pages to `silver/cards/dt=.../city=.../cards.parquet`.
- **Drug pages** (`drugs.py`, `scripts/drugs.sh`): price per pharmacy, Astana,
  after the nightly crawl, 2,100 pages a day. The 200 most widely sold drugs
  daily (cheapest 60 pharmacies); every other drug one page first, medicines
  before other products, so all leaflets are in within about a week.

- **Tables** (`parse_pages.py`, `tables.py`): price per pharmacy with
  coordinates, 12 weeks of weekly prices, active ingredient, leaflet sections.
- **Photos** (`photos.py`): real product photos, once each, private bucket.

## The project: where, when and why medicine prices differ

i-teka shows live prices, so a plain price list adds nothing. What it does not
show is patterns across places and time, and one ranking of price and distance
together. No chatbot for now. Everything comes from the site by itself; nothing
is photographed or typed in by hand.

1. **Maps (geospatial)**, from the first drug pages on:
   - **One trip for the whole list** (`finder.py`, `plan.js`, done): the best
     one-stop and two-stop trips for a list of medicines, with price, distance
     and the extra stop in one ranking. 40 medicines (`basket.py`), collected
     from every pharmacy daily. Each trip opens as a route in 2GIS or Yandex
     Maps, and can be ranked by real road distance and time (`road.js`, 2GIS
     Distance Matrix). The free key is for testing: 1,000 calculations in one
     month, 8 to 24 per search. After that: a paid key, or our own router on
     OpenStreetMap data;
   - price of the same basket by district, and which areas pay more;
   - "pharmacy deserts": distance to the nearest pharmacy, and to the nearest
     one that has a given medicine;
   - do pharmacies close to each other have lower prices? (spatial statistics)
   - bad coordinates found and excluded (about 1 in 35 in Astana).
2. **Time series**, weekly now, daily from 4 to 6 weeks of own data:
   - price index by category; which drugs rise faster than others;
   - unusual jumps and typing errors (10 tenge instead of 3,555);
   - early sign of a shortage: pharmacies that sell a drug drop week by week;
     and "back in stock" messages on Telegram when a rare one returns;
   - forecast against a simple baseline, tested walk-forward.
3. **Photos and LLM engineering**, without a chatbot:
   - same active ingredient, form and dose, sorted by price: shown as a fact to
     discuss with a doctor or pharmacist, never as "take this instead";
   - a vision model reads name, dose and pack size from the box photo; the
     catalog already has the right answer, so accuracy is measured for free;
   - an LLM turns leaflets into fields (age limit, pregnancy, storage), checked
     on a sample: structured output, evaluation, cost per 1,000 leaflets;
   - drugs with similar names but different active ingredients.
4. **dbt + DuckDB** under all of it, with tests (`dbt/`, started 2026-12-15:
   `stg_cards` as the example; *you:* stg_offers, stg_pharmacies,
   fct_drug_daily, fct_offer_daily, see dbt/README.md); then a **Streamlit** dashboard
   with the map, the price index and the alerts.

Ideas we cannot do, because the site shows prices and who has a drug, not
sales, stock amounts or expiry dates: demand forecasts for pharmacies, a market
for expiring stock, and an outbreak radar from sales (a price or availability
version is possible, but it would be weak evidence). Price benchmarking for a
pharmacy is possible, with i-teka's consent first.

An assistant on top of these tables stays possible later, if there is a need.
Later, too: medical services (`/meduslugi`) for a "cost of care" map, clinics
in aggregate only, without doctors' names.

## Rules for live data

The site changes while we crawl (Astana takes about 3 hours). Measured on
2026-12-10 to 12: 14 to 19 drugs a night show two prices within one crawl, and
27 drugs seen on the 10th and 12th are missing on the 11th. So, in dbt:

- **One price per drug, city and day**: the row with the latest `fetched_at`.
  Silver keeps every row as seen.
- **`dt` is the run, `fetched_at` is the truth**: use `fetched_at` for anything
  finer than a day, above all on days that were resumed after a crash.
- **Missing is not "out of stock"**: count a drug as gone only after two
  crawls in a row without it, both with `failed = 0` in `crawl.json`.
- **A missing day stays missing**: no filling in of prices we did not see.
- **Days before 2026-12-14 are incomplete**: each category lacks its second
  page (docs/recon.md, section 9). Drugs that "appear" on the 14th are not new.

## Durable execution

Goal: a job that is killed at any moment finishes later, without losing or
repeating work. Every new job (drug pages, parsers, dbt) follows these rules:

- **Small steps, each saved before the next**: one page, one file.
- **Safe to run twice**: a step checks for its saved result first.
- **State on disk, not in memory**: saved pages, `crawl.json`, `.done` files.
- **A block is final for the day**: no restart may retry after a 403/CAPTCHA.

Have: resume after a reboot, hourly retry of an unfinished night (at most 10
attempts a day), repair of damaged files, Sunday catch-up, Telegram alerts
(`notify.py`) with a daily check from GitHub in case the VM is off.

Missing, in this order:

1. **Restore from S3**: rebuild `data/` on a new VM from the bucket. Raw
   pages and `crawl.json` are there; the `.done` files are not uploaded yet.
2. **An orchestrator (Dagster or Prefect)**, once dbt and several dependent
   jobs exist. Not now: for one job it adds a server and a database on the
   same VM, and would go down with it.

## VM housekeeping (later)

- Delete local raw HTML after a confirmed upload (drug pages add about
  120 MB a day). Keep `crawl.json`: the Sunday catch-up reads it.
- Backups of the S3 data.

## Not collected, on purpose

- Doctors and clinics (`/doctors`, `/medcentry`): personal data about real
  people, and outside a price project.
- Search, cart, checkout, `drug-lazy-load-blocks`: disallowed by robots.txt.
