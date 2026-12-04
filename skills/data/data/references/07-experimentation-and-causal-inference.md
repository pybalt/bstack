# Experimentation (A/B Testing), Statistical Inference & Causal Analysis

Distilled from `UC Berkeley Data 8`, `MIT 18.05`, `MIT 18.650`, and `Harvard CS109A`. Never report an experiment "win" or causal claim until passing these gates.

## 1. Pre-Launch Experiment Design Checklist

Before shipping any A/B test, declare all 5 in writing:
1. **Randomization Unit == Analysis Unit?** If you randomize by `user_id` but compute conversion per `page_view` or `session_id`, observations are correlated (violates independence → massively underestimates variance and produces fake `p < 0.01`!). Use **user-level aggregated metrics** or **cluster-robust / delta-method variance**.
2. **Primary OEC + Guardrail Metrics:** Pick **1** Overall Evaluation Criterion (OEC) for the ship decision plus explicit **guardrails** (latency `p99`, crash rate, refund/unsubscribe rate, revenue per user).
3. **Power & Minimum Detectable Effect (MDE):** Run `python3 scripts/experiment_audit.py ab ...` BEFORE launch to verify required sample size per arm (standard: $\alpha = 0.05$, power $1-\beta = 0.80$). Underpowered tests waste weeks and inflate winner's curse (exaggerated effect sizes on lucky runs).
4. **Full Business Cycle Horizon:** Run at least **7–14 complete days** to cover weekday/weekend seasonality and let novelty/primacy effects settle.
5. **Pre-Experiment Bias Check (A/A or CUPED):** Verify pre-period balance between control and treatment; use pre-experiment covariate adjustment (**CUPED**) to shrink variance cleanly without changing the estimand.

## 2. Readout Integrity Gate (5 Mandatory Checks Before Reading Lift)

| Check | What Goes Wrong If Skipped | Action / Tool |
| :--- | :--- | :--- |
| **1. Sample Ratio Mismatch (SRM)** | A 50/50 split landing `50.8% / 49.2%` (`p < 0.001`) proves broken bucketing, bot skew, redirect drop-off, or telemetry loss — **every metric readout is invalid!** | Run `python3 scripts/experiment_audit.py srm --observed <c>,<t>` FIRST; **hard-stop analysis on SRM fail** |
| **2. Peeking / Optional Stopping** | Checking p-values daily and stopping the moment `p < 0.05` inflates true false-positive rate from `5%` to `25–35%+` | Enforce pre-committed fixed sample horizon, OR use explicit sequential testing (`alpha spending` / always-valid p-values) |
| **3. Multiple Testing / Segment Dredging** | Slicing by 20 countries/devices until one hits `p = 0.03` finds pure noise | Apply **Benjamini-Hochberg FDR** (`python3 scripts/experiment_audit.py fdr`) or Bonferroni; treat un-registered slice findings as hypotheses for a *new* test |
| **4. SUTVA / Network Interference** | In marketplaces (drivers/riders, doctors/patients, auctions) or social graphs, treating Group A steals supply/attention from Control Group B, **doubling apparent lift** | Switch from user randomization to **geo-cluster randomization** or **time-based switchback designs** |
| **5. Ratio Metrics & Outliers** | Mean revenue/clicks can be hijacked by 3 whale bots; ratio metrics (`clicks / impressions`) violate simple t-test variance | Winsorize/cap extreme outliers pre-registered, inspect Median/Bootstrap CI, use delta method for ratios |

## 3. Frequentist vs Bayesian Interpretation Discipline (`MIT 18.05`)

- **Do NOT misread p-values:** $p = 0.03$ is $P(\text{data this extreme} \mid H_0\text{ true})$ — it is **NOT** a 97% probability that Treatment is better!
- **Statistical ≠ Practical Significance:** With 5M users, a `+0.02%` lift yields $p < 10^{-6}$ while being financially worthless. Always report **point estimate + 95% confidence (or Bayesian credible) interval + business impact vs MDE**.
- **Bayesian Updating (`MIT 18.05`):** Particularly valuable for low-volume / sequential business decisions where prior rates are informative (e.g., Beta-Binomial conjugate prior for conversion); always document the chosen prior and verify sensitivity against a weakly informative prior.

## 4. Observational & Causal Inference (When You Cannot Run an A/B Test)

Predictive correlation does **not** answer *"What happens if we intervene?"*:
- **Watch 3 structural traps:**
  1. **Confounding:** Hidden variable $Z$ causes both treatment $T$ and outcome $Y$ (e.g., power users adopt Feature X AND retain better).
  2. **Collider Bias:** Conditioning on a *common effect* of $T$ and $Y$ (e.g., analyzing only paying customers or hospitalized patients) **creates** spurious correlation out of thin air! Never blindly control for post-treatment variables.
  3. **Reverse Causality / Selection:** Users upgrade *because* they hit a usage limit, not vice versa.
- **Quasi-Experimental Method Selector:**
  - **Difference-in-Differences (DiD):** Policy/feature rolled out to one region/cohort over time -> **MUST test parallel pre-trends** before treatment!
  - **Propensity Score / IPW / Matching:** Observable confounders only -> **MUST verify covariate balance (`SMD < 0.1`) AND overlap/positivity** (trim/inspect extreme propensities `< 0.05` or `> 0.95` blowing up weights).
  - **Regression Discontinuity (RDD):** Sharp eligibility cutoff (e.g., credit score `>= 700`) -> run a **McCrary density / bunching test** right at the threshold to verify subjects cannot game eligibility.
  - **Instrumental Variables (IV):** Unobserved confounding with an exogenous shock affecting $Y$ *only* through $T$ -> verify instrument strength (**first-stage F-statistic `> 10`**; weak instruments amplify bias).
- Always state **untestable identifying assumptions** explicitly next to any causal estimate.

## 5. Deterministic CLI Cookbook & Variance-Reduction Formulas

```sh
# 1. Mandatory SRM Gate FIRST (exit 1 on SRM fail — blocks readout)
python3 scripts/experiment_audit.py srm --observed 50120,49100 --expected 0.5,0.5 --alpha 0.001

# 2. Full A/B readout with built-in SRM gate, 95% CI, relative lift, and MDE required sample size
python3 scripts/experiment_audit.py ab --c-n 25000 --c-conv 1250 --t-n 25040 --t-conv 1390 --mde 0.005

# 3. Multi-metric / multi-segment Benjamini-Hochberg FDR + Bonferroni correction
python3 scripts/experiment_audit.py fdr --pvals 0.001,0.012,0.038,0.049,0.22,0.61 --alpha 0.05
```

### CUPED Variance Reduction & Delta-Method Ratio Variance
- **CUPED (Controlled-experiment Using Pre-Experiment Data):** given pre-period covariate $X_i$ (e.g., user's prior 14-day spend) and post-period metric $Y_i$, compute pooled $\hat{\theta} = \frac{\text{Cov}(Y, X)}{\text{Var}(X)}$ across both arms and analyze $Y_i^{\text{cuped}} = Y_i - \hat{\theta}(X_i - \bar{X})$. Variance shrinks by $(1 - \rho_{XY}^2)$ (often `20–50%` smaller required sample size) with zero bias when $X$ is strictly pre-randomization!
- **Ratio Metrics (`clicks / impressions`, `revenue / orders`) Randomized by User:** aggregate numerator $N_u$ and denominator $D_u$ to the **randomization unit** (`user_id`), compute $\hat{R} = \bar{N}/\bar{D}$, and linearize per user via the Delta Method:
  $$Z_u = N_u - \hat{R} \cdot D_u \quad\Longrightarrow\quad \text{Var}(\hat{R}) \approx \frac{\text{Var}(Z_u)}{n \cdot \bar{D}^2}$$
  Run standard two-sample Welch t-test on $Z_u / \bar{D}$ (never treat individual clicks or pageviews as independent!).
- **Bayesian Beta-Binomial Update (Low-Volume Conversion):** with prior $\text{Beta}(\alpha_0, \beta_0)$ (e.g., weakly informative $\alpha_0 = 1, \beta_0 = 1$), observing $k$ conversions in $n$ trials yields exact posterior $\text{Beta}(\alpha_0 + k, \beta_0 + n - k)$; estimate $P(\text{Treatment} > \text{Control})$ and expected loss via Monte Carlo draws from both posteriors.
