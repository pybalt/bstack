# Production Release Readiness Checklist (`GO / CAUTION / NO-GO`)

Complete before promoting any binary, schema migration, config push, or feature-flag rollout to Ring 0.

## 1. Release Identity & Verdict Header

| Field | Value |
| :--- | :--- |
| **Service / Artifact** | `<service>@<immutable-digest-or-tag>` |
| **Candidate Commit (`HEAD`)** | `<git-sha>` |
| **`qa-verify` RDD Receipt Fingerprint** | `<head>:<12-char-sha>` (Exact match: `YES / NO`) |
| **`scripts/release_preflight.py` Verdict** | `GO / CAUTION / NO-GO` |
| **Rolling 4-Week Error Budget Remaining** | `<X%>` (Active Feature Freeze: `YES / NO`) |
| **Active SEV1 / SEV2 Incidents** | `NONE / <incident-id>` |
| **Release Owner / Approver** | `<owner>` / `<approver>` |
| **Final Gate Verdict** | **`GO`** *(0 blockers, 0 unacked warnings)* · **`CAUTION`** *(0 blockers, warnings explicitly acked)* · **`NO-GO`** *(>=1 blocker)* |

---

## 2. Preflight Mechanical Gates (All Required)

- [ ] **Fresh `qa-verify` Fingerprint Parity (`ops/qa-fingerprint-drift`):** `scripts/release_preflight.py --qa-fingerprint <fp>` returned `PASS` (zero post-QA drift, clean working tree).
- [ ] **DORA Small-Batch Guard:** Diff size is `<= 400 LOC` (`PASS`) or `401–1000 LOC` (`CAUTION` with explicit slice rationale below); `> 1000 LOC` is blocked (`NO-GO`).
  - *Batch delta:* `<files> files, +<ins> / -<del> LOC`
- [ ] **N-1 / N+1 Schema & Contract Compatibility:**
  - Migration Phase: `None | Expand | Dual-Write | Backfill | Cutover | Contract`
  - `scripts/release_preflight.py --sql-dir <path>` passed with zero unguarded `DROP`/`RENAME`/`TRUNCATE`/`TYPE` changes or blocking `CREATE`/`DROP INDEX`.
  - If `Contract`: verified zero N-1/N+1 pods and zero `pg_stat` references to retired column/table (annotate each drop statement with `-- bstack:expand-contract-verified`; alias `-- ship-ops:contract-verified`).
  - If `Backfill`: throttled idempotent batches (`5,000–10,000` rows) with replication-lag abort threshold configured.
- [ ] **Config, Policy & Feature-Flag Hygiene:**
  - `scripts/release_preflight.py --flags-file <registry>` passed (zero expired flags on any type with `expires_at`, zero tombstoned name collisions, all `owner` and safe `fallback` fields set).
  - `scripts/release_preflight.py --config-file <cfg> --max-config-bytes <max> --prev-config-bytes <prev>` passed (schema valid, within size ceiling, shrinkage `<= 20%`, LKG fallback enabled).
- [ ] **Rollback & Kill-Switch Readiness:**
  - Immutable rollback ref: `<tag-or-sha>` (`--rollback-ref` verified distinct from `HEAD`).
  - Exact rollback / kill-switch command: `<exact-command-or-flag-name>`
  - Last rollback / kill-switch drill date: `<YYYY-MM-DD>` (within `90 days`).
  - Break-glass path independent of failing data plane (`YES / NO`).

---

## 3. Progressive Rollout Ring Plan & Auto-Halt Thresholds

| Ring | Traffic Scope | Minimum Soak | Auto-Halt / Instant Revert Criteria |
| :--- | :---: | :---: | :--- |
| **R0 Canary** | `0.1%–1%` | `15m` *(or `24h` for high-risk `10x/24h` ramp)* | 5xx / CUJ error delta `> 0.5%` vs. baseline |
| **R1 Early** | `10%` | `30m` *(or `24h`)* | P99 latency `> 1.5x` baseline or Mann-Whitney U `< 98%` pass |
| **R2 Half** | `50%` | `60m` *(or `24h`)* | MWMBR burn rate `>= 14.4x` (`1h` AND `5m`) |
| **R3 Fleet** | `100%` | `60m` post-ship watch | Saturation heatmap anomaly or replica lag spike |

---

## 4. Post-Deploy Verification (Beyond HTTP `200` `/health`)

- [ ] **Live RED Metrics Verified:** Request rate, error rate, and P99 latency match baseline across R0–R3.
- [ ] **Real CUJ Side-Effect Confirmed:** Verified trace ID `<trace-id>` timestamped post-promotion (`<YYYY-MM-DD HH:MM UTC>`).
- [ ] **Scope Honesty:**
  - **Verified:** `<exact routes, cohorts, metrics confirmed>`
  - **Unverified / Deferred:** `<explicit gaps or async jobs still soaking>`
- [ ] **CAUTION Waivers (if any):** `<explicit warning IDs, mitigation owner, and expiry date>`
