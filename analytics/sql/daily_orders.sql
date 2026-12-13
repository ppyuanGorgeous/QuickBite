-- Checkout order value, not collected payments or recognized revenue. USD integer cents.
SELECT date_key, count(*) AS completed_orders, sum(total_cents) AS order_value_cents,
       round(avg(total_cents),2) AS average_order_value_cents
FROM fact_order WHERE status='COMPLETED' AND date_key BETWEEN :start_date AND :end_date
GROUP BY date_key ORDER BY date_key;
