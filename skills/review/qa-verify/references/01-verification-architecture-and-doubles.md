# 01 — Verification Architecture, Test Sizes & Test Doubles

> Design verification suites by **physical resource envelope** and **observable behavioral boundaries** — never by fragile class-per-file mocks or arbitrary labels.

---

## 1. Test Size vs Test Scope (Google Resource-Envelope Law)

Separating **Size** (what machine resources a test may touch) from **Scope** (how many modules it exercises) eliminates over 75% of empirical test flakiness by construction. Calling a test that sleeps, queries Postgres, or calls `localhost` a "unit test" violates the envelope (`qa/resource-envelope-breach`) and poisons CI reliability.

| Dimension | Small (`~80%` target) | Medium (`~15%` target) | Large (`~5%` target) |
| :--- | :--- | :--- | :--- |
| **Execution Boundary** | Single process, single thread | Single machine, multi-process / multi-thread | Multi-machine / full environment |
| **Network** | **Forbidden** (even `localhost`) | `localhost` / loopback only | External / real service network |
| **Disk / Filesystem** | **Forbidden** (in-memory only) | Ephemeral temp dirs / local containers | Real storage / persistent volumes |
| **Database / Broker** | **Forbidden** (use contract-tested Fake) | Local real engine (e.g., Testcontainers) | Staging / shared prod-parity cluster |
| **`sleep` / Wall Clock** | **Forbidden** (inject logical clock) | Discouraged (condition waits only) | Condition waits with bounded timeouts |
| **Target Latency** | `< 50 ms` per test (suite in seconds) | `100 ms – 5 s` per test | `5 s – 60 s` per flow |
| **Primary Role** | Pure logic, invariants, state machines, sociable domain slices | API/DB vertical slices, migrations, schema/contract boundaries | Critical User Journeys (CUJs), browser hydration, cross-service wiring |

**Enforcement Rule:** Enforce the `Small` envelope mechanically in CI (disable outbound sockets, block external DNS, reject `time.sleep` via `scripts/test_integrity_audit.py` `QA006`). If a test needs Postgres, Redis, or loopback HTTP, classify it honestly as `Medium` so developers retain a sub-second `Small` inner loop.

---

## 2. Suite Shape: Testing Pyramid vs Testing Trophy / Honeycomb

Do not force one geometric ratio onto every architecture; match the suite shape to where complexity actually lives.

| Codebase Complexity Profile | Optimal Shape | Allocation Strategy |
| :--- | :--- | :--- |
| **Algorithmic / Core Domain** (pricing engines, compilers, ledgers, parsers, state machines, math) | **Classic Pyramid** | Heavy `Small` sociable unit + PBT/mutation base (`75–85%`), targeted `Medium` integration (`10–20%`), minimal `Large` E2E (`<= 5%`). |
| **Web App / API Glue / Microservices** (CRUD workflows, auth middleware, UI forms, thin orchestration over DB/APIs) | **Testing Trophy / Honeycomb** | Zero-runtime **Static Analysis** foundation (strict types, linters, schema validators) -> thin `Small` tests for non-trivial helpers -> **thick `Medium` vertical-slice integration layer** (real DB/router/DOM) -> focused `Large` CUJ smoke flows. |

**Anti-Pattern (Ice-Cream Cone):** Relying on brittle UI E2E suites or manual QA for edge cases that belong in `Small`/`Medium` tests creates multi-hour CI queues and chronic flake fatigue.

---

## 3. Sociable vs Solitary Tests & Behavior vs Implementation

| Attribute | Sociable Unit Test *(Default)* | Solitary Unit Test *(Exception Only)* |
| :--- | :--- | :--- |
| **Collaborators** | Calls real, fast, in-memory domain objects (value objects, policies, formatters) | Replaces every collaborator with a mock/stub |
| **Boundary Tested** | Public API / module behavior and observable outputs | Internal helper wiring and exact private call sequences |
| **Refactor Resilience** | **High** — internal splits/merges keep tests green | **Low** — produces **Change Detector Tests** (`qa/change-detector-mocks`) |
| **Bug Detection** | Catches wiring, contract, and composition bugs between collaborators | Misses real integration mismatches behind green mocks |

### Four Pillars of a High-Value Test

1. **Resistance to Refactoring (Non-Negotiable Binary Gate):** A test that breaks when you refactor internal implementation without changing observable behavior destroys test ROI. Never assert private methods, internal call order, or internal collaborator invocations.
2. **Protection Against Regressions:** Maximize real code paths exercised per test on high-risk domain behavior.
3. **Fast Feedback:** Keep the `Small` suite fast enough to run on every save/commit.
4. **Maintainability:** Keep fixtures minimal, local, and readable (prefer explicit builder helpers over deeply nested global fixture hierarchies).

---

## 4. Test Double Taxonomy & Fakes Over Mocks

Use precise terminology and strict boundaries for every test double:

| Double | Definition | Legal Usage | Primary Hazard |
| :--- | :--- | :--- | :--- |
| **Dummy** | Object passed only to satisfy a signature; never read or called. | Filling unused required arguments. | None if truly inert. |
| **Stub** | Returns canned answers to incoming queries (indirect inputs). | Simulating error responses, timeouts, or fixed clock/config values. | Never assert `expect(stub).toHaveBeenCalled()` — stubs verify state/output, not interactions. |
| **Spy** | Wraps a real object or records outgoing calls for post-hoc inspection. | Verifying side effects on an **unmanaged external port** (e.g., email/webhook dispatcher). | Over-asserting internal calls turns spies into change detectors. |
| **Mock** | Pre-programmed expectation object that fails if exact calls/args do not match. | **ONLY unmanaged external side effects** at the outermost system boundary. | Overuse couples tests to implementation (`qa/change-detector-mocks`) or mocks the SUT itself (`qa/mock-sut-or-shared-fake`). |
| **Fake** | Working, lightweight in-memory implementation of a real dependency (e.g., in-memory repository, fake object store, simulated clock). | Fast `Small` tests needing realistic stateful behavior across calls. | **Fake Drift** — fake behavior diverges from the real engine unless guarded by a shared **Contract Test Suite**. |

### Mandatory Dependency Boundary Rules

1. **Fakes Over Mocks (with Contract Parity):** When you need an in-memory Fake (e.g., `InMemoryOrderRepo`), run an **identical Contract Test Suite** against both `InMemoryOrderRepo` (`Small`) and the real `PostgresOrderRepo` (`Medium`). If the real dependency rejects duplicates, enforces sort order, or raises a specific typed error, the contract suite forces the Fake to match (`qa/mock-sut-or-shared-fake`).
2. **Managed vs Unmanaged Dependencies:**
   - **Managed dependencies** (your own Postgres/MySQL DB, Redis cache, internal message broker): verify against **real engines** in `Medium` tests (cross-link `backend` for Testcontainers, `oasdiff`, Schemathesis, and N+1 SQL query ceilings — never substitute SQLite for Postgres). Do not mock your own ORM/SQL driver.
   - **Unmanaged external dependencies** (third-party payment gateways, SMS/email APIs, partner webhooks): the **only** boundary where interaction assertions (Mocks/Spies) or recorded HTTP stubs belong.
3. **Never Mock the SUT:** Mocking methods on the class/function under test (`spyOn(sut, 'validate').mockReturnValue(true)`) invalidates the test (`qa/mock-sut-or-shared-fake`).

---

## 5. Predictive Test Selection (PTS) & CI Economics

Running every `Medium`/`Large` test on every commit does not scale in medium-to-large repos, while naive path-based filtering misses transitive breakage.

- **Meta Predictive Test Selection (PTS) Benchmark:** ML-based selection combining file/dependency graph distance, historical co-failure rates, and flakiness penalties reduces CI compute by **50% (2×)** while still catching **>95% of individual test failures** and **99.9% of faulty diffs**.
- **Practical Tiered CI Cadence:**
  1. **Pre-Commit / Local Inner Loop (`< 15 s`):** Typecheck + lint + affected `Small` tests.
  2. **PR Gate (`< 5–10 min`):** Selected `Small` + affected `Medium` vertical slices + diff-scoped hygiene/integrity/mutation checks (`scripts/scan_diff_hygiene.py`, `scripts/test_integrity_audit.py`) + targeted `Large` browser/CDP smoke tests (`scripts/browser_cdp_verify.mjs`).
  3. **Merge Queue / Post-Submit / Nightly:** Full regression suite, randomized order stress pass, fuzzing, and DST campaigns to catch the remaining `< 0.1%` transitive diff escapes.

---

## Cross-Links (Do Not Duplicate)

- **Backend Integration, Contracts & DB Testing:** Testcontainers (no SQLite stand-ins), `oasdiff`, Schemathesis, N+1 SQL ceilings -> `backend`.
- **Data Warehouse & Pipeline Parity:** 4-tier dataset reconciliation & WAP assertions -> `data`.
- **LLM & Agent Evaluation:** Golden eval sets, Rogan-Gladen correction, `pass^k` -> `ai-engineering`.
- **Visual Accessibility & Layout Audits:** APCA contrast, touch targets, `audit_cdp.mjs` -> `uiux`.
