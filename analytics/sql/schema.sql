PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS dim_customer (
  customer_key INTEGER PRIMARY KEY, customer_id TEXT NOT NULL UNIQUE,
  acquisition_channel TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS dim_product (
  product_key INTEGER PRIMARY KEY, product_id TEXT NOT NULL UNIQUE,
  product_name TEXT NOT NULL, category TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS dim_date (
  date_key TEXT PRIMARY KEY, year INTEGER NOT NULL, month INTEGER NOT NULL, day INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS fact_order (
  order_id TEXT PRIMARY KEY, customer_key INTEGER NOT NULL REFERENCES dim_customer,
  date_key TEXT NOT NULL REFERENCES dim_date, ordered_at TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('COMPLETED','CANCELLED')),
  currency TEXT NOT NULL CHECK(currency = 'USD'), total_cents INTEGER NOT NULL CHECK(total_cents >= 0),
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS fact_order_item (
  order_id TEXT NOT NULL REFERENCES fact_order, line_id TEXT NOT NULL,
  product_key INTEGER NOT NULL REFERENCES dim_product,
  quantity INTEGER NOT NULL CHECK(quantity > 0), unit_price_cents INTEGER NOT NULL CHECK(unit_price_cents >= 0),
  is_deleted INTEGER NOT NULL CHECK(is_deleted IN (0,1)), updated_at TEXT NOT NULL,
  PRIMARY KEY(order_id,line_id)
);
CREATE TABLE IF NOT EXISTS fact_event (
  event_id TEXT PRIMARY KEY, customer_key INTEGER NOT NULL REFERENCES dim_customer,
  session_id TEXT NOT NULL, date_key TEXT NOT NULL REFERENCES dim_date,
  event_type TEXT NOT NULL CHECK(event_type IN ('view_menu','add_to_cart','checkout_started','checkout_completed')),
  event_at TEXT NOT NULL, order_id TEXT REFERENCES fact_order, updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_order_customer_date ON fact_order(customer_key,date_key);
CREATE INDEX IF NOT EXISTS idx_event_session ON fact_event(customer_key,session_id,date_key,event_at);
CREATE TABLE IF NOT EXISTS source_state (
  dataset TEXT PRIMARY KEY, high_watermark TEXT NOT NULL, last_successful_run TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ingest_run (
  run_id TEXT PRIMARY KEY, source_label TEXT NOT NULL, started_at TEXT NOT NULL,
  status TEXT NOT NULL, details_json TEXT NOT NULL
);
