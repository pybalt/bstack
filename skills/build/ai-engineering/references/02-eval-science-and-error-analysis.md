# 02 — Eval Science, Error Analysis & Calibrated Judges

## 1. The Error-Analysis-First Loop

Allocate **`60%–80%`** of AI development effort to error analysis and evaluation. LLMs have an infinite surface area for potential failures — never write evaluators for imagined errors, and never rely on generic off-the-shelf metrics (`"helpfulness 1–5"`, `"generic hallucination score"`), which miss application-specific failures.

### Mandatory 5-Step Protocol

1. **Collect a Working Pool (`~100` diverse traces):** Sample real staging/production inputs covering core user journeys, edge cases, and high-value slices.
2. **Human Open Coding (`>= 30` traces first):** A domain expert inspects at least **`30–50` raw traces manually** BEFORE letting any LLM summarize or propose categories. Write free-form notes identifying the **first upstream failure** observed in each failing trace.
3. **Reach Theoretical Saturation (`~100` traces):** Continue open-coding until new traces stop surfacing new failure categories (typically `~100` traces).
4. **Axial Coding (Cluster into Orthogonal Modes):** Group raw notes into crisp, non-overlapping failure modes (e.g., `hallucinated_order_id`, `missed_refund_cutoff_policy`, `missing_citation`). An LLM may assist clustering **only after** human open coding (`30–50` traces); a human MUST manually validate and refine every cluster because LLMs overlook subtle failures and misclassify taxonomies.
5. **Fix Obvious Bugs First, Automate Persistent Ones:** Fix trivial prompt/code bugs discovered during open coding immediately. Build automated evaluators only for **persistent, high-frequency, or high-severity failure modes**, prioritizing deterministic assertions before LLM judges.

### Single Domain Expert ("Benevolent Dictator") & Review Ergonomics

- **Do NOT outsource annotation:** External annotators lack unspoken product context, causing severe tacit-knowledge loss and inter-annotator conflict. Appoint **one internal principal domain expert** as the "benevolent dictator" (tie-breaker of ground truth) to maintain consistency; if multiple internal raters label, iterate definitions via Inter-Annotator Agreement (IAA) until **`kappa >= 0.88`**.
- **Optimize the human trace-review UI:**
  - Render outputs in their **native user format** (render emails as emails, syntax-highlight code, render tables).
  - Keep input, context, tool calls, and output on **one screen** with expandable panels for secondary metadata.
  - Provide **keyboard shortcuts** to label `PASS`/`FAIL` and save notes without reaching for the mouse.
  - Require **true bulk export APIs** from any tracing/eval platform; avoid tools forcing timeout-prone paginated exports across thousands of traces.

---

## 2. Binary `{PASS, FAIL}` Rubrics (Ban Likert Scales)

- **Strictly ban 1–5 or 1–10 Likert scales** in both human labeling and LLM judges. Likert scales induce mid-scale clustering, endless subjective debates over `3` vs `4`, unactionable aggregate averages, and inflated sample-size requirements.
- **Use strict binary `{PASS, FAIL}` per orthogonal failure mode** (1 evaluator = 1 failure category; never a monolithic multi-criterion judge prompt).
- **Measure gradual progress with binary sub-checks:** Instead of rating completeness `1–5`, define explicit binary criteria and count satisfied checks (e.g., `4 of 5` required facts present, or separate binary checks per required constraint).
- **Build datasets properly:**
  - **Code-based (L1) evals:** Include explicit `PASS` and `FAIL` unit examples for every condition, continuously adding edge cases discovered during error analysis.
  - **Subjective LLM-judge (L2) evals:** Curate **`100–200` human-labeled examples per failure mode**, split cleanly into **`train`** (few-shot exemplars), **`dev`** (prompt iteration), and untouched **`test`** (final calibration metrics) to prevent judge overfitting.

---

## 3. Eval Pyramid & Dual Test Suites

| Tier | Grader Type | Scope & Cost | Mandatory Invariant |
| :--- | :--- | :--- | :--- |
| **L1 (Base)** | **Deterministic Code** | JSON schema, AST/unit tests, regex, DB/file state diffs, tool-call bounds, latency/cost (`0` variance) | Run 100% of CI cases here first; never pay an LLM judge for deterministic checks |
| **L2 (Middle)** | **Calibrated Binary Judge** | Semantic faithfulness, policy adherence, tone, completeness (1 dedicated judge per failure mode) | Cross-family model; evidence-before-verdict schema; swap-invariant; calibrated to `kappa >= 0.70`, `TPR/TNR >= 0.85` |
| **L3 (Apex)** | **Human Expert Audit** | Initial open/axial coding (`30–100` traces) + periodic drift audits on sampled prod traces & model bumps | Mandatory re-audit whenever provider bumps model snapshot or domain distribution shifts |

### Separate Capability vs Regression Suites

- **Capability Evals:** Hard tasks starting at `10%–30%` pass rate used to climb quality hills. **Retire or graduate** tasks once they saturate (`>= 95%`) to avoid Goodharting a stale benchmark.
- **Regression Evals:** Small, purpose-built curated dataset (**`100+` examples**) targeting `~100%` pass rate and running as a blocking CI gate on every prompt, tool, or model change.
- **Holdout Protection:** Keep an untouched rotating holdout set isolated from prompt iteration so optimization cannot overfit to frozen judge quirks.

---

## 4. Calibrating LLM-as-a-Judge & Rogan-Gladen Bias Correction

Treat every LLM judge as a noisy binary classifier with measurable error rates — **never report raw judge pass rate or raw `% agreement`** (under a `95%` pass base rate, a broken judge predicting `"PASS"` unconditionally achieves `95%` raw agreement with `TNR = 0`).

### Structural Bias Controls

1. **Cross-Family Requirement:** Never rely solely on the same model family to grade its own outputs (perplexity-linked **self-preference bias** inflates own-family scores). Use an independent model family as judge.
2. **Swap Invariance (Pairwise):** Run every pairwise evaluation in both `(A, B)` and `(B, A)` slot orders to defeat **position bias**; mark order-flips as `TIE` / abstain.
3. **Anti-Verbosity Rubric:** Explicitly instruct judges to penalize fluff and reward concise correctness to defeat **verbosity bias**.
4. **Scoped Trace Context:** Avoid feeding full raw multi-turn traces into every judge (causes **judge context rot** and overflows context windows on long-running agents). Pass only relevant evidence slices or equip long-trace judges with a scoped trace-search tool.

### Calibration Metrics & Ship Gates

Evaluate the judge against the held-out human-labeled `test` set (`TP`: human=1 & judge=1, `FN`: human=1 & judge=0, `TN`: human=0 & judge=0, `FP`: human=0 & judge=1):

$$\text{TPR} = \frac{TP}{TP + FN}, \qquad \text{TNR} = \frac{TN}{TN + FP}, \qquad J = \text{TPR} + \text{TNR} - 1$$

$$\kappa = \frac{p_o - p_e}{1 - p_e}, \qquad p_o = \frac{TP+TN}{N}, \qquad p_e = \frac{(TP+FP)(TP+FN) + (FN+TN)(FP+TN)}{N^2}$$

- **Calibration Ship Gates:**
  - **Cohen's $\kappa \ge 0.70$** (hard reject `< 0.60`; strong benchmark `>= 0.77–0.80`; use **Krippendorff's $\alpha$** for multi-rater or incomplete panels).
  - **$\text{TPR} \ge 0.85$** and **$\text{TNR} \ge 0.85$** (minimum safety floor `0.80`; Youden's $J \ge 0.70$).
  - If $J \le 0$ or either class is missing in the calibration set, **halt immediately** (degenerate/inverted judge).

### Rogan-Gladen True Pass Rate & Joint Bootstrap 95% CI

Given observed judge pass rate $\hat{q}$ on unlabeled eval or production runs, recover the unbiased true pass rate $\hat{\theta}$:

$$\hat{\theta} = \operatorname{clip}_{[0, 1]}\!\left(\frac{\hat{q} + \text{TNR} - 1}{\text{TPR} + \text{TNR} - 1}\right)$$

- **Propagate both sources of uncertainty:** Compute the **95% CI via seeded joint bootstrap** (`B >= 1000`): in every bootstrap iteration, resample the eval traces (size $n$) AND the human calibration gold set (size $m$) with replacement, recompute $\hat{\theta}_b$, and take the `2.5%` / `97.5%` quantiles.
- **Calibrated Abstention:** Do not declare a prompt/model winner when two candidates' bootstrap CIs overlap within sampling noise.

---

## 5. Outcomes + Transcripts & Unbiased `pass^k` Reliability

### Grade BOTH Ground-Truth Outcomes AND Transcripts

- **Satisfaction != Task Success:** Grading only conversational polish or simulated user satisfaction exhibits a **`> 57%` false-accept rate** when underlying database/filesystem/API state actually failed (agents frequently claim success after partial or failed tool calls).
- **Composite Ground-Truth Reward (`tau-bench`):** Assert real environment end-state alongside required user communication:
  $$r = r_{\text{action}} \times r_{\text{output}} \in \{0, 1\}$$
- **Transcript Assertions:** Inspect the full trajectory for illegal tool invocations, hallucinated IDs, loop thrashing, policy bypasses, and reward hacking.

### Unbiased `pass@k` vs `pass^k`

Single-run pass rates mask catastrophic reliability collapse under multi-turn stochasticity (`tau-bench` demonstrates `< 50%` `pass^1` collapsing to `< 25%` `pass^8`; even a `90%` per-step agent succeeds only $0.9^5 = 59.0\%$ across 5 steps and $34.9\%$ across 10 steps).

Run at least **`n >= 3` trials per task** (`n >= 5` for production reliability gating; set **agent temperature `0.0`** and **user-simulator temperature `1.0`** to test stability against realistic user variation). For each task $i$ with $n_i \ge k$ trials and $c_i$ passes:

$$\text{pass}@k_i = 1 - \frac{\binom{n_i - c_i}{k}}{\binom{n_i}{k}} \quad (\text{at least 1 of } k \text{ succeeds})$$

$$\text{pass}^k_i = \frac{\binom{c_i}{k}}{\binom{n_i}{k}} \quad (\text{all } k \text{ independent trials succeed})$$

- **Use `pass@k`** ONLY for interactive human-in-the-loop generation where the user picks 1 winning candidate (e.g., code drafts).
- **Gate unattended automation strictly on `pass^k` (`k >= 5`).** Never allow a high `pass@5` to mask a collapsed `pass^5`.

---

## 6. Inline Guardrails vs Async Evaluators & Online Monitoring

| Dimension | Inline Guardrails | Async Evaluators |
| :--- | :--- | :--- |
| **Execution Path** | Synchronous (or optimistic parallel cancel) before user sees output | Post-response / offline batch on logged traces |
| **Latency Budget** | **Few milliseconds** (`< 5ms` deterministic regex/schema/PII) | Seconds to minutes (zero user TTFT impact) |
| **False-Positive Policy** | **Every false positive is a production bug** — keep rules conservative, versioned, logged, and rate-monitored | Tuned to domain cost trade-off (catching rare failures increases false alarms; balance explicitly) |
| **Role** | Hard safety, PII, schema, and policy containment | Subjective quality monitoring (faithfulness, completeness), Rogan-Gladen trend tracking |

### Online Trace Sampling Strategy

Live production traces lack gold reference outputs — monitor them with calibrated L2 judges + bootstrap CIs using a **two-stream sampling policy**:
1. **Targeted sampling** for rare failures: pull traces matching high-signal heuristics (unusually long traces, high retry counts, specific tool chains, explicit user corrections, known edge-case input patterns).
2. **Random baseline traces in EVERY batch:** Always include an unbiased random sample so you continuously discover **unknown-unknown failure modes** that existing heuristics do not describe.

### Running the Deterministic Eval Gate

Use `assets/eval-rubric-template.md` to author each binary rubric and calibration log, then gate every release with `scripts/eval_scorecard.py`:

```bash
python3 scripts/eval_scorecard.py \
  --runs runs.jsonl \
  --baseline baseline.jsonl \
  --judge-cal judge_gold.jsonl \
  --k 5 \
  --min-pass-rate 0.90 \
  --min-pass-pow-k 0.70 \
  --min-kappa 0.70 --min-tpr 0.85 --min-tnr 0.85 \
  --max-slice-drop 0.05 --max-cost-ratio 1.25 \
  --seed 42
```

- Exit `0`: All quality, calibration, slice-regression, and unit-cost gates pass.
- Exit `1`: Blocking gate failure (uncalibrated judge, `pass^k` collapse, hidden slice drop `> 5%`, or cost-per-success spike).
- Exit `2`: Malformed input, insufficient trials (`1 < max_trials < k`), or degenerate calibration set (`J <= 0` or missing class).
