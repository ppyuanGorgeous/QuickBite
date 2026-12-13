-- Window-specific repeat rate: customers with >=2 completed orders / customers with >=1.
WITH customer_orders AS (
 SELECT customer_key, count(*) AS orders FROM fact_order
 WHERE status='COMPLETED' AND date_key BETWEEN :start_date AND :end_date GROUP BY customer_key
)
SELECT count(*) AS purchasing_customers, coalesce(sum(orders>=2),0) AS repeat_customers,
       CASE WHEN count(*)=0 THEN NULL ELSE round(1.0*sum(orders>=2)/count(*),6) END AS repeat_customer_rate
FROM customer_orders;
