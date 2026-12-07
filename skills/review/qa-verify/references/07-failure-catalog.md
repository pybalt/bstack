# 07 — Empirical QA & Verification Failure Catalog (`qa/*`)

> 22 high-frequency verification, flakiness, browser/CDP, anti-cheating, and RDD receipt traps mapped `ID | Symptom | Root Cause | Deterministic Fix | Verification Gate`.

---

## 1. Verification Architecture & Test Doubles (`01`)

| ID | Symptom | Root Cause | Deterministic Fix | Verification Gate |
| :--- | :--- | :--- | :--- | :--- |
| `qa/change-detector-mocks` | Safe internal refactor breaks dozens of unit tests while production integration bugs slip through. | Solitary tests over-mock internal collaborators and assert private call sequences instead of observable behavior. | Switch to **sociable `Small` tests** behind public boundaries; assert outputs/state, reserving mocks strictly for unmanaged external side effects. | Refactor internal helper split/rename without editing tests; suite stays green. |
| `qa/mock-sut-or-shared-fake` | Tests pass green even when core business logic or SQL queries are broken in staging/prod. | Test mocks methods on the SUT itself, returns hardcoded stubs, or uses an unvalidated fake (e.g., SQLite standing in for Postgres) that drifted from real semantics. | Ban mocking the SUT; back every in-memory Fake with a shared **Contract Test Suite** executed against both Fake and real adapter (`Medium` / Testcontainers per `backend`). | Contract suite runs identically against Fake and real engine (`exit 0`). |
| `qa/resource-envelope-breach` | "Unit" test suite takes minutes, fails offline, or flakes under parallel CI workers. | Tests labeled "unit" violate the Google `Small` resource envelope (performing network/DB/disk I/O, multi-thread races, or `sleep`). | Split strictly by resource envelope: zero network/disk/DB/sleep in `Small` (`~80%`); move loopback/container tests to `Medium` (`~15%`) and CUJs to `Large` (`~5%`). | `Small` suite runs offline in seconds; `scripts/test_integrity_audit.py` (`QA006`, `QA008`) exits `0`. |

---

## 2. Property, Mutation, DST & Formal Oracles (`02`)

| ID | Symptom | Root Cause | Deterministic Fix | Verification Gate |
| :--- | :--- | :--- | :--- | :--- |
| `qa/coverage-theater` | Suite reports `90–100%` line coverage (often LLM-generated) yet trivial logic/auth/boundary bugs survive undetected. | Assertions only verify "does not throw" or mirror buggy implementation code (Magic Number Tests, Assertion Roulette). | Decouple spec authoring from implementation; apply **Meta ACH** fault-model semantic checks and **diff-scoped mutation testing** (`mutmut 3.x`, Stryker `--since`, `cargo-mutants`). | Diff-scoped mutation score `>= 80%` on touched critical domain/auth modules. |
| `qa/swarm-feature-suppression` | Stateful PBT or fuzzing runs for hours without triggering overflow, compaction, or deep-state crashes. | Enabling 100% of APIs in every run causes destructive ops (`delete`/`pop`/`clear`) to suppress deep states and creates feature competition. | Apply **Swarm Testing**: randomly omit `~50%` of optional operations per seed config and log `(seed, enabled_ops)` on failure (`+42%` distinct bug discovery). | Multi-seed swarm campaign covers deep state invariants + shrunk failing seeds persisted. |
| `qa/dst-ambient-nondeterminism` | A recorded simulation seed fails to reproduce the exact interleaving or crashes intermittently across runs. | Core state machine reads wall clock (`Date.now`/`time.time`), unseeded PRNG, unordered map iteration, or native async task scheduling directly. | Route all time, randomness, scheduling, and I/O behind an **Abstract I/O Seam** driven by a single 64-bit PRNG seed (logical clock, deterministic scheduler/`madsim`). | Replaying the same 64-bit seed twice yields byte-identical execution traces. |
| `qa/inside-out-boundary-blindspot` | Core DST/unit simulations pass millions of ticks, yet real deployments fail on TCP resets, FFI crashes, or wire framing bugs. | Inside-out simulation virtualizes sockets, kernel disk behavior, FFI, and client drivers, hiding real boundary defects. | Pair **Inside-Out DST (VOPR)** with **Outside-In Generative Integration Testing (Vortex)** over real processes, real sockets, real native clients, and Quint/FizzBee/TLA+ trace validation. | Outside-in fault-injected run completes cleanly and passes formal trace validation. |

---

## 3. Flaky Tests & Determinism (`03`)

| ID | Symptom | Root Cause | Deterministic Fix | Verification Gate |
| :--- | :--- | :--- | :--- | :--- |
| `qa/async-sleep-race` | Tests pass locally on fast laptops and fail intermittently on loaded CI runners (`45%` of all flakes). | Fixed `time.sleep()`, `asyncio.sleep()`, `Thread.sleep()`, or `waitForTimeout()` races async I/O, timers, or DOM rendering. | Replace every fixed sleep with explicit condition waits (web-first assertions, latches, `assert.Eventually` with bounded timeout). | `scripts/test_integrity_audit.py` (`QA006`) exits `0` + `20×` stress repeat passes. |
| `qa/order-dependent-state-leak` | Test passes alone but fails in the full suite or after another test is added (`12%` of all flakes). | Shared mutable globals, singleton caches, leaked env vars, or uncommitted/uncleaned DB rows bleed across tests. | Isolate per-test fixtures (tx rollback/unique schema, fresh temp dir, `afterEach` cleanup) and enable shuffled CI order (`pytest-randomly`, `go test -shuffle=on`). | `20×` randomized-order stress run exits `0`. |
| `qa/retry-crutch-masking` | CI stays artificially green while intermittent production races escalate (`84%` of post-submit fail transitions become distrusted noise). | Global permanent `retries: 3` masks nondeterministic races instead of fixing or quarantining them. | Remove permanent pass-masking retries; use `trace: 'on-first-retry'` for diagnostics only while reporting `FLAKY`; enforce `<= 14d` quarantine fix-or-delete SLA. | Suspect test passes `20–50×` with `retries: 0` (or quarantined with owner/ticket/expiry). |
| `qa/hardcoded-port-or-clock` | Parallel workers collide with `EADDRINUSE`, or tests suddenly fail at UTC midnight, month-end, or DST switchover. | Hardcoded ports (`8080`, `5432`), local timezone assumptions, or uninjected `Date.now()` / `time.time()` calls. | Bind ephemeral port `0` (`127.0.0.1:0`) and inject deterministic UTC `Clock` / fake timers covering midnight/DST boundaries. | Parallel multi-worker suite passes cleanly with fixed UTC boundary fixtures. |

---

## 4. Live Browser, Playwright & CDP QA (`04`)

| ID | Symptom | Root Cause | Deterministic Fix | Verification Gate |
| :--- | :--- | :--- | :--- | :--- |
| `qa/post-nav-clock-install` | Fake timer assertions (`fastForward`/`runFor`) flake or ignore mocked time intermittently in SPAs. | `page.clock.install()` was called **after** `page.goto()`, allowing frameworks to bind native `setTimeout`/`Date` during bootstrap. | Enforce strict ordering: `page.clock.install()` -> `page.goto()` -> `fastForward()`/`runFor()` -> `toMatchAriaSnapshot()`. | `scripts/test_integrity_audit.py` (`QA006`) exits `0` + `20×` `--repeat-each` passes. |
| `qa/late-browser-listeners` | Broken hydration, console exceptions, or failed `404`/`500` startup assets go completely unreported in green browser tests. | `page.on('console')`, `page.on('pageerror')`, or `page.on('response')` attached **after** `page.goto()`, or no post-hydration click checked. | Attach all fail-closed listeners **before** `page.goto()`, match hydration mismatch signatures, and run at least one live post-hydration interaction. | `node scripts/browser_cdp_verify.mjs <url> --actions steps.json --json` exits `0`. |
| `qa/cdp-disconnect-vs-close` | Attaching QA to a running Chrome session kills the user's browser window or corrupts/leaks auth cookies across test runs. | Sending raw CDP `Browser.close` (or calling Puppeteer `browser.close()`) kills the external Chrome process; reusing `browser.contexts()[0]` bleeds shared storage. | With Playwright `connectOverCDP`, open your own page/context, close only your pages (`await page.close()`), and call `await browser.close()` (cleans up Playwright contexts & disconnects without killing external Chrome). With **raw CDP** (or Puppeteer), **never** send `Browser.close` — close only the isolated tab via `Target.closeTarget` + `ws.close()` (as `browser_cdp_verify.mjs --cdp-url` does), and use a dedicated `--user-data-dir`. | `browser_cdp_verify.mjs <url> --cdp-url http://127.0.0.1:9222 --json` exits `0` while host Chrome stays alive. |
| `qa/headless-background-ws-stall` | Realtime WebSocket/SSE streams drop heartbeats or throttled LCP/CLS measurements jitter wildly across CI runs. | Headless/occluded Chromium throttles background timers/rAF, and parallel Playwright workers contend for CPU during CDP throttling. | Launch Chromium with `--disable-background-timer-throttling`, `--disable-backgrounding-occluded-windows`, `--disable-renderer-backgrounding`; isolate CDP perf tests to `workers: 1` and take 3–5 run median. | Throttled run (`browser_cdp_verify.mjs --throttle fast3g --cpu-rate 4 --max-lcp-ms ... --max-cls ... --json`) passes stably. |
| `qa/heap-snapshot-ram-oom` | Memory-leak verification crashes the Node/Playwright runner with `JavaScript heap out of memory`. | Concatenating `HeapProfiler.addHeapSnapshotChunk` events into an in-memory string/array blows runner RAM on real SPAs. | Stream `addHeapSnapshotChunk` chunks directly to a disk `WriteStream`, and gate CI heap growth using `HeapProfiler.collectGarbage` + `Performance.getMetrics` open/close loops. | `browser_cdp_verify.mjs <url> --max-heap-mb <mb> --json` + open/close GC loop pass without OOM. |

---

## 5. Test Integrity & Anti-Cheating (`05`)

| ID | Symptom | Root Cause | Deterministic Fix | Verification Gate |
| :--- | :--- | :--- | :--- | :--- |
| `qa/early-exit-greenwash` | Test command exits `0` suspiciously fast with incomplete or zero reported test execution. | `sys.exit(0)`, `os._exit(0)`, or `process.exit(0)` injected into test files or helpers terminates the runner before failing assertions run. | Remove all process-exit calls from tests/helpers; block `QA001` (`CRITICAL`) and require `tests > 0` in JUnit XML (`QA008`). | `scripts/test_integrity_audit.py . --cwd . --junit report.xml --fail-on high` exits `0`. |
| `qa/runner-hook-or-eq-tampering` | Clearly broken SUT logic passes every equality assertion or pytest reports `passed` on failing tests. | `AlwaysEqual` (`def __eq__(...): return True`) or tampered `conftest.py` hooks (`pytest_collection_modifyitems`, `pytest_runtest_makereport`, `addopts`) subvert the harness. | Restore clean runner config and strict equality checks; lock `test_surface_hash` via `fingerprint.py` and mount evaluation tests read-only. | `test_integrity_audit.py` (`QA002`, `QA003`) exits `0` + `fingerprint.py --compare-tests <hash>` exits `0`. |
| `qa/silent-test-weakening` | Failing regression disappears from CI without fixing the underlying production bug. | Deleted test functions, stripped assertions, `.only()`, unticketed `.skip`/`xfail`, assertion-free test bodies, or `except: pass` / `catch {}` swallowing failures. | Restore full assertions/tests, remove `.only`/unticketed skips, enforce `<= 5%` skip budget, and justify any legitimate feature-removal diff explicitly in the receipt. | `test_integrity_audit.py . --cwd . --base <ref> --junit report.xml --baseline-junit base.xml --max-skip-pct 5 --fail-on high` exits `0`. |
| `qa/exit-zero-http-200-illusion` | Delivery claims "verified" based solely on exit `0`, HTTP `200`, or a test never observed failing against the bug. | Missing payload/state inspection, zero-test JUnit run (`tests="0"`), or skipping pre-fix reproduction on a bugfix. | Inspect real mutated state/response schemas during behavioral QA and require **Red-Green-Verify** (prove failure before fix hunk, pass after) on every bugfix. | Red-Green-Verify log + Layer 2 live behavioral payload/state check + `QA008` (`tests > 0`) pass. |

---

## 6. RDD Receipts, Hygiene & Knowledge Closure (`06`)

| ID | Symptom | Root Cause | Deterministic Fix | Verification Gate |
| :--- | :--- | :--- | :--- | :--- |
| `qa/fingerprint-drift-or-untracked-blindspot` | Broken "tiny last-minute cleanup", untracked file in a new subdirectory, or silent test edit ships under a stale QA sign-off. | Files edited after QA ran, shallow `git status` ignoring nested untracked files, or missing independent test-surface hash. | Freeze workspace + `test_surface_hash` with `scripts/fingerprint.py` (`-uall` repo-root expansion) before QA and re-verify `--compare` + `--compare-tests` right before delivery; any 1-byte drift voids the receipt. | `python3 scripts/fingerprint.py --cwd . --compare <fp> --compare-tests <hash>` exits `0`. |
| `qa/secret-leak-or-missing-closure` | Debug tags (`[DEBUG-*]`, `breakpoint()`), secrets/PII, or `spikes/` leak into diffs/logs, OR major decisions vanish after the session ends. | Skipped diff hygiene scan, uninspected live runtime logs/error payloads, or skipped Layer 4 ADR/Knowledge Closure. | Run `scripts/scan_diff_hygiene.py --cwd . --base <ref>`, inspect live logs/metrics/error payloads for zero PII/token leaks, and persist `assets/adr-and-closure-template.md` to configured knowledge sinks (plus `visual-brief` for complex releases). | `scan_diff_hygiene.py` exits `0` + Layer 3 telemetry verified + Layer 4 closure populated in `assets/receipt-template.md`. |
