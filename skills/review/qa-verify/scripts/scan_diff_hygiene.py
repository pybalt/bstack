#!/usr/bin/env python3
"""Scan tracked diffs and untracked files for secrets, breakpoints, debug tags, private paths, and leftover spikes.

Fail-closed hygiene gate for qa-verify (v2.0.0). Zero third-party dependencies.
Outputs JSON to stdout with mandatory secret redaction.
Exit 0 = clean, exit 1 = findings detected, exit 2 = error.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

TOOL_NAME = "scan_diff_hygiene"
VERSION = "2.0.0"

MAX_UNTRACKED_BYTES = 2 * 1024 * 1024  # 2 MiB

# Secret regexes are constructed safely without literal leak-trigger prefixes in source.
SECRET_TOKEN_RE = re.compile(
    r"(?:"
    r"\bgh[opusr]_[A-Za-z0-9]{20,}\b"
    r"|\bgithub_p" + r"at_[A-Za-z0-9_]{20,}\b"
    r"|\bA(?:KIA|SIA)[0-9A-Z]{16}\b"
    r"|\bsk[-_](?:live|test|proj|ant|[A-Za-z0-9])[A-Za-z0-9_-]{15,}\b"
    r"|\bAI" + r"za[0-9A-Za-z_-]{20,}\b"
    r"|\bxo" + r"x[baprs]-[0-9A-Za-z-]{10,}\b"
    r"|(?i:\bBearer)[ \t]+"
    r"(?!(?i:[A-Z0-9._~+/-]{0,120}(?:YOUR[_-]|EXAMPLE|PLACEHOLDER|REDACTED|TOKEN[_-]HERE|CHANGEME|REPLACE[_-](?:ME|WITH)|INSERT[_-])[A-Z0-9._~+/=-]{0,120})(?![A-Za-z0-9._~+/=-]))"
    r"[A-Za-z0-9._~+/=-]{16,}(?![A-Za-z0-9._~+/=-])"
    r"|\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}(?![A-Za-z0-9_-])"
    r")"
)

PRIVATE_KEY_RE = re.compile(
    r"-----BEG" + r"IN (?:RSA |EC |DSA |OPENSSH |PGP |ENCRYPTED )?PRI" + r"VATE KEY-----"
)

DOC_EXTENSIONS = (".md", ".mdx", ".rst")

LINE_RULES: list[tuple[str, re.Pattern[str], bool]] = [
    ("secret_token", SECRET_TOKEN_RE, True),
    ("private_key", PRIVATE_KEY_RE, True),
    ("debug_tag", re.compile(r"\[DEBUG-[A-Za-z0-9_-]+\]"), False),
    (
        "debug_breakpoint",
        re.compile(r"(?:\bbreakpoint\s*\(|\bi?pdb\.set_trace\s*\(|\bdebugger\s*;)"),
        False,
    ),
    (
        "hardcoded_home_path",
        re.compile(r"(?:[A-Za-z]:\\Users\\|/Users/|/home/)[A-Za-z0-9._-]+"),
        False,
    ),
]

HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")
ENV_SAFE_SUFFIXES = (".example", ".sample", ".template", ".dist")
REDACTED = "***REDACTED***"


def run_git(cwd: Path, args: list[str]) -> str:
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except FileNotFoundError as exc:
        raise RuntimeError("git executable not found in PATH") from exc
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or f"git {' '.join(args)} failed")
    return proc.stdout


def unquote_git_path(raw: str) -> str:
    """Decode Git C-quoted paths (including UTF-8 octal byte escapes) without mojibake."""
    s = raw.rstrip("\r\n")
    if not (len(s) >= 2 and s[0] == '"' and s[-1] == '"'):
        return s
    inner = s[1:-1]
    buf = bytearray()
    i = 0
    n = len(inner)
    simple_escapes = {
        "\\": 0x5C,
        '"': 0x22,
        "a": 0x07,
        "b": 0x08,
        "f": 0x0C,
        "n": 0x0A,
        "r": 0x0D,
        "t": 0x09,
        "v": 0x0B,
    }
    while i < n:
        ch = inner[i]
        if ch == "\\" and i + 1 < n:
            nxt = inner[i + 1]
            if nxt in simple_escapes:
                buf.append(simple_escapes[nxt])
                i += 2
                continue
            if i + 3 < n and all(c in "01234567" for c in inner[i + 1 : i + 4]):
                oct_val = int(inner[i + 1 : i + 4], 8)
                if oct_val <= 255:
                    buf.append(oct_val)
                    i += 4
                    continue
        buf.extend(ch.encode("utf-8", errors="surrogateescape"))
        i += 1
    return buf.decode("utf-8", errors="surrogateescape")


def redact_snippet(content: str) -> str:
    """Scrub any secret token or private key marker before truncating and returning."""
    scrubbed = SECRET_TOKEN_RE.sub(REDACTED, content)
    scrubbed = PRIVATE_KEY_RE.sub(REDACTED, scrubbed)
    return scrubbed.strip()[:120]


def scan_line_rules(
    content: str,
    file_path: str,
    line_no: int,
    source: str,
    findings: list[dict[str, Any]],
    seen: set[tuple[str, str, int | None]],
) -> None:
    is_doc_file = Path(file_path).suffix.lower() in DOC_EXTENSIONS
    for rule_name, rx, force_redact in LINE_RULES:
        if rule_name == "debug_breakpoint" and is_doc_file:
            continue
        if rx.search(content):
            key = (rule_name, file_path, line_no)
            if key in seen:
                continue
            seen.add(key)
            findings.append(
                {
                    "rule": rule_name,
                    "file": file_path,
                    "line": line_no,
                    "source": source,
                    "snippet": REDACTED if force_redact else redact_snippet(content),
                }
            )


def scan_unified_diff(
    diff_text: str,
    findings: list[dict[str, Any]],
    seen: set[tuple[str, str, int | None]],
) -> None:
    cur_file = ""
    cur_line = 0
    in_hunk = False

    for raw_line in diff_text.splitlines():
        if raw_line.startswith("diff --git "):
            cur_file = ""
            cur_line = 0
            in_hunk = False
            continue
        if raw_line.startswith("+++ "):
            target = raw_line[4:].rstrip("\r\n")
            if target == "/dev/null":
                cur_file = ""
            else:
                if target.endswith("\t") and not (len(target) >= 2 and target[0] == '"' and target[-1] == '"'):
                    target = target[:-1]
                target = unquote_git_path(target)
                if target.startswith("b/"):
                    target = target[2:]
                cur_file = target.replace("\\", "/")
            in_hunk = False
            continue
        if raw_line.startswith("--- "):
            continue
        m = HUNK_RE.match(raw_line)
        if m:
            cur_line = int(m.group(1))
            in_hunk = True
            continue
        if not in_hunk or not cur_file:
            continue
        if raw_line.startswith("+"):
            scan_line_rules(raw_line[1:], cur_file, cur_line, "diff", findings, seen)
            cur_line += 1
        elif raw_line.startswith(" "):
            cur_line += 1
        # Deleted lines ('-') and '\ No newline at end of file' do not advance cur_line.


def is_live_env_file(name: str) -> bool:
    if name == ".env":
        return True
    if name.startswith(".env."):
        lower = name.lower()
        return not any(lower.endswith(suf) for suf in ENV_SAFE_SUFFIXES)
    return False


def check_path_hygiene(
    norm: str,
    source: str,
    findings: list[dict[str, Any]],
    seen: set[tuple[str, str, int | None]],
) -> None:
    if norm.startswith("spikes/") or "/spikes/" in norm:
        key = ("leftover_spike", norm, None)
        if key not in seen:
            seen.add(key)
            findings.append(
                {
                    "rule": "leftover_spike",
                    "file": norm,
                    "line": None,
                    "source": source,
                    "detail": (
                        "Throwaway spike file present in branch diff"
                        if source == "diff"
                        else "Throwaway spike file present in workspace"
                    ),
                }
            )
    name = Path(norm).name
    if is_live_env_file(name):
        key = ("env_file_tracked", norm, None)
        if key not in seen:
            seen.add(key)
            findings.append(
                {
                    "rule": "env_file_tracked",
                    "file": norm,
                    "line": None,
                    "source": source,
                    "detail": (
                        "Live .env file present in branch diff"
                        if source == "diff"
                        else "Live .env file present in git status"
                    ),
                }
            )


def scan_diff(cwd: Path, base: str) -> dict[str, Any]:
    if not cwd.exists() or not cwd.is_dir():
        raise RuntimeError(f"Repository path does not exist or is not a directory: {cwd}")

    repo_root = Path(run_git(cwd, ["rev-parse", "--show-toplevel"]).strip()).resolve()
    status = run_git(repo_root, ["-c", "core.quotepath=false", "status", "--porcelain", "-uall"])

    findings: list[dict[str, Any]] = []
    seen: set[tuple[str, str, int | None]] = set()
    untracked_files: list[str] = []

    for line in status.splitlines():
        if not line.strip() or len(line) < 4:
            continue
        xy = line[:2]
        raw_path = line[3:]
        if ("R" in xy or "C" in xy) and " -> " in raw_path:
            raw_path = raw_path.rsplit(" -> ", 1)[1]
        rel = unquote_git_path(raw_path)
        norm = rel.replace("\\", "/")

        # Do not flag files currently being deleted as workspace hygiene violations.
        is_deleted = xy in ("D ", " D", "DD")
        if not is_deleted:
            check_path_hygiene(norm, "status", findings, seen)

        if xy == "??":
            untracked_files.append(rel)

    # 1. Tracked diffs (and branch-diff path hygiene when base != HEAD)
    if base == "HEAD":
        diff_head = run_git(repo_root, ["-c", "core.quotepath=false", "diff", "-U0", "HEAD"])
        scan_unified_diff(diff_head, findings, seen)
    else:
        name_status = run_git(
            repo_root,
            ["-c", "core.quotepath=false", "diff", "--name-status", "--diff-filter=AMCR", f"{base}...HEAD"],
        )
        for ns_line in name_status.splitlines():
            if not ns_line.strip():
                continue
            parts = ns_line.split("\t")
            if len(parts) < 2:
                continue
            code = parts[0].strip()
            raw_target = parts[2] if (code.startswith(("R", "C")) and len(parts) >= 3) else parts[1]
            norm_target = unquote_git_path(raw_target).replace("\\", "/")
            check_path_hygiene(norm_target, "diff", findings, seen)

        diff_branch = run_git(repo_root, ["-c", "core.quotepath=false", "diff", "-U0", f"{base}...HEAD"])
        scan_unified_diff(diff_branch, findings, seen)
        diff_worktree = run_git(repo_root, ["-c", "core.quotepath=false", "diff", "-U0", "HEAD"])
        scan_unified_diff(diff_worktree, findings, seen)

    # 2. Untracked files line-by-line (skipping binary or > 2 MiB files)
    for rel in sorted(untracked_files):
        p = repo_root / rel
        if not p.is_file():
            p = cwd / rel
        if not p.is_file():
            continue
        try:
            if p.stat().st_size > MAX_UNTRACKED_BYTES:
                continue
            raw_bytes = p.read_bytes()
        except OSError:
            continue
        if b"\x00" in raw_bytes:
            continue
        norm = rel.replace("\\", "/")
        text = raw_bytes.decode("utf-8", errors="replace")
        for line_no, content in enumerate(text.splitlines(), start=1):
            scan_line_rules(content, norm, line_no, "untracked", findings, seen)

    return {
        "tool": TOOL_NAME,
        "version": VERSION,
        "status": "clean" if not findings else "findings",
        "base": base,
        "finding_count": len(findings),
        "findings": findings,
    }


class JsonArgumentParser(argparse.ArgumentParser):
    """Fail-closed ArgumentParser emitting structured JSON on stderr with exit code 2."""

    def error(self, message: str) -> None:
        print(
            json.dumps({"status": "error", "error": message}, allow_nan=False),
            file=sys.stderr,
        )
        sys.exit(2)


def build_parser() -> JsonArgumentParser:
    ap = JsonArgumentParser(
        description=(
            "Scan tracked git diffs and untracked files for leaked secrets, private keys, "
            "breakpoints, debug tags, hardcoded home paths, live .env files, and leftover spikes."
        )
    )
    ap.add_argument("--cwd", type=Path, default=Path.cwd(), help="Repository path (default: current directory).")
    ap.add_argument(
        "--base",
        default="HEAD",
        help="Git ref to diff against (default: HEAD; non-HEAD scans <base>...HEAD plus working tree).",
    )
    return ap


def main() -> int:
    ap = build_parser()
    args = ap.parse_args()

    try:
        report = scan_diff(args.cwd.resolve(), args.base)
    except Exception as exc:
        print(
            json.dumps({"status": "error", "error": str(exc)}, allow_nan=False),
            file=sys.stderr,
        )
        return 2

    print(json.dumps(report, indent=2, allow_nan=False))
    return 0 if report["finding_count"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
