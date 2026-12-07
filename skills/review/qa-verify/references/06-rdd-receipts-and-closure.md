# 06 — RDD Verification Receipts, Live Telemetry & Knowledge Closure

> **RDD Law:** Verifying beats generating — **one edited byte invalidates the receipt**. Never declare a task done, fixed, or ready until Layers 1–4 pass on the exact final workspace fingerprint.

---

## 1. Fingerprint & Test-Surface Freezing (`scripts/fingerprint.py`)

Before executing QA, freeze the exact workspace state — repo root (`git rev-parse --show-toplevel`), `HEAD`, tracked working-tree diff, **all untracked files expanded recursively** (`git status --porcelain -uall`, eliminating silent drift inside untracked subdirectories), AND an independent **`test_surface_hash`** across all test files and runner configs (`qa/fingerprint-drift-or-untracked-blindspot`).

```bash
# Step 1 — Freeze pre-QA candidate fingerprint + test_surface_hash
python3 scripts/fingerprint.py --cwd .

# Step 2 — Re-verify right before issuing the final RDD Receipt (exits 1 on 1-byte drift)
python3 scripts/fingerprint.py --cwd . --compare <pre-qa-fingerprint> --compare-tests <pre-qa-test-surface-hash>
```

**Invalidation Rule:** If ANY file (code, config, asset, or test) changes by even 1 byte after QA starts, the receipt is **VOID (`INVALIDATED`)**. Re-freeze the fingerprint and re-run every gate affected by the edit before issuing the receipt.

**Downstream Handoff:** Pass the verified post-QA fingerprint directly into `ship-ops` (`release_preflight.py`) so production deployment proves zero drift after QA sign-off.

---

## 2. The 4-Layer Fail-Closed Verification Pyramid

Execute layers strictly in order. **Stop and fix immediately** if an earlier layer fails — never run behavioral QA on top of broken mechanical, hygiene, or test-integrity checks.

### Layer 1 — Mechanical, Diff-Hygiene & Test-Integrity Gates (Mandatory)
1. **Build, Typecheck & Lint:** Clean compile/typecheck/lint across changed modules with zero new errors.
2. **Diff Hygiene Scan (`scripts/scan_diff_hygiene.py`):**
   ```bash
   python3 scripts/scan_diff_hygiene.py --cwd . --base origin/main
   ```
   Scans tracked `base...HEAD` diffs, working-tree edits, and untracked file contents with exact `file:line` reporting and **mandatory secret redaction (`***REDACTED***` — never echoes raw secrets)**. Blocks credentials/keys, `.env` values, hardcoded local home paths, leftover `spikes/`, and debug/bypass leftovers (`[DEBUG-*]`, `breakpoint()`, `pdb.set_trace()`, `debugger;`) (`qa/secret-leak-or-missing-closure`).
3. **Test Integrity Audit (`scripts/test_integrity_audit.py`):**
   ```bash
   python3 scripts/test_integrity_audit.py . --cwd . --base origin/main --junit reports/junit.xml --fail-on high
   ```
   Enforces `QA001`–`QA008` (zero early-exit greenwashing, zero `conftest.py`/`__eq__` tampering, zero `.only`/unticketed skips, zero assertion-free or sleep-riddled tests, zero silent test deletions).
4. **Automated Test Suites:** Run affected `Small` and `Medium` suites cleanly (plus **Red-Green-Verify** failure-then-pass proof on every bugfix; see `references/05-test-integrity-and-anti-cheating.md`).

### Layer 2 — Real Behavioral & E2E QA (Matched to Domain)

Never treat CLI `exit 0` or HTTP `200 OK` alone as proof (`qa/exit-zero-http-200-illusion`). Inspect real returned payloads, rendered DOM/ARIA state, and persisted side effects across **happy paths AND edge/error paths**:

| Domain | Required Live Behavioral Verification | Cross-Link |
| :--- | :--- | :--- |
| **Frontend / Web UI** | Run `node scripts/browser_cdp_verify.mjs <url> ... --json` (happy + loading/empty/error/offline + desktop `1280×800` & mobile `390×844`), verify hydration interactivity, zero console/`pageerror`/unexpected `>=400`, ARIA snapshots, CLS/LCP/heap budgets (`references/04-browser-playwright-and-cdp-qa.md`). | `uiux` (APCA contrast, touch targets, `audit_cdp.mjs`) |
| **Backend / API / Worker** | Exercise real local or Tier A/B endpoints (`environment`): valid payload, invalid input (`4xx`), authz denial (`401`/`403`), idempotency/retry replay, and real persisted DB/queue state. | `backend` (Testcontainers, `oasdiff`, Schemathesis, N+1 SQL) |
| **CLI / Scripts** | Execute real CLI on valid fixtures, bad flags, missing files, and `--dry-run`/`--check`; verify stdout/stderr structure and exact exit codes. | — |
| **Data / Pipelines** | Verify grain uniqueness, idempotent rerun parity, and staging gates on real partitions. | `data` (4-tier warehouse reconciliation) |
| **AI / Prompts / Agents** | Verify structured output schema, fallback/timeout behavior, and adversarial/injection edge cases. | `ai-engineering` (evals, Rogan-Gladen, `pass^k`) |
| **Security & Releases** | Pair QA receipt with static crypto/ASVS checks and post-QA deploy preflight. | `security`, `ship-ops` |

### Layer 3 — Live Observability & Security Signal Audit
While Layer 2 executes, inspect the **actual emitted runtime telemetry** (structured logs, error responses, traces, metrics):
- Confirm key domain and lifecycle log events fire with valid `correlation_id` / trace context.
- Confirm health, latency, error, and domain counters increment as expected.
- Confirm **zero** tokens, API keys, passwords, `Authorization` headers, session cookies, or raw PII appear in logs, stack traces, or client-visible error payloads (`qa/secret-leak-or-missing-closure`).

### Layer 4 — Mandatory Post-QA Knowledge Closure (Last Step Before "Done")
For every non-trivial feature, refactor, architectural decision, or resolved incident, persist **what was decided, designed, and shipped** using `assets/adr-and-closure-template.md` into the workspace's configured **Knowledge Sink(s)** (`qa/secret-leak-or-missing-closure`):
1. **Visual Architecture Board (via MCP) and/or Repo ADRs (`docs/adr/ADR-NNN-*.md`, `ARCHITECTURE.md`):** Document architecture/contract updates, trade-offs locked, and operational runbook notes.
2. **Cross-Session Memory (e.g., Engram):** Persist architectural decisions, verified QA commands, discovered hazards, and root-cause lessons so future sessions start informed.
3. **Optional Visual Walkthrough (`visual-brief`):** Pair complex multi-service releases or architectural refactors with a concise interactive visual change walkthrough.
4. *(Strict Exception):* Only trivial single-file inline edits with zero architectural or behavioral contract impact may explicitly record `N/A (trivial inline)` in the receipt.

---

## 3. Scope Honesty & Final Receipt Issuance (`assets/receipt-template.md`)

Populate `assets/receipt-template.md` with exact observed outputs and enforce **brutal Scope Honesty** across three explicit buckets:
1. **Verified:** Exact commands executed on the frozen fingerprint + observed exit codes, test counts, and verified state/payload assertions.
2. **Sampled:** Partial subsets exercised (e.g., Chromium-only, specific viewport, sampled fixture partition) — never extrapolate a sample into full-matrix parity.
3. **Not Verified / Environment Limits:** Anything that could not be executed and why (e.g., external payment sandbox unavailable, Safari WebKit not installed, prod load scale).

### Receipt Verdict Semantics
- **`VERIFIED`:** Layers 1–4 pass cleanly on unchanged fingerprint + `test_surface_hash`, zero unresolved blockers, zero material verification gaps.
- **`PARTIAL`:** Executed gates pass cleanly on unchanged fingerprint, with non-blocking environment limits transparently documented under **Not Verified**.
- **`BLOCKED`:** Any Layer 1/2/3 failure, unresolved `QA001`–`QA008` blocker, secret/PII leak, or 1-byte fingerprint / `test_surface_hash` drift (`INVALIDATED`).
