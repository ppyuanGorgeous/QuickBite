# QuickBite checkout analytics — December 2026 extension

This module extends the actual QuickBite application with order snapshots and server-observed funnel events, then provides a read-only PostgreSQL export and a local Python/SQLite analytical pipeline. The runnable demonstration and correctness tests use deliberately **synthetic fixtures**. They measure correctness on small local inputs, not real customers, collected revenue, production traffic, or cloud scale.

## Run without Docker, PostgreSQL, cloud accounts, or Python packages

From the repository root, using Python 3.9+:

```bash
python3 -m unittest discover -s analytics/tests -v
python3 -m analytics.generate_fixture --output analytics/artifacts/synthetic
python3 -m analytics.pipeline ingest --db analytics/artifacts/demo.sqlite --input analytics/artifacts/synthetic/initial --source-label synthetic-fixture
python3 -m analytics.pipeline metrics --db analytics/artifacts/demo.sqlite
python3 -m analytics.pipeline ingest --db analytics/artifacts/demo.sqlite --input analytics/artifacts/synthetic/incremental --source-label synthetic-fixture-incremental
python3 -m analytics.pipeline metrics --db analytics/artifacts/demo.sqlite --start-date 2026-12-01 --end-date 2026-12-02
```

Replaying either batch is safe. An older version of an existing key is ignored, and an unseen late key is still accepted even below the observed high-water mark. The pipeline records run status, input/duplicate/insert/update/stale counts and quality results in `ingest_run`; `source_state` records observed watermarks. A watermark is audit information, **not** a rule that discards older incoming records. Full exports and partial delta CSV batches are both accepted. Export currently reads a full consistent snapshot, not CDC or incremental extraction from PostgreSQL.

## Actual application source path

The prior checkout only cleared a cart. The new Java `CheckoutService`:

1. Locks the customer's cart and reads its lines inside a Spring transaction. Cart add/clear writes use the same cart-row lock.
2. Calculates exact integer cents from item prices and quantities; rejects negative/sub-cent data and empty carts.
3. Persists `checkout_orders` and immutable `checkout_order_lines` snapshots, including item names/prices at checkout.
4. Persists a linked `checkout_completed` event, then clears the cart in that same transaction.

The existing `/cart/checkout` response stays empty, so the current frontend contract is preserved. `COMPLETED` means the checkout was archived; no payment processing, fulfillment or paid-revenue accounting is implemented. There is no order-history UI yet. A repeated request after the cart is emptied returns HTTP 409; there is no general client idempotency-key API.

Authenticated menu API reads, successful add-to-cart calls and checkout attempts produce `view_menu`, `add_to_cart` and `checkout_started` events. These observation events are best effort and log failures rather than turn a successful cart operation into an apparent failure. The completion event participates in the checkout transaction and fails the operation if it cannot be stored. Session keys are SHA-256 digests of the server session identifier; raw authentication cookies are not stored in analytical tables. Export omits passwords, emails and customer names.

Funnel coverage is **authenticated server-observed API calls**, not every browser visit: React Query caching, anonymous browsing, missing best-effort events, cross-day sessions and events before this extension are not reconstructed. A missing event is not fabricated from an order. Product category is the source restaurant id, not an inferred cuisine; acquisition channel is `unknown` because the application does not collect it.

## Read-only source export (implemented, not database-integration tested here)

An existing QuickBite database must first receive the additive migration below using a migration/writer connection. Keep `INIT_DB=never` for preserved data. The original `database-init.sql` is a destructive local reset and must not be used as a migration.

```bash
# Explicit administrative action against a database you select; not needed for the synthetic demo.
PGSERVICE=quickbite_migration psql --no-psqlrc -v ON_ERROR_STOP=1 -f backend/src/main/resources/analytics-source-schema.sql
```

Configure a named `quickbite_analytics` service in `~/.pg_service.conf` and use a role with SELECT on `customers`, `checkout_orders`, `checkout_order_lines` and `analytics_events`. Credentials stay in service/password files outside this repository and process arguments. The export itself begins `REPEATABLE READ READ ONLY`, uses one transaction for all five CSV files and publishes a new directory only after psql exits successfully and all five files exist. Failed exports leave no published partial batch. A manifest records file sizes and SHA-256 hashes.

```bash
python3 -m analytics.export_postgres --service quickbite_analytics --output analytics/artifacts/local-export-001
python3 -m analytics.pipeline ingest --db analytics/artifacts/local.sqlite --input analytics/artifacts/local-export-001 --source-label local-app-export
python3 -m analytics.pipeline metrics --db analytics/artifacts/local.sqlite
```

This path queries real QuickBite tables, not generated fixture queries or a mocked GET endpoint. It requires an installed `psql` client and a migrated running database. **No PostgreSQL database, production service, AWS or GCP account was contacted during this extension's verification.** The exporter subprocess and atomic-publication behavior were tested with a fake psql runner; the SQL and PostgreSQL/Spring transaction behavior still need a real database integration test before deployment.

## CSV input contract

UTF-8 CSV with the exact header/order below. IDs are opaque natural keys; whitespace is trimmed, currencies/statuses normalized, timestamps converted to UTC. Every `updated_at`, `ordered_at` and `event_at` must include a timezone. Money uses whole USD cents. Whole-number fields are bounded to 2^31−1; quantities must be positive. Unknown/missing required fields, unsupported enum values and malformed records fail the batch.

| File | Exact columns | Key / grain |
|---|---|---|
| `customers.csv` | `customer_id,acquisition_channel,updated_at` | One current row per customer |
| `products.csv` | `product_id,product_name,category,updated_at` | One current row per menu item |
| `orders.csv` | `order_id,customer_id,ordered_at,status,currency,total_cents,updated_at` | One checkout order; `COMPLETED` or `CANCELLED` |
| `order_items.csv` | `order_id,line_id,product_id,quantity,unit_price_cents,is_deleted,updated_at` | One line within an order; 0/1 tombstone |
| `events.csv` | `event_id,customer_id,session_id,event_type,event_at,order_id,updated_at` | One API event; order id required for completion, otherwise blank allowed |

Latest `updated_at` wins per natural key, both inside a file and across runs. Identical normalized key/version rows collapse; conflicting payloads at the same key/version fail instead of selecting an arbitrary winner. Older versions cannot overwrite newer facts. New dimensions load before their dependent facts. Deltas may omit unchanged CSVs, but orders and their matching line corrections must arrive together if their totals change. This is batch atomicity, not eventual reconciliation of independently delivered entity fragments.

Hard deletion is not inferred from an absent snapshot row. Use line tombstones and explicit cancelled-order updates in the input contract; the application currently creates immutable completed snapshots and exposes no cancellation endpoint. Customer/product attributes are type-1 current dimensions, not SCD2 history. Item names and prices at checkout remain in the source archive. The analytical pipeline never writes back to the business database.

## Star schema and SQL definitions

`dim_customer`, `dim_product` and UTC `dim_date` connect to `fact_order`, `fact_order_item` and `fact_event`. Customer/product dimensions have stable surrogate keys; source order/event IDs are degenerate fact identifiers. An order fact preserves the source total to reconcile independently against line quantity × price; event facts optionally link to an order.

| SQL | Definition |
|---|---|
| `daily_orders.sql` | Completed checkout count and summed checkout value by UTC order date; AOV = summed value / order count, in cents |
| `repeat_purchase.sql` | Customers with ≥2 completed checkouts / customers with ≥1, within the inclusive reporting window; denominator is purchasing customers |
| `funnel.sql` | Ordered view → add → checkout-start → checkout-complete in the same customer, session and UTC day; each session-day counts once; later stages require preceding stages |

Cancelled orders are excluded from order metrics. These are checkout values, not collected revenue. The repeat rate is window-specific, not lifetime retention. The funnel denominator is session-days with an observed menu-read event; it is not users or all sessions. Events may share a timestamp but cannot run backwards. Empty denominators return SQL NULL rather than an invented zero conversion.

## Quality gates and tested evidence

Every batch loads in a SQLite transaction and runs five warehouse checks before commit: completed orders have active lines; order totals equal active line totals; an event's linked order belongs to the same customer; completed events link to an order; foreign keys have no violations. Any failure rolls back all batch data and watermarks while retaining a failed-run audit record. Required fields, types, timestamps, enums and key/version conflicts are also checked during ingestion.

December 9, 2026 local verification:

- 17 Python unittest cases passed: 14 actual SQLite pipeline tests plus 3 exporter subprocess/publication tests using mocks. Includes duplicates, late arrival, stale update rejection, replay idempotency, correction/tombstone handling, timezone conversion, malformed relationships, total mismatch, batch rollback and ordered/session-isolated funnels.
- Java production code compiled offline and 11 selected CartService, CheckoutService and AnalyticsEventService unit tests passed (0 failures/skips). These tests use Mockito; they validate snapshot cents, call ordering, empty-cart rejection, failure before deletion, event validation, telemetry degradation and hashed session keys. They do **not** validate real PostgreSQL locking, SQL execution or Spring transaction rollback. A machine-readable summary is in [verification/2026-12-09-local.json](verification/2026-12-09-local.json).
- The full Spring context suite, PostgreSQL source persistence/export, browser behavior against the new backend and production/cloud operation were not run. GitHub Actions is configured for analytics tests; no remote workflow run is claimed.

The tiny fixture contains 3 synthetic customers, 2 synthetic products, 4 initial orders (3 completed), 4 lines and 9 unique events. Its initial completed checkout value is 4,500 cents, repeat-customer rate 1/2, and ordered funnel 3→3→1→1. The incremental fixture corrects one order, adds a late order and two late events; results are 4 completed orders worth 5,300 cents, repeat rate 2/2, funnel 3→3→2→2. These are hand-checkable correctness examples, **not business performance results**.

December 13, 2026 publication verification passed 19 Python tests, including regressions that reject conflicting superseded versions in every file order and recognize normalized duplicates of older versions. It also passed 11 selected Java unit tests, built the backend executable jar, and passed all 10 frontend tests plus lint and production build. This check ran on macOS ARM64 and did not contact a PostgreSQL database or run the load harness. See [the verification record](verification/2026-12-13-sync.json). The [performance tooling guide](../performance/README.md) describes a separate real-application/native-database workload; its existence is not a claim of measured production capacity.
