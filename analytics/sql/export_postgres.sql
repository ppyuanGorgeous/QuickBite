-- psql client-side exports. One consistent, read-only snapshot, no passwords/emails/names.
BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SET LOCAL TIME ZONE 'UTC';
\copy (SELECT id::text AS customer_id, 'unknown'::text AS acquisition_channel, to_char(transaction_timestamp(),'YYYY-MM-DD"T"HH24:MI:SS.US"Z"') AS updated_at FROM customers ORDER BY id) TO 'customers.csv' WITH (FORMAT csv, HEADER true)
-- Product ids/names come from immutable order snapshots, so deleted menu items retain their dimension.
\copy (SELECT DISTINCT ON (menu_item_id) menu_item_id::text AS product_id, menu_item_name AS product_name, 'restaurant:'||restaurant_id AS category, to_char(updated_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"') AS updated_at FROM checkout_order_lines ORDER BY menu_item_id,updated_at DESC,order_id DESC) TO 'products.csv' WITH (FORMAT csv, HEADER true)
\copy (SELECT order_id::text, customer_id::text, to_char(ordered_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"') AS ordered_at, status, currency, total_cents, to_char(updated_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"') AS updated_at FROM checkout_orders ORDER BY order_id) TO 'orders.csv' WITH (FORMAT csv, HEADER true)
\copy (SELECT order_id::text, line_id::text, menu_item_id::text AS product_id, quantity, unit_price_cents, 0 AS is_deleted, to_char(updated_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"') AS updated_at FROM checkout_order_lines ORDER BY order_id,line_id) TO 'order_items.csv' WITH (FORMAT csv, HEADER true)
\copy (SELECT event_id::text, customer_id::text, session_id, event_type, to_char(event_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"') AS event_at, order_id::text, to_char(updated_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"') AS updated_at FROM analytics_events ORDER BY event_id) TO 'events.csv' WITH (FORMAT csv, HEADER true)
COMMIT;
