# Optimization, Simulation & MLOps Production Systems

Distilled from `MIT 15.053`, `MIT 15.071`, `MIT 6.262`, `Stanford EE364a`, and `Stanford CS329S`.

## 1. Predict-then-Optimize: When NOT to Use Machine Learning

Before reaching for ML or ad-hoc heuristics, check whether the core problem is **constrained decision-making** (resource allocation, shift/OR scheduling, vehicle routing, inventory replenishment, ad budget pacing, pricing under capacity limits):

| Problem Shape | Right Mathematical Tool | Why It Beats Pure ML / Heuristics |
| :--- | :--- | :--- |
| Continuous decisions + linear objective & hard constraints | **Linear Programming (LP)** (`HiGHS`, `OR-Tools`, `SciPy`) | Guaranteed global optimum + **shadow prices** (exact marginal dollar value of relaxing each bottleneck constraint!) |
| Discrete yes/no, routing, scheduling, assignment constraints | **Mixed-Integer Programming (MIP)** (`Branch & Bound` / `Cutting Planes`, `OR-Tools CP-SAT`) | Enforces 100% hard feasibility and gives provable optimality gap (`MIP gap`) |
| Smooth convex objective (regularized fit, portfolio variance, resource fairness) | **Convex Optimization (QP / SOCP / SDP via `CVXPY`)** (`Stanford EE364a`) | Any local optimum is globally optimal; check convexity & KKT conditions before custom non-convex solvers |
| Uncertain parameters feeding a constrained plan | **Predict-then-Optimize / Chance-Constrained / Monte Carlo** | Use ML to forecast demand/cost distributions, then pass them into an optimizer or robust/stochastic solver — never train a black-box model to guess feasible schedules! |
| Service capacity, worker pools, queues, SLA tail latency | **Queueing Theory (`MIT 6.262`: Little's Law & $M/G/1$)** | $L = \lambda W$; wait time scales nonlinearly as $\propto \frac{\rho}{1-\rho}$ — running a DB, API, or clinic at `> 80–85%` utilization triggers exponential queue explosions under variance |

### Queueing Utilization Cliff & Quick LP Formulation (`SciPy HiGHS`)

| Server / Pool Utilization ($\rho$) | Wait Multiplier $\frac{\rho}{1-\rho}$ | Operational Regime |
| :---: | :---: | :--- |
| `50%` (`0.50`) | `1.0×` | Comfortable headroom for bursty traffic |
| `70%` (`0.70`) | `2.3×` | Healthy steady-state target for DBs / workers |
| `80%` (`0.80`) | `4.0×` | Warning threshold — autoscale before crossing |
| `90%` (`0.90`) | `9.0×` | Tail-latency (`p99`) degradation & retry storms |
| `95%` (`0.95`) | `19.0×` | Saturation cliff — minor arrival spikes trigger timeouts |

```python
# Predict-then-Optimize LP skeleton (SciPy HiGHS): minimize cost subject to capacity & demand
from scipy.optimize import linprog

# Decision vars x >= 0 (e.g., units allocated per channel); c = predicted unit costs
res = linprog(c=unit_costs, A_ub=capacity_matrix, b_ub=capacity_limits, A_eq=demand_matrix, b_eq=demand_targets, method="highs")
assert res.success, f"Infeasible plan: {res.message}"
# res.ineqlin.marginals gives exact SHADOW PRICES (marginal $ saved per +1 unit of bottleneck capacity!)
```

## 2. MLOps & Production Serving Edges (`Stanford CS329S`)

### Eliminate Training-Serving Skew (The #1 Prod ML Failure)
- **Root cause:** Features computed in offline Python/SQL notebooks subtly diverge from real-time serving code (different null fill, rounding, timezone, tokenizer, or aggregation window).
- **Fixes:**
  1. Share a **single feature definition / transformation library** (or Feature Store) across batch training and online serving.
  2. **Log online feature vectors verbatim at inference time** and train future versions on logged serving features (guarantees zero offline-online computation skew and automatic point-in-time correctness!).
  3. Add automated **parity unit tests** asserting offline transform output == online transform output on identical golden fixtures.

### Safe Rollout Progression (Never Deploy Directly to 100% Traffic)
1. **Offline Slice Gate:** Pass global metrics, calibration, AND critical-slice thresholds (worst-group performance, cold-start, empty/malformed inputs).
2. **Shadow Deployment:** Mirror live prod traffic to the new model without affecting users; verify **`p99` latency**, memory/CPU ceiling, null/error rates, and prediction distribution parity vs champion.
3. **Canary / Online A/B Rollout:** Shift `1% → 10% → 50% → 100%` with automated **rollback triggers** tied to online business & latency guardrails — offline AUC gains frequently fail to lift online business KPIs!

### Monitor the 3 Distinct Production Drifts & Feedback Loops

| Drift Type | Formal Meaning | When Detectable | Recommended Telemetry |
| :--- | :--- | :--- | :--- |
| **Covariate Shift** | Input feature distribution $P(X)$ changes | **Immediately** (no labels needed) | Feature null spikes, out-of-range rates, **PSI / KS / MAD shift** (`scripts/experiment_audit.py drift`) |
| **Label Shift** | Target base rate $P(Y)$ changes (e.g., sudden fraud wave) | Prediction output proxy immediately; exact on label arrival | Monitor predicted score distribution + calibration rate when labels land |
| **Concept Drift** | True relationship $P(Y \mid X)$ changes (user behavior shifts) | **Only after ground truth arrives** (watch delayed labels!) | Rolling online precision/recall/RMSE by cohort + champion/challenger shadow checks |

- **Degenerate Feedback Loops:** In credit, fraud, content moderation, and RecSys, you **only observe outcomes on items the model accepted/showed** (rejected applicants never reveal whether they would have paid!). Reserve a small randomized **exploration / control holdout slice** (`1–5%`) or audit sample so retraining data does not go blind.
- **Serving Latency & Reproducibility:** Always budget **`p99` tail latency** (not mean!) under peak load; weigh batch pre-computation, quantization, distillation, or caching before scaling GPU instances. Pin every deployed artifact with `(dataset_snapshot_hash, feature_schema_v, code_git_sha, model_artifact_sha256)` for instant rollback and auditability.
