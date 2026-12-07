#!/usr/bin/env python3
"""bstack installer for Antigravity, Claude Code, Codex, Cursor, and Hermes.

Reads bstack.yaml, installs the declared skills (from ./skills, local skill
directories, or a bstack-*.zip bundle), and optionally applies lightweight
per-IDE runtime adapters from adapters/<agent>.json without modifying canonical
source skills.
"""
import argparse
import json
import os
import re
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

from build import ROOT, find_skill, parse_yaml, resolve_skills_dirs

AGENT_CHOICES = ("antigravity", "claude", "codex", "cursor", "hermes")
ADAPTER_START = "<!-- bstack:adapter:start -->"
ADAPTER_END = "<!-- bstack:adapter:end -->"


def agent_target(agent: str) -> tuple[Path, str]:
    """Return (skills_root, layout) for a supported agent."""
    home = Path.home()
    if agent == "antigravity":
        return home / ".gemini" / "config" / "skills", "flat"
    if agent == "claude":
        return home / ".claude" / "skills", "flat"
    if agent == "codex":
        codex_dir = home / ".codex"
        base = codex_dir / "skills" if codex_dir.exists() else home / ".agents" / "skills"
        return base, "flat"
    if agent == "cursor":
        return home / ".cursor" / "skills", "flat"
    if agent == "hermes":
        if hermes_home := os.environ.get("HERMES_HOME"):
            return Path(hermes_home).expanduser() / "skills", "layered"
        win_dir = home / "AppData" / "Local" / "hermes" / "skills"
        return (win_dir if win_dir.exists() else home / ".hermes" / "skills"), "layered"
    raise ValueError(f"Unsupported agent: {agent}")


def agent_rule_target(agent: str) -> Path | None:
    """Return global always-on rule destination for agents that support modular rules."""
    if agent == "antigravity":
        return Path.home() / ".gemini" / "config" / "rules" / "bstack-workflow.md"
    return None


def install_global_rule(agent: str, skills_root: Path, force: bool, dry_run: bool) -> str | None:
    """Render and install rules/bstack-workflow.md with resolved skills path."""
    rule_dst = agent_rule_target(agent)
    rule_src = ROOT / "rules" / "bstack-workflow.md"
    if rule_dst is None or not rule_src.is_file():
        return None
    existed = rule_dst.exists()
    if existed and not force:
        return "skipped"
    if dry_run:
        return "updated" if existed else "installed"
    rendered = rule_src.read_text(encoding="utf-8").replace(
        "{{SKILLS_DIR}}", skills_root.resolve().as_posix()
    )
    rule_dst.parent.mkdir(parents=True, exist_ok=True)
    rule_dst.write_text(rendered, encoding="utf-8")
    return "updated" if existed else "installed"


def load_adapter(agent: str) -> dict[str, str]:
    path = ROOT / "adapters" / f"{agent}.json"
    if not path.is_file():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    return data.get("skills", {}) if isinstance(data, dict) else {}


def apply_adapter(dst: Path, skill_name: str, adapter_map: dict[str, str], dry_run: bool) -> bool:
    snippet = adapter_map.get(skill_name)
    if not snippet:
        return False
    if dry_run:
        return True
    skill_md = dst / "SKILL.md"
    if not skill_md.is_file():
        return False
    txt = skill_md.read_text(encoding="utf-8")
    block = f"\n\n{ADAPTER_START}\n{snippet.strip()}\n{ADAPTER_END}\n"
    rx = re.compile(rf"\n*{re.escape(ADAPTER_START)}.*?{re.escape(ADAPTER_END)}\n*", re.S)
    if rx.search(txt):
        updated = rx.sub(lambda _: block, txt)
    else:
        updated = txt.rstrip() + block
    skill_md.write_text(updated, encoding="utf-8")
    return True


def resolve_sources_from_zip(zip_path: Path, stage: Path, manifest: dict) -> list[tuple[str, str, Path]]:
    """Extract a bstack zip bundle into stage and return (layer, skill, dir) tuples."""
    with zipfile.ZipFile(zip_path, "r") as zf:
        zf.extractall(stage)
    resolved: list[tuple[str, str, Path]] = []
    for layer in manifest["layers"]:
        lid = layer["id"]
        for name in layer["skills"]:
            src = stage / "skills" / lid / name
            if not (src / "SKILL.md").is_file():
                raise FileNotFoundError(f"Missing {lid}/{name} inside {zip_path}")
            resolved.append((lid, name, src))
    return resolved


def resolve_sources_local(skills_dirs: list[Path], manifest: dict) -> list[tuple[str, str, Path]]:
    """Resolve all declared skills from local skill directories."""
    resolved: list[tuple[str, str, Path]] = []
    missing: list[str] = []
    for layer in manifest["layers"]:
        lid = layer["id"]
        for name in layer["skills"]:
            found = find_skill(name, skills_dirs)
            if found is None:
                missing.append(f"{lid}/{name}")
            else:
                resolved.append((lid, name, found))
    if missing:
        searched = ", ".join(str(d) for d in skills_dirs)
        raise FileNotFoundError(
            f"Missing {len(missing)} skills in [{searched}]: " + ", ".join(missing)
        )
    return resolved


def copy_skill(src: Path, dst: Path, force: bool, dry_run: bool) -> str:
    """Copy a single skill directory to dst and return status ('installed'|'updated'|'skipped')."""
    if dst.resolve() == src.resolve():
        return "skipped"
    existed = dst.exists()
    if existed and not force:
        return "skipped"
    if dry_run:
        return "updated" if existed else "installed"
    if existed:
        shutil.rmtree(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    return "updated" if existed else "installed"


def main() -> int:
    ap = argparse.ArgumentParser(description="Install bstack skills into a target coding agent.")
    ap.add_argument(
        "--agent",
        choices=[*AGENT_CHOICES, "all"],
        help="Target agent (antigravity, claude, codex, cursor, hermes, or all).",
    )
    ap.add_argument("--target", type=Path, help="Custom destination directory.")
    ap.add_argument(
        "--layout",
        choices=["flat", "layered"],
        default=None,
        help="Destination layout: flat (<dir>/<skill>) or layered (<dir>/<stage>/<skill>).",
    )
    ap.add_argument("--zip", type=Path, dest="zip_path", help="Source bstack-<version>.zip bundle.")
    ap.add_argument("--skills-dir", help="Local source directory to search for skills.")
    ap.add_argument("--no-adapter", action="store_true", help="Skip per-IDE host runtime adapter injection.")
    ap.add_argument("--no-rules", action="store_true", help="Skip global always-on workflow rule installation.")
    ap.add_argument("--force", action="store_true", help="Overwrite existing skills at destination.")
    ap.add_argument("--dry-run", action="store_true", help="Preview actions without copying files.")
    args = ap.parse_args()

    if not args.agent and not args.target:
        ap.error("Specify --agent {antigravity,claude,codex,cursor,hermes,all} or --target <path>.")

    manifest = parse_yaml(ROOT / "bstack.yaml")
    default_zip = ROOT / "dist" / f"{manifest.get('name', 'bstack')}-{manifest.get('version', '0.4.0')}.zip"
    skills_dirs = resolve_skills_dirs(args.skills_dir)
    zip_path = args.zip_path or (
        default_zip if not args.skills_dir and default_zip.is_file() and not any(d.exists() for d in skills_dirs) else None
    )

    targets: list[tuple[str, Path, str]] = []
    if args.target:
        targets.append(("custom", args.target.expanduser(), args.layout or "flat"))
    else:
        chosen = list(AGENT_CHOICES) if args.agent == "all" else [args.agent]
        for agent in chosen:
            path, default_layout = agent_target(agent)
            targets.append((agent, path, args.layout or default_layout))

    with tempfile.TemporaryDirectory() as tmp:
        if zip_path is not None:
            if not zip_path.is_file():
                print(f"Error: bundle not found: {zip_path}", file=sys.stderr)
                return 1
            sources = resolve_sources_from_zip(zip_path, Path(tmp), manifest)
        else:
            sources = resolve_sources_local(skills_dirs, manifest)

        for label, dest_root, layout in targets:
            counts = {"installed": 0, "updated": 0, "skipped": 0, "adapted": 0}
            adapter_map = {} if (args.no_adapter or label == "custom") else load_adapter(label)
            for layer_id, name, src in sources:
                dst = (dest_root / layer_id / name) if layout == "layered" else (dest_root / name)
                status = copy_skill(src, dst, force=args.force, dry_run=args.dry_run)
                counts[status] += 1
                if status != "skipped" and apply_adapter(dst, name, adapter_map, dry_run=args.dry_run):
                    counts["adapted"] += 1
            rule_status = None if (args.no_rules or label == "custom") else install_global_rule(
                label, dest_root, force=args.force, dry_run=args.dry_run
            )
            prefix = "[dry-run] " if args.dry_run else ""
            rule_note = f", rule {rule_status}" if rule_status else ""
            print(
                f"{prefix}{label} ({dest_root}, {layout}): "
                f"{counts['installed']} installed, {counts['updated']} updated, "
                f"{counts['skipped']} skipped, {counts['adapted']} adapted{rule_note}"
            )
    return 0


if __name__ == "__main__":
    sys.exit(main())
