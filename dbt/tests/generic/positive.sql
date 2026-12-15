-- Fails with every row where the column is zero or below (nulls pass).
{% test positive(model, column_name) %}
select * from {{ model }} where {{ column_name }} <= 0
{% endtest %}
