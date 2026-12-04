# Release & Deploy Safety

## 1. DORA 5-Metric Model & The AI Instability Guard

Measure delivery health across both throughput and instability — never ship speed at the expense of rework:
- **Throughput:** (1) Deployment Frequency, (2) Change Lead Time, (3) Failed Deployment Recovery Time.
- **Instability:** (4) Change Fail Rate, (5) **Deployment Rework Rate** (fraction of deployments that are unplanned fixes/rollbacks in response to production incidents).

**Empirical AI Stability Law:**
- Every **`+25%` increase in AI adoption** correlates with a **`-7.2%` drop in delivery stability** (throughput initially dropped `-1.5%` and later flipped positive as tooling matured, while stability remained negatively correlated).
- AI-coauthored commits average **`3.4x` longer** with **`5.5x` more net impact**, overwhelming human review and weak CI/CD.
- **Mandatory Batch Guard (`scripts/release_preflight.py`):**
  - `<= 400 LOC` changed (excluding lockfiles/snapshots): **`PASS`**
  - `> 400 LOC` and `<= 1000 LOC`: **`WARN` (`CAUTION`)** — split or document explicit risk justification + tighter canary soak.
  - `> 1000 LOC`: **`BLOCK` (`NO-GO`)** — slice into independently flaggable, small shippable diffs before shipping (`ops/big-bang-ai-batch`).
- **Persistence Caution Gradient:** The closer a change sits to persisting state (databases, filesystems, financial ledgers, safety/medical devices), the smaller the batch, the stricter the staged rollout, and the richer the pre-ship telemetry.

---

## 2. Pre-Release `GO / CAUTION / NO-GO` Gate & Fingerprint Parity

Never promote an unverified candidate. Before ring 0, run `scripts/release_preflight.py` and verify every gate:

| Gate | `GO` (Promote) | `CAUTION` (Explicit Human Ack) | `NO-GO` (Hard Block) |
| :--- | :--- | :--- | :--- |
| **`qa-verify` Receipt Fingerprint** | Exact match (`<head>:<12-sha>`) + clean tree | N/A — never waive drift | 1-byte drift or missing receipt (`ops/qa-fingerprint-drift`) |
| **Error Budget & Active Incidents** | Rolling 4w EB `> 0%`, zero SEV1/SEV2 | EB `< 10%` remaining (tighten soak) | EB `>= 100%` spent (freeze) or active SEV1/SEV2 |
| **Batch Size (DORA Guard)** | `<= 400 LOC` | `401–1000 LOC` with slice rationale | `> 1000 LOC` (`ops/big-bang-ai-batch`) |
| **N-1 / N+1 Schema Safety** | Additive Expand or verified Contract | `ADD CONSTRAINT` without `NOT VALID` | Unguarded `DROP`/`RENAME`/`TRUNCATE`/`TYPE` change |
| **Config & Flag Hygiene** | Valid schema/bounds, zero expired/reused flags | Flag expiring `< 3d` or missing cleanup ID | Expired flag, tombstoned name reuse, config bloat/shrink `> 20%` |
| **Rollback & Artifact Pinning** | Immutable digest pinned + `--rollback-ref` valid & tested | Rollback tested > 90d ago | Missing/untested rollback or unpinned `:latest` tag |

*Cross-links:* Pre-merge RDD receipts & diff hygiene belong to `qa-verify`; supply-chain digest pinning & CI workflow hardening belong to `security`; IaC & host bootstrap belong to `environment`.

---

## 3. Multi-Release Zero-Downtime Ordering (N-1 / N+1 Pod Coexistence)

During rolling updates and rollbacks, **N-1 (old) and N+1 (new) pods execute simultaneously against the same database, queue, and cache**. Any single-release breaking change locks you out of rollback (`ops/rollback-schema-lockin`). Enforce the strict 5-phase **Expand → Dual-Write → Backfill → Cutover → Contract** sequence across separate deploys:

1. **Expand (DB Release 1 — Additive Only):** Add nullable column (or fast metadata-only default), new table, or non-blocking index. N-1 pods continue running unmodified.
2. **Dual-Write (App Release 2):** Deploy rolling pods that write to **both** old and new fields while still reading from the old field (with null-safe fallback). Safe to roll back to Release 1 at any point.
3. **Backfill (Async Worker):** Copy historical rows in **throttled, idempotent batches of `5,000–10,000` rows/batch** with explicit sleep, replication-lag abort threshold, and lock timeout (`ops/unthrottled-backfill-lock`). Prove parity via row counts and checksum/shadow reads before advancing.
4. **Cutover (App Release 3):** Switch reads to the new field behind a short-lived Release feature flag. Soak `24–72h`; once rollback risk clears, deploy Release 4 to stop writing to the old field.
5. **Contract (DB Release 5 — Days/Weeks Later):** Confirm **zero** N-1/N+1 pods running old code and **zero** queries touching the old column/table in query stats (`pg_stat_statements` / query logs). Annotate each drop statement with `-- bstack:expand-contract-verified` (alias `-- ship-ops:contract-verified` also accepted per-statement) after proof, then execute `DROP`.

*Cross-link:* Engine-specific PostgreSQL DDL lock modes (`ACCESS EXCLUSIVE`, `CREATE INDEX CONCURRENTLY`, `NOT VALID` constraints, `SET lock_timeout`) and SQL linting belong to `backend`.

---

## 4. Progressive Delivery Rings & Automated Canary Scoring

Never ship binaries or configs to `100%` of the fleet simultaneously. Scale blast radius deliberately:

| Rollout Profile | Ring Progression | Soak Window | Use Case |
| :--- | :--- | :--- | :--- |
| **High-Risk / Conservative** | `0.1%` -> `1%` -> `10%` -> `100%` (`10x` every `24h`) | `24h` per order of magnitude | Core data plane, kernel/agent updates, payment paths, schema cutovers |
| **Standard Continuous Delivery** | `R0 Canary 1%` -> `R1 Early 10%` -> `R2 Half 50%` -> `R3 Fleet 100%` | `15m` -> `30m` -> `60m` -> observe | Stateless microservices, routine feature releases |

**Automated Canary Evaluation & Halt Criteria:**
- Score canary vs. baseline pods using a **non-parametric Mann-Whitney U test at `98%` confidence** (aggregated 0–100 canary score) to eliminate human confirmation bias during bake windows.
- **Auto-Halt & Revert immediately** if ANY of these breach during soak:
  - 5xx / CUJ error-rate delta `> 0.5%` vs. baseline
  - P99 latency `> 1.5x` baseline
  - Live MWMBR burn rate `>= 14.4x` (1h/5m gate)
- Size canary ramp pace using the SRE fault-order law (`CU = RK`, where `C` = cumulative error reports, `U` = fault order / scaling exponent vs. traffic, `R` = report rate, and `K` = e-folding traffic growth interval) before expanding rings.
- **Post-Deploy Verification Rule (Defeat `ops/post-deploy-200-illusion`):** Never declare a deploy healthy from CI exit `0` or `/health` HTTP `200` alone. Confirm live RED metrics, clean error logs, and at least one real post-deploy CUJ side-effect timestamped after promotion.

---

## 5. Configs, Policies & Feature Files Are Executable Code

Major global outages (CrowdStrike Channel File 291: `20` IPC fields supplied vs. `21` expected caused Ring-0 OOB BSOD across ~8.5M hosts; Cloudflare Bot Mgmt feature file: duplicate rows doubled ML file past hard proxy ceiling; Google Cloud Service Control: blank Spanner policy rows crashed unflagged null-deref path globally) prove that **dynamic data/config pushes kill faster than binary deploys**.

Mandatory guardrails for EVERY config, routing rule, policy table, and ML feature file:
1. **Schema & Bounds Parity:** Validate syntax, non-null invariants, producer/consumer field counts, and hard max-size/cardinality limits in CI and before ingest (`scripts/release_preflight.py --config-file --max-config-bytes`).
2. **N%-Shrinkage Fail-Safe:** Alert and reject any generated config that is **`> 20%` smaller** (tunable `N%`) than the previous version — shrinkage signals silent upstream truncation or failed query generation (`--prev-config-bytes`).
3. **Last-Known-Good (LKG) Fallback:** Fail in a way that preserves function — when incoming config fails validation or bounds checks, continue running on the cached LKG artifact and page/ticket for human approval.
4. **Test Configs Like Code:** Couple live production config diffs into automated tests (`ctests`) and pre-push network/policy emulation before Ring 0.
5. **Mandatory Staged Rings:** Push every "rapid response" config, rule, and feature file through progressive rings (`Fail Small`) with soak gates — zero global instant-broadcast exceptions.

---

## 6. Capacity Envelope, Break-Glass Recovery & Tested Rollbacks

- **`N + 2` Redundancy:** Provision peak capacity so `N` instances absorb full peak load when the **largest 2 instances/zones** are simultaneously unavailable (1 planned maintenance + 1 unplanned failure).
- **Load-Tested Capacity, Not Stale Forecasts:** Re-measure resource-to-capacity ratios via live load tests after major code/dependency changes; validate demand forecasts against actual traffic divergence. Design backend tasks to survive **`2x` to `10x` traffic bursts** via graceful degradation rather than cliff crashes.
- **Decoupled Out-of-Band Break-Glass Recovery:** Never let rollback, DNS, IAM, or kill-switch control planes depend on the exact data plane they repair (AWS `us-east-1` DynamoDB DNS Oct 2025: DNS enactor race deleted active DynamoDB record, deadlocking EC2/IAM consoles needed to recover). Enforce **monotonic version fencing** on automated control planes and maintain a static, out-of-band break-glass path.
- **Pre-Tested Rollbacks:** The first time a rollback or LKG config restore executes must NEVER be during a SEV1 (`ops/untested-rollback-path`). Drill rollback scripts and kill-switch flips in staging before large-scale tests and quarterly game days; pin immutable artifact digests.
