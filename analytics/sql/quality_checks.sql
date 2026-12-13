-- Every returned nonzero count blocks the entire batch and preserves the previous warehouse.
SELECT 'completed_order_without_items' AS check_name, count(*) AS violations
FROM fact_order o WHERE status='COMPLETED' AND NOT EXISTS (
  SELECT 1 FROM fact_order_item i WHERE i.order_id=o.order_id AND i.is_deleted=0
)
UNION ALL
SELECT 'order_total_reconciliation', count(*) FROM fact_order o
WHERE o.total_cents != coalesce((SELECT sum(quantity*unit_price_cents)
  FROM fact_order_item i WHERE i.order_id=o.order_id AND i.is_deleted=0),0)
UNION ALL
SELECT 'event_order_customer_mismatch', count(*) FROM fact_event e
JOIN fact_order o ON o.order_id=e.order_id WHERE e.customer_key!=o.customer_key
UNION ALL
SELECT 'completion_event_without_order', count(*) FROM fact_event
WHERE event_type='checkout_completed' AND order_id IS NULL;
