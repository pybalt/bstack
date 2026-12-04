#!/usr/bin/env python3
"""Deterministic statistical, A/B experimentation & robust drift auditor for the `data` skill.

Python 3 standard library only (zero external dependencies). Emits structured JSON to stdout
and exits with code 1 when a blocking integrity hazard is detected (SRM failure or severe drift).

Subcommands:
  srm   --observed 50120,49100 [--expected 0.5,0.5] [--alpha 0.001]
  ab    --c-n 10000 --c-conv 500 --t-n 10000 --t-conv 560 [--alpha 0.05] [--power 0.8] [--mde 0.01]
  fdr   --pvals 0.001,0.02,0.04,0.35 [--alpha 0.05]
  drift --baseline base.csv --current curr.csv --col amount [--psi-warn 0.1] [--psi-fail 0.25]
"""
import argparse
import csv
import json
import math
import statistics
import sys
from pathlib import Path


# ---------- Pure-stdlib statistical primitives ----------

def norm_cdf(z: float) -> float:
    return 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))


def norm_ppf(p: float) -> float:
    """Acklam-style rational approximation for standard normal inverse CDF (error < 1.15e-9)."""
    if not (0.0 < p < 1.0):
        raise ValueError("p must be strictly between 0 and 1")
    a = [-3.969683028665376e+01, 2.209460984245205e+02, -2.759285104469687e+02,
         1.383577518672690e+02, -3.066479806614716e+01, 2.506628277459239e+00]
    b = [-5.447609879822406e+01, 1.615858368580409e+02, -1.556989798598866e+02,
         6.680131188771972e+01, -1.328068155288572e+01]
    c = [-7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e+00,
         -2.549732539343734e+00, 4.374664141464968e+00, 2.938163982698783e+00]
    d = [7.784695709041462e-03, 3.224671290700398e-01, 2.445134137142996e+00,
         3.754408661907416e+00]
    plow, phigh = 0.02425, 1.0 - 0.02425
    if p < plow:
        q = math.sqrt(-2.0 * math.log(p))
        return (((((c[0]*q + c[1])*q + c[2])*q + c[3])*q + c[4])*q + c[5]) / \
               ((((d[0]*q + d[1])*q + d[2])*q + d[3])*q + 1.0)
    if p <= phigh:
        q = p - 0.5
        r = q * q
        return (((((a[0]*r + a[1])*r + a[2])*r + a[3])*r + a[4])*r + a[5])*q / \
               (((((b[0]*r + b[1])*r + b[2])*r + b[3])*r + b[4])*r + 1.0)
    q = math.sqrt(-2.0 * math.log(1.0 - p))
    return -(((((c[0]*q + c[1])*q + c[2])*q + c[3])*q + c[4])*q + c[5]) / \
            ((((d[0]*q + d[1])*q + d[2])*q + d[3])*q + 1.0)


def _gamma_p_series(a: float, x: float) -> float:
    ap = a
    summ = 1.0 / a
    delta = summ
    for _ in range(300):
        ap += 1.0
        delta *= x / ap
        summ += delta
        if abs(delta) < abs(summ) * 1e-13:
            break
    return summ * math.exp(-x + a * math.log(x) - math.lgamma(a))


def _gamma_q_cf(a: float, x: float) -> float:
    fpmin = 1e-300
    b = x + 1.0 - a
    c = 1.0 / fpmin
    d = 1.0 / b
    h = d
    for i in range(1, 300):
        an = -i * (i - a)
        b += 2.0
        d = an * d + b
        if abs(d) < fpmin:
            d = fpmin
        c = b + an / c
        if abs(c) < fpmin:
            c = fpmin
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < 1e-13:
            break
    return math.exp(-x + a * math.log(x) - math.lgamma(a)) * h


def chi2_sf(x: float, df: int) -> float:
    """Upper-tail survival function P(Chi2_df >= x) via regularized upper incomplete gamma Q(df/2, x/2)."""
    if x <= 0.0:
        return 1.0
    if df <= 0:
        raise ValueError("df must be positive")
    a = 0.5 * df
    z = 0.5 * x
    if z < a + 1.0:
        return max(0.0, min(1.0, 1.0 - _gamma_p_series(a, z)))
    return max(0.0, min(1.0, _gamma_q_cf(a, z)))


# ---------- Subcommands ----------

def cmd_srm(args: argparse.Namespace) -> int:
    observed = [float(x.strip()) for x in args.observed.split(",") if x.strip()]
    if len(observed) < 2 or any(v < 0 for v in observed):
        raise ValueError("observed must contain >= 2 non-negative counts")
    total = sum(observed)
    if total <= 0:
        raise ValueError("total observed count must be > 0")
    if args.expected:
        expected_props = [float(x.strip()) for x in args.expected.split(",") if x.strip()]
        if len(expected_props) != len(observed):
            raise ValueError("expected length must match observed length")
        prop_sum = sum(expected_props)
        expected_props = [p / prop_sum for p in expected_props]
    else:
        expected_props = [1.0 / len(observed)] * len(observed)

    expected_counts = [total * p for p in expected_props]
    chi2 = sum(((o - e) ** 2) / e for o, e in zip(observed, expected_counts) if e > 0)
    df = len(observed) - 1
    pval = chi2_sf(chi2, df)
    srm_fail = pval < args.alpha

    out = {
        "check": "srm",
        "status": "FAIL_SRM_DETECTED" if srm_fail else "PASS",
        "total": int(total) if total.is_integer() else total,
        "observed": observed,
        "expected_counts": [round(e, 2) for e in expected_counts],
        "observed_ratios": [round(o / total, 6) for o in observed],
        "chi2_stat": round(chi2, 6),
        "df": df,
        "p_value": pval,
        "alpha": args.alpha,
        "verdict": "STOP: Randomization/logging mismatch detected — do NOT trust experiment lift." if srm_fail else "Allocation matches expected split.",
    }
    print(json.dumps(out, indent=2))
    return 1 if srm_fail else 0


def cmd_ab(args: argparse.Namespace) -> int:
    cn, cc, tn, tc = args.c_n, args.c_conv, args.t_n, args.t_conv
    if min(cn, tn) <= 0 or cc < 0 or tc < 0 or cc > cn or tc > tn:
        raise ValueError("Invalid control/treatment counts")
    p_c = cc / cn
    p_t = tc / tn
    abs_lift = p_t - p_c
    rel_lift = (abs_lift / p_c) if p_c > 0 else None

    # First check SRM against expected split
    srm_exp = [0.5, 0.5]
    if args.split:
        parts = [float(x) for x in args.split.split(",")]
        srm_exp = [parts[0] / sum(parts), parts[1] / sum(parts)]
    total = cn + tn
    chi2_srm = ((cn - total * srm_exp[0]) ** 2) / (total * srm_exp[0]) + \
               ((tn - total * srm_exp[1]) ** 2) / (total * srm_exp[1])
    srm_p = chi2_sf(chi2_srm, 1)
    srm_fail = srm_p < args.srm_alpha

    # Two-proportion z-test (pooled SE for p-value, unpooled SE for CI)
    p_pool = (cc + tc) / total
    se_pool = math.sqrt(max(1e-18, p_pool * (1.0 - p_pool) * (1.0 / cn + 1.0 / tn)))
    z_stat = abs_lift / se_pool
    p_val = 2.0 * (1.0 - norm_cdf(abs(z_stat)))

    se_unpooled = math.sqrt(max(1e-18, p_c * (1.0 - p_c) / cn + p_t * (1.0 - p_t) / tn))
    z_crit = norm_ppf(1.0 - args.alpha / 2.0)
    ci_low = abs_lift - z_crit * se_unpooled
    ci_high = abs_lift + z_crit * se_unpooled

    # Required sample size per arm for target MDE (absolute) or observed lift
    target_mde = args.mde if args.mde is not None else max(abs(abs_lift), 1e-4)
    z_beta = norm_ppf(args.power)
    p2 = min(0.999999, max(0.000001, p_c + target_mde))
    p_bar = 0.5 * (p_c + p2)
    req_n_per_arm = math.ceil(
        ((z_crit * math.sqrt(2 * p_bar * (1 - p_bar)) + z_beta * math.sqrt(p_c * (1 - p_c) + p2 * (1 - p2))) ** 2)
        / (target_mde ** 2)
    )

    out = {
        "check": "ab_two_proportion",
        "status": "BLOCKED_BY_SRM" if srm_fail else ("SIGNIFICANT" if p_val < args.alpha else "NOT_SIGNIFICANT"),
        "srm_gate": {
            "status": "FAIL" if srm_fail else "PASS",
            "chi2": round(chi2_srm, 6),
            "p_value": srm_p,
            "alpha": args.srm_alpha,
        },
        "control": {"n": cn, "conversions": cc, "rate": round(p_c, 6)},
        "treatment": {"n": tn, "conversions": tc, "rate": round(p_t, 6)},
        "abs_lift": round(abs_lift, 6),
        "rel_lift_pct": round(rel_lift * 100.0, 4) if rel_lift is not None else None,
        "ci_95_abs": [round(ci_low, 6), round(ci_high, 6)],
        "z_stat": round(z_stat, 6),
        "p_value": p_val,
        "alpha": args.alpha,
        "power_check": {
            "target_abs_mde": target_mde,
            "target_power": args.power,
            "required_n_per_arm": req_n_per_arm,
            "underpowered": min(cn, tn) < req_n_per_arm,
        },
    }
    print(json.dumps(out, indent=2))
    return 1 if srm_fail else 0


def cmd_fdr(args: argparse.Namespace) -> int:
    raw = [float(x.strip()) for x in args.pvals.split(",") if x.strip()]
    if not raw or any(not (0.0 <= p <= 1.0) for p in raw):
        raise ValueError("pvals must be comma-separated numbers in [0, 1]")
    m = len(raw)
    indexed = sorted(enumerate(raw), key=lambda t: t[1])
    bh_adj = [0.0] * m
    running_min = 1.0
    for rank_idx in range(m - 1, -1, -1):
        orig_idx, p = indexed[rank_idx]
        rank = rank_idx + 1
        adj = min(running_min, (p * m) / rank)
        running_min = min(1.0, adj)
        bh_adj[orig_idx] = running_min

    results = []
    for i, p in enumerate(raw):
        bonf = min(1.0, p * m)
        results.append({
            "index": i,
            "raw_p": p,
            "bh_q_value": round(bh_adj[i], 6),
            "bh_reject": bh_adj[i] <= args.alpha,
            "bonferroni_p": round(bonf, 6),
            "bonferroni_reject": bonf <= args.alpha,
        })

    out = {
        "check": "multiple_testing_fdr",
        "num_tests": m,
        "alpha": args.alpha,
        "raw_significant_count": sum(1 for p in raw if p < args.alpha),
        "bh_fdr_significant_count": sum(1 for r in results if r["bh_reject"]),
        "bonferroni_significant_count": sum(1 for r in results if r["bonferroni_reject"]),
        "results": results,
    }
    print(json.dumps(out, indent=2))
    return 0


def _read_numeric_col(path: Path, col: str) -> tuple[list[float], int]:
    vals: list[float] = []
    nulls = 0
    if path.suffix.lower() == ".jsonl":
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            obj = json.loads(line)
            v = obj.get(col)
            if v is None or v == "":
                nulls += 1
            else:
                vals.append(float(v))
    else:
        with path.open("r", encoding="utf-8", newline="") as fh:
            reader = csv.DictReader(fh)
            if reader.fieldnames is None or col not in reader.fieldnames:
                raise ValueError(f"Column '{col}' not found in {path}")
            for row in reader:
                v = row.get(col)
                if v is None or v.strip() == "":
                    nulls += 1
                else:
                    vals.append(float(v))
    return vals, nulls


def _quantile(sorted_vals: list[float], q: float) -> float:
    n = len(sorted_vals)
    pos = q * (n - 1)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return sorted_vals[lo]
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (pos - lo)


def _robust_stats(vals: list[float]) -> dict:
    s = sorted(vals)
    med = _quantile(s, 0.5)
    mad = _quantile(sorted(abs(x - med) for x in s), 0.5)
    q25 = _quantile(s, 0.25)
    q75 = _quantile(s, 0.75)
    iqr = q75 - q25
    # Robust outlier count via modified z-score (0.6745 * |x - med| / MAD > 3.5) or 1.5*IQR fallback
    if mad > 0:
        outliers = sum(1 for x in s if 0.6745 * abs(x - med) / mad > 3.5)
    else:
        lo, hi = q25 - 1.5 * iqr, q75 + 1.5 * iqr
        outliers = sum(1 for x in s if x < lo or x > hi)
    return {
        "n": len(s),
        "mean": round(statistics.fmean(s), 6),
        "median": round(med, 6),
        "mad": round(mad, 6),
        "iqr": round(iqr, 6),
        "p95": round(_quantile(s, 0.95), 6),
        "p99": round(_quantile(s, 0.99), 6),
        "robust_outlier_count": outliers,
        "robust_outlier_pct": round(100.0 * outliers / len(s), 4),
    }


def _compute_psi(base: list[float], curr: list[float], bins: int = 10) -> float:
    sb = sorted(base)
    edges = sorted(set(_quantile(sb, i / bins) for i in range(1, bins)))
    if not edges:
        return 0.0

    def bin_props(arr: list[float]) -> list[float]:
        counts = [0] * (len(edges) + 1)
        for v in arr:
            placed = False
            for idx, e in enumerate(edges):
                if v <= e:
                    counts[idx] += 1
                    placed = True
                    break
            if not placed:
                counts[-1] += 1
        n = len(arr)
        eps = 1e-6
        return [max(c / n, eps) for c in counts]

    bp = bin_props(base)
    cp = bin_props(curr)
    return sum((c - b) * math.log(c / b) for b, c in zip(bp, cp))


def cmd_drift(args: argparse.Namespace) -> int:
    b_vals, b_nulls = _read_numeric_col(Path(args.baseline), args.col)
    c_vals, c_nulls = _read_numeric_col(Path(args.current), args.col)
    if not b_vals or not c_vals:
        raise ValueError("Baseline and current datasets must each contain >= 1 non-null numeric value")
    b_stats = _robust_stats(b_vals)
    c_stats = _robust_stats(c_vals)
    psi = _compute_psi(b_vals, c_vals, bins=args.bins)
    b_null_rate = b_nulls / (len(b_vals) + b_nulls)
    c_null_rate = c_nulls / (len(c_vals) + c_nulls)
    null_delta_pp = (c_null_rate - b_null_rate) * 100.0

    if psi >= args.psi_fail:
        status = "FAIL_MAJOR_DRIFT"
    elif psi >= args.psi_warn or abs(null_delta_pp) >= 5.0:
        status = "WARN_MODERATE_DRIFT"
    else:
        status = "PASS"

    out = {
        "check": "robust_distribution_drift",
        "column": args.col,
        "status": status,
        "psi": round(psi, 6),
        "thresholds": {"psi_warn": args.psi_warn, "psi_fail": args.psi_fail},
        "null_rate_pct": {
            "baseline": round(b_null_rate * 100.0, 4),
            "current": round(c_null_rate * 100.0, 4),
            "delta_pp": round(null_delta_pp, 4),
        },
        "baseline_stats": b_stats,
        "current_stats": c_stats,
    }
    print(json.dumps(out, indent=2))
    return 1 if status == "FAIL_MAJOR_DRIFT" else 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Deterministic experimentation & robust drift auditor.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_srm = sub.add_parser("srm", help="Check Sample Ratio Mismatch via chi-square goodness-of-fit.")
    p_srm.add_argument("--observed", required=True, help="Comma-separated observed arm counts (e.g. 50120,49100).")
    p_srm.add_argument("--expected", help="Optional comma-separated expected proportions (default: equal split).")
    p_srm.add_argument("--alpha", type=float, default=0.001, help="SRM significance threshold (default: 0.001).")
    p_srm.set_defaults(func=cmd_srm)

    p_ab = sub.add_parser("ab", help="Two-proportion A/B test with SRM gate, 95%% CI, and MDE power check.")
    p_ab.add_argument("--c-n", type=int, required=True)
    p_ab.add_argument("--c-conv", type=int, required=True)
    p_ab.add_argument("--t-n", type=int, required=True)
    p_ab.add_argument("--t-conv", type=int, required=True)
    p_ab.add_argument("--split", help="Expected control,treatment split (default: 0.5,0.5).")
    p_ab.add_argument("--alpha", type=float, default=0.05)
    p_ab.add_argument("--srm-alpha", type=float, default=0.001)
    p_ab.add_argument("--power", type=float, default=0.80)
    p_ab.add_argument("--mde", type=float, help="Target absolute MDE for required sample size.")
    p_ab.set_defaults(func=cmd_ab)

    p_fdr = sub.add_parser("fdr", help="Benjamini-Hochberg FDR and Bonferroni multiple-testing correction.")
    p_fdr.add_argument("--pvals", required=True, help="Comma-separated raw p-values.")
    p_fdr.add_argument("--alpha", type=float, default=0.05)
    p_fdr.set_defaults(func=cmd_fdr)

    p_drift = sub.add_parser("drift", help="Robust heavy-tail shift & PSI check between baseline and current CSV/JSONL.")
    p_drift.add_argument("--baseline", required=True)
    p_drift.add_argument("--current", required=True)
    p_drift.add_argument("--col", required=True)
    p_drift.add_argument("--bins", type=int, default=10)
    p_drift.add_argument("--psi-warn", type=float, default=0.10)
    p_drift.add_argument("--psi-fail", type=float, default=0.25)
    p_drift.set_defaults(func=cmd_drift)

    args = ap.parse_args()
    try:
        return args.func(args)
    except Exception as exc:
        print(json.dumps({"status": "ERROR", "error": str(exc)}, indent=2))
        return 2


if __name__ == "__main__":
    sys.exit(main())
