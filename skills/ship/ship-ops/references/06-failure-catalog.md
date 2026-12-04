# Production Operations Failure Catalog (`ops/*`)

Empirical failure modes distilled from production outages and reliability engineering practice. Use the trap IDs in preflight reports, incident reviews, and postmortem action audits.

---

## Release, Config & Schema Traps

### 1. `ops/config-unringed-push`
- **Symptom:** A policy, rule, routing table, or ML content file deploys simultaneously to `100%` of the fleet, causing an instant global outage (CrowdStrike Channel File 291; Google Cloud Service Control).
- **Root Cause:** Treating dynamic configs/data pushes as "non-code" rapid-response updates exempt from progressive delivery.
- **Deterministic Fix:** Route ALL config/content/policy artifacts through mandatory progressive rings (`0.1% -> 1% -> 10% -> 50% -> 100%`) with bake windows and automated error-delta halt gates.
- **Verification Gate:** Release pipeline blocks any config promotion lacking ring-stage metadata and soak timer.

### 2. `ops/poison-pill-unbounded-config`
- **Symptom:** Generated config doubles in size past hard proxy limits (Cloudflare Bot Mgmt), shrinks sharply due to upstream query truncation, or contains null/missing fields causing parser OOB crash (CrowdStrike `20` vs `21` fields).
- **Root Cause:** Missing schema parity, cardinality ceilings, shrinkage sanity checks, or Last-Known-Good (LKG) fallback on config ingest.
- **Deterministic Fix:** Enforce strict schema/non-null validation, max-byte ceiling, `>20%` shrinkage fail-safe, and LKG retention preserving prior working state until human approval.
- **Verification Gate:** `scripts/release_preflight.py --config-file <path> --max-config-bytes <limit> --prev-config-bytes <prev>` exits `0`.

### 3. `ops/rollback-schema-lockin`
- **Symptom:** Rolling back application binaries during an incident crashes immediately with missing column/table or type-mismatch errors.
- **Root Cause:** Single-release destructive DDL (`DROP COLUMN`, `DROP TABLE`, `RENAME COLUMN`, `ALTER COLUMN TYPE`, `TRUNCATE`, or un-defaulted `NOT NULL`) shipped while N-1 pods still run or rollback remains needed.
- **Deterministic Fix:** Enforce 5-phase **Expand -> Dual-Write -> Backfill -> Cutover -> Contract** across separate releases; defer `DROP` until zero N-1/N+1 pods and zero query-stat hits confirm safety.
- **Verification Gate:** `scripts/release_preflight.py --sql-dir <migrations>` exits `0` (zero unguarded destructive DDL without per-statement `-- bstack:expand-contract-verified`; alias `-- ship-ops:contract-verified` accepted).

### 4. `ops/unthrottled-backfill-lock`
- **Symptom:** A data migration or index build spikes replication lag, exhausts DB connection pools, and causes cascading request timeouts.
- **Root Cause:** Single unbatched `UPDATE` over millions of rows or blocking `CREATE`/`DROP INDEX` without `CONCURRENTLY` / lock timeouts.
- **Deterministic Fix:** Run idempotent async backfills in `5,000–10,000` row batches with sleep intervals and replication-lag abort guards; cross-link PG lock timeouts & online DDL patterns to `backend`.
- **Verification Gate:** `scripts/release_preflight.py --sql-dir <migrations>` passes with zero blocking `CREATE`/`DROP INDEX` statements; backfill worker spec includes batch size & lag abort threshold.

### 5. `ops/untested-rollback-path`
- **Symptom:** The first time a rollback script or LKG config restore executes is during a SEV1 outage — and it fails (missing image tag, expired CI token, broken Helm/manifest revision).
- **Root Cause:** Rollbacks treated as theoretical documentation rather than executable, verified artifacts.
- **Deterministic Fix:** Pin immutable artifact digests, require an explicit valid `--rollback-ref` distinct from `HEAD`, and drill rollbacks + kill switches in staging and quarterly game days.
- **Verification Gate:** `scripts/release_preflight.py --rollback-ref <ref>` exits `0` and staging rollback drill timestamp is within 90 days.

### 6. `ops/big-bang-ai-batch`
- **Symptom:** A massive AI-generated PR (`> 1,000 LOC` across multiple subsystems) ships in one deploy, driving higher Change Fail Rate and Deployment Rework Rate (`+25%` AI adoption -> `-7.2%` stability; AI commits `3.4x` longer / `5.5x` net impact).
- **Root Cause:** Reviewing and releasing huge code diffs exceeds human comprehension and prevents surgical isolation/rollback.
- **Deterministic Fix:** Slice changes into small, independently flaggable diffs (`<= 400 LOC` target) gated behind short-lived release flags.
- **Verification Gate:** `scripts/release_preflight.py --loc-warn 400 --loc-block 1000` passes without `NO-GO` breach.

### 7. `ops/post-deploy-200-illusion`
- **Symptom:** Deployment pipeline declares success on CI exit `0` or `/health` HTTP `200`, while real users see JSON error payloads, silent empty feeds, or dead background workers.
- **Root Cause:** Relying on shallow liveness checks instead of post-deploy Critical User Journey (CUJ) telemetry.
- **Deterministic Fix:** Verify live RED metrics, clean error logs, and at least one real post-deploy CUJ side-effect timestamped after promotion during the Ring 0 soak window.
- **Verification Gate:** Post-deploy soak checklist records live CUJ trace ID + baseline-matched RED metrics before advancing rings.

### 8. `ops/qa-fingerprint-drift`
- **Symptom:** Uncommitted edits, untracked files, or post-QA commits enter the release candidate after `qa-verify` ran, shipping unverified code under a stale QA receipt.
- **Root Cause:** Promoting a candidate without verifying a clean working tree and exact `<head>:<12-sha>` fingerprint parity against the `qa-verify` receipt.
- **Deterministic Fix:** Enforce clean git state (or explicit `--allow-dirty` waiver for dry runs) and re-run `qa-verify` whenever the workspace fingerprint changes by even 1 byte.
- **Verification Gate:** `scripts/release_preflight.py --qa-fingerprint <fp>` exits `0` with `fingerprint_match: true`.

---

## Feature Flag & Control-Plane Traps

### 9. `ops/zombie-flag-reuse`
- **Symptom:** Enabling a newly created feature flag unexpectedly triggers dormant legacy code on un-updated nodes (Knight Capital SMARS: `$440M` in `45 minutes`).
- **Root Cause:** Reusing a previously retired flag identifier while legacy code branches or mixed fleet versions still exist.
- **Deterministic Fix:** Maintain an append-only `tombstoned` list in the flag registry banning name reuse forever; delete dead branches on retirement and verify 100% fleet version parity before toggling.
- **Verification Gate:** `scripts/release_preflight.py --flags-file <registry>` exits `0` with zero tombstone collisions.

### 10. `ops/combinatorial-flag-explosion`
- **Symptom:** Dozens of expired release and experiment flags accumulate in production code; staging passes under one flag tuple while production explodes under an untested combination (`2^n` state space).
- **Root Cause:** Creating flags without mandatory `owner`, `fallback`, `expires_at` (`14–30d` release, `30–60d` experiment), `cleanup_ticket`, or automated CI expiry enforcement.
- **Deterministic Fix:** Require typed metadata on every flag, purge expired flags and dead branches immediately, and keep long-lived entitlements in a separate `permission` authz store.
- **Verification Gate:** `scripts/release_preflight.py --flags-file <registry>` exits `0` with zero expired, ownerless, or fallback-less flags.

### 11. `ops/control-plane-self-dep`
- **Symptom:** Operators cannot flip kill switches, roll back deploys, or access consoles during an outage because the control plane depends on the exact failing data plane (AWS `us-east-1` DynamoDB DNS outage).
- **Root Cause:** Circular runtime dependency between recovery tooling/IAM/flag stores and core production data stores, plus non-monotonic automated control loops.
- **Deterministic Fix:** Enforce monotonic version fencing on automated control planes, cache LKG flags locally with fail-closed defaults, and maintain a static out-of-band break-glass recovery path.
- **Verification Gate:** Game-day drill proves kill switch and LKG rollback succeed with primary DB/auth/flag control plane simulated unavailable.

---

## Alerting & SLI Traps

### 12. `ops/symptom-cpu-alert-fatigue`
- **Symptom:** On-call engineers get paged at 3 AM for host CPU `> 80%`, memory pressure, or disk warnings while users experience zero errors; real SEV1 pages get missed due to desensitization.
- **Root Cause:** Paging on low-level infrastructure symptoms instead of user-facing SLO error-budget burn.
- **Deterministic Fix:** Restrict paging strictly to user-facing CUJ MWMBR burn rates (`14.4x` / `6.0x`); demote host CPU/memory/saturation heatmaps to diagnostic USE dashboards and capacity tickets.
- **Verification Gate:** Weekly page audit confirms 100% of paging alerts map to an SLO burn rule with a linked executable runbook and shift load `<= 2` incidents per 12h shift.

### 13. `ops/single-window-alert-flapping`
- **Symptom:** A `1h` burn-rate alert remains stuck firing for `55 minutes` after the incident is completely mitigated, confusing responders and masking secondary regressions.
- **Root Cause:** Evaluating only the long window `L` without pairing the short confirmation window `S = L / 12`.
- **Deterministic Fix:** Require logical `AND` between `L` and `S = L / 12` (`1h`+`5m`, `6h`+`30m`, `1d`+`2h`, `3d`+`6h`) so alerts clear within `<= S` after recovery.
- **Verification Gate:** `scripts/slo_burn_calc.py budget --prom-rules` generates paired `L and S` expressions; `slo_burn_calc.py eval` with recovered `5m` window exits `0`.

### 14. `ops/low-qps-sli-noise`
- **Symptom:** Low-traffic endpoints (`< 10 RPS`) fire false SEV1 pages whenever 1–2 transient requests fail in a 5-minute window.
- **Root Cause:** Request-ratio burn rates become statistically hypersensitive at small request denominators.
- **Deterministic Fix:** Switch endpoints below `10 RPS` to time-windowed **good-minutes SLIs** or steady **synthetic canary probes** (or widen `S >= 15m`).
- **Verification Gate:** `scripts/slo_burn_calc.py eval --qps <val>` flags `low_qps_warning: true` below `10 RPS` and SLI spec documents good-minutes or synthetic coverage.

---

## Incident Response, Metastability & Postmortem Traps

### 15. `ops/metastable-retry-storm`
- **Symptom:** After rolling back a bad deploy or removing a tiny trigger (`2%` CPU drop or `+1s` stall), CPU/DB stays pegged at `100%` with near-zero goodput for hours or days.
- **Root Cause:** Low normal headroom (`C_norm - L_norm`) allowed a trigger to ignite a self-sustaining retry/cache-miss amplification loop (`> 50%` of metastable outages sustained by retries; up to `100x` amplification).
- **Deterministic Fix:** Shed non-critical load directly at the edge until `L_sys(t) < C_stable`, enforce retry budgets (`<= 10%`), propagate deadlines, drain queues, then ramp back with jitter; cross-link code-level retry/circuit-breaker fixes to `backend`.
- **Verification Gate:** Edge load-shedding switch tested in game day; client retry budget capped `<= 10%` with jittered backoff.

### 16. `ops/ic-touches-keyboard`
- **Symptom:** During SEV1/SEV2, the Incident Commander simultaneously runs terminal commands and tails logs — timeline stops, status updates go silent, and two SMEs apply conflicting fixes.
- **Root Cause:** Failing to separate command/coordination from hands-on technical execution.
- **Deterministic Fix:** Enforce strict ICS role split: IC coordinates and decides ONLY; Scribe logs UTC timeline; Comms Lead updates stakeholders every `30m`; SMEs execute delegated mitigations.
- **Verification Gate:** War-room header explicitly names distinct IC, Scribe, Comms Lead, and SME owners before mutations begin.

### 17. `ops/self-induced-probe-alarm`
- **Symptom:** On-call escalates a war room for an error spike or traffic surge that was actually triggered by an internal deploy, load test, synthetic probe, or diagnostic agent command.
- **Root Cause:** Skipping self-attribution verification before chasing external faults, or running invasive diagnostics that create observer-effect alarms.
- **Deterministic Fix:** Always execute **Step 0 ("Was it our deploy, test, or probe?")** against deploy logs, synthetic schedules, and agent audit trails first; use read-only snapshots during triage.
- **Verification Gate:** Initial incident status update includes explicit Step 0 verification line (`Evidence Verified` vs `Unverified`).

### 18. `ops/telemetry-prompt-injection`
- **Symptom:** An automated ops agent reading raw production logs, headers, or stack traces follows attacker-crafted instructions embedded in user input (`AIOpsDoom`) to run destructive commands or silence alerts.
- **Root Cause:** Treating untrusted user-influenced production telemetry as trusted control instructions with write permissions.
- **Deterministic Fix:** Treat all logs/traces/errors as untrusted data (sanitize/quote freeform fields), default ops agents to read-only, and require deterministic gate output plus explicit human approval for any production write.
- **Verification Gate:** Ops automation credentials lack unapproved prod-write scopes; runbook mutations require human confirmation.

### 19. `ops/hollow-be-careful-postmortem`
- **Symptom:** Outage postmortem lists *"remind engineers to double-check configs"* or *"add manual approval gate"* without code changes, owners, or tracker links — and the exact same outage recurs two quarters later.
- **Root Cause:** Substituting human-vigilance theater and bureaucracy for systemic engineering guardrails.
- **Deterministic Fix:** Reject vigilance-only items; require every P0/P1 action item to ship a verifiable code, schema lint, alert rule, or ring-rollout guardrail with `[Owner | Priority | Tracker ID | Due Date | Binary Verification Test]`.
- **Verification Gate:** Postmortem peer review rejects any P0/P1 item missing a tracker ID and executable binary verification test (`assets/postmortem-template.md`).
