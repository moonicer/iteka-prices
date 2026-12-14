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

## Next

1. **Pharmacy directory** (`/{city}/spisokaptek`, 15 pages, weekly): name,
   address, lat/lon, `data-apteka-id` into `silver/pharmacies/`. This is
   `dim_pharmacy`; the id is the same one drug pages use.
   *You:* the parser, same pattern as the card parser.
2. **Drug-page crawler** (`drugs.py`): after the category crawl, a nightly
   time budget (about 6 h, about 2,000 pages). Queue order: new drugs, then
   drugs whose card price changed, then the longest not visited. The queue is
   rebuilt each night from silver cards and the drug manifest, so there is no
   extra state to lose.
3. **Drug-page parser**: `drug_info` (МНН, form, dosage, Rx, photo URL),
   `drug_offers` (one row per pharmacy and price), `drug_chart` (the site's
   own weekly averages, kept separate). JSON-LD is parsed with `json.loads`.
   *You:* the parser, with fixtures and tests prepared.
4. **Watchlist**: every pharmacy page (`?page=N`) for about 200 popular drugs,
   weekly.
5. **Photos**: once per drug into `images/{drug_id}/`, after checking the
   robots.txt of `assets.i-teka.kz`. Kept private: they belong to the site.
6. **dbt + DuckDB**: staging, `fct_drug_daily`, `fct_offer_daily`,
   `dim_drug`, `dim_pharmacy`, price-change detection, dbt tests.
   *You:* the marts after the first staging model.
7. **Streamlit dashboard**, then **ML** (after 4 to 6 weeks of history), then
   the **LLM assistant** with FastAPI and Docker.

## Later: "cheapest nearby" Telegram bot

You send a drug name and your location; the bot lists the cheapest pharmacies
near you with price, distance, address and when the price was seen.

Needs steps 1 to 4 first: category cards only have one price per drug, not
which pharmacy has it. `dim_pharmacy` gives the coordinates (step 1) and
`drug_offers` the price per pharmacy (steps 2 and 3). Every pharmacy page of
every drug is about 45,000 pages, too many per night, so the bot starts with
the watchlist drugs (step 4).

- **A separate bot** from the alert bot, with its own token.
- **Finds prices, gives no medical advice**: it never suggests a drug or a
  substitute.
- **Always shows the age of a price** and links to the i-teka page.
- **Hides prices that look like typing errors** (for example 10 tenge instead
  of 3,555).
- **Does not store user locations**: used for one answer, then dropped.
- **Private at first** (you and friends). Ask i-teka before opening it to
  everyone: it would show their data to the public.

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
