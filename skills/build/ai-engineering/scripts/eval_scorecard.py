#!/usr/bin/env python3
"""Deterministic AI Engineering Evaluation Scorecard & CI Gate.

Zero-dependency Python 3 stdlib CLI computing:
- Raw pass rate + exact Wilson confidence interval
- Unbiased multi-trial pass@k and pass^k via exact math.comb
- Judge calibration (TP/FP/TN/FN, TPR, TNR, Youden's J, Cohen's kappa)
- Rogan-Gladen bias-corrected true pass rate + seeded joint bootstrap 95% CI
- Per-slice pass rates, Wilson CIs, and regression deltas vs baseline
- FinOps & latency metrics (cache_hit_rate, cost_per_success_usd, p50/p95 latency)

Exit codes:
  0 = PASS (all configured quality, calibration, slice, and cost gates passed)
  1 = FAIL (one or more blocking gates failed, regression detected, or judge uncalibrated)
  2 = ERROR (invalid CLI usage, missing/malformed input, insufficient trials, or degenerate judge)
"""

from __future__ import annotations

import argparse
import json
import math
import random
import sys
from collections import defaultdict
from pathlib import Path
from statistics import NormalDist
from typing import Any, NoReturn


EPS = 1e-12


class ScorecardError(Exception):
    """Input, schema, or mathematical validity error (exit 2)."""


def fail_error(message: str, code: str = "INPUT_ERROR") -> NoReturn:
    payload = {"error": code, "message": message}
    print(json.dumps(payload, indent=2), file=sys.stderr)
    sys.exit(2)


class JsonArgumentParser(argparse.ArgumentParser):
    """ArgumentParser emitting structured JSON errors to stderr and exiting 2."""

    def error(self, message: str) -> NoReturn:
        fail_error(message, "USAGE_ERROR")


def load_records(path_str: str, label: str) -> list[dict[str, Any]]:
    path = Path(path_str)
    if not path.is_file():
        raise ScorecardError(f"{label} file not found: {path_str}")
    try:
        raw = path.read_text(encoding="utf-8-sig").strip()
    except (OSError, UnicodeDecodeError) as exc:
        raise ScorecardError(f"Unable to read {label} file '{path_str}': {exc}") from exc

    if not raw:
        raise ScorecardError(f"{label} file is empty: {path_str}")

    # Support JSON array / wrapper object OR JSONL
    if raw.startswith("[") or raw.startswith("{"):
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            parsed = None
        if parsed is not None:
            if isinstance(parsed, list):
                records = parsed
            elif isinstance(parsed, dict):
                for key in ("runs", "records", "items", "calibration", "data"):
                    if key in parsed and isinstance(parsed[key], list):
                        records = parsed[key]
                        break
                else:
                    # Single JSON object (1-line JSONL)
                    records = [parsed]
            else:
                raise ScorecardError(f"{label} JSON root must be a list or object: {path_str}")
            for idx, rec in enumerate(records, start=1):
                if not isinstance(rec, dict):
                    raise ScorecardError(f"{label} item #{idx} is not a JSON object in {path_str}")
            if not records:
                raise ScorecardError(f"{label} contains 0 records: {path_str}")
            return records

    records = []
    for line_no, line in enumerate(raw.splitlines(), start=1):
        stripped = line.strip()
        if not stripped:
            continue
        try:
            obj = json.loads(stripped)
        except json.JSONDecodeError as exc:
            raise ScorecardError(
                f"Malformed JSON in {label} '{path_str}' at line {line_no}: {exc.msg}"
            ) from exc
        if not isinstance(obj, dict):
            raise ScorecardError(
                f"{label} '{path_str}' line {line_no} must be a JSON object"
            )
        records.append(obj)

    if not records:
        raise ScorecardError(f"{label} contains 0 records: {path_str}")
    return records


def is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def normalize_run_records(raw_records: list[dict[str, Any]], label: str) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    auto_trial_counter: dict[str, int] = defaultdict(int)
    seen_explicit_trials: set[tuple[str, str]] = set()

    for idx, rec in enumerate(raw_records, start=1):
        if "task_id" not in rec or rec["task_id"] is None or str(rec["task_id"]).strip() == "":
            raise ScorecardError(f"{label} record #{idx} missing non-empty 'task_id'")
        task_id = str(rec["task_id"])

        if "passed" not in rec or not isinstance(rec["passed"], bool):
            raise ScorecardError(f"{label} record #{idx} must contain boolean 'passed'")
        passed = rec["passed"]

        has_trial = "trial" in rec and rec["trial"] is not None
        has_trial_id = "trial_id" in rec and rec["trial_id"] is not None
        if has_trial or has_trial_id:
            if has_trial and has_trial_id and str(rec["trial"]).strip() != str(rec["trial_id"]).strip():
                raise ScorecardError(
                    f"{label} record #{idx} has conflicting 'trial' ({rec['trial']!r}) and 'trial_id' ({rec['trial_id']!r})"
                )
            trial_val = rec["trial"] if has_trial else rec["trial_id"]
            if isinstance(trial_val, bool) or not isinstance(trial_val, (int, str)):
                raise ScorecardError(
                    f"{label} record #{idx} has invalid 'trial'/'trial_id' (must be int or non-empty string)"
                )
            trial_key = str(trial_val).strip()
            if not trial_key:
                raise ScorecardError(f"{label} record #{idx} has empty 'trial'/'trial_id'")
            dup_key = (task_id, trial_key)
            if dup_key in seen_explicit_trials:
                raise ScorecardError(
                    f"{label} record #{idx} has duplicate (task_id={task_id!r}, trial={trial_val!r})"
                )
            seen_explicit_trials.add(dup_key)
            trial: int | str = trial_val
        else:
            auto_trial_counter[task_id] += 1
            while (task_id, str(auto_trial_counter[task_id])) in seen_explicit_trials:
                auto_trial_counter[task_id] += 1
            trial = auto_trial_counter[task_id]

        slice_raw = rec.get("slice", "default")
        if slice_raw is None or str(slice_raw).strip() == "":
            slice_name = "default"
        else:
            slice_name = str(slice_raw)

        cost_usd = None
        if "cost_usd" in rec and rec["cost_usd"] is not None:
            if not is_number(rec["cost_usd"]) or rec["cost_usd"] < 0:
                raise ScorecardError(f"{label} record #{idx} has invalid negative/non-numeric 'cost_usd'")
            cost_usd = float(rec["cost_usd"])

        latency_ms = None
        if "latency_ms" in rec and rec["latency_ms"] is not None:
            if not is_number(rec["latency_ms"]) or rec["latency_ms"] < 0:
                raise ScorecardError(f"{label} record #{idx} has invalid negative/non-numeric 'latency_ms'")
            latency_ms = float(rec["latency_ms"])

        input_tokens = None
        if "input_tokens" in rec and rec["input_tokens"] is not None:
            if not isinstance(rec["input_tokens"], int) or isinstance(rec["input_tokens"], bool) or rec["input_tokens"] < 0:
                raise ScorecardError(f"{label} record #{idx} has invalid 'input_tokens'")
            input_tokens = int(rec["input_tokens"])

        cached_tokens = None
        for cached_key in (
            "cached_tokens",
            "cached_input_tokens",
            "cache_read_input_tokens",
            "gen_ai.usage.cache_read.input_tokens",
        ):
            if cached_key in rec and rec[cached_key] is not None:
                val = rec[cached_key]
                if not isinstance(val, int) or isinstance(val, bool) or val < 0:
                    raise ScorecardError(f"{label} record #{idx} has invalid '{cached_key}'")
                if cached_tokens is not None and cached_tokens != int(val):
                    raise ScorecardError(
                        f"{label} record #{idx} has conflicting cached token fields ({cached_tokens} vs '{cached_key}'={val})"
                    )
                cached_tokens = int(val)

        if input_tokens is not None and cached_tokens is not None and cached_tokens > input_tokens:
            raise ScorecardError(
                f"{label} record #{idx} has cached_tokens ({cached_tokens}) > input_tokens ({input_tokens})"
            )

        normalized.append(
            {
                "task_id": task_id,
                "trial": trial,
                "passed": passed,
                "slice": slice_name,
                "cost_usd": cost_usd,
                "latency_ms": latency_ms,
                "input_tokens": input_tokens,
                "cached_tokens": cached_tokens,
            }
        )

    return normalized


def normalize_cal_records(raw_records: list[dict[str, Any]]) -> list[tuple[bool, bool]]:
    pairs: list[tuple[bool, bool]] = []
    for idx, rec in enumerate(raw_records, start=1):
        if "human_pass" not in rec or not isinstance(rec["human_pass"], bool):
            raise ScorecardError(f"calibration record #{idx} must contain boolean 'human_pass'")
        if "judge_pass" not in rec or not isinstance(rec["judge_pass"], bool):
            raise ScorecardError(f"calibration record #{idx} must contain boolean 'judge_pass'")
        pairs.append((rec["human_pass"], rec["judge_pass"]))
    return pairs


def wilson_ci(successes: int, total: int, alpha: float = 0.05) -> list[float]:
    if total <= 0:
        return [0.0, 0.0]
    z = NormalDist().inv_cdf(1.0 - alpha / 2.0)
    p = successes / total
    z2 = z * z
    denom = 1.0 + z2 / total
    center = (p + z2 / (2.0 * total)) / denom
    half = (z * math.sqrt((p * (1.0 - p) / total) + (z2 / (4.0 * total * total)))) / denom
    return [round(max(0.0, center - half), 6), round(min(1.0, center + half), 6)]


def quantile(sorted_vals: list[float], q: float) -> float:
    if not sorted_vals:
        raise ScorecardError("Cannot compute quantile of empty sample")
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    pos = q * (len(sorted_vals) - 1)
    lo = math.floor(pos)
    hi = math.ceil(pos)
    if lo == hi:
        return sorted_vals[lo]
    frac = pos - lo
    return sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac


def compute_multi_trial_metrics(
    records: list[dict[str, Any]], k: int, raw_pass_rate: float
) -> tuple[dict[str, Any], list[str]]:
    if k < 1:
        raise ScorecardError(f"--k must be >= 1, got {k}")

    warnings: list[str] = []
    by_task: dict[str, list[bool]] = defaultdict(list)
    for rec in records:
        by_task[rec["task_id"]].append(rec["passed"])

    n_tasks = len(by_task)
    max_trials = max(len(v) for v in by_task.values())
    min_trials = min(len(v) for v in by_task.values())

    eligible = [(tid, vals) for tid, vals in by_task.items() if len(vals) >= k]
    if eligible:
        if len(eligible) < n_tasks:
            warnings.append(
                f"{n_tasks - len(eligible)} of {n_tasks} tasks had fewer than k={k} trials and were excluded from pass@k/pass^k."
            )
        pass_at_k_vals: list[float] = []
        pass_pow_k_vals: list[float] = []
        for _, vals in eligible:
            n_i = len(vals)
            c_i = sum(1 for v in vals if v)
            denom = math.comb(n_i, k)
            pass_at_k_i = 1.0 - (math.comb(n_i - c_i, k) / denom)
            pass_pow_k_i = math.comb(c_i, k) / denom
            pass_at_k_vals.append(pass_at_k_i)
            pass_pow_k_vals.append(pass_pow_k_i)

        return (
            {
                "k": k,
                "n_tasks": n_tasks,
                "eligible_tasks": len(eligible),
                "min_trials_per_task": min_trials,
                "max_trials_per_task": max_trials,
                "pass_at_k": round(sum(pass_at_k_vals) / len(pass_at_k_vals), 6),
                "pass_pow_k": round(sum(pass_pow_k_vals) / len(pass_pow_k_vals), 6),
                "pass_pow_k_mode": "unbiased_comb",
            },
            warnings,
        )

    if max_trials == 1 and k > 1:
        warnings.append(
            f"All tasks have only 1 trial while k={k}; emitting proxy pass_rate**k instead of unbiased combinatorial pass^k."
        )
        return (
            {
                "k": k,
                "n_tasks": n_tasks,
                "eligible_tasks": 0,
                "min_trials_per_task": min_trials,
                "max_trials_per_task": max_trials,
                "pass_at_k": None,
                "pass_pow_k": round(raw_pass_rate**k, 6),
                "pass_pow_k_mode": "proxy_p_pow_k",
            },
            warnings,
        )

    raise ScorecardError(
        f"Insufficient trials per task for k={k}: max trials per task is {max_trials} (need >= {k} for unbiased pass^k)."
    )


def compute_confusion(pairs: list[tuple[bool, bool]]) -> tuple[int, int, int, int]:
    tp = fn = tn = fp = 0
    for human_pass, judge_pass in pairs:
        if human_pass and judge_pass:
            tp += 1
        elif human_pass and not judge_pass:
            fn += 1
        elif not human_pass and not judge_pass:
            tn += 1
        else:
            fp += 1
    return tp, fn, tn, fp


def compute_judge_calibration(
    cal_pairs: list[tuple[bool, bool]],
    runs: list[dict[str, Any]],
    bootstrap_iters: int,
    seed: int,
    alpha: float,
) -> tuple[dict[str, Any], list[str]]:
    warnings: list[str] = []
    tp, fn, tn, fp = compute_confusion(cal_pairs)
    n_cal = len(cal_pairs)

    if (tp + fn) == 0 or (tn + fp) == 0:
        raise ScorecardError(
            f"Degenerate calibration set: requires both human_pass=true (got {tp + fn}) and human_pass=false (got {tn + fp})."
        )

    tpr = tp / (tp + fn)
    tnr = tn / (tn + fp)
    youden_j = tpr + tnr - 1.0
    if youden_j <= EPS:
        raise ScorecardError(
            f"Degenerate or inverted judge: Youden's J = {youden_j:.4f} <= 0 (TPR={tpr:.4f}, TNR={tnr:.4f})."
        )

    po = (tp + tn) / n_cal
    pe = ((tp + fp) * (tp + fn) + (fn + tn) * (fp + tn)) / (n_cal * n_cal)
    if abs(1.0 - pe) <= EPS:
        kappa = 1.0 if abs(po - 1.0) <= EPS else 0.0
    else:
        kappa = (po - pe) / (1.0 - pe)

    n_runs = len(runs)
    run_ints = [1 if r["passed"] else 0 for r in runs]
    q_hat = sum(run_ints) / n_runs
    rg_unclipped = (q_hat + tnr - 1.0) / youden_j
    rg_true = min(1.0, max(0.0, rg_unclipped))

    by_task: dict[str, list[int]] = defaultdict(list)
    for r in runs:
        by_task[r["task_id"]].append(1 if r["passed"] else 0)
    max_trials = max(len(v) for v in by_task.values())
    use_cluster_bootstrap = max_trials > 1
    task_clusters = [(sum(v), len(v)) for v in by_task.values()]
    n_clusters = len(task_clusters)

    # Seeded joint bootstrap over BOTH eval traces (clustered by task_id if multi-trial) and human calibration set
    rng = random.Random(seed)
    # Encode calibration outcomes: 0=TP, 1=FN, 2=TN, 3=FP
    cal_codes = [
        0 if (h and j) else (1 if (h and not j) else (2 if (not h and not j) else 3))
        for h, j in cal_pairs
    ]

    boot_thetas: list[float] = []
    skipped = 0
    for _ in range(bootstrap_iters):
        if use_cluster_bootstrap:
            sampled_clusters = rng.choices(task_clusters, k=n_clusters)
            q_b = sum(c for c, _ in sampled_clusters) / sum(n for _, n in sampled_clusters)
        else:
            q_b = sum(rng.choices(run_ints, k=n_runs)) / n_runs
        sample_cal = rng.choices(cal_codes, k=n_cal)
        tp_b = sample_cal.count(0)
        fn_b = sample_cal.count(1)
        tn_b = sample_cal.count(2)
        fp_b = sample_cal.count(3)
        pos_b = tp_b + fn_b
        neg_b = tn_b + fp_b
        if pos_b == 0 or neg_b == 0:
            skipped += 1
            continue
        tpr_b = tp_b / pos_b
        tnr_b = tn_b / neg_b
        j_b = tpr_b + tnr_b - 1.0
        if j_b <= EPS:
            skipped += 1
            continue
        theta_b = min(1.0, max(0.0, (q_b + tnr_b - 1.0) / j_b))
        boot_thetas.append(theta_b)

    if not boot_thetas:
        raise ScorecardError(
            "All joint bootstrap draws were degenerate (J <= 0 or missing class); enlarge calibration set."
        )

    if skipped > 0:
        warnings.append(
            f"Skipped {skipped}/{bootstrap_iters} degenerate joint bootstrap draws where J <= 0 or a class was absent."
        )
    if len(boot_thetas) < 0.8 * bootstrap_iters:
        warnings.append(
            f"Low bootstrap validity: only {len(boot_thetas)}/{bootstrap_iters} "
            f"({len(boot_thetas) / bootstrap_iters:.1%}) joint bootstrap draws were non-degenerate (< 80%); "
            f"Rogan-Gladen CI may be unreliable — enlarge calibration set."
        )

    boot_thetas.sort()
    ci_lo = quantile(boot_thetas, alpha / 2.0)
    ci_hi = quantile(boot_thetas, 1.0 - alpha / 2.0)
    ci_level = round((1.0 - alpha) * 100.0, 2)
    rg_ci = [round(ci_lo, 6), round(ci_hi, 6)]

    summary: dict[str, Any] = {
        "n_cal": n_cal,
        "confusion_matrix": {"tp": tp, "fn": fn, "tn": tn, "fp": fp},
        "raw_agreement": round(po, 6),
        "tpr": round(tpr, 6),
        "tnr": round(tnr, 6),
        "youden_j": round(youden_j, 6),
        "cohens_kappa": round(kappa, 6),
        "observed_judge_pass_rate": round(q_hat, 6),
        "rogan_gladen_unclipped": round(rg_unclipped, 6),
        "rogan_gladen_true_pass_rate": round(rg_true, 6),
        "ci_alpha": alpha,
        "ci_level": ci_level,
        "rogan_gladen_ci": rg_ci,
        "bootstrap_iters": bootstrap_iters,
        "bootstrap_valid_draws": len(boot_thetas),
        "bootstrap_skipped_draws": skipped,
        "bootstrap_resampling_unit": "task_cluster" if use_cluster_bootstrap else "trial",
        "seed": seed,
    }
    if abs(alpha - 0.05) < 1e-9:
        summary["rogan_gladen_95_ci"] = rg_ci

    return summary, warnings


def summarize_slices(records: list[dict[str, Any]], alpha: float) -> dict[str, dict[str, Any]]:
    grouped: dict[str, list[bool]] = defaultdict(list)
    for rec in records:
        grouped[rec["slice"]].append(rec["passed"])

    ci_level = round((1.0 - alpha) * 100.0, 2)
    include_95_alias = abs(alpha - 0.05) < 1e-9
    result: dict[str, dict[str, Any]] = {}
    for slice_name in sorted(grouped.keys()):
        vals = grouped[slice_name]
        n = len(vals)
        c = sum(1 for v in vals if v)
        slice_ci = wilson_ci(c, n, alpha)
        entry: dict[str, Any] = {
            "n": n,
            "passed": c,
            "pass_rate": round(c / n, 6),
            "ci_alpha": alpha,
            "ci_level": ci_level,
            "wilson_ci": slice_ci,
        }
        if include_95_alias:
            entry["wilson_95_ci"] = slice_ci
        result[slice_name] = entry
    return result


def summarize_perf_finops(
    records: list[dict[str, Any]], label: str = "runs"
) -> tuple[dict[str, Any], dict[str, float | None], list[str]]:
    finops_warnings: list[str] = []
    latencies = sorted(r["latency_ms"] for r in records if r["latency_ms"] is not None)

    costed_records = [r for r in records if r["cost_usd"] is not None]
    costs = [r["cost_usd"] for r in costed_records]
    costed_passed_count = sum(1 for r in costed_records if r["passed"])

    if 0 < len(costs) < len(records):
        finops_warnings.append(
            f"{label}: partial cost_usd telemetry ({len(costs)}/{len(records)} records costed); "
            f"cost_per_success_usd computed over costed records only ({costed_passed_count} costed passes)."
        )

    raw_p50 = quantile(latencies, 0.50) if latencies else None
    raw_p95 = quantile(latencies, 0.95) if latencies else None

    raw_total_cost = sum(costs) if costs else None
    raw_cps = (
        (raw_total_cost / costed_passed_count)
        if (raw_total_cost is not None and costed_passed_count > 0)
        else None
    )

    has_input = any(r["input_tokens"] is not None for r in records)
    total_input_tokens = sum(r["input_tokens"] for r in records if r["input_tokens"] is not None)
    has_cached = any(r["cached_tokens"] is not None for r in records)
    total_cached_tokens = sum(r["cached_tokens"] for r in records if r["cached_tokens"] is not None)

    paired = [r for r in records if r["input_tokens"] is not None and r["cached_tokens"] is not None]
    unpaired_cached = sum(1 for r in records if r["cached_tokens"] is not None and r["input_tokens"] is None)
    unpaired_input = sum(1 for r in records if r["input_tokens"] is not None and r["cached_tokens"] is None)

    if unpaired_cached > 0:
        finops_warnings.append(
            f"{label}: {unpaired_cached} record(s) set cached_tokens without input_tokens and were excluded from cache_hit_rate."
        )
    if paired and unpaired_input > 0:
        finops_warnings.append(
            f"{label}: {unpaired_input} record(s) set input_tokens without cached_tokens and were excluded from cache_hit_rate."
        )

    paired_input_tokens = sum(r["input_tokens"] for r in paired)
    paired_cached_tokens = sum(r["cached_tokens"] for r in paired)
    raw_chr = (
        (paired_cached_tokens / paired_input_tokens)
        if (paired and paired_input_tokens > 0)
        else None
    )

    public = {
        "n_latency_samples": len(latencies),
        "n_cost_samples": len(costs),
        "n_cache_paired_samples": len(paired),
        "p50_latency_ms": round(raw_p50, 3) if raw_p50 is not None else None,
        "p95_latency_ms": round(raw_p95, 3) if raw_p95 is not None else None,
        "total_cost_usd": round(raw_total_cost, 6) if raw_total_cost is not None else None,
        "cost_per_success_usd": round(raw_cps, 6) if raw_cps is not None else None,
        "total_input_tokens": total_input_tokens if has_input else None,
        "total_cached_tokens": total_cached_tokens if has_cached else None,
        "cache_hit_rate": round(raw_chr, 6) if raw_chr is not None else None,
    }
    raw_vals = {
        "p50_ms": raw_p50,
        "p95_ms": raw_p95,
        "total_cost_usd": raw_total_cost,
        "cost_per_success_usd": raw_cps,
        "cache_hit_rate": raw_chr,
    }
    return public, raw_vals, finops_warnings


def pct_delta(current: float | None, baseline: float | None) -> float | None:
    if current is None or baseline is None or baseline <= 0.0:
        return None
    return round(((current - baseline) / baseline) * 100.0, 3)


def build_parser() -> JsonArgumentParser:
    parser = JsonArgumentParser(
        description="Deterministic AI Engineering Eval Scorecard (Wilson CI, pass^k, Cohen's kappa, Rogan-Gladen + joint bootstrap, slices, FinOps)."
    )
    parser.add_argument(
        "run_files",
        nargs="*",
        help="Optional positional run JSON/JSONL file(s) (used if --runs is omitted).",
    )
    parser.add_argument(
        "--runs",
        nargs="+",
        help="Run JSON or JSONL file(s) containing per-task trial outcomes.",
    )
    parser.add_argument("--baseline", help="Optional baseline JSON/JSONL run file for regression & cost comparison.")
    parser.add_argument(
        "--judge-cal",
        "--calibration",
        dest="judge_cal",
        help="Optional JSON/JSONL file of {human_pass, judge_pass} pairs for judge calibration & Rogan-Gladen correction.",
    )
    parser.add_argument("--k", type=int, default=5, help="k for unbiased pass@k and pass^k (default: 5).")
    parser.add_argument("--min-pass-rate", type=float, default=None, help="Optional minimum pass rate gate (uses Rogan-Gladen rate if calibrated).")
    parser.add_argument(
        "--min-pass-pow-k",
        "--min-pass-hat-k",
        dest="min_pass_pow_k",
        type=float,
        default=None,
        help="Optional minimum unbiased pass^k gate.",
    )
    parser.add_argument(
        "--allow-partial-k",
        action="store_true",
        help="Allow --min-pass-pow-k to pass when some tasks have fewer than k trials (otherwise fails closed).",
    )
    parser.add_argument("--min-kappa", type=float, default=0.70, help="Minimum Cohen's kappa when --judge-cal is given (default: 0.70).")
    parser.add_argument("--min-tpr", type=float, default=0.85, help="Minimum judge TPR when --judge-cal is given (default: 0.85).")
    parser.add_argument("--min-tnr", type=float, default=0.85, help="Minimum judge TNR when --judge-cal is given (default: 0.85).")
    parser.add_argument("--max-slice-drop", type=float, default=0.05, help="Maximum allowed per-slice pass-rate drop vs baseline (default: 0.05).")
    parser.add_argument("--max-cost-ratio", type=float, default=1.25, help="Maximum allowed cost_per_success_usd ratio vs baseline (default: 1.25).")
    parser.add_argument("--max-cache-drop", type=float, default=None, help="Optional maximum allowed cache_hit_rate drop vs baseline.")
    parser.add_argument("--max-p95-ratio", type=float, default=None, help="Optional maximum allowed p95_latency_ms ratio vs baseline.")
    parser.add_argument("--bootstrap-iters", type=int, default=1000, help="Joint bootstrap iterations for Rogan-Gladen CI (default: 1000).")
    parser.add_argument("--seed", type=int, default=42, help="PRNG seed for reproducible joint bootstrap (default: 42).")
    parser.add_argument("--ci-alpha", type=float, default=0.05, help="Significance level alpha for 1-alpha CIs (default: 0.05 -> 95%% CI).")
    return parser


def validate_cli_args(args: argparse.Namespace) -> None:
    if args.k < 1:
        fail_error(f"--k must be >= 1, got {args.k}", "USAGE_ERROR")
    if not (math.isfinite(args.ci_alpha) and 0.0 < args.ci_alpha < 1.0):
        fail_error(f"--ci-alpha must be in (0, 1), got {args.ci_alpha}", "USAGE_ERROR")
    if args.bootstrap_iters < 100:
        fail_error(f"--bootstrap-iters must be >= 100, got {args.bootstrap_iters}", "USAGE_ERROR")

    for flag, val in (
        ("--min-pass-rate", args.min_pass_rate),
        ("--min-pass-pow-k", args.min_pass_pow_k),
        ("--min-tpr", args.min_tpr),
        ("--min-tnr", args.min_tnr),
        ("--max-slice-drop", args.max_slice_drop),
        ("--max-cache-drop", args.max_cache_drop),
    ):
        if val is not None and not (math.isfinite(val) and 0.0 <= val <= 1.0):
            fail_error(f"{flag} must be in [0, 1], got {val}", "USAGE_ERROR")

    if not (math.isfinite(args.min_kappa) and -1.0 <= args.min_kappa <= 1.0):
        fail_error(f"--min-kappa must be in [-1, 1], got {args.min_kappa}", "USAGE_ERROR")

    for flag, val in (
        ("--max-cost-ratio", args.max_cost_ratio),
        ("--max-p95-ratio", args.max_p95_ratio),
    ):
        if val is not None and not (math.isfinite(val) and val > 0.0):
            fail_error(f"{flag} must be > 0, got {val}", "USAGE_ERROR")


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    validate_cli_args(args)

    run_paths = list(args.runs or []) + list(args.run_files or [])
    if not run_paths:
        fail_error("No run file provided. Pass --runs <file> or positional <file>.", "USAGE_ERROR")

    try:
        raw_runs: list[dict[str, Any]] = []
        for rp in run_paths:
            raw_runs.extend(load_records(rp, "runs"))
        runs = normalize_run_records(raw_runs, "runs")

        baseline: list[dict[str, Any]] | None = None
        if args.baseline:
            baseline = normalize_run_records(load_records(args.baseline, "baseline"), "baseline")

        cal_pairs: list[tuple[bool, bool]] | None = None
        if args.judge_cal:
            cal_pairs = normalize_cal_records(load_records(args.judge_cal, "calibration"))

        warnings: list[str] = []
        gates: list[dict[str, Any]] = []
        failures: list[dict[str, Any]] = []

        def record_gate(name: str, passed: bool, actual: Any, threshold: Any, reason: str = "") -> None:
            entry = {"gate": name, "passed": passed, "actual": actual, "threshold": threshold}
            gates.append(entry)
            if not passed:
                failures.append(
                    {
                        "gate": name,
                        "actual": actual,
                        "threshold": threshold,
                        "reason": reason or f"{name} failed (actual={actual}, threshold={threshold})",
                    }
                )

        n_runs = len(runs)
        n_passed = sum(1 for r in runs if r["passed"])
        raw_pass_rate = n_passed / n_runs
        raw_ci = wilson_ci(n_passed, n_runs, args.ci_alpha)
        ci_level = round((1.0 - args.ci_alpha) * 100.0, 2)

        multi_trial, mt_warnings = compute_multi_trial_metrics(runs, args.k, raw_pass_rate)
        warnings.extend(mt_warnings)

        overall: dict[str, Any] = {
            "n_runs": n_runs,
            "n_passed": n_passed,
            "raw_pass_rate": round(raw_pass_rate, 6),
            "ci_alpha": args.ci_alpha,
            "ci_level": ci_level,
            "wilson_ci": raw_ci,
            **({"wilson_95_ci": raw_ci} if abs(args.ci_alpha - 0.05) < 1e-9 else {}),
            **multi_trial,
        }

        judge_cal_summary: dict[str, Any] | None = None
        effective_pass_rate = raw_pass_rate
        if cal_pairs is not None:
            judge_cal_summary, cal_warnings = compute_judge_calibration(
                cal_pairs,
                runs,
                bootstrap_iters=args.bootstrap_iters,
                seed=args.seed,
                alpha=args.ci_alpha,
            )
            warnings.extend(cal_warnings)
            effective_pass_rate = judge_cal_summary["rogan_gladen_true_pass_rate"]

            record_gate(
                "min_kappa",
                judge_cal_summary["cohens_kappa"] + EPS >= args.min_kappa,
                judge_cal_summary["cohens_kappa"],
                args.min_kappa,
                f"Uncalibrated judge: Cohen's kappa {judge_cal_summary['cohens_kappa']} < {args.min_kappa}",
            )
            record_gate(
                "min_tpr",
                judge_cal_summary["tpr"] + EPS >= args.min_tpr,
                judge_cal_summary["tpr"],
                args.min_tpr,
                f"Uncalibrated judge: TPR {judge_cal_summary['tpr']} < {args.min_tpr}",
            )
            record_gate(
                "min_tnr",
                judge_cal_summary["tnr"] + EPS >= args.min_tnr,
                judge_cal_summary["tnr"],
                args.min_tnr,
                f"Uncalibrated judge: TNR {judge_cal_summary['tnr']} < {args.min_tnr}",
            )

        if args.min_pass_rate is not None:
            metric_label = "rogan_gladen_true_pass_rate" if cal_pairs is not None else "raw_pass_rate"
            record_gate(
                "min_pass_rate",
                effective_pass_rate + EPS >= args.min_pass_rate,
                round(effective_pass_rate, 6),
                args.min_pass_rate,
                f"{metric_label} {effective_pass_rate:.4f} < {args.min_pass_rate:.4f}",
            )

        if args.min_pass_pow_k is not None:
            if overall["pass_pow_k_mode"] != "unbiased_comb":
                record_gate(
                    "min_pass_pow_k",
                    False,
                    overall["pass_pow_k"],
                    args.min_pass_pow_k,
                    f"Cannot verify unbiased pass^{args.k} from single-trial runs; run >= {args.k} trials per task.",
                )
            else:
                if overall["eligible_tasks"] < overall["n_tasks"] and not args.allow_partial_k:
                    record_gate(
                        "partial_k_coverage",
                        False,
                        overall["eligible_tasks"],
                        overall["n_tasks"],
                        f"Partial k={args.k} coverage: only {overall['eligible_tasks']}/{overall['n_tasks']} tasks have >= {args.k} trials; pass --allow-partial-k to override.",
                    )
                record_gate(
                    "min_pass_pow_k",
                    overall["pass_pow_k"] + EPS >= args.min_pass_pow_k,
                    overall["pass_pow_k"],
                    args.min_pass_pow_k,
                    f"Unbiased pass^{args.k} {overall['pass_pow_k']:.4f} < {args.min_pass_pow_k:.4f} (despite pass@{args.k}={overall['pass_at_k']:.4f})",
                )

        run_slices = summarize_slices(runs, args.ci_alpha)
        perf_finops, raw_perf, run_finops_warnings = summarize_perf_finops(runs, label="runs")
        warnings.extend(run_finops_warnings)

        baseline_summary: dict[str, Any] | None = None
        if baseline is not None:
            base_n = len(baseline)
            base_passed = sum(1 for r in baseline if r["passed"])
            base_rate = base_passed / base_n
            base_slices = summarize_slices(baseline, args.ci_alpha)
            base_perf, raw_base_perf, base_finops_warnings = summarize_perf_finops(baseline, label="baseline")
            warnings.extend(base_finops_warnings)

            overall["baseline_pass_rate"] = round(base_rate, 6)
            overall["baseline_pass_rate_delta"] = round(raw_pass_rate - base_rate, 6)

            for s_name, s_stats in run_slices.items():
                if s_name in base_slices:
                    b_rate = base_slices[s_name]["pass_rate"]
                    delta = round(s_stats["pass_rate"] - b_rate, 6)
                    drop = b_rate - s_stats["pass_rate"]
                    regressed = drop > (args.max_slice_drop + EPS)
                    s_stats["baseline_pass_rate"] = b_rate
                    s_stats["baseline_delta"] = delta
                    s_stats["regression"] = regressed
                    record_gate(
                        f"slice_regression:{s_name}",
                        not regressed,
                        delta,
                        -args.max_slice_drop,
                        f"Slice '{s_name}' dropped by {drop:.4f} (from {b_rate:.4f} to {s_stats['pass_rate']:.4f}, limit {args.max_slice_drop:.4f})",
                    )
                else:
                    s_stats["baseline_pass_rate"] = None
                    s_stats["baseline_delta"] = None
                    s_stats["regression"] = False

            missing_slices = sorted(set(base_slices.keys()) - set(run_slices.keys()))
            if missing_slices:
                warnings.append(f"Baseline slices absent in current run: {', '.join(missing_slices)}")

            perf_finops["p50_latency_delta_pct"] = pct_delta(
                raw_perf["p50_ms"], raw_base_perf["p50_ms"]
            )
            perf_finops["p95_latency_delta_pct"] = pct_delta(
                raw_perf["p95_ms"], raw_base_perf["p95_ms"]
            )
            perf_finops["baseline_cost_per_success_usd"] = base_perf["cost_per_success_usd"]
            perf_finops["cost_per_success_delta_pct"] = pct_delta(
                raw_perf["cost_per_success_usd"], raw_base_perf["cost_per_success_usd"]
            )

            run_cps = raw_perf["cost_per_success_usd"]
            base_cps = raw_base_perf["cost_per_success_usd"]
            if base_cps is not None and base_cps > 0.0:
                if run_cps is not None:
                    cost_ratio = round(run_cps / base_cps, 6)
                    perf_finops["cost_per_success_ratio"] = cost_ratio
                    record_gate(
                        "max_cost_ratio",
                        cost_ratio <= args.max_cost_ratio + EPS,
                        cost_ratio,
                        args.max_cost_ratio,
                        f"cost_per_success_usd spiked to {cost_ratio:.3f}x baseline ({run_cps:.6f} vs {base_cps:.6f}, limit {args.max_cost_ratio:.2f}x)",
                    )
                elif raw_perf["total_cost_usd"] is not None and raw_perf["total_cost_usd"] > 0.0:
                    perf_finops["cost_per_success_ratio"] = None
                    record_gate(
                        "max_cost_ratio",
                        False,
                        "inf",
                        args.max_cost_ratio,
                        "Zero verified successes with positive spend (infinite cost_per_success_usd).",
                    )

            run_chr = raw_perf["cache_hit_rate"]
            base_chr = raw_base_perf["cache_hit_rate"]
            perf_finops["baseline_cache_hit_rate"] = base_perf["cache_hit_rate"]
            if run_chr is not None and base_chr is not None:
                chr_delta = round(run_chr - base_chr, 6)
                perf_finops["cache_hit_rate_delta"] = chr_delta
                chr_drop = base_chr - run_chr
                if chr_drop > 0.20:
                    warnings.append(
                        f"Severe cache_hit_rate drop ({base_chr:.3f} -> {run_chr:.3f}, delta {chr_delta:.3f}): inspect for ai/prefix-cache-bust."
                    )
                if args.max_cache_drop is not None:
                    record_gate(
                        "max_cache_drop",
                        chr_drop <= args.max_cache_drop + EPS,
                        round(chr_drop, 6),
                        args.max_cache_drop,
                        f"cache_hit_rate dropped by {chr_drop:.4f} ({base_chr:.4f} -> {run_chr:.4f}, limit {args.max_cache_drop:.4f})",
                    )

            if args.max_p95_ratio is not None and raw_perf["p95_ms"] is not None and raw_base_perf["p95_ms"]:
                p95_ratio = round(raw_perf["p95_ms"] / raw_base_perf["p95_ms"], 6)
                perf_finops["p95_latency_ratio"] = p95_ratio
                record_gate(
                    "max_p95_ratio",
                    p95_ratio <= args.max_p95_ratio + EPS,
                    p95_ratio,
                    args.max_p95_ratio,
                    f"p95_latency_ms spiked to {p95_ratio:.3f}x baseline (limit {args.max_p95_ratio:.2f}x)",
                )

            baseline_summary = {
                "n_runs": base_n,
                "raw_pass_rate": round(base_rate, 6),
                "perf_finops": base_perf,
            }

        verdict = "PASS" if not failures else "FAIL"
        output = {
            "verdict": verdict,
            "failures": failures,
            "gates": gates,
            "overall": overall,
            "judge_calibration": judge_cal_summary,
            "slices": run_slices,
            "perf_finops": perf_finops,
            "baseline": baseline_summary,
            "warnings": warnings,
        }
        print(json.dumps(output, indent=2))
        return 0 if verdict == "PASS" else 1

    except ScorecardError as exc:
        fail_error(str(exc), "SCORECARD_ERROR")
        return 2


if __name__ == "__main__":
    sys.exit(main())
