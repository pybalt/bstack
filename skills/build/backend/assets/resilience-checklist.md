# Pre-Production Backend Service Readiness Checklist

Run this checklist before promoting any new backend service, high-traffic endpoint, or infrastructure-adjacent change to production. Cross-link `ship-ops` for cluster/ALB IaC and `security` for deep crypto/ASVS audits.

---

## 1. Database Connections, Transactions & Migrations
- [ ] **Active DB Pool Sized to Physics:** Total `(pods × maxPoolSize)` fits DB capacity; PgBouncer (`pool_mode = transaction`) deployed when total client connections exceed `((DB_cores × 2) + spindles) × 2` or `> 200`.
- [ ] **PgBouncer Prepared Statements Configured:** `max_prepared_statements > 0` on PgBouncer `>= 1.21` (or driver named prepared statements disabled); zero session-level `SET` assumptions.
- [ ] **Zero Network I/O Inside `BEGIN..COMMIT`:** No outbound HTTP, webhook, or broker calls execute while holding a DB transaction; background workers use a separate bulkhead pool.
- [ ] **Transaction Guardrails:** Global `idle_in_transaction_session_timeout = '30s'`; multi-row invariants guarded against MVCC write skew (`SERIALIZABLE` + `40001` retry or `SELECT ... FOR UPDATE`).
- [ ] **Zero-Downtime Migrations Verified:** All SQL migrations pass `python3 scripts/migration_lock_lint.py --strict` (exit `0`).

## 2. Timeouts, Retries, Backpressure & Rate Limits
- [ ] **Bounded Timeouts & Deadlines:** Connect `1–3 s`, per-RPC sized to `p99.9` (`>= 2d + r`), and caller remaining deadline propagated (`child_timeout < parent_remaining_deadline`).
- [ ] **Single-Layer Bounded Retries:** Retries active at **1 layer only**, `<= 3` attempts, `<= 10%` global token-bucket retry budget, AWS **Full Jitter**, and **ONLY** on transient errors for idempotent/keyed operations.
- [ ] **Overload Protection:** Circuit breaker configured (`50%` threshold, `15–60 s` open, `3–5` half-open probes); adaptive concurrency / sojourn-time shedding (CoDel/Gradient2) active at service entry.
- [ ] **Distributed Rate Limiting:** Atomic Redis Lua Token Bucket, GCRA, or Sliding Window Counter (no Fixed Window); returns `429` (`application/problem+json`) + `Retry-After` + `RateLimit-*`.

## 3. Transport Keep-Alive & Container Shutdown
- [ ] **ALB Keep-Alive Alignment:** App `keepAliveTimeout` strictly exceeds upstream LB idle timeout (`65 s` behind `60 s` ALB; Node.js `headersTimeout = 66_000` > `keepAliveTimeout = 65_000`).
- [ ] **Graceful `SIGTERM` Drain:** `preStop: sleep 5–15s`, `SIGTERM` stops new accepts, drains in-flight requests (`15–30 s`), closes DB/Redis pools cleanly, exits `0`; `terminationGracePeriodSeconds >= preStop + drain + 10s`.
- [ ] **Local-Only `livenessProbe`:** `/health/live` checks local process health ONLY (never queries PostgreSQL/Redis); dependency checks isolated in `/health/ready`.

## 4. API Contracts, Idempotency, Webhooks & AuthZ
- [ ] **OpenAPI 3.1 Contract Gate:** `python3 scripts/openapi_contract_lint.py <spec> --baseline <main> --strict` exits `0` (no legacy `nullable`, RFC 9457 `application/problem+json`, AIP-158 cursor pagination, no breaking diffs).
- [ ] **Idempotency & Outbox:** Critical `POST` routes enforce `Idempotency-Key` + SHA-256 hash (`409` in-flight, `422` mismatch, `>= 24 h` TTL); domain events emitted via Transactional Outbox (`FOR UPDATE SKIP LOCKED`), never dual-writes.
- [ ] **Webhooks Hardened:** Raw-byte constant-time HMAC-SHA256, `<= 300 s` timestamp skew check, multi-key rotation, `UNIQUE(provider, event_id)` dedupe before side effects, `< 3 s` ack.
- [ ] **AuthZ & Multi-Tenancy:** OAuth 2.1 + PKCE + `state`; pinned JWT `alg` (`EdDSA`/`ES256`/`PS256`; `RS256` legacy-compat only), sanitized `kid`, blocked arbitrary `jku`/`x5u`, `5–15 m` TTL + refresh reuse revocation (or opaque Redis session); repository + PostgreSQL `FORCE ROW LEVEL SECURITY` tenant scoping.

## 5. Testing & Performance Evidence
- [ ] **Testcontainers Proof:** Integration suite passes against real PostgreSQL/Redis containers (no SQLite stand-ins) with N+1 constant query-count assertions (`N=5` vs `N=50`) and `EXPLAIN (ANALYZE, BUFFERS)` checked on hot queries.
- [ ] **Contract Fuzzing & Profiling:** Schemathesis pass with zero `500`s; live latency measured at `p95`/`p99` (and profiled via `py-spy` / `Clinic.js` / `pprof` for hot paths).
