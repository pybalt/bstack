---
name: backend
description: "Use when designing or building backend services, APIs, and distributed workflows: choosing Modular Monolith vs microservices or Sagas, authoring OpenAPI 3.1 contracts with RFC 9457 Problem Details, AIP-158 keyset pagination, ETags, idempotent POST/webhook handlers, or Transactional Outbox relays; writing zero-downtime PostgreSQL 11-18 DDL migrations (lock_timeout, CONCURRENTLY, NOT VALID, Expand-Contract), solving MVCC write skew, sizing DB pools/PgBouncer, enforcing timeouts/Full-Jitter retry budgets/CoDel adaptive concurrency/Redis Lua rate limits, fixing ALB 60s keep-alive 502s and K8s graceful shutdown, designing OAuth 2.1/DPoP/RFC 8725 JWT vs opaque sessions and RBAC/ABAC/ReBAC multi-tenancy, or running Testcontainers, oasdiff, Schemathesis, N+1, and profiling gates. Skip for analytical OLAP/ETL pipelines (use data), infra/cluster rollout manifests (use ship-ops), deep PQC/ASVS crypto audits (use security), or UI work (use uiux)."
version: 1.0.0
author: Leonel Baltazar Bravo
license: MIT
platforms: [linux, macos, windows]
metadata:
  hermes:
    tags: [backend, api, openapi, postgres, migrations, idempotency, webhooks, resilience, rate-limiting, authz, multitenancy, testing]
    related_skills: [grill, odd-build, security, ship-ops, data, qa-verify]
---

# Backend Master Stack (Services, Contracts, Concurrency & Resilience)

Prevent **silent production outages** across service boundaries — lock-queue freezes, retry amplification storms, dual-write event loss, ghost keep-alive `502`s, MVCC write skew, broken API contracts, and tenant leaks.

## When to Use — and When NOT to Use

- **Use when:** designing service/module boundaries, Sagas, Outbox relays, or caches; authoring OpenAPI 3.1 APIs, RFC 9457 errors, keyset pagination, idempotency keys, or webhooks; writing zero-downtime PostgreSQL 11–18 DDL migrations; tuning pools/PgBouncer, timeouts, retries, rate limits, keep-alive, or graceful shutdown; building OAuth 2.1/DPoP/JWT/session AuthZ and multi-tenant isolation; testing with Testcontainers, contract fuzzing, N+1 guards, and profilers.
- **Cross-link only (do NOT duplicate):** multi-release pod/canary deploy orchestration and K8s/ALB IaC (`ship-ops`); PQC/ML-DSA-65/CBOM/Argon2id/ASVS 5.0 deep crypto & threat modeling (`security`); OLAP/warehouse/lakehouse/ETL/ML pipelines (`data`); implementation ceremony scaling (`odd-build`); pre-build architecture interviews (`grill`); root-cause bug bisection (`systematic-debugging`); pre-commit RDD receipts (`qa-verify`).

## 1. Mode Router (Strict Progressive Disclosure)

Load **ONLY the 1–2 `references/*.md` files** matching the active job — never read the full tree upfront.

| User intent / backend task | Load ONLY these file(s) | Scripts / assets |
| :--- | :--- | :--- |
| **Service boundaries, Modular Monolith vs Microservices, Sagas, Outbox, Caches, Fitness Functions** | `references/01-architecture-and-boundaries.md` | `assets/adr-template.md` |
| **OpenAPI 3.1, RFC 9457 errors, RFC 9110 HTTP, AIP-158 pagination, ETags, Idempotency, Webhooks** | `references/02-api-contracts-and-idempotency.md` | `scripts/openapi_contract_lint.py`, `assets/openapi-problem-starter.yaml` |
| **Zero-downtime PostgreSQL 11–18 DDL, MVCC/Write Skew, Quorums, Logical Upgrades, PgBouncer/Pools** | `references/03-database-concurrency-and-migrations.md` | `scripts/migration_lock_lint.py`, `assets/migration-expand-contract.sql` |
| **Timeouts, Full-Jitter Retry Budgets, CoDel/Adaptive Concurrency, Redis Lua Limits, Keep-Alive & SIGTERM** | `references/04-resilience-backpressure-and-transport.md` | `assets/resilience-checklist.md` |
| **Opaque Sessions vs JWT (RFC 8725), OAuth 2.1 (RFC 9700), DPoP (RFC 9449), RBAC/ABAC/ReBAC, Tenant RLS** | `references/05-authz-and-multitenancy.md` | — |
| **Testcontainers (no SQLite), `oasdiff`, Schemathesis, N+1 Query Ceilings, Profilers, Tail Latency** | `references/06-testing-profiling-and-performance.md` | `scripts/openapi_contract_lint.py` |
| **Rapid incident pattern lookup or pre-PR audit across all 20 empirical `be/*` production traps** | `references/07-failure-catalog.md` | `assets/resilience-checklist.md` |

**Deterministic Scripts (Python 3 stdlib, JSON stdout, exit `0`=clean/warn, `1`=blocking, `2`=error):**
- `python3 scripts/migration_lock_lint.py <file_or_dir> [--pg-version 16] [--strict]` — enforces `PG001`–`PG010` zero-downtime DDL rules.
- `python3 scripts/openapi_contract_lint.py <spec.yaml|json> [--baseline <old>] [--strict]` — enforces `OAS001`–`OAS009` + breaking-change diff.

## 2. Task & Invariant Lock

Before writing service code, schemas, or migrations, **state 2 lines out loud**:
1. **Active Mode & Runtime Profile** (e.g., *Zero-Downtime Migration — PG 16* · *API Contract — OpenAPI 3.1 / FastAPI* · *Resilience — Sync RPC Fan-out*).
2. **Primary Reliability Invariant** (e.g., *Zero `ACCESS EXCLUSIVE` >2s* · *Atomic `Idempotency-Key` + RFC 9457* · *Pool ≤17 + 10% Retry Budget + 65s Keep-Alive*).

## 3. Universal Non-Negotiable Operating Laws

1. **Default to a Modular Monolith; prove Disintegrators before splitting services.** Never build distributed Sagas (and ban `AAC`/`AAO` outright) where a local ACID transaction suffices.
2. **Enforce machine-checked OpenAPI 3.1 contracts.** Ban legacy `nullable` (`true`/`false`); return RFC 9457 `application/problem+json`; paginate mutable collections with opaque keyset cursors (AIP-158); guard lost updates with `ETag`/`If-Match` (`412`/`428`); diff with `openapi_contract_lint.py --baseline`.
3. **Make every mutating boundary atomic and idempotent.** Require `Idempotency-Key` + SHA-256 payload hash (`409` in-flight, `422` mismatch, `≥24h` TTL); verify webhook HMAC over **raw bytes** (`≤300s` skew, `UNIQUE(event_id)`); use a **Transactional Outbox** (`FOR UPDATE SKIP LOCKED`) instead of dual-writes.
4. **Ship zero-downtime PostgreSQL DDL only.** Always set `lock_timeout = '2s'` + `statement_timeout = '30s'`, run `CONCURRENTLY` outside transactions, apply `NOT VALID` + `VALIDATE` on constraints/NOT NULL, use 2-release Expand-Contract for drops/rewrites, and pass `migration_lock_lint.py`.
5. **Bound every timeout, retry, concurrency limit, and DB pool.** Propagate deadlines (`timeout ≥ 2d+r`); retry at **1 layer only** (`≤3` attempts, `≤10%` budget, AWS Full Jitter); shed overload at the edge; size active DB conns to `(DB_cores*2)+spindles` behind PgBouncer; perform **zero network I/O inside `BEGIN..COMMIT`**.
6. **Align transport and shutdown lifecycles with infrastructure.** Set app `keepAliveTimeout > LB idle` (`65s` / `headersTimeout 66s` behind `60s` ALB); drain on `preStop` (`5–15s`) + `SIGTERM`; keep `livenessProbe` local-only (never query DB/Redis).
7. **Fail-closed AuthZ and multi-tenancy by construction.** Enforce OAuth 2.1 + mandatory PKCE + `state`, explicit JWT `alg` allowlist (`EdDSA`/`ES256`/`PS256`, `RS256` legacy-compat only; `5–15m` TTL + refresh rotation/reuse revoke, DPoP nonces) or opaque Redis sessions, and repository + PG RLS tenant scoping.
8. **Prove behavior against real engines.** Run integration tests on **Testcontainers** (never SQLite stand-ins for PostgreSQL), assert N+1 query ceilings, fuzz contracts with Schemathesis, and hand off to `qa-verify` for RDD Receipt closure.

## 4. Verification & Completion Gate (Anti-Rationalization)

- [ ] **Deterministic Mechanical Gate:** Executed `migration_lock_lint.py` on changed SQL migrations, and `openapi_contract_lint.py` on changed API specs (passing `--baseline` to `openapi_contract_lint.py` on contract updates) — zero unresolved `ERROR` findings (`exit 0`).
- [ ] **Real Behavioral Proof:** Vertical-slice integration tests pass against **Testcontainers** covering happy paths and failure invariants (`409`/`422` idempotency, `412` stale ETag, `>300s` webhook rejection, N+1 query ceiling).
- [ ] **Lifecycle & Handoff Closure:** Confirmed bounded pools/timeouts/keep-alive (`65s/66s` > `60s` LB), local-only `livenessProbe`, and ADR recorded for major boundary trade-offs; ready for `qa-verify` and `ship-ops`.
