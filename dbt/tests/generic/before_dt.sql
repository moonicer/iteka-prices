-- Fails when a "previous" date is not before the row's own date.
{% test before_dt(model, column_name) %}
select * from {{ model }} where {{ column_name }} >= dt
{% endtest %}
