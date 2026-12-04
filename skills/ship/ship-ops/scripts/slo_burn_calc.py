#!/usr/bin/env python3
"""Deterministic SLO error-budget calculator, MWMBR table generator, and policy evaluator.

Zero third-party dependencies (Python 3 stdlib only). Outputs JSON to stdout.

Exit codes:
  0 = OK / healthy (budget calculation succeeded, or live eval is OK / TICKET-only)
  1 = Policy violation (PAGE burn rate triggered, >20% single-incident postmortem, or >=100% feature freeze)
  2 = Invalid CLI arguments or runtime error
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from typing import Any

# Canonical Multi-Window, Multi-Burn-Rate (MWMBR) alerting tiers (S = L / 12 AND-gate)
MWMBR_TIERS = (
    {
        "name": "fast_burn",
        "label": "Fast Burn",
        "severity": "PAGE",
        "burn_rate": Decimal("14.4"),
        "long_window": "1h",
        "short_window": "5m",
        "long_hours": Decimal("1"),
        "short_hours": Fraction(5, 60),
        "canonical_30d_budget_pct": Decimal("2"),
        "max_reset_minutes": 5,
    },
    {
        "name": "slow_burn",
        "label": "Slow Burn",
        "severity": "PAGE",
        "burn_rate": Decimal("6"),
        "long_window": "6h",
        "short_window": "30m",
        "long_hours": Decimal("6"),
        "short_hours": Fraction(30, 60),
        "canonical_30d_budget_pct": Decimal("5"),
        "max_reset_minutes": 30,
    },
    {
        "name": "mid_burn",
        "label": "Mid Burn",
        "severity": "TICKET",
        "burn_rate": Decimal("3"),
        "long_window": "1d",
        "short_window": "2h",
        "long_hours": Decimal("24"),
        "short_hours": Fraction(2, 1),
        "canonical_30d_budget_pct": Decimal("10"),
        "max_reset_minutes": 120,
    },
    {
        "name": "budget_drift",
        "label": "Budget Drift",
        "severity": "TICKET",
        "burn_rate": Decimal("1"),
        "long_window": "3d",
        "short_window": "6h",
        "long_hours": Decimal("72"),
        "short_hours": Fraction(6, 1),
        "canonical_30d_budget_pct": Decimal("10"),
        "max_reset_minutes": 360,
    },
)

LOW_QPS_THRESHOLD = Decimal("10")
POSTMORTEM_SINGLE_INCIDENT_PCT = Decimal("20")
FEATURE_FREEZE_EB_PCT = Decimal("100")

SERVICE_LABEL_RE = re.compile(r"^[A-Za-z0-9_.:-]+$")
METRIC_NAME_RE = re.compile(r"^[A-Za-z_:][A-Za-z0-9_:]*$")


def parse_finite_decimal(raw: Any, arg_name: str) -> Decimal:
    """Parse CLI numeric string/value into a finite Decimal that also converts to a finite float."""
    s = str(raw).strip()
    try:
        d = Decimal(s)
    except InvalidOperation as exc:
        raise ValueError(f"{arg_name} must be a valid finite number, got '{raw}'") from exc
    if not d.is_finite():
        raise ValueError(f"{arg_name} must be finite (NaN/inf not allowed), got '{raw}'")
    try:
        f = float(d)
    except OverflowError as exc:
        raise ValueError(f"{arg_name} overflows finite float range, got '{raw}'") from exc
    if not math.isfinite(f):
        raise ValueError(f"{arg_name} must be finite (NaN/inf not allowed), got '{raw}'")
    return d


def parse_slo(raw: Any) -> Decimal:
    """Normalize SLO given as percentage (e.g., 99.9) or ratio (e.g., 0.999) into exact Decimal in (0, 1)."""
    d = parse_finite_decimal(raw, "--slo")
    if d <= Decimal("0"):
        raise ValueError(f"SLO must be positive, got {raw}")
    if d > Decimal("1"):
        if d >= Decimal("100"):
            raise ValueError(f"SLO percentage must be strictly less than 100, got {raw}")
        slo = d / Decimal("100")
    else:
        if d >= Decimal("1"):
            raise ValueError(f"SLO ratio must be strictly less than 1.0, got {raw}")
        slo = d
    if not (Decimal("0") < slo < Decimal("1")):
        raise ValueError(f"Normalized SLO must be in (0, 1), got {slo}")
    return slo


def validate_prom_identifiers(service: str, metric: str) -> None:
    if not SERVICE_LABEL_RE.fullmatch(service):
        raise ValueError(
            f"Invalid --service label '{service}': must match ^[A-Za-z0-9_.:-]+$ "
            "(quotes, spaces, and PromQL/YAML metacharacters are forbidden)."
        )
    if not METRIC_NAME_RE.fullmatch(metric):
        raise ValueError(
            f"Invalid --metric name '{metric}': must match ^[A-Za-z_:][A-Za-z0-9_:]*$ "
            "(valid PromQL recording-rule metric identifier)."
        )


def _format_decimal_plain(d: Decimal) -> str:
    norm = d.normalize()
    text = format(norm, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def _format_fraction_for_prom(f: Fraction) -> str:
    if f.denominator == 1:
        return str(f.numerator)
    d = Decimal(f.numerator) / Decimal(f.denominator)
    # Use exact plain string if terminating decimal, else round cleanly to 6 decimal places
    val_dec = round(float(f), 6)
    try:
        # Check if denominator has only factors 2 and 5
        den = f.denominator
        while den % 2 == 0:
            den //= 2
        while den % 5 == 0:
            den //= 5
        if den == 1:
            return _format_decimal_plain(d)
    except Exception:
        pass
    return f"{val_dec:g}"


def build_tiers(
    slo: Decimal,
    window_days: Decimal,
    scale_to_window: bool = False,
) -> list[dict[str, Any]]:
    eb = Decimal("1") - slo
    eb_f = Fraction(eb)
    window_hours = window_days * Decimal("24")
    window_hours_f = Fraction(window_hours)

    tiers: list[dict[str, Any]] = []
    for t in MWMBR_TIERS:
        fixed_br_f = Fraction(t["burn_rate"])
        long_h_f = Fraction(t["long_hours"])
        canon_frac_f = Fraction(t["canonical_30d_budget_pct"]) / 100
        window_scaled_br_f = (canon_frac_f * window_hours_f) / long_h_f

        active_br_f = window_scaled_br_f if scale_to_window else fixed_br_f
        err_thresh_f = active_br_f * eb_f
        window_budget_pct_f = (active_br_f * long_h_f / window_hours_f) * 100
        tte_hours_f = window_hours_f / active_br_f
        unreachable = err_thresh_f > 1

        entry: dict[str, Any] = {
            "name": t["name"],
            "label": t["label"],
            "severity": t["severity"],
            "burn_rate": round(float(active_br_f), 4),
            "canonical_30d_burn_rate": float(t["burn_rate"]),
            "long_window": t["long_window"],
            "short_window": t["short_window"],
            "short_window_ratio": "L/12",
            "unreachable_alert": unreachable,
            "error_rate_threshold": None if unreachable else round(float(err_thresh_f), 10),
            "error_rate_threshold_pct": None if unreachable else round(float(err_thresh_f) * 100.0, 6),
            "canonical_30d_budget_pct": float(t["canonical_30d_budget_pct"]),
            "window_budget_consumed_pct": round(float(window_budget_pct_f), 2),
            "window_scaled_burn_rate": round(float(window_scaled_br_f), 4),
            "tte_hours": round(float(tte_hours_f), 2),
            "detect_100pct_outage_sec": (
                None if unreachable else round(float(err_thresh_f * long_h_f * 3600), 2)
            ),
            "max_reset_minutes": t["max_reset_minutes"],
            "_burn_rate_exact": active_br_f,
        }
        if unreachable:
            theo_pct = round(float(err_thresh_f) * 100.0, 2)
            slo_pct_disp = round(float(slo * Decimal("100")), 6)
            entry["warning"] = (
                f"Unreachable alert: theoretical error-rate threshold ({theo_pct}%) exceeds 100% "
                f"for SLO {slo_pct_disp}% at {entry['burn_rate']}x burn; lower burn rate or widen window."
            )
        tiers.append(entry)
    return tiers


def strip_internal_tier_fields(tiers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{k: v for k, v in t.items() if not k.startswith("_")} for t in tiers]


def build_prom_rules(
    tiers: list[dict[str, Any]],
    slo: Decimal,
    service: str,
    metric: str,
) -> tuple[list[dict[str, Any]], str]:
    validate_prom_identifiers(service, metric)
    eb_str = _format_decimal_plain(Decimal("1") - slo)
    rules: list[dict[str, Any]] = []
    yaml_lines: list[str] = ["groups:", f"  - name: {service}_slo_burn_alerts", "    rules:"]
    svc_title = "".join(part.capitalize() for part in re.split(r"[-_.:]+", service) if part) or "Service"

    for tier in tiers:
        alert_name = f"{svc_title}Slo{tier['label'].replace(' ', '')}"
        sev_label = "page" if tier["severity"] == "PAGE" else "ticket"
        br_str = _format_fraction_for_prom(tier["_burn_rate_exact"])
        lw = tier["long_window"]
        sw = tier["short_window"]
        expr = (
            f'job:{metric}:rate{lw}{{service="{service}"}} >= ({br_str} * {eb_str}) '
            f'and job:{metric}:rate{sw}{{service="{service}"}} >= ({br_str} * {eb_str})'
        )
        summary = (
            f"{service} {tier['label']} ({br_str}x burn, {lw}/{sw} AND-gate): "
            f"consumes ~{tier['window_budget_consumed_pct']}% of error budget"
        )
        rule_obj: dict[str, Any] = {
            "alert": alert_name,
            "expr": expr,
            "unreachable_alert": tier["unreachable_alert"],
            "labels": {"severity": sev_label, "service": service, "tier": tier["name"]},
            "annotations": {
                "summary": summary,
                "runbook": f"https://runbooks.internal/{service}/slo-{tier['name'].replace('_', '-')}",
            },
        }
        if tier["unreachable_alert"]:
            rule_obj["warning"] = tier["warning"]
            yaml_lines.append(f"      # WARNING: {tier['warning']}")
        rules.append(rule_obj)
        yaml_lines.extend(
            [
                f"      - alert: {alert_name}",
                "        expr: |",
                "          (",
                f'            job:{metric}:rate{lw}{{service="{service}"}} >= ({br_str} * {eb_str})',
                "            and",
                f'            job:{metric}:rate{sw}{{service="{service}"}} >= ({br_str} * {eb_str})',
                "          )",
                "        labels:",
                f"          severity: {sev_label}",
                f"          service: {service}",
                f"          tier: {tier['name']}",
                "        annotations:",
                f'          summary: "{summary}"',
                f'          runbook: "https://runbooks.internal/{service}/slo-{tier["name"].replace("_", "-")}"',
            ]
        )
    return rules, "\n".join(yaml_lines)


def cmd_budget(args: argparse.Namespace) -> int:
    slo = parse_slo(args.slo)
    window_days = parse_finite_decimal(args.window_days, "--window-days")
    if window_days <= Decimal("0"):
        raise ValueError(f"--window-days must be positive, got {args.window_days}")

    qps: Decimal | None = None
    if args.qps is not None:
        qps = parse_finite_decimal(args.qps, "--qps")
        if qps < Decimal("0"):
            raise ValueError(f"--qps cannot be negative, got {args.qps}")

    validate_prom_identifiers(args.service, args.metric)

    eb = Decimal("1") - slo
    window_hours = window_days * Decimal("24")
    window_minutes = window_days * Decimal("1440")
    downtime_minutes = eb * window_minutes
    tiers_raw = build_tiers(slo, window_days, scale_to_window=args.scale_to_window)
    tiers_pub = strip_internal_tier_fields(tiers_raw)
    unreachable_any = any(t["unreachable_alert"] for t in tiers_pub)
    tier_warnings = [t["warning"] for t in tiers_pub if t["unreachable_alert"]]

    low_qps_warning = qps is not None and qps < LOW_QPS_THRESHOLD
    payload: dict[str, Any] = {
        "mode": "budget",
        "slo": round(float(slo), 10),
        "slo_pct": round(float(slo * Decimal("100")), 6),
        "window_days": float(window_days),
        "window_hours": round(float(window_hours), 2),
        "window_minutes": round(float(window_minutes), 2),
        "scale_to_window": bool(args.scale_to_window),
        "error_budget_ratio": round(float(eb), 10),
        "error_budget_pct": round(float(eb * Decimal("100")), 6),
        "downtime_budget_minutes": round(float(downtime_minutes), 4),
        "downtime_budget_seconds": round(float(downtime_minutes * Decimal("60")), 2),
        "quarterly_reset_recommended": slo > Decimal("0.9999"),
        "unreachable_alert": unreachable_any,
        "low_qps_warning": low_qps_warning,
        "policy_thresholds": {
            "postmortem_single_incident_eb_pct": float(POSTMORTEM_SINGLE_INCIDENT_PCT),
            "feature_freeze_rolling_eb_pct": float(FEATURE_FREEZE_EB_PCT),
            "low_qps_threshold_rps": float(LOW_QPS_THRESHOLD),
        },
        "tiers": tiers_pub,
    }
    if tier_warnings:
        payload["warnings"] = tier_warnings
    if low_qps_warning:
        payload["low_qps_guidance"] = (
            f"Traffic ({float(qps)} RPS) is below {float(LOW_QPS_THRESHOLD)} RPS; request-ratio burn rates "
            "flap on 1-2 failures. Use time-windowed good-minutes SLIs or synthetic canary probes."
        )
    if args.prom_rules:
        prom_rules, prom_yaml = build_prom_rules(tiers_raw, slo, args.service, args.metric)
        payload["prom_rules"] = prom_rules
        payload["prom_rules_yaml"] = prom_yaml

    print(json.dumps(payload, indent=2, allow_nan=False))
    return 0


def validate_pair(name: str, bad: int | None, total: int | None) -> tuple[int, int] | None:
    if bad is None and total is None:
        return None
    if bad is None or total is None:
        raise ValueError(f"Window '{name}' requires both --bad-{name} and --total-{name}")
    if bad < 0:
        raise ValueError(f"--bad-{name} cannot be negative, got {bad}")
    if total < 0:
        raise ValueError(f"--total-{name} cannot be negative, got {total}")
    if bad > total:
        raise ValueError(f"--bad-{name} ({bad}) cannot exceed --total-{name} ({total})")
    return bad, total


def cmd_eval(args: argparse.Namespace) -> int:
    slo = parse_slo(args.slo)
    window_days = parse_finite_decimal(args.window_days, "--window-days")
    if window_days <= Decimal("0"):
        raise ValueError(f"--window-days must be positive, got {args.window_days}")

    qps_arg: Decimal | None = None
    if args.qps is not None:
        qps_arg = parse_finite_decimal(args.qps, "--qps")
        if qps_arg < Decimal("0"):
            raise ValueError(f"--qps cannot be negative, got {args.qps}")

    eb_consumed_pct: Decimal | None = None
    if args.eb_consumed_pct is not None:
        eb_consumed_pct = parse_finite_decimal(args.eb_consumed_pct, "--eb-consumed-pct")
        if eb_consumed_pct < Decimal("0"):
            raise ValueError(f"--eb-consumed-pct cannot be negative, got {args.eb_consumed_pct}")

    incident_eb_pct: Decimal | None = None
    if args.incident_eb_pct is not None:
        incident_eb_pct = parse_finite_decimal(args.incident_eb_pct, "--incident-eb-pct")
        if incident_eb_pct < Decimal("0"):
            raise ValueError(f"--incident-eb-pct cannot be negative, got {args.incident_eb_pct}")

    eb = Decimal("1") - slo
    eb_f = Fraction(eb)
    tiers_map = {t["name"]: t for t in build_tiers(slo, window_days, scale_to_window=args.scale_to_window)}

    windows: dict[str, tuple[int, int] | None] = {
        "5m": validate_pair("5m", args.bad_5m, args.total_5m),
        "30m": validate_pair("30m", args.bad_30m, args.total_30m),
        "1h": validate_pair("1h", args.bad_1h, args.total_1h),
        "2h": validate_pair("2h", args.bad_2h, args.total_2h),
        "6h": validate_pair("6h", args.bad_6h, args.total_6h),
        "1d": validate_pair("1d", args.bad_1d, args.total_1d),
        "3d": validate_pair("3d", args.bad_3d, args.total_3d),
    }

    tier_pairs = [
        ("fast_burn", "1h", "5m"),
        ("slow_burn", "6h", "30m"),
        ("mid_burn", "1d", "2h"),
        ("budget_drift", "3d", "6h"),
    ]
    evaluated_tiers: list[dict[str, Any]] = []
    triggered_alerts: list[dict[str, Any]] = []
    any_zero_traffic = False

    for tier_name, lw, sw in tier_pairs:
        l_val = windows[lw]
        s_val = windows[sw]
        if l_val is None and s_val is None:
            continue
        # 6h is shared between slow_burn (as L) and budget_drift (as S)
        if tier_name == "slow_burn" and l_val is not None and s_val is None and windows["3d"] is not None:
            continue
        if tier_name == "budget_drift" and s_val is not None and l_val is None and windows["30m"] is not None:
            continue
        if l_val is None or s_val is None:
            raise ValueError(
                f"Tier '{tier_name}' requires paired long ({lw}) and short ({sw}) window counts "
                "for the S = L/12 AND-gate."
            )

        t = tiers_map[tier_name]
        thresh_f: Fraction = t["_burn_rate_exact"]

        l_zero = l_val[1] == 0
        s_zero = s_val[1] == 0
        tier_zero = l_zero or s_zero
        if tier_zero:
            any_zero_traffic = True

        l_err_f = Fraction(0) if l_zero else Fraction(l_val[0], l_val[1])
        s_err_f = Fraction(0) if s_zero else Fraction(s_val[0], s_val[1])
        l_burn_f = Fraction(0) if l_zero else (l_err_f / eb_f)
        s_burn_f = Fraction(0) if s_zero else (s_err_f / eb_f)

        l_ge = (not l_zero) and (l_burn_f >= thresh_f)
        s_ge = (not s_zero) and (s_burn_f >= thresh_f)
        triggered = l_ge and s_ge
        suppressed_by_short = l_ge and (not s_ge)

        entry: dict[str, Any] = {
            "tier": tier_name,
            "severity": t["severity"],
            "burn_rate_threshold": t["burn_rate"],
            "long_window": lw,
            "short_window": sw,
            "long_error_rate": 0.0 if l_zero else round(float(l_err_f), 8),
            "short_error_rate": 0.0 if s_zero else round(float(s_err_f), 8),
            "long_burn_rate": 0.0 if l_zero else round(float(l_burn_f), 4),
            "short_burn_rate": 0.0 if s_zero else round(float(s_burn_f), 4),
            "zero_traffic": tier_zero,
            "unreachable_alert": t["unreachable_alert"],
            "triggered": triggered,
            "suppressed_by_short_window": suppressed_by_short,
        }
        if t["unreachable_alert"]:
            entry["warning"] = t["warning"]
        evaluated_tiers.append(entry)
        if triggered:
            triggered_alerts.append(entry)

    if not evaluated_tiers and eb_consumed_pct is None and incident_eb_pct is None:
        raise ValueError(
            "Provide at least one paired MWMBR window (--bad-1h/--total-1h + --bad-5m/--total-5m, etc.) "
            "or --eb-consumed-pct / --incident-eb-pct."
        )

    # Determine QPS (explicit or inferred from shortest supplied window)
    window_secs = {"5m": 300, "30m": 1800, "1h": 3600, "2h": 7200, "6h": 21600, "1d": 86400, "3d": 259200}
    inferred_qps: Decimal | None = None
    for w_key in ("5m", "30m", "1h", "2h", "6h", "1d", "3d"):
        w_pair = windows[w_key]
        if w_pair is not None:
            inferred_qps = Decimal(w_pair[1]) / Decimal(window_secs[w_key])
            break
    effective_qps_d = qps_arg if qps_arg is not None else inferred_qps
    effective_qps = round(float(effective_qps_d), 4) if effective_qps_d is not None else None
    low_qps_warning = (effective_qps_d is not None and effective_qps_d < LOW_QPS_THRESHOLD) or any_zero_traffic

    severities = {a["severity"] for a in triggered_alerts}
    if "PAGE" in severities:
        alert_severity = "PAGE"
    elif "TICKET" in severities:
        alert_severity = "TICKET"
    else:
        alert_severity = "OK"

    postmortem_required = incident_eb_pct is not None and incident_eb_pct > POSTMORTEM_SINGLE_INCIDENT_PCT
    feature_freeze = eb_consumed_pct is not None and eb_consumed_pct >= FEATURE_FREEZE_EB_PCT

    policy_violations: list[str] = []
    for a in triggered_alerts:
        if a["severity"] == "PAGE":
            policy_violations.append(f"{a['tier']}_page")
    if postmortem_required:
        policy_violations.append("postmortem_required_gt_20pct")
    if feature_freeze:
        policy_violations.append("feature_freeze_100pct")

    if policy_violations:
        status = "POLICY_VIOLATION"
        exit_code = 1
    elif alert_severity == "TICKET":
        status = "TICKET"
        exit_code = 0
    else:
        status = "OK"
        exit_code = 0

    unreachable_any = any(e["unreachable_alert"] for e in evaluated_tiers)
    payload: dict[str, Any] = {
        "mode": "eval",
        "status": status,
        "alert_severity": alert_severity,
        "slo": round(float(slo), 10),
        "slo_pct": round(float(slo * Decimal("100")), 6),
        "window_days": float(window_days),
        "scale_to_window": bool(args.scale_to_window),
        "error_budget_ratio": round(float(eb), 10),
        "downtime_budget_minutes": round(float(eb * window_days * Decimal("1440")), 4),
        "quarterly_reset_recommended": slo > Decimal("0.9999"),
        "unreachable_alert": unreachable_any,
        "zero_traffic": any_zero_traffic,
        "evaluated_tiers": evaluated_tiers,
        "triggered_alerts": triggered_alerts,
        "eb_consumed_pct": float(eb_consumed_pct) if eb_consumed_pct is not None else None,
        "incident_eb_pct": float(incident_eb_pct) if incident_eb_pct is not None else None,
        "postmortem_required": postmortem_required,
        "feature_freeze": feature_freeze,
        "policy_violations": policy_violations,
        "effective_qps": effective_qps,
        "low_qps_warning": low_qps_warning,
    }
    if unreachable_any:
        payload["warnings"] = [e["warning"] for e in evaluated_tiers if e["unreachable_alert"]]
    if low_qps_warning:
        if any_zero_traffic:
            payload["low_qps_guidance"] = (
                "Zero-traffic window detected (total=0); burn rate treated as 0.0. Verify traffic routing "
                "and use good-minutes SLIs or synthetic canary probes for low-volume endpoints."
            )
        else:
            payload["low_qps_guidance"] = (
                f"Effective QPS ({effective_qps}) is below {float(LOW_QPS_THRESHOLD)} RPS; verify against "
                "good-minutes SLIs or synthetic canary probes to avoid low-volume false pages."
            )
    if eb_consumed_pct is not None and incident_eb_pct is None:
        payload["postmortem_note"] = (
            "Pass --incident-eb-pct to evaluate the >20% single-incident blameless postmortem trigger."
        )

    print(json.dumps(payload, indent=2, allow_nan=False))
    return exit_code


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description=(__doc__ or "").replace("%", "%%"),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = ap.add_subparsers(dest="command", required=True)

    p_budget = sub.add_parser("budget", help="Compute downtime budget, MWMBR tiers, and Prometheus rules.")
    p_budget.add_argument("--slo", type=str, required=True, help="SLO target as pct (99.9) or ratio (0.999).")
    p_budget.add_argument("--window-days", type=str, default="28", help="Compliance window in days (default: 28).")
    p_budget.add_argument("--qps", type=str, default=None, help="Expected steady-state RPS (flags <10 RPS).")
    p_budget.add_argument(
        "--scale-to-window",
        action="store_true",
        help="Scale MWMBR burn-rate thresholds to --window-days (default: classic 30d fixed thresholds).",
    )
    p_budget.add_argument("--prom-rules", action="store_true", help="Include Prometheus Alertmanager MWMBR rules.")
    p_budget.add_argument("--service", default="service", help="Service label for Prometheus rules.")
    p_budget.add_argument("--metric", default="sli_error_ratio", help="Base SLI recording-rule metric name.")

    p_eval = sub.add_parser("eval", help="Evaluate live MWMBR burn rates and error-budget policy triggers.")
    p_eval.add_argument("--slo", type=str, required=True, help="SLO target as pct (99.9) or ratio (0.999).")
    p_eval.add_argument("--window-days", type=str, default="28", help="Compliance window in days (default: 28).")
    p_eval.add_argument(
        "--scale-to-window",
        action="store_true",
        help="Scale MWMBR burn-rate thresholds to --window-days (default: classic 30d fixed thresholds).",
    )
    for win in ("5m", "30m", "1h", "2h", "6h", "1d", "3d"):
        p_eval.add_argument(f"--bad-{win}", type=int, default=None, help=f"Bad events in {win} window.")
        p_eval.add_argument(f"--total-{win}", type=int, default=None, help=f"Total events in {win} window.")
    p_eval.add_argument(
        "--eb-consumed-pct",
        type=str,
        default=None,
        help="Rolling window error budget consumed in percent (>=100 triggers feature_freeze).",
    )
    p_eval.add_argument(
        "--incident-eb-pct",
        type=str,
        default=None,
        help="Single-incident error budget consumed in percent (>20 triggers postmortem_required).",
    )
    p_eval.add_argument("--qps", type=str, default=None, help="Observed RPS override for <10 RPS low-QPS guard.")

    return ap


def main() -> int:
    parser = build_parser()
    try:
        args = parser.parse_args()
        if args.command == "budget":
            return cmd_budget(args)
        if args.command == "eval":
            return cmd_eval(args)
        raise ValueError(f"Unknown command: {args.command}")
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2
    except Exception as exc:
        print(json.dumps({"status": "error", "error": str(exc)}, indent=2, allow_nan=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
