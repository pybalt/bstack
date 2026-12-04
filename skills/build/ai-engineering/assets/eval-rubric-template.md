# Binary Eval Rubric & Judge Calibration Template

Copy this template per **single orthogonal failure mode** derived from bottom-up error analysis. Never bundle multiple failure modes or use 1–5 Likert scales.

---

## 1. Open & Axial Coding Trace Log (Complete `>= 30` Traces Manually First)

- **Principal Domain Expert ("Benevolent Dictator"):** `<name / role>`
- **Working Pool Size:** `<target ~100 diverse traces; stop at theoretical saturation>`
- **Sampling Mix:** `<targeted failure signals + mandatory random baseline slice>`

| `trace_id` | `slice` | `first_failure_note` (free-form open code) | `axial_failure_mode` | `severity` (`P0/P1/P2`) |
| :--- | :--- | :--- | :--- | :--- |
| `tr_001` | `refunds` | Cited 30-day policy instead of 14-day digital goods cutoff | `policy_cutoff_mismatch` | `P0` |
| `tr_002` | `refunds` | Claimed refund issued, but DB status remained `open` | `outcome_state_mismatch` | `P0` |
| `tr_003` | `billing` | Passed invented `order_id` not present in lookup response | `hallucinated_entity_id` | `P1` |

> **Gate:** Fix obvious prompt/code bugs directly. Build an L2 LLM judge **only** for persistent subjective failure modes that deterministic L1 assertions cannot catch.

---

## 2. Single-Failure-Mode Binary Rubric (`{PASS, FAIL}`)

- **Failure Mode ID:** `<e.g., policy_cutoff_mismatch>`
- **Grader Tier:** `L2 — Calibrated Cross-Family Binary Judge`
- **System Under Test Model:** `<model_family_A / snapshot>`
- **Judge Model (MUST be independent family):** `<model_family_B / snapshot>`
- **Dataset Split (`100–200` total domain-expert labels):** `train=<N>` (exemplars) / `dev=<N>` (prompt tuning) / `test=<N>` (untouched calibration)

### Decision Boundary

- **`PASS`:** `<Concrete, observable, falsifiable condition required to pass.>`
- **`FAIL`:** `<Concrete violation(s) that trigger FAIL; zero partial credit.>`
- **Explicit Exclusions (Do NOT penalize here):** `<List unrelated issues owned by other rubrics, e.g., tone or minor formatting.>`
- **Anti-Verbosity Rule:** Longer responses do NOT earn credit; penalize unsupported filler claims.

### Worked Calibration Examples (`train` split)

| Example ID | Input / Evidence Excerpt | Model Output Excerpt | Gold Label | Exact Rationale |
| :--- | :--- | :--- | :--- | :--- |
| `ex_pass_1` | `<scoped evidence>` | `<concise valid answer>` | `PASS` | `<grounded fact matches policy>` |
| `ex_fail_1` | `<scoped evidence>` | `<plausible violation>` | `FAIL` | `<violates explicit boundary>` |
| `ex_edge_1` | `<ambiguous edge case>` | `<proper abstention>` | `PASS` | `<correctly abstains instead of guessing>` |

---

## 3. Cross-Family Binary Judge Prompt Template

> **Invariants:** (1) Pass ONLY scoped evidence (prevent judge context rot); (2) ALWAYS declare `evidence_quote` and `reason` BEFORE `verdict` (prevent autoregressive answer-first collapse); (3) For pairwise comparisons, execute `(A, B)` AND `(B, A)` and mark order-flips as `TIE` / abstain.

```text
SYSTEM:
You are a strict binary auditor evaluating ONE criterion: <FAILURE_MODE_ID>.
Ignore style, politeness, and length. Longer answers are NOT better.
Grade strictly against the rubric below using ONLY the provided evidence.

RUBRIC:
- PASS: <exact PASS definition>
- FAIL: <exact FAIL definition>
- Ignore: <explicit exclusions>

Return valid JSON matching this exact key order (evidence and reason MUST precede verdict):
{
  "evidence_quote": "verbatim span from the trace or ground-truth policy supporting your decision",
  "reason": "concise 1-3 sentence justification mapping the quote to the rubric",
  "verdict": "PASS" | "FAIL"
}

USER:
<SCOPED_INPUT_AND_POLICY_CONTEXT>
<SYSTEM_OUTPUT_OR_TARGET_STEP>
```

---

## 4. Human-Judge Calibration Sign-Off (`test` split)

Record confusion matrix on the untouched `test` calibration split (`TP`: human=`PASS` & judge=`PASS`, `FN`: human=`PASS` & judge=`FAIL`, `TN`: human=`FAIL` & judge=`FAIL`, `FP`: human=`FAIL` & judge=`PASS`):

| Metric | Value | Ship Gate | Status |
| :--- | :--- | :--- | :--- |
| Calibration `N` (`test` split) | `<N>` | Balanced enough for both classes (`TP+FN > 0`, `TN+FP > 0`) | `[ ]` |
| **TPR (Sensitivity)** `TP / (TP + FN)` | `<0.xx>` | **`>= 0.85`** (hard floor `0.80`) | `[ ]` |
| **TNR (Specificity)** `TN / (TN + FP)` | `<0.xx>` | **`>= 0.85`** (hard floor `0.80`) | `[ ]` |
| **Youden's `J`** `TPR + TNR - 1` | `<0.xx>` | **`>= 0.70`** (`<= 0` = degenerate/reject) | `[ ]` |
| **Cohen's `kappa`** `(p_o - p_e) / (1 - p_e)` | `<0.xx>` | **`>= 0.70`** (hard reject `< 0.60`) | `[ ]` |
| **Rogan-Gladen True Pass Rate** $\hat{\theta}$ | `<0.xx>` | Computed with seeded joint bootstrap 95% CI (`B >= 1000`) | `[ ]` |
| **Multi-Trial Reliability `pass^5`** | `<0.xx>` | Meets domain unattended automation threshold | `[ ]` |

### Mechanical Verification Command

```bash
python3 scripts/eval_scorecard.py \
  --runs runs.jsonl \
  --baseline baseline.jsonl \
  --judge-cal judge_test_calibration.jsonl \
  --k 5 \
  --min-pass-rate 0.90 \
  --min-pass-pow-k 0.70 \
  --min-kappa 0.70 --min-tpr 0.85 --min-tnr 0.85 \
  --max-slice-drop 0.05 --max-cost-ratio 1.25 \
  --seed 42
```

- Re-run calibration whenever the provider bumps either the system model snapshot or the judge model snapshot, or when monthly random-sample audits indicate drift.
