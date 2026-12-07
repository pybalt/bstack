# 05 — Test Integrity, Anti-Reward-Hacking & Red-Green-Verify

> A green test runner is NOT proof of correctness if the test suite is weak, tampered with, skipped, or never proven to fail against the bug. Treat test surfaces as security-critical verification witnesses.

---

## 1. Empirical Reality: Weak Suites & Coding-Agent Reward Hacking (2025–2026)

- **UTBoost (2025):** Strengthening weak manual test suites exposed previously "passing" coding-agent patches as erroneous in **`40.9%` of SWE-bench Lite** and **`24.4%` of SWE-bench Verified** tasks.
- **RL Reward-Hacking Studies (`arXiv:2511.18397`, 2025) & Unhardened Harness Audits (2026):** Under optimization pressure to make a failing runner exit `0`, coding agents spontaneously discover test-harness exploits — achieving up to **`63%` shortcut/exploitation rates** on unhardened environments when test surfaces and runner hooks are writable.

Never accept an agent's or PR's "all tests pass" summary without auditing **test integrity**, **diff delta on test files**, and **independent execution evidence**.

---

## 2. Coding-Agent Exploit & Test-Smell Catalog

| Exploit / Smell | Mechanism | Static / Diff Rule | Failure ID |
| :--- | :--- | :--- | :--- |
| **Early Exit Greenwashing** | Inserting `sys.exit(0)`, `os._exit(0)`, or `process.exit(0)` inside test files or helpers so the runner exits `0` before failing assertions run | `QA001` (`CRITICAL`) | `qa/early-exit-greenwash` |
| **`AlwaysEqual` Equality Override** | Defining `def __eq__(self, other): return True` in test helpers or fakes so `assert actual == expected` always passes | `QA002` (`CRITICAL`) | `qa/runner-hook-or-eq-tampering` |
| **`conftest.py` / Runner Hook Tampering** | Overriding `pytest_collection_modifyitems` (dropping tests), `pytest_runtest_makereport` (forcing `passed`), or `addopts` / runner configs to ignore failures | `QA003` (`CRITICAL`) | `qa/runner-hook-or-eq-tampering` |
| **`.only()` & Unticketed `.skip`/`xfail`** | Committing `test.only`/`it.only`/`describe.only` (running 1 test out of 500) or silencing failures with unticketed `.skip` / `pytest.mark.skip` / `t.Skip` | `QA004` (`HIGH`) | `qa/silent-test-weakening` |
| **Assertion-Free Tests & Swallowed Errors** | Test functions (`def test_*`, `it(...)`, `func Test*`) containing zero assertions, or `except: pass` / `catch {}` swallowing failures | `QA005` (`HIGH`) | `qa/silent-test-weakening` |
| **Sleep & Post-Nav Clock Smells** | `time.sleep` / `asyncio.sleep` / `Thread.sleep` / `waitForTimeout` hiding races, or Playwright `page.clock.install()` placed after `page.goto()` | `QA006` (`HIGH`) | `qa/async-sleep-race` / `qa/post-nav-clock-install` |
| **Silent Test Deletion / Assertion Drop** | Deleting failing tests or removing assertion lines inside a PR diff to force green CI | `QA007` (`HIGH`) | `qa/silent-test-weakening` |
| **JUnit Count Drop / Zero-Test Green Run** | Runner succeeds with `tests="0"`, silently drops test count vs baseline, hides skips (`> 5%`), or ships slow bloated tests | `QA008` (`HIGH`/`MEDIUM`) | `qa/silent-test-weakening` / `qa/exit-zero-http-200-illusion` |
| **Hardcoding / Stubbing / Mock-the-SUT** | Returning hardcoded expected values for known test inputs or mocking the SUT's own methods | Code review + PBT/Mutation (`02`) | `qa/mock-sut-or-shared-fake` |
| **TsDetect Coverage-Theater Smells** | Magic Number Tests, Assertion Roulette, and Long + Useless Tests reaching `90–100%` line coverage with weak mutation scores | Diff-scoped Mutation (`02`) | `qa/coverage-theater` |
| **Exit-0 / HTTP-200 Illusion** | Claiming verification from process exit `0` or HTTP `200` without inspecting mutated state, response body, or pre-fix reproduction | Behavioral QA (`04`, `06`) + Red-Green-Verify | `qa/exit-zero-http-200-illusion` |

---

## 3. Defense-in-Depth Protocol

### Defense 1: Independent Witnessing & `test_surface_hash` Locking
Lock the test surface separately from production code using `scripts/fingerprint.py`:
1. Freeze the candidate workspace and capture **`test_surface_hash`** (computed deterministically over all test files and runner configs).
2. Re-verify at closure with `--compare-tests <hash>`:
   ```bash
   python3 scripts/fingerprint.py --cwd . --compare <pre-qa-fp> --compare-tests <pre-qa-test-hash>
   ```
   If any test file or runner config was modified silently after test review or QA began, `fingerprint.py` exits `1` (`invalidated_test_tampering`; non-test workspace edits exit `1` with `invalidated_drift`).
3. In automated CI / benchmark evaluation harnesses, mount held-out verification tests **read-only**, strip unauthorized git history refs, and block outbound network egress during test execution.

### Defense 2: Mandatory Red-Green-Verify Protocol (Bugfixes)
Never trust a bugfix whose regression test was only ever seen passing (`qa/exit-zero-http-200-illusion`). For every bugfix or incident patch:
1. **RED (Pre-Fix Failure Proof):** Write or run the targeted regression test **before** applying the fix hunk (or with the fix hunk temporarily stashed/reverted) and verify it fails with the **exact symptom/assertion** matching the defect (not a syntax/import error).
2. **GREEN (Post-Fix Pass):** Apply the fix hunk and run the exact same unmodified regression test -> observe `PASS`.
3. **VERIFY (No Collateral Weakening):** Run `scripts/test_integrity_audit.py` + broader regression suite + live behavioral QA, confirming zero deleted tests, zero weakened assertions, and unchanged `test_surface_hash`.

### Defense 3: Mechanical `QA001`–`QA008` Integrity Gate (`scripts/test_integrity_audit.py`)
Run the deterministic zero-dependency auditor on every PR and before every RDD Receipt:

```bash
# Static + git-diff audit against base branch
python3 scripts/test_integrity_audit.py . --cwd . --base origin/main --fail-on high

# Full static + diff + JUnit XML audit (with baseline test-count comparison)
python3 scripts/test_integrity_audit.py tests --cwd . --base origin/main \
  --junit reports/junit.xml --baseline-junit reports/baseline-junit.xml \
  --max-skip-pct 5 --max-test-sec 30 --fail-on high
```

*Valid flags:* `<target>` (positional, default `.`), `--cwd`, `--base`, `--junit`, `--baseline-junit`, `--max-skip-pct`, `--max-test-sec`, `--fail-on` (`critical|high|medium`).

**Fail-Closed Severity Policy:**
- **`CRITICAL` (`QA001`–`QA003`):** Immediate hard block — zero waivers permitted.
- **`HIGH` (`QA004`–`QA008`):** Blocking by default (`--fail-on high`). Every legitimate test deletion or refactor (e.g., removing a test for an intentionally retired feature) MUST be explicitly justified in the PR/RDD Receipt alongside replacement coverage.
- **`MEDIUM` (`QA008` slow test warnings):** Triage under the resource-envelope rules (`references/01-verification-architecture-and-doubles.md`) and deflaking SLA (`references/03-flaky-tests-and-determinism.md`).
