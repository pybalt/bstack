#!/usr/bin/env python3
"""Compute or verify a deterministic git workspace fingerprint for RDD receipts.

Outputs JSON to stdout. Exit 0 on success (or matching --compare / --compare-tests),
exit 1 on fingerprint drift or test-surface tampering, exit 2 on git/runtime errors.
"""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

TOOL_NAME = "fingerprint"
VERSION = "2.0.0"

TEST_SURFACE_EXCLUDED_DIRS = {
    ".git",
    "node_modules",
    "__pycache__",
    ".pytest_cache",
    ".venv",
    "venv",
    ".tox",
}
TEST_SURFACE_DIRS = {"tests", "__tests__", "e2e", "test", "spec"}
TEST_SURFACE_EXACT_NAMES = {"conftest.py", "pytest.ini", "pyproject.toml", "setup.cfg", "tox.ini"}
TEST_SURFACE_GLOBS = (
    "test_*",
    "*_test.*",
    "*.spec.*",
    "*.test.*",
    "playwright.config.*",
    "jest.config.*",
    "vitest.config.*",
)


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


def run_git_bytes(cwd: Path, args: list[str]) -> bytes:
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(cwd),
            capture_output=True,
        )
    except FileNotFoundError as exc:
        raise RuntimeError("git executable not found in PATH") from exc
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(err or f"git {' '.join(args)} failed")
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


def is_test_surface_path(rel_posix: str) -> bool:
    parts = [p for p in rel_posix.split("/") if p]
    if not parts:
        return False
    if any(part in TEST_SURFACE_EXCLUDED_DIRS for part in parts):
        return False
    name = parts[-1]
    if name.endswith((".pyc", ".pyo")):
        return False
    if any(part in TEST_SURFACE_DIRS for part in parts[:-1]):
        return True
    if name in TEST_SURFACE_EXACT_NAMES:
        return True
    return any(fnmatch.fnmatch(name, pat) for pat in TEST_SURFACE_GLOBS)


def compute_test_surface_hash(repo_root: Path) -> tuple[str, int]:
    """Compute an independent SHA-256 hash over tracked + untracked test files and configs."""
    raw = run_git_bytes(
        repo_root,
        ["-c", "core.quotepath=false", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
    )
    candidates: set[str] = set()
    for entry in raw.split(b"\x00"):
        if not entry:
            continue
        rel_posix = unquote_git_path(entry.decode("utf-8", errors="surrogateescape")).replace("\\", "/")
        if is_test_surface_path(rel_posix):
            candidates.add(rel_posix)

    h = hashlib.sha256()
    hashed_count = 0
    for rel_posix in sorted(candidates):
        p = repo_root / Path(rel_posix)
        if p.is_file():
            h.update(f"---TEST:{rel_posix}---\n".encode("utf-8", errors="surrogateescape"))
            h.update(p.read_bytes())
            h.update(b"\n")
            hashed_count += 1
    return h.hexdigest()[:12], hashed_count


def compute_fingerprint(cwd: Path) -> dict[str, Any]:
    if not cwd.exists() or not cwd.is_dir():
        raise RuntimeError(f"Repository path does not exist or is not a directory: {cwd}")

    repo_root = Path(run_git(cwd, ["rev-parse", "--show-toplevel"]).strip()).resolve()
    head = run_git(cwd, ["rev-parse", "--short", "HEAD"]).strip()
    branch = run_git(cwd, ["rev-parse", "--abbrev-ref", "HEAD"]).strip()
    status = run_git(cwd, ["-c", "core.quotepath=false", "status", "--porcelain", "-uall"])
    diff = run_git(cwd, ["-c", "core.quotepath=false", "diff", "HEAD"])

    # Byte-for-byte parity with ship-ops/scripts/release_preflight.py:compute_qa_fingerprint
    h = hashlib.sha256()
    h.update(head.encode("utf-8"))
    h.update(b"\n---STATUS---\n")
    h.update(status.encode("utf-8"))
    h.update(b"\n---DIFF---\n")
    h.update(diff.encode("utf-8"))

    # Include untracked non-ignored file contents (expanded recursively via -uall)
    for line in status.splitlines():
        if line.startswith("?? "):
            rel = unquote_git_path(line[3:])
            p = repo_root / rel
            if not p.is_file():
                p = cwd / rel
            if p.is_file():
                h.update(f"\n---UNTRACKED:{rel}---\n".encode("utf-8", errors="surrogateescape"))
                h.update(p.read_bytes())

    digest = h.hexdigest()[:12]
    dirty = bool(status.strip())
    test_surface_hash, test_files_hashed = compute_test_surface_hash(repo_root)

    return {
        "tool": TOOL_NAME,
        "version": VERSION,
        "repo_root": str(repo_root),
        "head": head,
        "branch": branch,
        "dirty": dirty,
        "changed_entries": len([ln for ln in status.splitlines() if ln.strip()]),
        "fingerprint": f"{head}:{digest}",
        "diff_hash": digest,
        "test_surface_hash": test_surface_hash,
        "test_files_hashed": test_files_hashed,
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
            "Compute or verify a deterministic git workspace fingerprint and independent "
            "test-surface hash for QA verification receipts."
        )
    )
    ap.add_argument("--cwd", type=Path, default=Path.cwd(), help="Repository path (default: current directory).")
    ap.add_argument(
        "--compare",
        help="Previously recorded fingerprint (<head>:<hash> or <hash>) to check for workspace drift.",
    )
    ap.add_argument(
        "--compare-tests",
        help="Previously recorded test_surface_hash (12-hex SHA-256) to detect test-file tampering.",
    )
    return ap


def main() -> int:
    ap = build_parser()
    args = ap.parse_args()

    try:
        info = compute_fingerprint(args.cwd.resolve())
    except Exception as exc:
        print(
            json.dumps({"status": "error", "error": str(exc)}, allow_nan=False),
            file=sys.stderr,
        )
        return 2

    fp_failed = False
    tests_failed = False

    if args.compare:
        matched = args.compare in (info["fingerprint"], info["diff_hash"])
        info["compare_expected"] = args.compare
        info["unchanged"] = matched
        if not matched:
            fp_failed = True

    if args.compare_tests:
        tests_matched = args.compare_tests == info["test_surface_hash"]
        info["compare_tests_expected"] = args.compare_tests
        info["test_surface_unchanged"] = tests_matched
        if not tests_matched:
            tests_failed = True

    if args.compare or args.compare_tests:
        if tests_failed:
            info["status"] = "invalidated_test_tampering"
            exit_code = 1
        elif fp_failed:
            info["status"] = "invalidated_drift"
            exit_code = 1
        else:
            info["status"] = "valid"
            exit_code = 0
        print(json.dumps(info, indent=2, allow_nan=False))
        return exit_code

    info["status"] = "ok"
    print(json.dumps(info, indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
