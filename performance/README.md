# Reproducible local HTTP + PostgreSQL measurements

This harness benchmarks the **real Spring Boot application against a new native PostgreSQL cluster on the same computer**. It does not start Docker, contact an existing database, access cloud services, or use real users. PostgreSQL listens only on a fresh loopback port; the application uses another fresh loopback port and an explicitly overridden JDBC URL. A minimal environment excludes inherited database/cloud configuration.

## Setup and reproduction

The current harness reads macOS hardware details with `sysctl`, and the bundled bootstrap supports macOS ARM64. Linux execution of this benchmark is not verified or currently advertised; use the standalone [analytics fixture and tests](../analytics/README.md) for a platform-independent correctness demonstration.

Java 21, `javac`, Python 3.9+ and a native PostgreSQL installation containing `initdb`, `pg_ctl` and `postgres` are required. The pinned bootstrap below downloads an ARM macOS PostgreSQL 17.5 binary archive from Maven Central, verifies its SHA-256, and extracts it to the specified directory without system installation:

```bash
python3 performance/bootstrap_postgres.py --output /tmp/quickbite-native-pg-17.5.0
cd backend
bash ./gradlew --no-daemon bootJar
cd ..
python3 performance/benchmark.py \
  --pg-dir /tmp/quickbite-native-pg-17.5.0 \
  --jar backend/build/libs/OnlineOrder-0.0.1-SNAPSHOT.jar \
  --output /tmp/quickbite-api-results-new \
  --concurrency 10 --rounds 3 --requests 200 --warmup 20
```

The output directory must not exist. After dependencies are cached, `bootJar` can run with `--offline`. The harness extracts this built jar, compiles a small probe, and calls the same `SpringApplication.run(OnlineOrderApplication.class, args)` entry point. The probe records the actual data source URL and cache manager class; the run fails unless Spring reports `NoOpCacheManager`. No benchmark-only HTTP endpoint is added.

## Fixed workload and interpretation

- 100 synthetic customers/carts, 50 synthetic restaurants and 1,000 synthetic menu items are inserted alongside the application's original restaurant/menu seeds. The report records actual total table counts. There are **10 active distinct customers**, one per load client; 100 fixture accounts do not mean 100 concurrent users.
- `GET /cart`: every client has 20 distinct lines, one unit each, with a known $20 total. Every response must be JSON with that client's cart id, exactly 20 lines, unit quantities and the expected total. This rejects login redirects/HTML, business errors and incorrect payloads even if HTTP status is 200.
- `POST /cart`: each client owns its cart. HTTP success is checked, then aggregate quantities and cart totals are reconciled against the exact number of successful warmup and measured additions.
- `POST /cart/checkout`: before **each** checkout, the same client makes five add-item HTTP calls to prepare a five-line cart. These calls are retained as `*_prepare` samples. Checkout latency excludes preparation, while measured-stage wall time and checkout **operations per second include it**. This value is not total HTTP QPS. Archive order/line/completion-event counts and empty carts are checked in PostgreSQL afterward.
- Each endpoint has 20 warmup requests per round, excluded from measured quantiles. All clients finish warmup and synchronize on a barrier before 200 measured requests; each client runs sequential requests with keep-alive, creating a closed-loop load of 10 clients. There are no automatic retries. Login and SQL fixture/reset/control queries are outside measured samples.
- Three rounds use the same parameters. Every p50/p95/p99 uses the nearest-rank definition and full HTTP response-body duration, including failed request durations. Do not average percentiles or select the best round. A concise claim can use the **worst round's p95** and all 600 measured `GET /cart` requests.

The application runs with `spring.cache.type=none`, a 10-connection Hikari pool, at most 50 Tomcat threads, and a 256–512 MiB Java heap. JDBC/HTTP-input logging is explicitly reduced to WARN; the log configuration is part of the result. PostgreSQL has `fsync=on` and `synchronous_commit=on`. JVM/JIT, OS page caches and PostgreSQL buffers are not reset between measured phases; application caching is disabled. This is a short local workload, not an AWS latency, production capacity, user conversion, or before/after optimization result.

## Evidence and cleanup

`requests.jsonl` preserves every warmup/preparation/measured HTTP status, success flag, error category, duration, response-byte count, client index and round; it stores no session cookies or response bodies. `results.json` records hardware/software, built-jar hash, base commit/dirty worktree, configured and actual runtime, seed counts, every round's metrics and PostgreSQL business checks. `source_snapshot.tar.gz`, `source_manifest.json`, `tracked_changes.patch` and `seed.sql` preserve the tested source including untracked analytics extension files. Application, native database and start/stop logs are retained.

The harness stops its Spring process and its own PostgreSQL cluster in `finally`, removes the temporary cluster and extracted application, and records cleanup status. It does not stop or modify any preexisting service. The downloaded native tools and result artifacts remain for reproduction.
