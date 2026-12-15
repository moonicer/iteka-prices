# dbt: from silver files to tables you can trust

**Why dbt:** SQL in files, built in the right order, with tests that run every
time. A broken assumption ("one price per drug per day") fails loudly instead
of quietly skewing a map or a forecast. DuckDB is the database: one file, no
server.

```
silver Parquet  ->  staging (stg_*, views)  ->  marts (fct_*, tables)  ->  maps, time series, ML
   (scraper)          clean and rename             answer questions
```

## Run it

From the repo root:

```powershell
uv run python -m iteka.storage download --layer silver
```
(gets the newest tables from the VM's S3, needs `s3.env`)

```powershell
uv run dbt build --project-dir dbt --profiles-dir dbt
```

Only one model and what depends on it: add `--select stg_offers+`.

Look at the result:

```powershell
uv run python -c "import duckdb; print(duckdb.connect('data/iteka.duckdb').sql('select * from stg_cards limit 5'))"
```

## Your tasks

The tests are already in `models/_your_models.yml`. Each task is one `.sql`
file. Done = `dbt build` says `ERROR=0` and no `FAIL`.

| # | File | You learn |
|---|---|---|
| 1 | `models/staging/stg_offers.sql` | the staging pattern again, deduplication |
| 2 | `models/staging/stg_pharmacies.sql` | aggregates in a CTE, a join, geo sanity checks |
| 3 | `models/marts/fct_drug_daily.sql` | **window functions for time series**: `LAG` |
| 4 | `models/marts/fct_offer_daily.sql` | window aggregates, the table behind maps |

**Start by reading `models/staging/stg_cards.sql`**: task 1 is the same shape.

### Hints (read only when stuck)

1. Copy stg_cards. Which columns make one offer unique? What happens to a row
   with no price?
2. Two steps: first the newest row per pharmacy (like task 1), then a CTE with
   `median(lat)`, `median(lon)` per city, joined back. Distance in km, good
   enough inside a city:
   `111.32 * sqrt((lat1-lat2)^2 + ((lon1-lon2) * cos(radians(lat1)))^2)`.
   What should has_location be when lat is null?
3. `lag(price_kzt) over (partition by city, drug_slug order by dt)`. Write the
   window once with `window w as (...)` and reuse it. Why partition by city?
4. `median(price_kzt) over (partition by ...)` keeps every row, unlike
   `group by`. Join stg_pharmacies on city and pharmacy_id: which join keeps
   offers from pharmacies missing in the directory?

### Questions to answer when all four pass

Write the answer and the query next to it; these are the first analysis.

- How many drugs changed card price between 2026-12-14 and 12-15 in Astana?
  Rose or fell more?
- What share of offers is suspicious? Which drugs have the most?
- How many pharmacies have no usable location, per city?

## Rules the models follow

From `docs/roadmap.md`, "Rules for live data": the newest row wins, `dt` is the
run and `fetched_at` the truth, missing is not "out of stock", and days before
2026-12-14 lack each category's second page.
