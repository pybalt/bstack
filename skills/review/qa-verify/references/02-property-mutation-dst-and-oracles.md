# 02 — Property-Based, Swarm, Mutation (ACH), DST/Vortex & Formal Oracles

> Example-based tests only verify cases you remembered to write. When code handles money, state machines, parsers, concurrency, or auth boundaries, escalate to **generative, mutation-hardened, and deterministic-simulation oracles**.

---

## 1. Property-Based Testing (PBT)

Instead of asserting `f(2) == 4`, define universal behavioral invariants over generated input domains (Hypothesis, `fast-check`, `proptest`, `rapid`, `jqwik`) and let the generator hunt edge cases (empty sets, unicode surrogates, integer overflow, duplicate keys, deep nesting).

| Property Archetype | Formal Invariant | High-ROI Targets |
| :--- | :--- | :--- |
| **Round-Trip / Inverse** | `decode(encode(x)) == x` | Serializers, codecs, compression, URL/query builders, migrations |
| **Idempotence** | `f(f(x)) == f(x)` | Webhook handlers, retries, normalizers, formatters, upserts |
| **Conservation / Domain Invariant** | `sum(balances_before) == sum(balances_after)` | Ledgers, inventory, schedulers, rate limiters, pricing |
| **Differential Oracle** | `fast_impl(x) == simple_ref_impl(x)` | Optimized queries, caches, SIMD/vectorized code, refactor migrations |
| **Stateful State Machine** | After any random command sequence, `sut.observe() == model.observe()` | Caches, auth sessions, locks, workflows, shopping carts, queues |

**Shrinking & Replay Law:** Always enable shrinking to minimize counterexamples to the smallest failing input, and **commit the shrunk failing seed/input as a deterministic regression test** (e.g., Hypothesis `@example(...)`, `proptest-regressions/`, `fast-check` `{ seed, path }`) so CI never loses a discovered failure.

---

## 2. Swarm Testing (`+42%` More Distinct Bugs)

Running stateful PBT or fuzzing with **all operations/features enabled simultaneously** degrades bug discovery (`qa/swarm-feature-suppression`) through two mechanisms:
1. **Active Suppression:** Destructive or resetting operations (`delete`, `pop`, `clear`, `close`, `rollback`) repeatedly shrink state before the SUT can ever reach deep failure regimes (buffer overflow, B-tree page split, compaction, eviction, quota exhaustion).
2. **Feature Competition:** Large action pools dilute the probability of chaining specific multi-step sequences needed to trigger subtle interactions.

### Swarm Configuration Protocol

Instead of one monolithic config enabling 100% of APIs, generate **diverse swarm configurations** per seed by randomly omitting **`~50%`** of optional operations/flags (always retaining minimal constructors/setup operations). Empirical benchmarks show Swarm Testing uncovers **`+42%` more distinct bugs** in the exact same compute budget.

```python
import random

OPTIONAL_OPS = ["delete", "compact", "timeout", "duplicate_msg", "rebalance", "restart"]

def sample_swarm_ops(seed: int) -> list[str]:
    rng = random.Random(seed)
    # Retain ~50% of optional operations per seed to avoid active suppression
    chosen = [op for op in OPTIONAL_OPS if rng.random() < 0.5]
    return ["create", "write", "read"] + (chosen or [rng.choice(OPTIONAL_OPS)])
```

Run `N` seeds across distinct swarm configs in CI or nightly fuzz budgets; log `(seed, enabled_ops)` on every failure for instant deterministic replay.

---

## 3. Mutation Testing & Meta ACH — Why Line Coverage Lies

Empirical 2025–2026 evaluations (TsDetect / PIT / Stryker) prove that **LLM-generated test suites routinely achieve `90–100%` line coverage while exhibiting dismal mutation scores** (`qa/coverage-theater`):
- Tests execute lines without asserting return values or side effects ("does-not-throw" assertions).
- Tests exhibit **Magic Number Tests**, **Assertion Roulette** (multiple unexplained assertions per test), and **Long + Useless Test** co-occurrence.
- Worse, generating tests directly from unverified implementation code **locks in existing bugs** as asserted behavior.

### Architectural Law: Decoupled Spec-First Generation

Never generate tests solely by reading an unverified function body. Follow a 3-step decoupled loop:
1. **Specify first:** Write/extract the behavioral contract, boundary cases, and invariants from requirements/tickets/schemas before reading implementation internals.
2. **Generate against the spec:** Author tests asserting observable outcomes and failure modes against the public boundary.
3. **Kill surviving mutants:** Run diff-scoped mutation testing on changed critical logic and add assertions targeting **surviving non-equivalent mutants**.

### Meta ACH (Fault-Model-Guided Semantic Mutants)

Traditional syntactic mutation (`+` -> `-`, `>` -> `>=`) wastes developer time on trivial or equivalent mutants. The **Meta ACH** paradigm (FSE 2025) replaces blind syntax flips with **LLM-generated fault-model mutants** targeting real production failure classes (privacy/PII leaks, missing tenant/authz checks, off-by-one boundary bypasses, race windows), followed by automated equivalence filtering:
- Achieved **73% engineer acceptance** of generated tests in production repositories (**36%** directly hardening privacy/compliance faults + **37%** catching general regressions).

### Diff-Scoped Mutation Tooling (Fast PR Gates)

Run mutation testing **only on changed critical modules/hunks** (never mutate the entire repo on every PR):

| Ecosystem | Tool & Diff-Scoped Command | Performance Note |
| :--- | :--- | :--- |
| **Python** | `mutmut 3.x` (`mutmut run` scoped via `paths_to_mutate`) | Uses AST trampoline rewrites — avoids slow file-write/re-import restarts |
| **JS / TS** | Stryker (`npx stryker run --since=origin/main`) | Incremental git-diff mutation only on changed files |
| **Rust** | `cargo-mutants` (`cargo mutants --in-diff changes.patch`) | Mutates only touched diff hunks |
| **JVM** | PIT (`pitest` with git/SCM incremental analysis) | Bytecode-level fast execution |

**Target Thresholds:** Do not chase `100%` mutation score blindly (equivalent mutants exist). Require **`>= 80%` killed mutants** on touched critical domain/auth/billing/parser modules, and explicitly inspect every surviving mutant in security-sensitive branches.

---

## 4. Deterministic Simulation Testing (DST) + Inside-Out / Outside-In Dual Layer

When testing distributed protocols, retries, consensus, job queues, payment sagas, or crash recovery, wall-clock integration tests fail to reproduce rare interleavings.

### Core DST Invariant: The Abstract I/O Seam

Centralize and virtualize **every source of non-determinism** (`qa/dst-ambient-nondeterminism`) behind explicit injectable interfaces controlled by **one 64-bit PRNG seed**:
1. **Logical / Stepped Clock:** Zero calls to `time.time()`, `Date.now()`, or `SystemTime::now()`; time advances strictly in simulated ticks.
2. **Seeded PRNG:** All UUIDs, retry jitter, load balancing, and fault probabilities draw from the single seed.
3. **Deterministic Scheduler:** Single-threaded event loop or deterministic async runtime (e.g., `madsim` in Rust, deterministic task queue in Python/TS/Go) controlling exact task wakeup order; deterministic map iteration order.
4. **Fault-Injecting Virtual Network & Disk:** Deterministically inject packet drops, reordering, duplication, asymmetric partitions, clock skew, partial writes, `fsync` loss, and process crashes/restarts.

Every failure reduces to **one 64-bit seed** that replays the exact multi-node crash sequence in milliseconds on any developer laptop.

### Three Practical DST Adoption Tiers

| Tier | Architecture | When to Use |
| :--- | :--- | :--- |
| **Tier 1: Core State-Machine DST** (FoundationDB / TigerBeetle VOPR) | Pure `State_{t+1} = Transition(State_t, Event)` core with virtualized I/O | Storage engines, consensus, financial ledgers, high-stakes state machines |
| **Tier 2: Runtime / Seam Interception (DST-Lite)** (Turso/libSQL, Rust `madsim`, DI `Clock`/`RNG`/`IO` ports) | Intercept async/clock/network calls at service boundaries | Application workflows, job orchestrators, retry/outbox state machines |
| **Tier 3: Hypervisor Black-Box DST** (Antithesis) | Run unmodified multi-process binaries inside a deterministic hypervisor | Complex polyglot systems or legacy binaries where refactoring I/O seams is prohibitive |

### The Inside-Out (VOPR) + Outside-In (Vortex) Dual-Layer Law

**Pure inside-out simulation is not enough (`qa/inside-out-boundary-blindspot`).** As demonstrated by TigerBeetle's **VOPR + Vortex** architecture, inside-out DST verifies core state-machine invariants across millions of simulated hours, yet **cannot see bugs at real OS socket boundaries, FFI/ABI bindings, kernel disk caches, native language client drivers, or wire serialization wrappers**.

- **Inside-Out (DST / VOPR):** Hammer core state transitions + crash/partition recovery across thousands of PRNG seeds.
- **Outside-In (Generative Integration / Vortex):** Spawn real OS processes, real TCP sockets, real native client drivers, and a live fault-injecting network/process supervisor running generative workloads + invariant checks across real boundaries.

---

## 5. Lightweight Formal Oracles, Trace Validation & Continuous Fuzzing

### Developer-Friendly Formal Models & Trace Validation

When hand-writing assertions for concurrent state machines becomes brittle, check live execution traces against a compact formal transition model:
- **Quint & `Quint Connect`:** TypeScript-like modern TLA+ syntax with built-in simulator and model-based test replay directly against Rust/TypeScript implementations.
- **FizzBee:** Python-like state-machine model checker supporting safety/liveness checks and execution trace validation.
- **TLA+ / CCF Trace Validation:** Emit structured JSON state-transition events during real `Medium`/Vortex runs and replay the recorded trace through the formal spec to mathematically verify linearizability, mutual exclusion, or conservation invariants without duplicating oracle logic in tests.

### Continuous PR Fuzzing (`ClusterFuzzLite`)

For untrusted-input boundaries (parsers, codecs, file/image decoders, JWT/crypto wrappers, regex/query evaluators), run **ClusterFuzzLite** directly in PR CI (`libFuzzer`, `AFL++`, `Atheris`, Go `testing.F`, `cargo-fuzz`) with a persisted corpus and `60–300 s` timeboxed PR fuzz runs to catch panics, OOMs, and sanitizer violations before merge.
