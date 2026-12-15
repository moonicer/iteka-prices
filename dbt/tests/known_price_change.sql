-- A real case, checked by hand: Смекта's card price in Astana on 2026-12-14
-- and the day before we have. If your fct_drug_daily is right, this returns no
-- rows. (Singular test: a query that must come back empty.)
select *
from {{ ref('fct_drug_daily') }}
where city = 'astana'
  and drug_slug = 'smekta-poroshok-3-gr-10'
  and dt = date '2026-12-14'
  and not (prev_dt = date '2026-12-12' and prev_price_kzt is not null)
