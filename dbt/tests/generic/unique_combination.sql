-- Fails with every combination of `columns` that appears more than once.
-- (dbt_utils has the same test; written here so the project needs no package.)
{% test unique_combination(model, columns) %}
select {{ columns | join(', ') }}, count(*) as rows
from {{ model }}
group by {{ columns | join(', ') }}
having count(*) > 1
{% endtest %}
