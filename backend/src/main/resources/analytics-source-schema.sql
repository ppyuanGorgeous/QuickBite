-- Additive migration for existing databases. Do not run database-init.sql on existing data.
CREATE TABLE IF NOT EXISTS checkout_orders (
 order_id UUID PRIMARY KEY, customer_id INTEGER NOT NULL REFERENCES customers(id),
 session_id VARCHAR(128) NOT NULL, ordered_at TIMESTAMPTZ NOT NULL,
 status VARCHAR(20) NOT NULL CHECK(status IN ('COMPLETED','CANCELLED')),
 currency VARCHAR(3) NOT NULL CHECK(currency='USD'), total_cents BIGINT NOT NULL CHECK(total_cents>=0),
 updated_at TIMESTAMPTZ NOT NULL
);
CREATE TABLE IF NOT EXISTS checkout_order_lines (
 order_id UUID NOT NULL REFERENCES checkout_orders(order_id), line_id INTEGER NOT NULL,
 menu_item_id INTEGER NOT NULL, menu_item_name TEXT NOT NULL, restaurant_id INTEGER NOT NULL,
 quantity INTEGER NOT NULL CHECK(quantity>0), unit_price_cents BIGINT NOT NULL CHECK(unit_price_cents>=0),
 updated_at TIMESTAMPTZ NOT NULL, PRIMARY KEY(order_id,line_id)
);
CREATE TABLE IF NOT EXISTS analytics_events (
 event_id UUID PRIMARY KEY, customer_id INTEGER NOT NULL REFERENCES customers(id),
 session_id VARCHAR(128) NOT NULL,
 event_type VARCHAR(32) NOT NULL CHECK(event_type IN ('view_menu','add_to_cart','checkout_started','checkout_completed')),
 event_at TIMESTAMPTZ NOT NULL, order_id UUID REFERENCES checkout_orders(order_id), updated_at TIMESTAMPTZ NOT NULL,
 CHECK(event_type<>'checkout_completed' OR order_id IS NOT NULL)
);
CREATE INDEX IF NOT EXISTS idx_checkout_orders_updated ON checkout_orders(updated_at,order_id);
CREATE INDEX IF NOT EXISTS idx_analytics_events_updated ON analytics_events(updated_at,event_id);
