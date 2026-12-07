# 03 — Flaky Tests & Determinism Engineering

> Flakiness is not a minor annoyance — it is a silent integrity failure that trains engineers to ignore red CI builds until real regressions reach production.

---

## 1. Empirical Flakiness Physics

Large-scale production CI telemetry establishes why even "low" flake rates destroy delivery speed and trust:
- **Google Empirical Baseline:** Just **`1.5%`** of individual test runs flaking contaminates **`16%` of the entire test suite**, causing **`84%` of all post-submit pass-to-fail transitions to be FLAKES** rather than real code regressions.
- **Empirical Root-Cause Breakdown:** Just **3 root causes account for `77%`** of all flaky tests:

| Rank | Root-Cause Category | Empirical Share | Primary Mechanism | Failure Catalog ID |
| :--- | :--- | :--- | :--- | :--- |
| **1** | **Async Wait** | **`45%`** | Fixed `sleep()` / `waitForTimeout()` racing background I/O, timers, or UI renders | `qa/async-sleep-race` |
| **2** | **Concurrency** | **`20%`** | Unsynchronized threads/coroutines/workers, data races, nondeterministic lock order | `qa/async-sleep-race` / `qa/dst-ambient-nondeterminism` |
| **3** | **Test Order Dependency** | **`12%`** | Shared mutable globals, dirty DB rows, unreset singletons, leaked env/filesystem state | `qa/order-dependent-state-leak` |
| 4 | Resource Leak | `~7–8%` | Unclosed file descriptors, DB connections, sockets, temp files, browser contexts | `qa/order-dependent-state-leak` |
| 5 | Network | `~5–6%` | External internet calls, port collisions (`8080`), DNS hiccups | `qa/hardcoded-port-or-clock` / `qa/resource-envelope-breach` |
| 6 | Time / Clock | `~3–4%` | `Date.now()` / `time.time()` assertions, midnight/month-end rollover, DST/TZ drift | `qa/hardcoded-port-or-clock` |
| 7 | I/O, Randomness, Float, Unordered Collections | `~7%` combined | Unseeded RNG, raw float `==`, SQL without `ORDER BY`, Go map / set iteration order | `qa/dst-ambient-nondeterminism` |

---

## 2. Deterministic Fix Playbook (By Root Cause)

### Async Wait (`45%` — Ban Fixed Sleeps)
- **Never write:** `time.sleep(2)`, `asyncio.sleep(1)`, `Thread.sleep(500)`, `await page.waitForTimeout(1000)` (flagged by `scripts/test_integrity_audit.py` `QA006`).
- **Deterministic Fix:** Wait on an explicit observable state condition with a bounded deadline:
  - Browser UI: Playwright web-first assertions (`await expect(locator).toBeVisible()`, `await expect(region).toMatchAriaSnapshot(...)`) — see `references/04-browser-playwright-and-cdp-qa.md`.
  - Backend / Async: Event latches, channels, notification hooks, or bounded condition polling (`assert.Eventually`, Awaitility, `tenacity`/polling helper checking persisted DB/queue state with short backoff).

### Concurrency (`20%` — Synchronize or Virtualize)
- Enable language race detectors on CI (`go test -race`, C/C++ TSAN, Rust `loom` for concurrent primitives).
- Replace "spawn thread and hope it finished" with explicit barriers, join handles, `WaitGroup`, or deterministic single-threaded async simulation (see `references/02-property-mutation-dst-and-oracles.md`).
- If a test intermittently fails due to a race in **production code**, treat it as a real bug — do **NOT** weaken the test to hide it.

### Test Order Dependency (`12%` — Isolate & Shuffle)
- **Zero shared mutable state:** Each test creates its own isolated DB transaction (rolled back on teardown) or unique tenant/schema prefix, fresh temp directory (`tmp_path`), fresh DI container, and restored env vars (`monkeypatch`).
- **Mandatory CI Order Randomization:** Run suites in randomized order by default so order leaks fail on the PR that introduced them:
  - Python: `pytest` with `pytest-randomly` (logs `--randomly-seed=<N>` for instant reproduction).
  - Go: `go test -shuffle=on ./...`
  - JS/TS: Vitest `--sequence.shuffle` or Jest `--randomize`.
  - Playwright: fresh `BrowserContext` per test; never share mutable storage across tests unless using read-only pre-authenticated `storageState`.

### Time, Network, Randomness, Floats & Ordering (`~23%`)
- **Clock:** Inject a `Clock` interface (or `freezegun` / `vi.useFakeTimers()` / Playwright `page.clock.install()` BEFORE `page.goto()`). Test explicit UTC edge cases (`23:59:59Z`, leap day, DST transition) deterministically (`qa/hardcoded-port-or-clock`).
- **Ports & Network:** Bind ephemeral port `0` (`127.0.0.1:0`) and read the kernel-assigned port from the listener; forbid external network calls in `Small` and `Medium` tests (`qa/resource-envelope-breach`).
- **Randomness:** Seed every PRNG explicitly (`seed = ...`) and emit the seed in test failure output.
- **Floating Point:** Compare with explicit tolerances (`pytest.approx(expected, rel=1e-6)`, `math.isclose`, `expect(val).toBeCloseTo(expected, 5)`), or use exact fixed-point `Decimal` / integer minor units for money.
- **Unordered Collections:** Assert set/multiset equality or apply explicit `ORDER BY` / deterministic sorting before comparing slices, JSON arrays, or Go map outputs.
- **Resource Cleanup:** Always release FDs, DB pools, sockets, temp files, and browser handles inside `finally` / `try-with-resources` / `t.Cleanup` / `afterEach`.

---

## 3. The Deflaking Protocol (Zero Permanent Retry Crutches)

### Ban Permanent `retries: 3` Crutches (`qa/retry-crutch-masking`)
Configuring global `retries: 3` (or `pytest-rerunfailures`) to make red builds turn green **hides real production race conditions**, inflates CI runtime, and masks degrading suite health.
- **Only legal use of a single retry:** Diagnostic artifact capture (e.g., Playwright `trace: 'on-first-retry'`) **while still reporting the test as `FLAKY` to telemetry/triage** — never treating "failed once, passed on retry" as a clean health signal.

### 4-Step Deterministic Deflaking Loop

1. **Stress-Reproduce Under Load & Shuffled Order:**
   Re-run the candidate test `20–100×` under realistic concurrency and randomized ordering before claiming a fix:
   ```bash
   # Python (requires pytest-repeat + pytest-randomly)
   pytest tests/test_checkout.py --count=20 --randomly-seed=last

   # Playwright
   npx playwright test tests/checkout.spec.ts --repeat-each=20

   # Go (with race detector + shuffle)
   go test -race -count=20 -shuffle=on ./internal/checkout/...
   ```
2. **Bisect Order Contamination (If Alone Passes, Suite Fails):**
   Run the failing test in isolation vs with the recorded random seed subset (`pytest --randomly-seed=<N>`) to identify which preceding test leaked global/DB/cache state (`qa/order-dependent-state-leak`).
3. **Hard Quarantine with `<= 14-Day` Fix-or-Delete SLA:**
   When a confirmed flake blocks unrelated engineers and cannot be fixed immediately:
   - Move it out of the blocking PR gate into a tracked quarantine job **with owner, tracker issue ID, and expiry date (`<= 14 days`)**.
   - **No unticketed skips:** `scripts/test_integrity_audit.py` (`QA004`, `QA008`) flags unticketed `.skip`/`xfail` and fails if total suite skip ratio exceeds `--max-skip-pct` (default `5%`).
   - **Day-14 Hard Rule:** Either merge a verified root-cause fix (`50×` clean stress passes) or **delete the test** and replace it with a properly scoped `Small`/`Medium` deterministic check. Never allow a permanent quarantine graveyard.
4. **Run the Mechanical Integrity & Flake-Smell Gate:**
   ```bash
   python3 scripts/test_integrity_audit.py . --cwd . --base origin/main --junit reports/junit.xml --max-skip-pct 5 --max-test-sec 30 --fail-on high
   ```
   Flags fixed-sleep / post-nav clock smells (`QA006`), `.only` / unticketed skips (`QA004`), and slow/bloated tests (`QA008`).
