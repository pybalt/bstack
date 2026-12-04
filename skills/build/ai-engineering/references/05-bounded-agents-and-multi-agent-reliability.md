# 05 — Bounded Agents, Runtime Guardrails & Multi-Agent Reliability

## 1. Why Single-Agent / Fixed Workflows Beat Ad-Hoc Swarms

Empirical analysis of **`1,600+` execution traces** across open-source multi-agent frameworks (**MAST**, human IAA `kappa = 0.88`, calibrated LLM annotator `kappa = 0.77` at `94%` accuracy and `kappa = 0.79` on unseen systems) reveals systemic failure rates of **`41%–86.7%`**.

- **Distributed Implicit State Compounds Errors:** Every conversational handoff between autonomous peers loses context, diverges on assumptions, and multiplies end-to-end failure probability.
- **Default Architecture Rule:** Do **not** split a flaky single-agent workflow into `3–5` chatting peers. Collapse back to either:
  1. A **deterministic fixed workflow** (`01-architecture-and-adaptation-ladder.md`), OR
  2. A **single orchestrating agent** delegating narrow **read-only compression** subtasks to stateless workers with explicit shared-state schemas and deterministic verification gates.
- **Design Matters More Than Model Swaps:** Multi-agent failure is heavily driven by pre-execution system design flaws — fixing role boundaries, termination logic, and verification yields substantial accuracy gains on the **exact same underlying LLM**.

---

## 2. The MAST 14-Mode Multi-Agent Failure Taxonomy

Use this breakdown during pre-ship architecture reviews and trace postmortems:

### FC1 — System Design Issues (`41.8%` of all failures)

| Code | Failure Mode | Share | Deterministic Mitigation |
| :--- | :--- | :--- | :--- |
| **`FM-1.1`** | Disobey task specification | **`11.0%`** (`10.98%`) | Pin structured task assertions & `DO_NOT` rules outside compaction; validate output schema in code |
| **`FM-1.2`** | Disobey role specification | **`0.5%`** | Enforce role-scoped tool allowlists in the runtime proxy (not prompt-only roles) |
| **`FM-1.3`** | Step repetition | **`17.1%`** (`17.14%`) | Hash every `(tool_name, canonical_args)` call and trip a loop breaker at `>= 3` repeats |
| **`FM-1.4`** | Loss of conversation history | **`3.3%`** (`3.33%`) | Persist canonical state out-of-band; avoid naive prose compaction; keep concise error tracebacks |
| **`FM-1.5`** | Unaware of termination conditions | **`9.8%`** (`9.82%`) | Define explicit programmatic exit predicates and hard `max_steps` caps in the host loop |

### FC2 — Inter-Agent Misalignment (`36.9%` of all failures)

| Code | Failure Mode | Deterministic Mitigation |
| :--- | :--- | :--- |
| **`FM-2.1`** | Conversation reset | Pass explicit typed state snapshot + immutable `conversation_id` across every handoff |
| **`FM-2.2`** | Fail to ask for clarification | Require explicit `MISSING_INFO` structured return state when required slots are empty |
| **`FM-2.3`** | Task derailment | Recite pinned `todo.md` objective at context tail; gate each step against declared goal |
| **`FM-2.4`** | Information withholding | Enforce structured handoff contracts with required evidence/context fields (never free-text summaries alone) |
| **`FM-2.5`** | Ignored other agent's input | Validate downstream payload references upstream artifact IDs/hashes before proceeding |
| **`FM-2.6`** | Reasoning-action mismatch | Decouple NL planning from tool translation; verify tool arguments match declared plan |

### FC3 — Task Verification (`21.3%` of all failures)

| Code | Failure Mode | Deterministic Mitigation |
| :--- | :--- | :--- |
| **`FM-3.1`** | Premature termination | Block `DONE` status until required state assertions pass |
| **`FM-3.2`** | No or incomplete verification | Replace superficial final-stage checks with intermediate + end-state deterministic checks |
| **`FM-3.3`** | Incorrect verification | Ground verification against external truth (DB/API/test runner) rather than LLM self-attestation |

**High-Leverage Verification Gain:** Adding external knowledge plus **multi-level verification** (checking both intermediate invariants and final task objectives beyond superficial completion checks) produces a **`+15.6%`** task resolution improvement.

---

## 3. Dual-Control Communication Bottleneck (`tau2-bench`)

Modeled as a Decentralized POMDP ($S = S_{\text{world}} \otimes S_{\text{history}}$, action space $A_i = \{a_{i,\text{tool}}, m_i \in M\}$, single-player turn observations), shifting an agent from **autonomous execution ("no-user" mode)** to **guiding a human or peer who holds the tools ("dual-control" mode)** triggers steep reliability collapse:

- **Dual-Control Penalty:** Performance drops sharply (e.g., **`~20% pass^1`** collapse on complex diagnostic domains) when communication and decentralized execution become the bottleneck; autonomous tool execution consistently outperforms user-guided execution as task complexity rises.
- **Sub-Task Compounding:** Failure rates climb monotonically with the number of distinct sub-tasks (`mobile_data_issue`, compound policy modifications). Decompose workflows so simpler diagnostic checks resolve first before compounding state mutations.
- **User Simulator & Spec Hygiene:** Even when a user simulator is tightly coupled to observable environment state, simulator errors remain non-trivial (`16%` total error rate, `6%` task-critical errors). Manually audit task instructions for typos and ambiguities so every evaluation prompt maps to a **unique deterministic database outcome** (in `tau-bench` retail, `34.8%` of tasks failed — `40/115`, of which `36` were agent failures and `4` were ambiguous user instructions).

---

## 4. Out-of-Band Runtime Bounds & Capability Isolation

**Never enforce spend limits, loop caps, tool permissions, or `DO_NOT` prohibitions solely inside the system prompt (`ai/prompt-only-governance`).** Compaction erases `~83%` of prompt-only constraints, and indirect prompt injection bypasses them.

### Mandatory Host-Side Controls (Decouple Visibility from Authority)

Model each agent execution as an isolated capability-checked process with explicit latency class (**Hard-RT**, **Soft-RT**, or **Delay-Tolerant**) and out-of-band guards checked before **every** LLM call and **every** tool invocation:

1. **`max_steps` Hard Cap:** Default `10–20` actions; **strict upper ceiling `<= 30` agent actions** per task episode.
2. **`max_usd` Spend Cap:** Abort immediately if cumulative run cost exceeds configured budget (stops **Denial-of-Wallet** runaway loops).
3. **`max_tokens` Cumulative Cap:** Bound cumulative input + output tokens per run to prevent `100k+`-token retry storms.
4. **Wall-Clock & Per-Tool Timeouts:** Enforce total run deadline plus per-tool timeout; retry transient `429`/`5xx` with **exponential backoff + jitter** and bounded retry count (`<= 3`).
5. **Tool-Call Hash Loop Breaker:** Compute `sha256(tool_name + canonical_json(args))`. If the identical call repeats **`>= 3` times**, halt the loop and surface structured failure / escalation (`FM-1.3`).
6. **Immutable `DO_NOT` Policy Proxy & HITL Gate:** Validate every tool call against an out-of-band role allowlist and policy rule engine. Any tool that mutates external state (`mutates_state=True`) requires a verified out-of-band **HITL approval token** or deterministic idempotency policy (see `security` for full capability & OWASP `ASI01`–`ASI10` hardening).

### Copy-Ready Bounded Agent Loop Skeleton (Python)

```python
import hashlib, json, time
from collections import Counter
from dataclasses import dataclass

@dataclass(frozen=True)
class AgentBudget:
    max_steps: int = 20          # Hard ceiling <= 30
    max_tokens: int = 120_000
    max_usd: float = 0.50
    wall_timeout_s: float = 90.0
    max_identical_tool_calls: int = 3

def tool_call_hash(name: str, args: dict) -> str:
    canonical = json.dumps({"n": name, "a": args}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

def run_bounded_agent(step_fn, execute_tool, allowlist: set[str], mutating_tools: set[str],
                      verify_outcome, budget: AgentBudget, approval_fn=None) -> dict:
    t0 = time.monotonic()
    cum_tokens, cum_usd = 0, 0.0
    seen_hashes: Counter[str] = Counter()

    for step in range(1, budget.max_steps + 1):
        if time.monotonic() - t0 > budget.wall_timeout_s:
            return {"status": "ABORT_TIMEOUT", "step": step}
        if cum_tokens >= budget.max_tokens or cum_usd >= budget.max_usd:
            return {"status": "ABORT_BUDGET", "step": step, "usd": round(cum_usd, 4)}

        turn = step_fn(step)  # returns {usage_tokens, cost_usd, done, tool_call?, response?}
        cum_tokens += turn["usage_tokens"]
        cum_usd += turn["cost_usd"]

        if turn.get("done"):
            r_action, r_output = verify_outcome(turn["response"])  # r = r_action * r_output
            if r_action and r_output:
                return {"status": "SUCCESS", "step": step, "usd": round(cum_usd, 4)}
            # Reject premature completion (FM-3.1); feed deterministic verification failure back
            continue

        call = turn["tool_call"]
        if call["name"] not in allowlist:
            return {"status": "ABORT_POLICY_DENIED", "tool": call["name"]}

        h = tool_call_hash(call["name"], call["args"])
        seen_hashes[h] += 1
        if seen_hashes[h] >= budget.max_identical_tool_calls:
            return {"status": "ABORT_LOOP_BREAKER", "tool": call["name"], "step": step}

        if call["name"] in mutating_tools:
            if approval_fn is None or not approval_fn(call["name"], call["args"]):
                return {"status": "ABORT_HITL_REJECTED", "tool": call["name"]}

        execute_tool(call["name"], call["args"])  # keep concise error tracebacks in history

    return {"status": "ABORT_MAX_STEPS", "step": budget.max_steps, "usd": round(cum_usd, 4)}
```

---

## 5. Ground-Truth Outcome Verification (`r_action * r_output`)

Never allow an agent to self-certify task completion:
- Compute composite binary reward $r = r_{\text{action}} \times r_{\text{output}} \in \{0, 1\}$, where:
  - **$r_{\text{action}} = 1$** iff deterministic assertion functions confirm actual database rows, files, or external API state match ground truth after initialization and execution.
  - **$r_{\text{output}} = 1$** iff the final user response includes every required verifiable fact/value without policy violations.
- Gate unattended production rollout on **multi-trial `pass^k` (`k >= 5`)** using `scripts/eval_scorecard.py`, NOT single-run success.
