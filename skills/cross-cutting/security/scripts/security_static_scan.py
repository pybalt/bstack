#!/usr/bin/env python3
"""Deterministic static security scanner & CycloneDX 1.6 CBOM exporter.

Zero-dependency Python 3.10+ stdlib scanner implementing 20 high-precision rules
across 4 security families:
  - Secrets (SEC001-SEC005): AWS keys, GitHub tokens, PEM private keys, API keys,
    hardcoded DB credentials / high-entropy secret assignments (STRICTLY REDACTED).
  - Dangerous Sinks (SEC006-SEC010): eval/exec, shell injection, unsafe deser,
    SQL string interpolation, disabled TLS/JWT verification (Python AST + regex).
  - CI/CD GitHub Actions (SEC011-SEC015): unpinned action tags, template injection,
    pull_request_target checkout, excessive permissions, persist-credentials.
  - PQC & Deprecated Crypto (SEC016-SEC020 + --cbom): broken primitives (MD5/SHA1/
    RC4/DES/ECB/RSA-1024/PKCS1v15), Shor-vulnerable PK (NIST IR 8547 lvl 0),
    Grover-weakened AES-128, TLS < 1.2 (SSLv2/SSLv3/TLSv1.0/TLSv1.1),
    non-hybrid TLS/OpenSSH KEX.

Exit codes:
  0 = clean or warnings below --fail-on threshold
  1 = >= 1 blocking finding at or above --fail-on threshold
  2 = CLI / IO / usage error (structured JSON written to stderr)
"""

from __future__ import annotations

import argparse
import ast
import datetime
import fnmatch
import hashlib
import json
import math
import os
import re
import sys
import uuid
from pathlib import Path
from typing import Any

TOOL_NAME = "security_static_scan"
TOOL_VERSION = "1.0.0"

SEVERITY_ORDER = {"low": 1, "medium": 2, "high": 3, "critical": 4}
FAIL_ON_MAP = {"any": 1, "low": 1, "medium": 2, "high": 3, "critical": 4}

DEFAULT_EXCLUDES = {
    ".git",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    "dist",
    "build",
    ".tox",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".next",
    "coverage",
    "vendor",
}

DEFAULT_EXCLUDED_FILES = {
    "package-lock.json",
    "yarn.lock",
    "pnpm-lock.yaml",
    "poetry.lock",
    "uv.lock",
    "Cargo.lock",
    "composer.lock",
    "Gemfile.lock",
}

BINARY_EXTS = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".svg", ".pdf",
    ".zip", ".tar", ".gz", ".bz2", ".xz", ".7z", ".jar", ".war",
    ".exe", ".dll", ".so", ".dylib", ".pyc", ".pyo", ".wasm",
    ".woff", ".woff2", ".ttf", ".eot", ".mp3", ".mp4", ".mov", ".bin",
}

CODE_EXTS = {
    ".py", ".js", ".ts", ".jsx", ".tsx", ".mjs", ".cjs", ".go",
    ".sh", ".bash", ".rb", ".php", ".java", ".rs", ".c", ".h", ".cpp",
}

CRYPTO_CONFIG_EXTS = {
    ".conf", ".nginx", ".cfg", ".ini", ".toml", ".tf", ".hcl",
    ".yaml", ".yml", ".json", ".env",
}

CRYPTO_CONFIG_NAMES = {
    "sshd_config", "ssh_config", "nginx.conf", "haproxy.cfg", "caddyfile",
}

PROSE_EXTS = {".md", ".rst", ".txt", ".adoc"}

# Secret detection patterns built via concatenation/character classes so
# static secret scanners never flag the scanner's own source code.
RE_AWS_KEY = re.compile(r"\bA" + r"[KS]IA[0-9A-Z]{16}\b")
RE_GH_TOKEN = re.compile(
    r"\b(?:gh" + r"[oprsu]_[A-Za-z0-9]{20,}|github_" + r"pat_[A-Za-z0-9_]{22,})\b"
)
RE_PEM_KEY = re.compile(
    "-" * 5
    + r"BEGIN (?:RSA |EC |OPENSSH |DSA |PGP |ENCRYPTED )?PRIVATE KEY"
    + "-" * 5
)
RE_API_KEY = re.compile(
    r"\b(?:"
    + r"sk" + r"[-_](?:live|proj|ant|test)[A-Za-z0-9_-]{16,}|"
    + r"sk" + r"-[A-Za-z0-9]{32,}|"
    + r"AI" + r"za[0-9A-Za-z_-]{35,}|"
    + r"gl" + r"pat-[A-Za-z0-9_-]{20,}|"
    + r"xox" + r"[baprs]-[0-9A-Za-z-]{10,}|"
    + r"npm" + r"_[A-Za-z0-9]{36}|"
    + r"pypi" + r"-AgEI[A-Za-z0-9_-]{20,}"
    + r")\b"
)
RE_DB_URI_CRED = re.compile(
    r"\b(?:postgres(?:ql)?|mysql|mariadb|mongodb(?:\+srv)?|redis|rediss|amqp|amqps|mssql)"
    r"://([^:\s/@'\"`]+):([^@\s/'\"`]{6,})@([^/\s'\"`]+)",
    re.IGNORECASE,
)
RE_SECRET_ASSIGN = re.compile(
    r"(?i)['\"]?\b([A-Za-z0-9_-]*(?:api_?key|secret_?key|client_?secret|access_?token|"
    r"auth_?token|private_?key|db_?password|database_?password|master_?key|signing_?key))\b['\"]?"
    r"\s*(?:=|:)\s*(?:['\"]([^'\"\n]{20,})['\"]|([^\s#'\"`,;}{)\]&]{20,}))"
)

PLACEHOLDER_SUBSTRINGS = (
    "changeme", "example", "placeholder", "redacted", "dummy", "sample",
    "your_", "replace_me", "replace-me", "fake_", "test_", "mock_",
    "not_a_secret", "insert_", "xxxx", "000000", "123456", "abcdef",
    "password", "secret_here", "token_here",
)

SQL_CLAUSE_RE = re.compile(
    r"\b(?:SELECT\s+.+\s+FROM|UPDATE\s+\S+\s+SET|DELETE\s+FROM|INSERT\s+INTO)\b",
    re.IGNORECASE | re.DOTALL,
)

INLINE_IGNORE_RE = re.compile(r"#\s*sec-ignore:\s*(SEC\d{3})\b")


def shannon_entropy(text: str) -> float:
    if not text:
        return 0.0
    counts: dict[str, int] = {}
    for ch in text:
        counts[ch] = counts.get(ch, 0) + 1
    length = len(text)
    return -sum((c / length) * math.log2(c / length) for c in counts.values())


def is_placeholder(val: str) -> bool:
    low = val.lower().strip()
    if any(tok in low for tok in PLACEHOLDER_SUBSTRINGS):
        return True
    if low.startswith(("${", "{{", "<", "$", "env.", "os.environ", "http://", "https://", "arn:aws:")):
        return True
    if len(set(low)) <= 4:
        return True
    return False


def make_fingerprint(rule_id: str, rel_file: str, line: int, discriminator: str) -> str:
    payload = f"{rule_id}|{rel_file}|{line}|{discriminator}".encode("utf-8", errors="replace")
    return hashlib.sha256(payload).hexdigest()[:16]


def _redact_secret_assign(match: re.Match[str]) -> str:
    val_grp = 2 if match.group(2) is not None else 3
    val = match.group(val_grp)
    if not val or is_placeholder(val):
        return match.group(0)
    rel_start = match.start(val_grp) - match.start(0)
    rel_end = match.end(val_grp) - match.start(0)
    full = match.group(0)
    return full[:rel_start] + "***REDACTED***" + full[rel_end:]


def redact_snippet(text: str, max_len: int = 120) -> str:
    clean = text.strip().replace("\r", "")
    # Always scrub ALL secret patterns before truncation across every rule category
    clean = RE_AWS_KEY.sub("***REDACTED***", clean)
    clean = RE_GH_TOKEN.sub("***REDACTED***", clean)
    clean = RE_PEM_KEY.sub("***REDACTED***", clean)
    clean = RE_API_KEY.sub("***REDACTED***", clean)
    clean = RE_DB_URI_CRED.sub(
        lambda m: m.group(0).replace(f":{m.group(2)}@", ":***REDACTED***@", 1),
        clean,
    )
    clean = RE_SECRET_ASSIGN.sub(_redact_secret_assign, clean)
    if len(clean) > max_len:
        return clean[: max_len - 3] + "..."
    return clean


class ScanContext:
    def __init__(
        self,
        root: Path,
        modes: set[str],
        allow_inline_ignore: bool,
        baseline_fps: set[str],
    ) -> None:
        self.root = root
        self.modes = modes
        self.allow_inline_ignore = allow_inline_ignore
        self.baseline_fps = baseline_fps
        self.findings: list[dict[str, Any]] = []
        self.cbom_assets: dict[tuple[str, str, str, int], dict[str, Any]] = {}
        self.warnings: list[str] = []
        self.scanned_files = 0

    def rel_path(self, path: Path) -> str:
        try:
            return path.resolve().relative_to(self.root.resolve()).as_posix()
        except ValueError:
            return path.as_posix()

    def record_cbom_asset(
        self,
        name: str,
        asset_type: str,
        primitive: str,
        nist_quantum_level: int,
        rel_file: str,
        line: int,
        param_set: str | None = None,
        deprecated_after: int | None = None,
        disallowed_after: int | None = None,
        protocol_type: str | None = None,
        protocol_version: str | None = None,
    ) -> None:
        key = (name, asset_type, primitive, nist_quantum_level)
        if key not in self.cbom_assets:
            props: list[dict[str, str]] = []
            if deprecated_after is not None:
                props.append({"name": "nist:ir8547:deprecatedAfter", "value": str(deprecated_after)})
            if disallowed_after is not None:
                props.append({"name": "nist:ir8547:disallowedAfter", "value": str(disallowed_after)})

            if asset_type == "protocol":
                crypto_props: dict[str, Any] = {
                    "assetType": "protocol",
                    "protocolProperties": {
                        "type": protocol_type or "tls",
                        "version": protocol_version or name,
                    },
                }
            else:
                alg_props: dict[str, Any] = {
                    "primitive": primitive,
                    "nistQuantumSecurityLevel": nist_quantum_level,
                }
                if param_set:
                    alg_props["parameterSetIdentifier"] = param_set
                crypto_props = {
                    "assetType": asset_type,
                    "algorithmProperties": alg_props,
                }

            ref_seed = f"{name}|{asset_type}|{primitive}|{nist_quantum_level}".encode("utf-8")
            entry: dict[str, Any] = {
                "type": "cryptographic-asset",
                "bom-ref": f"crypto-{hashlib.sha256(ref_seed).hexdigest()[:16]}",
                "name": name,
                "cryptoProperties": crypto_props,
                "evidence": {"occurrences": []},
            }
            if props:
                entry["properties"] = props
            self.cbom_assets[key] = entry
        occ = {"location": rel_file, "line": line}
        if occ not in self.cbom_assets[key]["evidence"]["occurrences"]:
            self.cbom_assets[key]["evidence"]["occurrences"].append(occ)

    def add_finding(
        self,
        *,
        rule_id: str,
        trap_id: str,
        severity: str,
        category: str,
        cwe: str,
        rel_file: str,
        line: int,
        match_redacted: str,
        remediation: str,
        raw_line: str = "",
        discriminator: str = "",
        pqc_metadata: dict[str, Any] | None = None,
    ) -> None:
        if self.allow_inline_ignore and raw_line:
            m = INLINE_IGNORE_RE.search(raw_line)
            if m and m.group(1) == rule_id:
                return
        fp = make_fingerprint(rule_id, rel_file, line, discriminator or match_redacted)
        if fp in self.baseline_fps:
            return
        # Strictly prevent raw secret values in secrets category
        safe_preview = "***REDACTED***" if category == "secrets" else redact_snippet(match_redacted)
        item: dict[str, Any] = {
            "rule_id": rule_id,
            "trap_id": trap_id,
            "severity": severity,
            "category": category,
            "cwe": cwe,
            "file": rel_file,
            "line": line,
            "match_redacted": safe_preview,
            "fingerprint": fp,
            "remediation": remediation,
        }
        if pqc_metadata is not None:
            item["pqc_metadata"] = pqc_metadata
        self.findings.append(item)


# ---------------------------------------------------------------------------
# Family 1: Secrets (SEC001-SEC005) — STRICTLY REDACTED
# ---------------------------------------------------------------------------
def scan_secrets(ctx: ScanContext, rel_file: str, lines: list[str]) -> None:
    for idx, line in enumerate(lines, start=1):
        for m in RE_AWS_KEY.finditer(line):
            ctx.add_finding(
                rule_id="SEC001",
                trap_id="sec/cicd-excessive-token",
                severity="critical",
                category="secrets",
                cwe="CWE-798",
                rel_file=rel_file,
                line=idx,
                match_redacted="***REDACTED***",
                discriminator=m.group(0),
                raw_line=line,
                remediation="Revoke AWS access key immediately and switch to short-lived OIDC/IAM roles.",
            )
        for m in RE_GH_TOKEN.finditer(line):
            ctx.add_finding(
                rule_id="SEC002",
                trap_id="sec/cicd-excessive-token",
                severity="critical",
                category="secrets",
                cwe="CWE-798",
                rel_file=rel_file,
                line=idx,
                match_redacted="***REDACTED***",
                discriminator=m.group(0),
                raw_line=line,
                remediation="Revoke GitHub token immediately and use short-lived GitHub App or OIDC tokens.",
            )
        for m in RE_PEM_KEY.finditer(line):
            ctx.add_finding(
                rule_id="SEC003",
                trap_id="sec/cicd-excessive-token",
                severity="critical",
                category="secrets",
                cwe="CWE-798",
                rel_file=rel_file,
                line=idx,
                match_redacted="***REDACTED***",
                discriminator=m.group(0),
                raw_line=line,
                remediation="Remove private key material from source, rotate keypair, and store in KMS/HSM.",
            )
        for m in RE_API_KEY.finditer(line):
            ctx.add_finding(
                rule_id="SEC004",
                trap_id="sec/cicd-excessive-token",
                severity="critical",
                category="secrets",
                cwe="CWE-798",
                rel_file=rel_file,
                line=idx,
                match_redacted="***REDACTED***",
                discriminator=m.group(0),
                raw_line=line,
                remediation="Revoke exposed API key and inject credentials via KMS/Secrets Manager at runtime.",
            )
        for m in RE_DB_URI_CRED.finditer(line):
            pwd = m.group(2)
            if not is_placeholder(pwd) and shannon_entropy(pwd) >= 2.8:
                ctx.add_finding(
                    rule_id="SEC005",
                    trap_id="sec/cicd-excessive-token",
                    severity="high",
                    category="secrets",
                    cwe="CWE-798",
                    rel_file=rel_file,
                    line=idx,
                    match_redacted="***REDACTED***",
                    discriminator=pwd,
                    raw_line=line,
                    remediation="Remove embedded DB password from connection URI; use IAM/OIDC auth or Secrets Manager.",
                )
        for m in RE_SECRET_ASSIGN.finditer(line):
            val = m.group(2) or m.group(3) or ""
            if val and not is_placeholder(val) and shannon_entropy(val) >= 4.0:
                ctx.add_finding(
                    rule_id="SEC005",
                    trap_id="sec/cicd-excessive-token",
                    severity="high",
                    category="secrets",
                    cwe="CWE-798",
                    rel_file=rel_file,
                    line=idx,
                    match_redacted="***REDACTED***",
                    discriminator=val,
                    raw_line=line,
                    remediation="Remove hardcoded high-entropy secret literal; load from KMS or runtime environment.",
                )


# ---------------------------------------------------------------------------
# Family 2 & 4 (Python AST): Sinks (SEC006-SEC010) & Crypto/PQC (SEC016-SEC020)
# ---------------------------------------------------------------------------
DEPRECATED_TLS_CANONICAL: dict[str, tuple[str, str]] = {
    "ssl.PROTOCOL_SSLv2": ("SSLv2", "SSLv2"),
    "ssl.PROTOCOL_SSLv3": ("SSLv3", "SSLv3"),
    "ssl.PROTOCOL_TLSv1": ("TLSv1", "1.0"),
    "ssl.PROTOCOL_TLSv1_1": ("TLSv1.1", "1.1"),
    "TLSVersion.SSLv3": ("SSLv3", "SSLv3"),
    "TLSVersion.TLSv1": ("TLSv1", "1.0"),
    "TLSVersion.TLSv1_1": ("TLSv1.1", "1.1"),
    "ssl.TLSVersion.SSLv3": ("SSLv3", "SSLv3"),
    "ssl.TLSVersion.TLSv1": ("TLSv1", "1.0"),
    "ssl.TLSVersion.TLSv1_1": ("TLSv1.1", "1.1"),
}


def _dotted_name(node: ast.AST) -> str:
    parts: list[str] = []
    cur: ast.AST | None = node
    while isinstance(cur, ast.Attribute):
        parts.append(cur.attr)
        cur = cur.value
    if isinstance(cur, ast.Name):
        parts.append(cur.id)
    return ".".join(reversed(parts))


def _build_import_aliases(tree: ast.AST) -> dict[str, str]:
    aliases: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname:
                    aliases[alias.asname] = alias.name
                else:
                    top = alias.name.split(".", 1)[0]
                    aliases[top] = top
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            for alias in node.names:
                if alias.name == "*":
                    continue
                local = alias.asname or alias.name
                full = f"{mod}.{alias.name}" if mod else alias.name
                aliases[local] = full
    return aliases


def _resolve_name(node: ast.AST, aliases: dict[str, str]) -> str:
    raw = _dotted_name(node)
    if not raw:
        return ""
    parts = raw.split(".")
    head = parts[0]
    if head in aliases:
        return ".".join([aliases[head]] + parts[1:])
    return raw


def _matches_canonical(fname: str, targets: set[str]) -> bool:
    if fname in targets:
        return True
    return any(fname.endswith("." + t) for t in targets)


def _is_http_client_call(fname: str) -> bool:
    if not fname:
        return False
    low_parts = [p.lower() for p in fname.split(".")]
    if "jwt" in low_parts:
        return False
    for part in low_parts:
        if part in {"requests", "httpx", "urllib3", "aiohttp"}:
            return True
        if "session" in part or "client" in part:
            return True
    return False


def _kwarg_value(call: ast.Call, name: str) -> ast.AST | None:
    for kw in call.keywords:
        if kw.arg == name:
            return kw.value
    return None


def _is_const_bool(node: ast.AST | None, expected: bool) -> bool:
    return isinstance(node, ast.Constant) and node.value is expected


def _is_const_int(node: ast.AST | None) -> int | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, int) and not isinstance(node.value, bool):
        return node.value
    return None


def _is_const_expr(node: ast.AST) -> bool:
    if isinstance(node, ast.Constant):
        return True
    if isinstance(node, (ast.Tuple, ast.List)):
        return all(_is_const_expr(e) for e in node.elts)
    if isinstance(node, ast.Dict):
        return all(
            (k is None or _is_const_expr(k)) and _is_const_expr(v)
            for k, v in zip(node.keys, node.values)
        )
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return _is_const_expr(node.left) and _is_const_expr(node.right)
    if isinstance(node, ast.JoinedStr):
        return all(
            isinstance(v, ast.Constant)
            or (isinstance(v, ast.FormattedValue) and _is_const_expr(v.value))
            for v in node.values
        )
    return False


def _sql_template_text(node: ast.AST) -> str:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        parts: list[str] = []
        for v in node.values:
            if isinstance(v, ast.Constant) and isinstance(v.value, str):
                parts.append(v.value)
            else:
                parts.append("X")
        return "".join(parts)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return _sql_template_text(node.left) + _sql_template_text(node.right)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod):
        return _sql_template_text(node.left)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "format":
        return _sql_template_text(node.func.value)
    return "X"


def _is_dynamic_sql(node: ast.AST) -> bool:
    if isinstance(node, ast.JoinedStr):
        has_dynamic = any(
            isinstance(v, ast.FormattedValue) and not _is_const_expr(v.value)
            for v in node.values
        )
        return has_dynamic and bool(SQL_CLAUSE_RE.search(_sql_template_text(node)))
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        has_dynamic = not (_is_const_expr(node.left) and _is_const_expr(node.right))
        return has_dynamic and bool(SQL_CLAUSE_RE.search(_sql_template_text(node)))
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod):
        has_dynamic = not _is_const_expr(node.right)
        return has_dynamic and bool(SQL_CLAUSE_RE.search(_sql_template_text(node)))
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "format":
        has_dynamic = any(not _is_const_expr(a) for a in node.args) or any(
            not _is_const_expr(kw.value) for kw in node.keywords
        )
        return has_dynamic and bool(SQL_CLAUSE_RE.search(_sql_template_text(node.func.value)))
    return False


class _PythonSecurityVisitor(ast.NodeVisitor):
    def __init__(
        self,
        ctx: ScanContext,
        rel_file: str,
        lines: list[str],
        aliases: dict[str, str],
    ) -> None:
        self.ctx = ctx
        self.rel_file = rel_file
        self.lines = lines
        self.aliases = aliases
        self.do_sinks = "sinks" in ctx.modes
        self.do_pqc = "pqc" in ctx.modes
        self.tainted_stack: list[set[str]] = [set()]

    def _raw_line(self, line_no: int) -> str:
        return self.lines[line_no - 1] if 1 <= line_no <= len(self.lines) else ""

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self.tainted_stack.append(set())
        try:
            self.generic_visit(node)
        finally:
            self.tainted_stack.pop()

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self.tainted_stack.append(set())
        try:
            self.generic_visit(node)
        finally:
            self.tainted_stack.pop()

    def _check_tls_attr_assign(self, target: ast.AST, value: ast.AST, line_no: int) -> None:
        if not self.do_sinks or not isinstance(target, ast.Attribute):
            return
        raw_line = self._raw_line(line_no)
        if target.attr == "verify_mode":
            val_name = _resolve_name(value, self.aliases)
            if val_name in {"ssl.CERT_NONE", "CERT_NONE"} or (
                isinstance(value, ast.Attribute) and value.attr == "CERT_NONE"
            ):
                self.ctx.add_finding(
                    rule_id="SEC010",
                    trap_id="sec/auth-jwt-alg-confusion",
                    severity="high",
                    category="sinks",
                    cwe="CWE-295",
                    rel_file=self.rel_file,
                    line=line_no,
                    match_redacted=raw_line,
                    raw_line=raw_line,
                    remediation="Do not set ssl verify_mode to CERT_NONE; require ssl.CERT_REQUIRED.",
                )
        elif target.attr == "check_hostname" and _is_const_bool(value, False):
            self.ctx.add_finding(
                rule_id="SEC010",
                trap_id="sec/auth-jwt-alg-confusion",
                severity="high",
                category="sinks",
                cwe="CWE-295",
                rel_file=self.rel_file,
                line=line_no,
                match_redacted=raw_line,
                raw_line=raw_line,
                remediation="Keep TLS check_hostname=True to prevent MITM certificate substitution.",
            )

    def visit_Assign(self, node: ast.Assign) -> None:
        line_no = getattr(node, "lineno", 1)
        is_dyn = self.do_sinks and _is_dynamic_sql(node.value)
        cur_tainted = self.tainted_stack[-1]
        for tgt in node.targets:
            self._check_tls_attr_assign(tgt, node.value, line_no)
            if isinstance(tgt, ast.Name):
                if is_dyn:
                    cur_tainted.add(tgt.id)
                else:
                    cur_tainted.discard(tgt.id)
        self.generic_visit(node)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        line_no = getattr(node, "lineno", 1)
        if node.value is not None:
            self._check_tls_attr_assign(node.target, node.value, line_no)
            if isinstance(node.target, ast.Name):
                cur_tainted = self.tainted_stack[-1]
                if self.do_sinks and _is_dynamic_sql(node.value):
                    cur_tainted.add(node.target.id)
                else:
                    cur_tainted.discard(node.target.id)
        self.generic_visit(node)

    def visit_AugAssign(self, node: ast.AugAssign) -> None:
        if (
            self.do_sinks
            and isinstance(node.target, ast.Name)
            and isinstance(node.op, ast.Add)
            and _is_dynamic_sql(node.value)
        ):
            self.tainted_stack[-1].add(node.target.id)
        self.generic_visit(node)

    def _check_deprecated_tls_ref(self, node: ast.AST) -> None:
        if not self.do_pqc:
            return
        dname = _resolve_name(node, self.aliases)
        if dname in DEPRECATED_TLS_CANONICAL:
            line_no = getattr(node, "lineno", 1)
            raw_line = self._raw_line(line_no)
            proto_name, proto_ver = DEPRECATED_TLS_CANONICAL[dname]
            self.ctx.record_cbom_asset(
                proto_name,
                "protocol",
                "tls",
                0,
                self.rel_file,
                line_no,
                protocol_type="tls",
                protocol_version=proto_ver,
            )
            self.ctx.add_finding(
                rule_id="SEC019",
                trap_id="sec/crypto-weak-hash-or-ecb",
                severity="high",
                category="pqc",
                cwe="CWE-327",
                rel_file=self.rel_file,
                line=line_no,
                match_redacted=raw_line,
                raw_line=raw_line,
                remediation="Remove legacy SSLv2/SSLv3/TLSv1.0/TLSv1.1 protocol pins; enforce TLS 1.3 (minimum TLSv1.3).",
            )

    def visit_Attribute(self, node: ast.Attribute) -> None:
        self._check_deprecated_tls_ref(node)
        self.generic_visit(node)

    def visit_Name(self, node: ast.Name) -> None:
        self._check_deprecated_tls_ref(node)

    def visit_Call(self, node: ast.Call) -> None:
        line_no = getattr(node, "lineno", 1)
        raw_line = self._raw_line(line_no)
        fname = _resolve_name(node.func, self.aliases)
        attr = node.func.attr if isinstance(node.func, ast.Attribute) else fname

        # --- Sinks (SEC006-SEC010) ---
        if self.do_sinks:
            # SEC006: eval / exec
            if fname in {"eval", "exec", "builtins.eval", "builtins.exec"}:
                self.ctx.add_finding(
                    rule_id="SEC006",
                    trap_id="sec/agent-mcp-oauth-rce",
                    severity="critical",
                    category="sinks",
                    cwe="CWE-95",
                    rel_file=self.rel_file,
                    line=line_no,
                    match_redacted=raw_line,
                    raw_line=raw_line,
                    remediation="Remove eval()/exec(); use ast.literal_eval() or strict declarative dispatch.",
                )

            # SEC007: subprocess(..., shell=True) / getoutput / os.system / os.popen
            if (
                fname.startswith("subprocess.")
                or attr in {"Popen", "run", "call", "check_call", "check_output"}
            ) and _is_const_bool(_kwarg_value(node, "shell"), True):
                self.ctx.add_finding(
                    rule_id="SEC007",
                    trap_id="sec/agent-mcp-oauth-rce",
                    severity="high",
                    category="sinks",
                    cwe="CWE-78",
                    rel_file=self.rel_file,
                    line=line_no,
                    match_redacted=raw_line,
                    raw_line=raw_line,
                    remediation="Pass an explicit argv list with shell=False to eliminate shell injection.",
                )
            elif fname in {
                "os.system",
                "os.popen",
                "asyncio.create_subprocess_shell",
                "subprocess.getoutput",
                "subprocess.getstatusoutput",
            }:
                is_static_const = (
                    fname == "os.system"
                    and len(node.args) == 1
                    and isinstance(node.args[0], ast.Constant)
                )
                if not is_static_const:
                    self.ctx.add_finding(
                        rule_id="SEC007",
                        trap_id="sec/agent-mcp-oauth-rce",
                        severity="high",
                        category="sinks",
                        cwe="CWE-78",
                        rel_file=self.rel_file,
                        line=line_no,
                        match_redacted=raw_line,
                        raw_line=raw_line,
                        remediation="Replace shell execution with subprocess.run([...], shell=False).",
                    )

            # SEC008: pickle.loads/load, marshal.loads, yaml.load without SafeLoader
            if fname in {
                "pickle.loads", "pickle.load", "_pickle.loads", "_pickle.load",
                "cPickle.loads", "cPickle.load", "marshal.loads", "marshal.load",
                "yaml.unsafe_load",
            }:
                self.ctx.add_finding(
                    rule_id="SEC008",
                    trap_id="sec/agent-mcp-oauth-rce",
                    severity="critical",
                    category="sinks",
                    cwe="CWE-502",
                    rel_file=self.rel_file,
                    line=line_no,
                    match_redacted=raw_line,
                    raw_line=raw_line,
                    remediation="Avoid pickle/marshal/unsafe_load on untrusted data; use JSON or yaml.safe_load().",
                )
            elif fname in {"yaml.load", "yaml.load_all"}:
                loader = _kwarg_value(node, "Loader")
                if loader is None and len(node.args) >= 2:
                    loader = node.args[1]
                loader_name = _resolve_name(loader, self.aliases) if loader is not None else ""
                if not any(
                    loader_name == safe or loader_name.endswith("." + safe)
                    for safe in ("SafeLoader", "CSafeLoader", "BaseLoader", "CBaseLoader")
                ):
                    self.ctx.add_finding(
                        rule_id="SEC008",
                        trap_id="sec/agent-mcp-oauth-rce",
                        severity="critical",
                        category="sinks",
                        cwe="CWE-502",
                        rel_file=self.rel_file,
                        line=line_no,
                        match_redacted=raw_line,
                        raw_line=raw_line,
                        remediation="Use yaml.safe_load() or pass Loader=yaml.SafeLoader explicitly.",
                    )

            # SEC009: SQL string interpolation inside .execute()/.executemany()/.raw()
            if attr in {"execute", "executemany", "raw"} and node.args:
                arg0 = node.args[0]
                is_sqli = _is_dynamic_sql(arg0) or (
                    isinstance(arg0, ast.Name) and arg0.id in self.tainted_stack[-1]
                )
                if is_sqli:
                    self.ctx.add_finding(
                        rule_id="SEC009",
                        trap_id="sec/api-bola-bfla",
                        severity="high",
                        category="sinks",
                        cwe="CWE-89",
                        rel_file=self.rel_file,
                        line=line_no,
                        match_redacted=raw_line,
                        raw_line=raw_line,
                        remediation="Use parameterized SQL queries with bind placeholders instead of string interpolation.",
                    )

            # SEC010: Insecure JWT decode (checked BEFORE HTTP verify=False so jwt.decode(..., verify=False) keeps CWE-347)
            if fname in {"jwt.decode", "jose.jwt.decode"} or fname.endswith(".jwt.decode"):
                opts = _kwarg_value(node, "options")
                algs = _kwarg_value(node, "algorithms")
                if algs is None and len(node.args) >= 3:
                    algs = node.args[2]
                verify_kw = _kwarg_value(node, "verify")
                insecure_jwt = False
                if _is_const_bool(verify_kw, False):
                    insecure_jwt = True
                if isinstance(opts, ast.Dict):
                    for k, v in zip(opts.keys, opts.values):
                        if isinstance(k, ast.Constant) and k.value == "verify_signature" and _is_const_bool(v, False):
                            insecure_jwt = True
                if algs is None:
                    insecure_jwt = True
                elif isinstance(algs, ast.Constant):
                    if algs.value is None or (isinstance(algs.value, str) and algs.value.strip().lower() in {"none", ""}):
                        insecure_jwt = True
                elif isinstance(algs, (ast.List, ast.Tuple, ast.Set)):
                    if not algs.elts:
                        insecure_jwt = True
                    for elt in algs.elts:
                        if isinstance(elt, ast.Constant) and str(elt.value).strip().lower() == "none":
                            insecure_jwt = True
                if insecure_jwt:
                    self.ctx.add_finding(
                        rule_id="SEC010",
                        trap_id="sec/auth-jwt-alg-confusion",
                        severity="high",
                        category="sinks",
                        cwe="CWE-347",
                        rel_file=self.rel_file,
                        line=line_no,
                        match_redacted=raw_line,
                        raw_line=raw_line,
                        remediation="Verify JWT signatures and pass an explicit asymmetric algorithms allowlist (e.g., ['EdDSA'] or ['ES256']).",
                    )
            elif _is_http_client_call(fname) and (
                _is_const_bool(_kwarg_value(node, "verify"), False)
                or _is_const_bool(_kwarg_value(node, "ssl"), False)
            ):
                self.ctx.add_finding(
                    rule_id="SEC010",
                    trap_id="sec/auth-jwt-alg-confusion",
                    severity="high",
                    category="sinks",
                    cwe="CWE-295",
                    rel_file=self.rel_file,
                    line=line_no,
                    match_redacted=raw_line,
                    raw_line=raw_line,
                    remediation="Enable TLS certificate verification (verify=True) and proper CA bundles.",
                )
            elif fname == "ssl._create_unverified_context":
                self.ctx.add_finding(
                    rule_id="SEC010",
                    trap_id="sec/auth-jwt-alg-confusion",
                    severity="high",
                    category="sinks",
                    cwe="CWE-295",
                    rel_file=self.rel_file,
                    line=line_no,
                    match_redacted=raw_line,
                    raw_line=raw_line,
                    remediation="Use ssl.create_default_context() with full hostname and certificate verification.",
                )

        # --- PQC & Deprecated Crypto (SEC016-SEC020 + CBOM) ---
        if self.do_pqc:
            # SEC016: Broken / weak hashes (MD5 / SHA1 unless usedforsecurity=False)
            if fname in {"hashlib.md5", "hashlib.sha1"}:
                if not _is_const_bool(_kwarg_value(node, "usedforsecurity"), False):
                    alg_label = "MD5" if fname.endswith("md5") else "SHA-1"
                    self.ctx.record_cbom_asset(alg_label, "algorithm", "hash", 0, self.rel_file, line_no)
                    self.ctx.add_finding(
                        rule_id="SEC016",
                        trap_id="sec/crypto-weak-hash-or-ecb",
                        severity="high",
                        category="pqc",
                        cwe="CWE-327",
                        rel_file=self.rel_file,
                        line=line_no,
                        match_redacted=raw_line,
                        raw_line=raw_line,
                        remediation=f"Replace {alg_label} with SHA-384/SHA-512 (or pass usedforsecurity=False for non-security checksums).",
                    )
            elif fname == "hashlib.new" and node.args and isinstance(node.args[0], ast.Constant):
                alg = str(node.args[0].value).lower().replace("-", "")
                if alg in {"md5", "sha1"} and not _is_const_bool(_kwarg_value(node, "usedforsecurity"), False):
                    alg_label = "MD5" if alg == "md5" else "SHA-1"
                    self.ctx.record_cbom_asset(alg_label, "algorithm", "hash", 0, self.rel_file, line_no)
                    self.ctx.add_finding(
                        rule_id="SEC016",
                        trap_id="sec/crypto-weak-hash-or-ecb",
                        severity="high",
                        category="pqc",
                        cwe="CWE-327",
                        rel_file=self.rel_file,
                        line=line_no,
                        match_redacted=raw_line,
                        raw_line=raw_line,
                        remediation=f"Replace {alg_label} with SHA-384/SHA-512.",
                    )
            elif _matches_canonical(fname, {"hashes.MD5", "hashes.SHA1", "MD5.new", "SHA1.new"}):
                alg_label = "MD5" if "MD5" in fname else "SHA-1"
                self.ctx.record_cbom_asset(alg_label, "algorithm", "hash", 0, self.rel_file, line_no)
                self.ctx.add_finding(
                    rule_id="SEC016",
                    trap_id="sec/crypto-weak-hash-or-ecb",
                    severity="high",
                    category="pqc",
                    cwe="CWE-327",
                    rel_file=self.rel_file,
                    line=line_no,
                    match_redacted=raw_line,
                    raw_line=raw_line,
                    remediation=f"Replace {alg_label} with SHA-384 or SHA-512.",
                )
            elif _matches_canonical(
                fname,
                {"modes.ECB", "algorithms.TripleDES", "algorithms.ARC4", "DES.new", "DES3.new", "ARC4.new"},
            ):
                if _matches_canonical(fname, {"modes.ECB"}):
                    alg_label, prim = "AES-ECB", "block-cipher"
                elif _matches_canonical(fname, {"algorithms.ARC4", "ARC4.new"}):
                    alg_label, prim = "RC4", "stream-cipher"
                elif _matches_canonical(fname, {"algorithms.TripleDES", "DES3.new"}):
                    alg_label, prim = "3DES", "block-cipher"
                else:
                    alg_label, prim = "DES", "block-cipher"
                self.ctx.record_cbom_asset(alg_label, "algorithm", prim, 0, self.rel_file, line_no)
                self.ctx.add_finding(
                    rule_id="SEC016",
                    trap_id="sec/crypto-weak-hash-or-ecb",
                    severity="high",
                    category="pqc",
                    cwe="CWE-327",
                    rel_file=self.rel_file,
                    line=line_no,
                    match_redacted=raw_line,
                    raw_line=raw_line,
                    remediation="Replace broken cipher/ECB mode with AES-256-GCM or XChaCha20-Poly1305.",
                )
            elif _matches_canonical(fname, {"padding.PKCS1v15", "PKCS1_v1_5.new"}):
                self.ctx.record_cbom_asset("RSA-PKCS1v15", "algorithm", "pke", 0, self.rel_file, line_no)
                self.ctx.add_finding(
                    rule_id="SEC016",
                    trap_id="sec/crypto-weak-hash-or-ecb",
                    severity="high",
                    category="pqc",
                    cwe="CWE-327",
                    rel_file=self.rel_file,
                    line=line_no,
                    match_redacted=raw_line,
                    raw_line=raw_line,
                    remediation="Ban RSA PKCS#1 v1.5 encryption (Bleichenbacher oracle); migrate to ML-DSA-65/87 (or RSA-PSS / OAEP with migration plan).",
                )

            # SEC016 / SEC017: RSA keygen & classical PK (Shor-vulnerable lvl 0)
            if _matches_canonical(fname, {"rsa.generate_private_key", "RSA.generate"}):
                ks = _is_const_int(_kwarg_value(node, "key_size"))
                if ks is None:
                    if _matches_canonical(fname, {"RSA.generate"}) and node.args:
                        ks = _is_const_int(node.args[0])
                    elif _matches_canonical(fname, {"rsa.generate_private_key"}) and len(node.args) >= 2:
                        ks = _is_const_int(node.args[1])
                key_bits = ks or 2048
                name = f"RSA-{key_bits}"
                self.ctx.record_cbom_asset(
                    name, "algorithm", "pke", 0, self.rel_file, line_no,
                    param_set=str(key_bits), deprecated_after=2030, disallowed_after=2035,
                )
                if key_bits < 2048:
                    self.ctx.add_finding(
                        rule_id="SEC016",
                        trap_id="sec/crypto-weak-hash-or-ecb",
                        severity="high",
                        category="pqc",
                        cwe="CWE-326",
                        rel_file=self.rel_file,
                        line=line_no,
                        match_redacted=raw_line,
                        raw_line=raw_line,
                        pqc_metadata={"algorithm": name, "nistQuantumSecurityLevel": 0, "deprecated_after": 2030, "disallowed_after": 2035},
                        remediation="RSA < 2048 bits is broken; migrate to ML-KEM-768 / ML-DSA-65 hybrid.",
                    )
                else:
                    self.ctx.add_finding(
                        rule_id="SEC017",
                        trap_id="sec/pqc-hndl-exposure",
                        severity="medium",
                        category="pqc",
                        cwe="CWE-326",
                        rel_file=self.rel_file,
                        line=line_no,
                        match_redacted=raw_line,
                        raw_line=raw_line,
                        pqc_metadata={"algorithm": name, "nistQuantumSecurityLevel": 0, "deprecated_after": 2030, "disallowed_after": 2035},
                        remediation="Inventory Shor-vulnerable RSA in CBOM; plan NIST IR 8547 transition to ML-KEM/ML-DSA (deprecated >2030, disallowed >2035).",
                    )
            else:
                shor_specs = (
                    ("ec.SECP256R1", "ECDSA-P256", "signature", "P-256"),
                    ("ec.SECP384R1", "ECDSA-P384", "signature", "P-384"),
                    ("ec.SECP256K1", "ECDSA-secp256k1", "signature", "secp256k1"),
                    ("Ed25519PrivateKey.generate", "Ed25519", "signature", "25519"),
                    ("X25519PrivateKey.generate", "X25519", "key-agree", "25519"),
                    ("dsa.generate_private_key", "DSA", "signature", "2048"),
                )
                for suffix, cname, prim, pset in shor_specs:
                    if fname == suffix or fname.endswith("." + suffix):
                        self.ctx.record_cbom_asset(
                            cname, "algorithm", prim, 0, self.rel_file, line_no,
                            param_set=pset, deprecated_after=2030, disallowed_after=2035,
                        )
                        self.ctx.add_finding(
                            rule_id="SEC017",
                            trap_id="sec/pqc-hndl-exposure",
                            severity="medium",
                            category="pqc",
                            cwe="CWE-326",
                            rel_file=self.rel_file,
                            line=line_no,
                            match_redacted=raw_line,
                            raw_line=raw_line,
                            pqc_metadata={"algorithm": cname, "nistQuantumSecurityLevel": 0, "deprecated_after": 2030, "disallowed_after": 2035},
                            remediation=f"Inventory Shor-vulnerable {cname} in CBOM; migrate toward hybrid ML-KEM/ML-DSA per NIST IR 8547 (>2030 deprecated, >2035 disallowed).",
                        )
                        break

            # SEC018: AES-128 Grover warning / AES-256 / AES-ECB / SHA-384 / SHA-512
            if _matches_canonical(fname, {"AESGCM.generate_key"}):
                bits = _is_const_int(_kwarg_value(node, "bit_length"))
                if bits is None and node.args:
                    bits = _is_const_int(node.args[0])
                if bits == 128:
                    self.ctx.record_cbom_asset("AES-128-GCM", "algorithm", "ae", 1, self.rel_file, line_no, param_set="128")
                    self.ctx.add_finding(
                        rule_id="SEC018",
                        trap_id="sec/pqc-hndl-exposure",
                        severity="low",
                        category="pqc",
                        cwe="CWE-326",
                        rel_file=self.rel_file,
                        line=line_no,
                        match_redacted=raw_line,
                        raw_line=raw_line,
                        remediation="Widen AES-128 to AES-256 (bit_length=256) to preserve 128-bit post-quantum security under Grover's algorithm.",
                    )
                elif bits == 256:
                    self.ctx.record_cbom_asset("AES-256-GCM", "algorithm", "ae", 5, self.rel_file, line_no, param_set="256")
            elif _matches_canonical(fname, {"AES.new"}):
                mode_nodes = list(node.args)
                mode_kw = _kwarg_value(node, "mode")
                if mode_kw is not None:
                    mode_nodes.append(mode_kw)
                for a in mode_nodes:
                    if _matches_canonical(_resolve_name(a, self.aliases), {"AES.MODE_ECB"}):
                        self.ctx.record_cbom_asset("AES-ECB", "algorithm", "block-cipher", 0, self.rel_file, line_no)
                        self.ctx.add_finding(
                            rule_id="SEC016",
                            trap_id="sec/crypto-weak-hash-or-ecb",
                            severity="high",
                            category="pqc",
                            cwe="CWE-327",
                            rel_file=self.rel_file,
                            line=line_no,
                            match_redacted=raw_line,
                            raw_line=raw_line,
                            remediation="Replace AES-ECB with AES-256-GCM or XChaCha20-Poly1305.",
                        )
                        break
            elif _matches_canonical(fname, {"hashlib.sha384", "hashes.SHA384"}):
                self.ctx.record_cbom_asset("SHA-384", "algorithm", "hash", 4, self.rel_file, line_no)
            elif _matches_canonical(fname, {"hashlib.sha512", "hashes.SHA512"}):
                self.ctx.record_cbom_asset("SHA-512", "algorithm", "hash", 5, self.rel_file, line_no)

        self.generic_visit(node)


def scan_python_ast(ctx: ScanContext, rel_file: str, source: str, lines: list[str]) -> None:
    try:
        tree = ast.parse(source, filename=rel_file)
    except SyntaxError as exc:
        msg = f"Python SyntaxError in {rel_file}:{exc.lineno or 1}: {exc.msg}"
        ctx.warnings.append(msg)
        sys.stderr.write(f"WARNING: {msg}\n")
        return

    aliases = _build_import_aliases(tree)
    _PythonSecurityVisitor(ctx, rel_file, lines, aliases).visit(tree)


# ---------------------------------------------------------------------------
# Family 2 (Non-Python Code): Sinks (SEC006-SEC010)
# ---------------------------------------------------------------------------
C_STYLE_COMMENT_EXTS = {
    ".js", ".ts", ".jsx", ".tsx", ".mjs", ".cjs",
    ".go", ".java", ".rs", ".c", ".h", ".cpp",
}

RE_JS_EVAL = re.compile(r"(?:\beval\s*\(|\bnew\s+Function\s*\()")
RE_JS_EXEC = re.compile(
    r"(?:child_process\.)?(?:exec|execSync)\s*\(\s*(?:`[^`]*\$\{|['\"][^'\"]*['\"]\s*\+)"
)
RE_SH_EVAL = re.compile(r"\beval\s+[\"']?\$")
RE_JS_SQLI = re.compile(
    r"\.(?:query|execute)\s*\(\s*(?:`[^`]*(?:SELECT\s+.+\s+FROM|UPDATE\s+\S+\s+SET|DELETE\s+FROM|INSERT\s+INTO)[^`]*\$\{|"
    r"['\"][^'\"]*(?:SELECT\s+.+\s+FROM|UPDATE\s+\S+\s+SET|DELETE\s+FROM|INSERT\s+INTO)[^'\"]*['\"]\s*\+(?!\s*['\"`]))",
    re.IGNORECASE,
)
RE_TLS_DISABLE = re.compile(
    r"(?:NODE_TLS_REJECT_UNAUTHORIZED\s*[:=]\s*['\"]?0\b|"
    r"rejectUnauthorized\s*:\s*false\b|"
    r"InsecureSkipVerify\s*:\s*true\b|"
    r"StrictHostKeyChecking\s*[= ]\s*no\b)",
    re.IGNORECASE,
)


def _strip_c_style_comments(text: str, ext: str = ".js") -> list[str]:
    """Strip // line comments and /* ... */ block comments while preserving line numbers."""
    out: list[str] = []
    i = 0
    n = len(text)
    in_str: str | None = None
    raw_backtick = ext == ".go"
    while i < n:
        ch = text[i]
        if in_str is not None:
            out.append(ch)
            if ch == "\\" and not (in_str == "`" and raw_backtick) and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if ch == in_str:
                in_str = None
            elif ch == "\n" and in_str in ("'", '"'):
                in_str = None
            i += 1
            continue

        if ch in ("'", '"', "`"):
            in_str = ch
            out.append(ch)
            i += 1
            continue

        if ch == "/" and i + 1 < n:
            nxt = text[i + 1]
            if nxt == "/":
                i += 2
                while i < n and text[i] != "\n":
                    i += 1
                continue
            if nxt == "*":
                out.append(" ")
                i += 2
                while i < n:
                    if text[i] == "*" and i + 1 < n and text[i + 1] == "/":
                        i += 2
                        break
                    if text[i] == "\n":
                        out.append("\n")
                    i += 1
                continue

        out.append(ch)
        i += 1

    return "".join(out).splitlines()


def _is_comment_line(stripped: str, ext: str) -> bool:
    if not stripped:
        return True
    if ext in {".py", ".sh", ".bash", ".rb", ".yaml", ".yml", ".conf", ".nginx", ".cfg", ".ini", ".toml", ".tf"}:
        return stripped.startswith("#")
    return stripped.startswith(("//", "/*", "*", "#"))


def scan_non_python_sinks(
    ctx: ScanContext,
    rel_file: str,
    ext: str,
    lines: list[str],
    orig_lines: list[str] | None = None,
) -> None:
    raw_src = orig_lines if orig_lines is not None else lines
    for idx, line in enumerate(lines, start=1):
        stripped = line.strip()
        if _is_comment_line(stripped, ext):
            continue
        orig = raw_src[idx - 1] if idx - 1 < len(raw_src) else line
        if ext in {".js", ".ts", ".jsx", ".tsx", ".mjs", ".cjs"}:
            if RE_JS_EVAL.search(line):
                ctx.add_finding(
                    rule_id="SEC006",
                    trap_id="sec/web-xss-csp-unsafe",
                    severity="critical",
                    category="sinks",
                    cwe="CWE-95",
                    rel_file=rel_file,
                    line=idx,
                    match_redacted=line,
                    raw_line=orig,
                    remediation="Remove eval()/new Function(); use JSON.parse() or declarative logic.",
                )
            if RE_JS_EXEC.search(line):
                ctx.add_finding(
                    rule_id="SEC007",
                    trap_id="sec/agent-mcp-oauth-rce",
                    severity="high",
                    category="sinks",
                    cwe="CWE-78",
                    rel_file=rel_file,
                    line=idx,
                    match_redacted=line,
                    raw_line=orig,
                    remediation="Use execFile/execFileSync with an explicit argument array instead of shell interpolation.",
                )
            if RE_JS_SQLI.search(line):
                ctx.add_finding(
                    rule_id="SEC009",
                    trap_id="sec/api-bola-bfla",
                    severity="high",
                    category="sinks",
                    cwe="CWE-89",
                    rel_file=rel_file,
                    line=idx,
                    match_redacted=line,
                    raw_line=orig,
                    remediation="Use parameterized SQL queries ($1/?) instead of string concatenation/template interpolation.",
                )
        if ext in {".sh", ".bash"} and RE_SH_EVAL.search(line):
            ctx.add_finding(
                rule_id="SEC007",
                trap_id="sec/agent-mcp-oauth-rce",
                severity="high",
                category="sinks",
                cwe="CWE-78",
                rel_file=rel_file,
                line=idx,
                match_redacted=line,
                raw_line=orig,
                remediation="Avoid eval on variable expansions in shell scripts; use arrays and quoted arguments.",
            )
        if RE_TLS_DISABLE.search(line):
            ctx.add_finding(
                rule_id="SEC010",
                trap_id="sec/auth-jwt-alg-confusion",
                severity="high",
                category="sinks",
                cwe="CWE-295",
                rel_file=rel_file,
                line=idx,
                match_redacted=line,
                raw_line=orig,
                remediation="Restore strict TLS certificate and SSH host-key verification.",
            )


# ---------------------------------------------------------------------------
# Family 3: CI/CD GitHub Actions (SEC011-SEC015)
# ---------------------------------------------------------------------------
RE_GHA_USES = re.compile(r"^\s*(?:-\s*)?uses:\s*['\"]?([^'\"\s#]+)['\"]?")
RE_GHA_SHA40 = re.compile(r"^[0-9a-fA-F]{40}$")
RE_GHA_UNTRUSTED_EXPR = re.compile(
    r"\$\{\{[^}]*\b(?:"
    r"github\.event\.(?:issue|pull_request|comment|review|head_commit|commits|discussion|workflow_run)\.[A-Za-z0-9_.\[\]'\"]+"
    r"|github\.head_ref\b"
    r")[^}]*\}\}"
)
RE_GHA_PR_HEAD = re.compile(
    r"github\.event\.pull_request\.head\.(?:sha|ref)|github\.head_ref\b|refs/pull/\$\{\{",
    re.IGNORECASE,
)


def is_github_workflow(path: Path, lines: list[str], ci_only_mode: bool) -> bool:
    ext = path.suffix.lower()
    if ext not in {".yml", ".yaml"}:
        return False
    posix = path.as_posix().lower()
    if "/.github/workflows/" in posix or posix.startswith(".github/workflows/"):
        return True
    if ci_only_mode:
        text = "\n".join(lines[:100])
        return bool(re.search(r"(?m)^on\s*:", text) and re.search(r"(?m)^jobs\s*:", text))
    return False


def scan_github_workflow(ctx: ScanContext, rel_file: str, lines: list[str]) -> None:
    has_top_permissions = False
    has_pr_target = False
    in_run_block = False
    run_indent = 0
    pr_head_checkouts: list[int] = []

    i = 0
    n = len(lines)
    while i < n:
        line = lines[i]
        line_no = i + 1
        stripped = line.strip()
        indent = len(line) - len(line.lstrip(" "))

        # Handle multiline run: block FIRST — GH Actions expands ${{ ... }} BEFORE
        # shell parsing (even inside `#` shell comments!), and YAML-level rules
        # (uses:, permissions:, pull_request_target) MUST NOT fire inside run:.
        if in_run_block:
            if stripped and indent <= run_indent:
                in_run_block = False
            else:
                if RE_GHA_UNTRUSTED_EXPR.search(line):
                    ctx.add_finding(
                        rule_id="SEC012",
                        trap_id="sec/cicd-template-injection",
                        severity="critical",
                        category="ci",
                        cwe="CWE-94",
                        rel_file=rel_file,
                        line=line_no,
                        match_redacted=line,
                        raw_line=line,
                        remediation="Pass ${{ github.event.* }} / ${{ github.head_ref }} via step env: and reference double-quoted \"$VAR\" inside run:.",
                    )
                i += 1
                continue

        if not stripped or stripped.startswith("#"):
            i += 1
            continue

        # Detect start of run: (multiline or inline) before YAML-level rules
        run_match = re.match(r"^(\s*(?:-\s+)?)run\s*:\s*(.*)$", line)
        if run_match:
            run_indent = len(run_match.group(1))
            rest = run_match.group(2).strip()
            if not rest or rest.startswith(("|", ">", "#")):
                in_run_block = True
            elif RE_GHA_UNTRUSTED_EXPR.search(rest):
                ctx.add_finding(
                    rule_id="SEC012",
                    trap_id="sec/cicd-template-injection",
                    severity="critical",
                    category="ci",
                    cwe="CWE-94",
                    rel_file=rel_file,
                    line=line_no,
                    match_redacted=line,
                    raw_line=line,
                    remediation="Pass ${{ github.event.* }} / ${{ github.head_ref }} via step env: and reference double-quoted \"$VAR\" inside run:.",
                )
            i += 1
            continue

        # Check permissions (SEC014): track top-level presence; flag write-all at ANY indent
        if indent == 0 and re.match(r"^permissions\s*:", line):
            has_top_permissions = True
        if re.match(r"^\s*permissions\s*:\s*['\"]?write-all['\"]?\b", line):
            ctx.add_finding(
                rule_id="SEC014",
                trap_id="sec/cicd-excessive-token",
                severity="high",
                category="ci",
                cwe="CWE-250",
                rel_file=rel_file,
                line=line_no,
                match_redacted=line,
                raw_line=line,
                remediation="Replace permissions: write-all with top-level permissions: {} and minimal per-job scopes.",
            )

        if re.search(r"\bpull_request_target\b", stripped):
            has_pr_target = True

        # Check uses: pinning (SEC011) and checkout options (SEC013, SEC015)
        uses_m = RE_GHA_USES.match(line)
        if uses_m:
            target = uses_m.group(1)
            is_local = target.startswith("./") or target.startswith(".\\")
            is_docker_pinned = target.startswith("docker://") and "@sha256:" in target
            if not is_local and not is_docker_pinned:
                if "@" not in target or not RE_GHA_SHA40.match(target.rsplit("@", 1)[1]):
                    ctx.add_finding(
                        rule_id="SEC011",
                        trap_id="sec/cicd-unpinned-action-tag",
                        severity="high",
                        category="ci",
                        cwe="CWE-829",
                        rel_file=rel_file,
                        line=line_no,
                        match_redacted=line,
                        raw_line=line,
                        remediation="Pin GitHub Action to a full 40-character commit SHA with a version comment (# vX.Y.Z).",
                    )

            target_low = target.lower()
            if target_low == "actions/checkout" or target_low.startswith("actions/checkout@"):
                # Locate enclosing step list-item start (`- `) and capture item_indent
                if stripped.startswith("- "):
                    step_start = i
                    item_indent = indent
                else:
                    step_start = i
                    item_indent = max(0, indent - 2)
                    k = i - 1
                    while k >= 0:
                        prev = lines[k]
                        prev_strip = prev.strip()
                        if not prev_strip or prev_strip.startswith("#"):
                            k -= 1
                            continue
                        prev_indent = len(prev) - len(prev.lstrip(" "))
                        if prev_indent < indent:
                            if prev_strip.startswith("- "):
                                step_start = k
                                item_indent = prev_indent
                            break
                        k -= 1

                has_persist_false = False
                checks_out_pr_head = False
                pr_head_line = line_no
                in_with = False
                with_indent = -1

                j = step_start
                while j < n:
                    cur = lines[j]
                    cur_strip = cur.strip()
                    if not cur_strip or cur_strip.startswith("#"):
                        j += 1
                        continue
                    cur_indent = len(cur) - len(cur.lstrip(" "))
                    if j > step_start and cur_indent <= item_indent:
                        break

                    with_m = re.match(r"^(\s*(?:-\s+)?)with\s*:\s*(.*)$", cur)
                    if with_m:
                        with_key_indent = len(with_m.group(1))
                        with_rest = with_m.group(2).strip()
                        if with_rest and not with_rest.startswith("#"):
                            if re.search(r"persist-credentials\s*:\s*['\"]?false['\"]?\b", with_rest, re.IGNORECASE):
                                has_persist_false = True
                            if RE_GHA_PR_HEAD.search(with_rest):
                                checks_out_pr_head = True
                                pr_head_line = j + 1
                            in_with = False
                        else:
                            in_with = True
                            with_indent = with_key_indent
                        j += 1
                        continue

                    if in_with:
                        if cur_indent <= with_indent:
                            in_with = False
                        else:
                            if re.search(r"persist-credentials\s*:\s*['\"]?false['\"]?\b", cur_strip, re.IGNORECASE):
                                has_persist_false = True
                            if RE_GHA_PR_HEAD.search(cur_strip):
                                checks_out_pr_head = True
                                pr_head_line = j + 1
                    j += 1

                if not has_persist_false:
                    ctx.add_finding(
                        rule_id="SEC015",
                        trap_id="sec/cicd-unpinned-action-tag",
                        severity="medium",
                        category="ci",
                        cwe="CWE-522",
                        rel_file=rel_file,
                        line=line_no,
                        match_redacted=line,
                        raw_line=line,
                        remediation="Set persist-credentials: false under actions/checkout with: block.",
                    )
                if checks_out_pr_head:
                    pr_head_checkouts.append(pr_head_line)

        i += 1

    if has_pr_target:
        for pr_head_line in pr_head_checkouts:
            ctx.add_finding(
                rule_id="SEC013",
                trap_id="sec/cicd-pwn-request",
                severity="critical",
                category="ci",
                cwe="CWE-829",
                rel_file=rel_file,
                line=pr_head_line,
                match_redacted=lines[pr_head_line - 1],
                raw_line=lines[pr_head_line - 1],
                remediation="Never check out untrusted fork PR head inside pull_request_target; split into pull_request + validated workflow_run.",
            )

    if not has_top_permissions:
        ctx.add_finding(
            rule_id="SEC014",
            trap_id="sec/cicd-excessive-token",
            severity="medium",
            category="ci",
            cwe="CWE-250",
            rel_file=rel_file,
            line=1,
            match_redacted="missing top-level permissions: {}",
            remediation="Add top-level permissions: {} and grant minimal per-job scopes explicitly.",
        )


# ---------------------------------------------------------------------------
# Family 4 (Non-Python Code & Config): PQC & Deprecated Crypto (SEC016-SEC020)
# ---------------------------------------------------------------------------
RE_BROKEN_CRYPTO = re.compile(
    r"(?:createHash\(\s*['\"](?:md5|sha1)['\"]\s*\)|"
    r"\b(?:md5|sha1)\.New\s*\(|"
    r"\baes-(?:128|192|256)-ecb\b|"
    r"\b(?:DES-CBC3|3DES|RC4|DES_EDE3|RSA_PKCS1_PADDING)\b)",
    re.IGNORECASE,
)
RE_RSA_SMALL = re.compile(
    r"(?:modulusLength\s*:\s*1024\b|rsa\.GenerateKey\([^,]+,\s*1024\b|RSA-1024\b)",
    re.IGNORECASE,
)
RE_SHOR_PK = re.compile(
    r"(?:generateKeyPair(?:Sync)?\(\s*['\"](rsa|ec|ed25519|x25519)['\"]|"
    r"\brsa\.GenerateKey\([^,]+,\s*(2048|3072|4096)\b|"
    r"\belliptic\.(P256|P384)\s*\(|"
    r"\bed25519\.GenerateKey\b|"
    r"\bssh-rsa\b|"
    r"\b(RSA-2048|RSA-3072|RSA-4096|ECDSA-P256|ECDSA-P384)\b)"
)
RE_AES128 = re.compile(r"\b(?:aes-128-(?:gcm|cbc|ctr)|AES_128_GCM|AES128)\b", re.IGNORECASE)
RE_OLD_TLS = re.compile(
    r"(?:\bssl_protocols\b[^;\n]*\b(?:SSLv2|SSLv3|TLSv1(?:\.0|\.1)?)(?![.\d])|"
    r"\b(?:VersionSSL30|VersionTLS10|VersionTLS11|TLSv1_method|TLSv1_1_method|SSLv3_method)\b|"
    r"(?:minVersion|ssl_version)\s*[:=]\s*['\"]?(?:SSLv3|TLSv1(?:\.0|\.1)?)(?![.\d])['\"]?)"
)
RE_WARN_WEAK_NO = re.compile(r"^\s*WarnWeakCrypto\s+no\b", re.IGNORECASE)
RE_SSH_KEX = re.compile(r"^\s*KexAlgorithms\s+(.+)$", re.IGNORECASE)
RE_TLS_CURVE = re.compile(r"(?:^\s*ssl_ecdh_curve\s+([^;#]+)|CurvePreferences\s*:\s*\[[^\]]+\])")
RE_PQC_PRESENT = re.compile(r"(?:mlkem|X25519MLKEM768|SecP256r1MLKEM768|SecP384r1MLKEM1024|sntrup761)", re.IGNORECASE)


def _parse_old_tls_protocol(matched_text: str) -> tuple[str, str]:
    low = matched_text.lower()
    if "sslv2" in low:
        return "SSLv2", "SSLv2"
    if "sslv3" in low or "ssl30" in low:
        return "SSLv3", "SSLv3"
    if "tlsv1.1" in low or "tlsv1_1" in low or "tls11" in low:
        return "TLSv1.1", "1.1"
    if "tlsv1" in low or "tls10" in low:
        return "TLSv1", "1.0"
    return "TLS<1.2", "<1.2"


def scan_non_python_pqc(
    ctx: ScanContext,
    rel_file: str,
    ext: str,
    lines: list[str],
    orig_lines: list[str] | None = None,
) -> None:
    raw_src = orig_lines if orig_lines is not None else lines
    for idx, line in enumerate(lines, start=1):
        stripped = line.strip()
        if _is_comment_line(stripped, ext):
            continue
        orig = raw_src[idx - 1] if idx - 1 < len(raw_src) else line

        # Compliant PQC inventory discovery for CBOM
        if "X25519MLKEM768" in line:
            ctx.record_cbom_asset("X25519MLKEM768", "algorithm", "kem", 3, rel_file, idx, param_set="768")
        if "mlkem768x25519-sha256" in line:
            ctx.record_cbom_asset("mlkem768x25519-sha256", "algorithm", "kem", 3, rel_file, idx, param_set="768")
        if re.search(r"\bML-DSA-65\b", line):
            ctx.record_cbom_asset("ML-DSA-65", "algorithm", "signature", 3, rel_file, idx, param_set="65")
        if re.search(r"\bML-DSA-87\b", line):
            ctx.record_cbom_asset("ML-DSA-87", "algorithm", "signature", 5, rel_file, idx, param_set="87")
        if re.search(r"\baes-256-gcm\b", line, re.IGNORECASE):
            ctx.record_cbom_asset("AES-256-GCM", "algorithm", "ae", 5, rel_file, idx, param_set="256")
        if re.search(r"(?:createHash\(\s*['\"]sha384['\"]\s*\)|\bsha512\.New384\s*\()", line, re.IGNORECASE):
            ctx.record_cbom_asset("SHA-384", "algorithm", "hash", 4, rel_file, idx)
        if re.search(r"(?:createHash\(\s*['\"]sha512['\"]\s*\)|\bsha512\.New\s*\()", line, re.IGNORECASE):
            ctx.record_cbom_asset("SHA-512", "algorithm", "hash", 5, rel_file, idx)

        # SEC016: Broken / weak crypto
        m_broken = RE_BROKEN_CRYPTO.search(line)
        if m_broken:
            tok = m_broken.group(0).upper()
            if "ECB" in tok:
                alg_name, prim = "AES-ECB", "block-cipher"
            elif "MD5" in tok:
                alg_name, prim = "MD5", "hash"
            elif "SHA1" in tok:
                alg_name, prim = "SHA-1", "hash"
            elif "RC4" in tok:
                alg_name, prim = "RC4", "stream-cipher"
            elif "DES" in tok or "3DES" in tok:
                alg_name, prim = "3DES", "block-cipher"
            elif "PKCS1" in tok:
                alg_name, prim = "RSA-PKCS1v15", "pke"
            else:
                alg_name, prim = tok[:24], "other"
            ctx.record_cbom_asset(alg_name, "algorithm", prim, 0, rel_file, idx)
            ctx.add_finding(
                rule_id="SEC016",
                trap_id="sec/crypto-weak-hash-or-ecb",
                severity="high",
                category="pqc",
                cwe="CWE-327",
                rel_file=rel_file,
                line=idx,
                match_redacted=line,
                raw_line=orig,
                remediation="Replace broken primitive (MD5/SHA-1/RC4/3DES/ECB/PKCS1v15) with AES-256-GCM and SHA-384/512.",
            )
        elif RE_RSA_SMALL.search(line):
            ctx.record_cbom_asset("RSA-1024", "algorithm", "pke", 0, rel_file, idx, param_set="1024", deprecated_after=2030, disallowed_after=2035)
            ctx.add_finding(
                rule_id="SEC016",
                trap_id="sec/crypto-weak-hash-or-ecb",
                severity="high",
                category="pqc",
                cwe="CWE-326",
                rel_file=rel_file,
                line=idx,
                match_redacted=line,
                raw_line=orig,
                remediation="RSA-1024 is broken; migrate to ML-KEM-768 / ML-DSA-65 hybrid.",
            )

        # SEC017: Shor-vulnerable classical PK
        m_shor = RE_SHOR_PK.search(line)
        if m_shor:
            tok = m_shor.group(0)
            if "rsa" in tok.lower():
                bits = m_shor.group(2) or ("3072" if "3072" in tok else ("4096" if "4096" in tok else "2048"))
                cname, prim, pset = (f"RSA-{bits}", "pke", bits)
            elif "P384" in tok:
                cname, prim, pset = ("ECDSA-P384", "signature", "P-384")
            elif "ec" in tok.lower() or "P256" in tok:
                cname, prim, pset = ("ECDSA-P256", "signature", "P-256")
            elif "ed25519" in tok.lower():
                cname, prim, pset = ("Ed25519", "signature", "25519")
            else:
                cname, prim, pset = ("X25519", "key-agree", "25519")
            ctx.record_cbom_asset(
                cname, "algorithm", prim, 0, rel_file, idx,
                param_set=pset, deprecated_after=2030, disallowed_after=2035,
            )
            ctx.add_finding(
                rule_id="SEC017",
                trap_id="sec/pqc-hndl-exposure",
                severity="medium",
                category="pqc",
                cwe="CWE-326",
                rel_file=rel_file,
                line=idx,
                match_redacted=line,
                raw_line=orig,
                pqc_metadata={"algorithm": cname, "nistQuantumSecurityLevel": 0, "deprecated_after": 2030, "disallowed_after": 2035},
                remediation=f"Inventory Shor-vulnerable {cname} in CBOM; transition to hybrid ML-KEM/ML-DSA per NIST IR 8547 (>2030 deprecated, >2035 disallowed).",
            )

        # SEC018: AES-128 Grover warning
        if RE_AES128.search(line) and "ecb" not in line.lower():
            ctx.record_cbom_asset("AES-128", "algorithm", "block-cipher", 1, rel_file, idx, param_set="128")
            ctx.add_finding(
                rule_id="SEC018",
                trap_id="sec/pqc-hndl-exposure",
                severity="low",
                category="pqc",
                cwe="CWE-326",
                rel_file=rel_file,
                line=idx,
                match_redacted=line,
                raw_line=orig,
                remediation="Widen AES-128 to AES-256 for long-lived confidentiality (Grover halves effective PQ key bits).",
            )

        # SEC019: Hardcoded TLS < 1.2 (SSLv2/SSLv3/TLSv1.0/TLSv1.1)
        m_old_tls = RE_OLD_TLS.search(line)
        if m_old_tls:
            proto_name, proto_ver = _parse_old_tls_protocol(m_old_tls.group(0))
            ctx.record_cbom_asset(
                proto_name,
                "protocol",
                "tls",
                0,
                rel_file,
                idx,
                protocol_type="tls",
                protocol_version=proto_ver,
            )
            ctx.add_finding(
                rule_id="SEC019",
                trap_id="sec/crypto-weak-hash-or-ecb",
                severity="high",
                category="pqc",
                cwe="CWE-327",
                rel_file=rel_file,
                line=idx,
                match_redacted=line,
                raw_line=orig,
                remediation="Disable SSLv2/SSLv3/TLSv1.0/TLSv1.1 and enforce TLS 1.3.",
            )

        # SEC020: Non-hybrid OpenSSH/TLS KEX or disabled WarnWeakCrypto
        if RE_WARN_WEAK_NO.search(line):
            ctx.add_finding(
                rule_id="SEC020",
                trap_id="sec/pqc-hndl-exposure",
                severity="medium",
                category="pqc",
                cwe="CWE-327",
                rel_file=rel_file,
                line=idx,
                match_redacted=line,
                raw_line=orig,
                remediation="Keep OpenSSH 10.1+ WarnWeakCrypto enabled and upgrade sshd to support mlkem768x25519-sha256.",
            )
        elif RE_SSH_KEX.search(line) and not RE_PQC_PRESENT.search(line):
            ctx.record_cbom_asset("SSH-KEX-Classical", "algorithm", "key-agree", 0, rel_file, idx, deprecated_after=2030, disallowed_after=2035)
            ctx.add_finding(
                rule_id="SEC020",
                trap_id="sec/pqc-hndl-exposure",
                severity="medium",
                category="pqc",
                cwe="CWE-327",
                rel_file=rel_file,
                line=idx,
                match_redacted=line,
                raw_line=orig,
                remediation="Include mlkem768x25519-sha256 (OpenSSH 10.0+) first in KexAlgorithms.",
            )
        elif RE_TLS_CURVE.search(line) and not RE_PQC_PRESENT.search(line):
            ctx.record_cbom_asset("TLS-KEX-Classical", "algorithm", "key-agree", 0, rel_file, idx, deprecated_after=2030, disallowed_after=2035)
            ctx.add_finding(
                rule_id="SEC020",
                trap_id="sec/pqc-hndl-exposure",
                severity="medium",
                category="pqc",
                cwe="CWE-327",
                rel_file=rel_file,
                line=idx,
                match_redacted=line,
                raw_line=orig,
                remediation="Include X25519MLKEM768 (RFC 10024) first in TLS hybrid key-exchange curves.",
            )


# ---------------------------------------------------------------------------
# File Discovery & Orchestration
# ---------------------------------------------------------------------------
def should_exclude(
    path: Path,
    rel_posix: str,
    exclude_globs: list[str],
    *,
    is_explicit_file: bool = False,
    rel_dir_posix: str | None = None,
) -> bool:
    if path.suffix.lower() in BINARY_EXTS:
        return True
    if not is_explicit_file:
        if path.name in DEFAULT_EXCLUDED_FILES:
            return True
        check_rel = rel_dir_posix if rel_dir_posix is not None else rel_posix
        for part in Path(check_rel).parts:
            if part in DEFAULT_EXCLUDES:
                return True
    for pattern in exclude_globs:
        if fnmatch.fnmatch(rel_posix, pattern) or fnmatch.fnmatch(path.name, pattern):
            return True
    return False


def collect_files(targets: list[Path], exclude_globs: list[str]) -> tuple[Path, list[Path]]:
    files: list[Path] = []
    if len(targets) == 1 and targets[0].is_dir():
        root = targets[0].resolve()
    else:
        try:
            root = Path(os.path.commonpath([str(t.resolve()) for t in targets]))
        except ValueError:
            root = Path.cwd().resolve()
        if root.is_file():
            root = root.parent

    for target in targets:
        resolved = target.resolve()
        if resolved.is_file():
            try:
                rel_posix = resolved.relative_to(root).as_posix()
            except ValueError:
                rel_posix = resolved.name
            if not should_exclude(resolved, rel_posix, exclude_globs, is_explicit_file=True):
                files.append(resolved)
        elif resolved.is_dir():
            for dirpath, dirnames, filenames in os.walk(resolved):
                dirnames[:] = sorted(
                    d for d in dirnames
                    if d not in DEFAULT_EXCLUDES
                    and not any(fnmatch.fnmatch(d, g) for g in exclude_globs)
                )
                for fn in sorted(filenames):
                    fpath = Path(dirpath) / fn
                    rel_to_target = fpath.relative_to(resolved).as_posix()
                    try:
                        rel_posix = fpath.relative_to(root).as_posix()
                    except ValueError:
                        rel_posix = rel_to_target
                    if not should_exclude(
                        fpath,
                        rel_posix,
                        exclude_globs,
                        rel_dir_posix=rel_to_target,
                    ):
                        files.append(fpath)
    return root, sorted(set(files))


def scan_file(ctx: ScanContext, path: Path, ci_only_mode: bool) -> None:
    try:
        raw_bytes = path.read_bytes()
    except OSError:
        return
    if b"\x00" in raw_bytes[:8192]:
        return  # Skip binary files safely

    text = raw_bytes.decode("utf-8", errors="replace")
    lines = text.splitlines()
    rel_file = ctx.rel_path(path)
    ext = path.suffix.lower()
    fname_lower = path.name.lower()
    ctx.scanned_files += 1

    # Family 1: Secrets (all text/source/config/docs, including comments)
    if "secrets" in ctx.modes:
        scan_secrets(ctx, rel_file, lines)

    # Family 2 & 4 (Python AST)
    if ext == ".py":
        if "sinks" in ctx.modes or "pqc" in ctx.modes:
            scan_python_ast(ctx, rel_file, text, lines)
        return

    # Family 3: CI/CD GitHub Actions
    if "ci" in ctx.modes and is_github_workflow(path, lines, ci_only_mode):
        scan_github_workflow(ctx, rel_file, lines)

    # Skip prose markdown/text for code sinks & crypto regex checks
    if ext in PROSE_EXTS:
        return

    code_lines = _strip_c_style_comments(text, ext) if ext in C_STYLE_COMMENT_EXTS else lines

    # Family 2: Non-Python Sinks
    if "sinks" in ctx.modes and ext in CODE_EXTS:
        scan_non_python_sinks(ctx, rel_file, ext, code_lines, lines)

    # Family 4: Non-Python PQC / Crypto & Configs
    if "pqc" in ctx.modes and (
        ext in CODE_EXTS or ext in CRYPTO_CONFIG_EXTS or fname_lower in CRYPTO_CONFIG_NAMES
    ):
        scan_non_python_pqc(ctx, rel_file, ext, code_lines, lines)


def write_cbom(cbom_path: Path, ctx: ScanContext) -> None:
    components = sorted(ctx.cbom_assets.values(), key=lambda c: (c["name"], c["bom-ref"]))
    doc = {
        "bomFormat": "CycloneDX",
        "specVersion": "1.6",
        "serialNumber": f"urn:uuid:{uuid.uuid4()}",
        "version": 1,
        "metadata": {
            "timestamp": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "tools": {
                "components": [
                    {
                        "type": "application",
                        "name": TOOL_NAME,
                        "version": TOOL_VERSION,
                    }
                ]
            },
        },
        "components": components,
    }
    cbom_path.parent.mkdir(parents=True, exist_ok=True)
    cbom_path.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")


def emit_error(message: str) -> int:
    err = {"tool": TOOL_NAME, "version": TOOL_VERSION, "status": "ERROR", "error": message}
    sys.stderr.write(json.dumps(err) + "\n")
    return 2


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Deterministic static security scanner & CycloneDX 1.6 CBOM exporter."
    )
    parser.add_argument("paths", nargs="+", help="File(s) or directory(ies) to scan.")
    parser.add_argument(
        "--mode",
        choices=["all", "secrets", "sinks", "ci", "pqc"],
        default="all",
        help="Rule family to run (default: all).",
    )
    parser.add_argument(
        "--cbom",
        default=None,
        help="Optional output path for CycloneDX 1.6 CBOM JSON.",
    )
    parser.add_argument(
        "--severity",
        choices=["low", "medium", "high", "critical"],
        default="low",
        help="Minimum severity to include in JSON report (default: low).",
    )
    parser.add_argument(
        "--fail-on",
        choices=["critical", "high", "medium", "any"],
        default="high",
        help="Severity threshold that triggers exit code 1 (default: high).",
    )
    parser.add_argument(
        "--exclude",
        action="append",
        default=[],
        help="Repeatable glob pattern to exclude.",
    )
    parser.add_argument(
        "--baseline",
        default=None,
        help="Optional JSON report path whose finding fingerprints should be suppressed.",
    )
    parser.add_argument(
        "--allow-inline-ignore",
        action="store_true",
        help="Honor inline '# sec-ignore: SEC0XX' comments (disabled by default).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    try:
        args = parse_args(argv if argv is not None else sys.argv[1:])
    except SystemExit as exc:
        return 2 if exc.code != 0 else 0

    targets: list[Path] = []
    for raw in args.paths:
        p = Path(raw)
        if not p.exists():
            return emit_error(f"Target path does not exist: {raw}")
        targets.append(p)

    baseline_fps: set[str] = set()
    if args.baseline:
        bp = Path(args.baseline)
        if not bp.is_file():
            return emit_error(f"Baseline file not found: {args.baseline}")
        try:
            bdata = json.loads(bp.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            return emit_error(f"Failed to parse baseline JSON: {exc}")
        if not isinstance(bdata, dict) or not isinstance(bdata.get("findings"), list):
            return emit_error(
                "Invalid baseline JSON format: expected a JSON object with a 'findings' list."
            )
        for item in bdata["findings"]:
            if isinstance(item, dict) and "fingerprint" in item:
                baseline_fps.add(str(item["fingerprint"]))

    modes = {"secrets", "sinks", "ci", "pqc"} if args.mode == "all" else {args.mode}
    if args.cbom:
        modes.add("pqc")

    root, files = collect_files(targets, args.exclude)
    ctx = ScanContext(
        root=root,
        modes=modes,
        allow_inline_ignore=args.allow_inline_ignore,
        baseline_fps=baseline_fps,
    )

    skip_paths: set[Path] = set()
    if args.baseline:
        skip_paths.add(Path(args.baseline).resolve())
    if args.cbom:
        skip_paths.add(Path(args.cbom).resolve())

    ci_only_mode = args.mode == "ci"
    for fpath in files:
        if fpath.resolve() in skip_paths:
            continue
        scan_file(ctx, fpath, ci_only_mode)

    min_rank = SEVERITY_ORDER[args.severity]
    filtered = [f for f in ctx.findings if SEVERITY_ORDER[f["severity"]] >= min_rank]
    filtered.sort(
        key=lambda f: (
            -SEVERITY_ORDER[f["severity"]],
            f["file"],
            f["line"],
            f["rule_id"],
        )
    )

    cbom_out: str | None = None
    if args.cbom:
        cbom_path = Path(args.cbom)
        try:
            write_cbom(cbom_path, ctx)
            cbom_out = str(cbom_path.resolve())
        except OSError as exc:
            return emit_error(f"Failed to write CBOM output: {exc}")

    # Evaluate blocking threshold against unfiltered findings so --severity cannot hide blockers
    fail_rank = FAIL_ON_MAP[args.fail_on]
    blocking = [f for f in ctx.findings if SEVERITY_ORDER[f["severity"]] >= fail_rank]
    status = "FAIL" if blocking else "PASS"

    pqc_lvl0 = sum(
        1
        for asset in ctx.cbom_assets.values()
        if asset["cryptoProperties"].get("algorithmProperties", {}).get("nistQuantumSecurityLevel") == 0
    )

    report = {
        "tool": TOOL_NAME,
        "version": TOOL_VERSION,
        "target": str(root),
        "mode": args.mode,
        "scanned_files": ctx.scanned_files,
        "fail_on": args.fail_on,
        "status": status,
        "summary": {
            "critical": sum(1 for f in filtered if f["severity"] == "critical"),
            "high": sum(1 for f in filtered if f["severity"] == "high"),
            "medium": sum(1 for f in filtered if f["severity"] == "medium"),
            "low": sum(1 for f in filtered if f["severity"] == "low"),
            "total": len(filtered),
            "blocking": len(blocking),
            "pqc_quantum_level_0_assets": pqc_lvl0,
        },
        "warnings": ctx.warnings,
        "cbom_path": cbom_out,
        "findings": filtered,
    }
    sys.stdout.write(json.dumps(report, indent=2) + "\n")
    return 1 if blocking else 0


if __name__ == "__main__":
    raise SystemExit(main())
