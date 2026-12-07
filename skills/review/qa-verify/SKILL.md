---
name: qa-verify
description: "Use when architecting test suites or proving a completed change actually works before committing, merging, or delivering: enforcing Google Resource-Envelope Test Sizes (Small/Medium/Large), Trophy vs Pyramid, Sociable tests, and Fakes over Mocks; applying Property-Based, Swarm, diff-scoped Mutation (Meta ACH), Deterministic Simulation (DST/Vortex), or Quint/FizzBee trace validation; deflaking async, concurrency, and order-dependent tests; executing live Playwright + Chrome DevTools Protocol (CDP) browser QA (hydration, console/network errors, ARIA snapshots, page.clock, throttling, heap leaks); blocking coding-agent test tampering (sys.exit(0), conftest hooks, AlwaysEqual, Red-Green-Verify); and issuing fingerprint-bound RDD Verification Receipts with live observability/security audits and post-QA knowledge closure. Skip for static diff red-teaming (adversarial-review), APCA/layout audits (uiux), or post-QA release preflight (ship-ops)."
version: 2.0.0
author: Leonel Baltazar Bravo
license: MIT
platforms: [linux, macos, windows]
metadata:
  hermes:
    tags: [qa, verification, rdd, receipt, testing, playwright, cdp, mutation-testing, dst, flaky-tests, test-integrity, observability, quality-gate]
    related_skills: [adversarial-review, odd-build, ship-ops, uiux, backend, security, ai-engineering, systematic-debugging, visual-brief, environment]
---

# QA Verify (Verification Architecture, Live Browser/CDP QA & RDD Receipts)

Close the verification gap with **executed, tamper-resistant proof**. One edited byte invalidates the RDD Receipt.

## When to Use — and When NOT to Use

- **Use when:** architecting Small/Medium/Large suites or test doubles; adding PBT, Swarm, Mutation, DST/Vortex, or formal trace checks; deflaking CI; running live Playwright/CDP browser, CLI, or API behavioral QA; auditing test integrity; or issuing a final RDD Verification Receipt before committing, merging, or shipping.
- **Cross-link only (do NOT duplicate):** pre-QA diff red-team (`adversarial-review`); APCA contrast, touch targets & `audit_cdp.mjs` (`uiux`); Testcontainers, `oasdiff`, Schemathesis & N+1 SQL (`backend`); LLM evals, Rogan-Gladen & `pass^k` (`ai-engineering`); 4-tier warehouse reconciliation (`data`); post-QA deploy preflight & MWMBR (`ship-ops`); static security/PQC scans (`security`); 4-phase RCA & `git bisect` (`systematic-debugging`).

## 1. Mode Router (Strict Progressive Disclosure)

Load **ONLY the 1–2 `references/*.md` files** matching the active task — never read the full directory upfront.

| Active Verification Task | Load ONLY these file(s) | Scripts / Assets |
| :--- | :--- | :--- |
| **Test Sizes (Small/Medium/Large), Trophy vs Pyramid, Sociable vs Solitary, Doubles, PTS** | `references/01-verification-architecture-and-doubles.md` | — |
| **PBT, Swarm Testing, Mutation/ACH, DST + Vortex, Quint/FizzBee Trace Validation, Fuzzing** | `references/02-property-mutation-dst-and-oracles.md` | — |
| **Flaky test physics, async/concurrency/order determinism, stress-repeat & quarantine SLA** | `references/03-flaky-tests-and-determinism.md` | `scripts/test_integrity_audit.py` |
| **Live Playwright + CDP browser QA (hydration, ARIA snapshots, `page.clock`, throttling, heap)** | `references/04-browser-playwright-and-cdp-qa.md` | `scripts/browser_cdp_verify.mjs` |
| **Coding-agent anti-cheating (`QA001`–`QA008`), test-surface locking, Red-Green-Verify** | `references/05-test-integrity-and-anti-cheating.md` | `scripts/test_integrity_audit.py`, `scripts/fingerprint.py` |
| **RDD Fingerprint Freezing, 4-Layer Pyramid, Live Telemetry/Security & Knowledge Closure** | `references/06-rdd-receipts-and-closure.md` | `scripts/fingerprint.py`, `scripts/scan_diff_hygiene.py`, `assets/receipt-template.md`, `assets/adr-and-closure-template.md` |
| **Rapid failure-mode lookup or pre-PR audit across all 22 empirical `qa/*` traps** | `references/07-failure-catalog.md` | All scripts |

**Deterministic Scripts (JSON stdout; exit `0`=pass, `1`=blocking, `2`=error):**
- `python3 scripts/fingerprint.py --cwd . [--compare <fp>] [--compare-tests <hash>]` — freezes HEAD + diff + `-uall` untracked files + `test_surface_hash`.
- `python3 scripts/scan_diff_hygiene.py --cwd . [--base <ref>]` — redacted secret, `.env`, debug-tag, path, and `spikes/` diff scanner.
- `python3 scripts/test_integrity_audit.py [target] [--cwd .] [--base <ref>] [--junit <xml>] [--baseline-junit <xml>] [--max-skip-pct 5] [--max-test-sec 30] [--fail-on high]` — static/diff/JUnit `QA001`–`QA008` integrity gate.
- `node scripts/browser_cdp_verify.mjs <url-or-file> [--cdp-url http://127.0.0.1:9222] [--actions steps.json] [--throttle fast3g] [--cpu-rate 4] [--width 1280] [--height 800] [--timeout 30] [--storage-state s.json] [--cookie k=v] [--allow-status 404] [--max-cls 0.1] [--max-lcp-ms 2500] [--max-heap-mb 250] [--screenshot-on-fail fail.png] [--json]` — fail-closed raw-CDP runtime/hydration/perf verifier.

## 2. Task & Invariant Lock

Before running QA or authoring tests, **state 2 lines out loud**:
1. **Active Mode & Verification Target** (e.g., *RDD Closure — Checkout UI + API* · *Deflake — Async Order Suite* · *Test Design — Ledger State Machine*).
2. **Primary Verification Invariant** (e.g., *Zero 1-byte/test-surface drift* · *Zero console/hydration/4xx errors* · *Mutation-killed invariant + Red-Green-Verify*).

## 3. Universal Non-Negotiable Operating Laws

1. **Freeze fingerprint + `test_surface_hash` before QA; re-verify at closure.** Any 1-byte edit voids the receipt; re-freeze and re-run affected gates.
2. **Fail closed on mechanical, hygiene, and integrity gates.** Build, types, lint, `scan_diff_hygiene.py`, `test_integrity_audit.py` (`QA001`–`QA008`), and tests MUST pass cleanly before behavioral QA.
3. **Test observable behavior, never implementation details.** Default to `Small` resource-envelope sociable tests with Fakes over Mocks; mock only unmanaged external side effects.
4. **Prove bugfixes with Red-Green-Verify; never trust line coverage alone.** Demonstrate failure before the fix hunk and pass after; validate critical logic with PBT/Swarm/diff-scoped Mutation or DST + Vortex.
5. **Never mask flakes with permanent retries or fixed sleeps.** Replace sleeps with condition waits, isolate state under shuffled runs, stress-repeat (`20×`), and enforce `<=14d` quarantine fix-or-delete.
6. **Attach browser fail-closed listeners and `page.clock.install()` BEFORE `page.goto()`.** Verify real hydration, ARIA snapshots, network/console cleanliness, and CDP perf/heap invariants live — never treat HTTP `200` or exit `0` alone as proof.
7. **Verify live observability & security signals during execution.** Confirm structured logs, correlation IDs, and metrics emit with zero secrets, tokens, or PII leaked.
8. **Enforce brutal Scope Honesty and mandatory Knowledge Closure.** Separate **Verified**, **Sampled**, and **Unverified** items in `assets/receipt-template.md`, and persist ADRs/changes (`assets/adr-and-closure-template.md`) to configured knowledge sinks (pair complex releases with `visual-brief`).

## 4. Verification & Completion Gate (Anti-Rationalization)

- [ ] **Mechanical + Integrity Gate:** `fingerprint.py` frozen, `scan_diff_hygiene.py` clean, `test_integrity_audit.py` clean (`QA001`–`QA008`), and targeted/regression suites pass.
- [ ] **Real Behavioral + Telemetry Proof:** Live runtime/CLI/API or `browser_cdp_verify.mjs` executed across happy + edge states with structured logs/metrics verified and zero leaks.
- [ ] **Unchanged Fingerprint & Closure:** `fingerprint.py --compare <fp> --compare-tests <hash>` exits `0`, `assets/receipt-template.md` populated honestly, and `assets/adr-and-closure-template.md` persisted (or `N/A` justified for trivial inline edits).
