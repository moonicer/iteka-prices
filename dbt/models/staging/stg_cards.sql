-- EXAMPLE MODEL: read this one carefully, then write the others the same way.
--
-- Staging = the silver table, cleaned and renamed, nothing more: no joins and
-- no business rules yet. Every later model reads stg_*, never the files.
--
-- One drug can appear in several categories on the same day. The price is the
-- same thing seen twice, so we keep the newest card per drug, city and day
-- (roadmap: "one price per drug, city and day: the row with the latest
-- fetched_at").

with cards as (

    select
        cast(dt as date)    as dt,           -- the run day, from the folder name
        city,
        slug                as drug_slug,
        drug_id,
        name                as drug_name,
        price_kzt,                          -- null for "На заказ" (on order)
        on_order,
        is_rx,
        pharmacy_count,
        category,
        fetched_at
    from {{ source('silver', 'cards') }}

),

newest as (

    select *
    from cards
    -- DuckDB's QUALIFY filters on a window function: here, keep row 1 of each group
    qualify row_number() over (
        partition by dt, city, drug_slug
        order by fetched_at desc, category
    ) = 1

)

select * from newest
