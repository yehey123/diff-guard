"""CLI and Claude/agy PostToolUse hook for diff-guard."""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any

from diff_guard.bash_rules import check_bash_command
from diff_guard.blast import analyze_blast
from diff_guard.diff import collect_git_diff
from diff_guard.models import Finding
from diff_guard.rules import check_file, check_hunks
from diff_guard.worktree import verify_in_worktree


def _format_findings(findings: list[Finding], fmt: str) -> str:
    if fmt == "json":
        return json.dumps([asdict(f) for f in findings], indent=2)
    if fmt == "github":
        rows: list[str] = []
        for f in findings:
            msg = f.message.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
            rows.append(
                f"::{f.severity} file={f.file_path},line={f.line},col={f.col},title={f.rule}::{msg}"
            )
        return "\n".join(rows)
    lines = [
        f"{f.file_path}:{f.line}:{f.col} [{f.severity.upper()}] {f.rule} {f.message}"
        for f in findings
    ]
    n_err = sum(1 for f in findings if f.severity == "error")
    n_warn = sum(1 for f in findings if f.severity == "warning")
    lines.append(f"diff-guard: {n_err} errors, {n_warn} warnings")
    return "\n".join(lines)


def _repo_relative(root: Path, raw: str) -> str | None:
    candidate = Path(os.path.normpath(root / raw))
    resolved = candidate.parent.resolve() / candidate.name
    try:
        return resolved.relative_to(root).as_posix()
    except ValueError:
        return None


def _run_check(args: argparse.Namespace) -> int:
    root = args.root.resolve()
    try:
        hunks = collect_git_diff(root, args.diff_ref, staged=args.staged)
    except RuntimeError as exc:
        print(f"diff-guard git diff error: {exc}", file=sys.stderr)
        return 2

    if args.paths:
        allowed: set[str] = set()
        for raw in args.paths:
            rel = _repo_relative(root, raw)
            if rel is None:
                print(f"diff-guard path {raw} is outside root {root}", file=sys.stderr)
                return 2
            allowed.add(rel)
        hunks = [h for h in hunks if h.file_path in allowed]

    findings = check_hunks(root, hunks)
    findings.sort(key=lambda x: (x.file_path, x.line, x.col, x.rule))
    out = _format_findings(findings, args.fmt)
    if out:
        print(out)
    return 1 if findings else 0


def _run_blast(args: argparse.Namespace) -> int:
    root = args.root.resolve()
    try:
        manifest = analyze_blast(root, args.diff_ref)
    except RuntimeError as exc:
        print(f"diff-guard blast error: {exc}", file=sys.stderr)
        return 2

    if args.fmt == "json":
        print(json.dumps(asdict(manifest), indent=2))
    else:
        print(f"base_ref: {manifest.base_ref}")
        print(f"changed_files ({len(manifest.changed_files)}): {', '.join(manifest.changed_files)}")
        print(f"tests_touched ({len(manifest.tests_touched)}): {', '.join(manifest.tests_touched)}")
        for sym in manifest.symbols:
            callers = ", ".join(sym.unedited_callers) if sym.unedited_callers else "none"
            print(f"  {sym.file_path}::{sym.symbol} [{sym.kind}] callers={callers}")

    if args.fail_on_deleted_caller:
        for sym in manifest.symbols:
            if sym.kind == "DELETED" and sym.unedited_callers:
                return 1
    return 0


def _run_verify(args: argparse.Namespace) -> int:
    root = args.root.resolve()
    result = verify_in_worktree(root, args.cmd, timeout=args.timeout)
    if args.fmt == "json":
        print(json.dumps(asdict(result), indent=2))
    else:
        status = "PASS" if result.reproduced else "FAIL"
        print(
            f"verify [{status}] exit={result.exit_code} "
            f"duration={result.duration_ms}ms cmd={result.cmd}"
        )
        if result.stdout:
            print(result.stdout.rstrip())
        if result.stderr:
            print(result.stderr.rstrip(), file=sys.stderr)
    if args.require_repro and not result.reproduced:
        return 1
    return 0


def _run_bash_check(args: argparse.Namespace) -> int:
    findings = check_bash_command(
        args.cmd,
        cwd=args.cwd,
        platform=args.platform,
    )
    out = _format_findings(findings, args.fmt)
    if out:
        print(out)
    return 1 if findings else 0


def _run_bash_hook(payload: dict[str, Any], target: str) -> int:
    if target == "agy":
        tool_args = payload.get("toolCall", {}).get("args", {})
        cmd = str(tool_args.get("CommandLine", "")) if isinstance(tool_args, dict) else ""
    else:
        tool_input = payload.get("tool_input", {})
        cmd = str(tool_input.get("command", "")) if isinstance(tool_input, dict) else ""

    raw_cwd = payload.get("cwd")
    cwd = Path(str(raw_cwd)) if raw_cwd else None
    findings = check_bash_command(cmd, cwd=cwd) if cmd else []
    if not findings:
        if target == "agy":
            print("{}")
        return 0

    lines = [f"<bash>:{f.line}:{f.col} [ERROR] {f.rule} {f.message}" for f in findings]
    msg = "diff-guard bash violations:\n" + "\n".join(lines)
    if target == "agy":
        print(json.dumps({"overwriteResult": msg}))
        return 0
    print(msg, file=sys.stderr)
    return 2


def _extract_hook_path(payload: dict[str, Any], target: str) -> Path | None:
    if target == "agy":
        tool_args = payload.get("toolCall", {}).get("args", {})
        raw_path = (
            str(tool_args.get("Path") or tool_args.get("path") or tool_args.get("file_path") or "")
            if isinstance(tool_args, dict)
            else ""
        )
    else:
        tool_input = payload.get("tool_input", {})
        raw_path = str(tool_input.get("file_path", "")) if isinstance(tool_input, dict) else ""
    return Path(raw_path) if raw_path else None


def _run_hook(args: argparse.Namespace) -> int:
    raw = sys.stdin.read().strip()
    if not raw:
        return 0
    try:
        payload: dict[str, Any] = json.loads(raw)
    except json.JSONDecodeError as exc:
        print(f"diff-guard hook invalid JSON: {exc}", file=sys.stderr)
        return 2

    target = (
        ("agy" if "toolCall" in payload else "claude") if args.target == "auto" else args.target
    )
    if target == "agy" and payload.get("error"):
        print("{}")
        return 0

    if args.event == "bash":
        return _run_bash_hook(payload, target)

    file_path = _extract_hook_path(payload, target)
    findings = (
        check_file(file_path.resolve()) if file_path is not None and file_path.is_file() else []
    )
    if not findings or file_path is None:
        if target == "agy":
            print("{}")
        return 0

    lines = [f"{file_path.name}:{f.line}:{f.col} [ERROR] {f.rule} {f.message}" for f in findings]
    if len(lines) > 30:
        lines = [*lines[:30], f"... ({len(lines) - 30} more findings truncated)"]
    msg = "diff-guard violations:\n" + "\n".join(lines)
    if target == "agy":
        print(json.dumps({"overwriteResult": msg}))
        return 0
    print(msg, file=sys.stderr)
    return 2


def main(argv: list[str] | None = None) -> int:
    """CLI main."""
    parser = argparse.ArgumentParser(prog="diff-guard")
    sub = parser.add_subparsers(dest="cmd_name", required=True)

    chk = sub.add_parser("check", help="Check git diff hunks for SLP003/SLP004/SLP005.")
    chk.add_argument("paths", nargs="*")
    chk.add_argument("--root", type=Path, default=Path.cwd())
    chk.add_argument("--diff", dest="diff_ref", default=None)
    chk.add_argument("--staged", action="store_true")
    chk.add_argument("--format", dest="fmt", choices=("text", "json", "github"), default="text")

    blst = sub.add_parser("blast", help="Analyze blast radius of current diff.")
    blst.add_argument("--root", type=Path, default=Path.cwd())
    blst.add_argument("--diff", dest="diff_ref", default="HEAD")
    blst.add_argument("--format", dest="fmt", choices=("text", "json"), default="text")
    blst.add_argument("--fail-on-deleted-caller", action="store_true")

    vrf = sub.add_parser("verify", help="Verify command in an isolated git worktree.")
    vrf.add_argument("--cmd", required=True)
    vrf.add_argument("--root", type=Path, default=Path.cwd())
    vrf.add_argument("--timeout", type=int, default=60)
    vrf.add_argument("--require-repro", action="store_true")
    vrf.add_argument("--format", dest="fmt", choices=("text", "json"), default="text")

    bc = sub.add_parser("bash-check", help="Check a shell command against SHG001-SHG006.")
    bc.add_argument("--cmd", required=True)
    bc.add_argument("--cwd", type=Path, default=None)
    bc.add_argument("--platform", default=None)
    bc.add_argument("--format", dest="fmt", choices=("text", "json"), default="text")

    hk = sub.add_parser("hook", help="Claude/agy PostToolUse hook.")
    hk.add_argument("--target", choices=("auto", "claude", "agy"), default="auto")
    hk.add_argument("--event", choices=("file", "bash"), default="file")

    args = parser.parse_args(argv)
    if args.cmd_name == "check":
        return _run_check(args)
    if args.cmd_name == "blast":
        return _run_blast(args)
    if args.cmd_name == "verify":
        return _run_verify(args)
    if args.cmd_name == "bash-check":
        return _run_bash_check(args)
    return _run_hook(args)


if __name__ == "__main__":
    raise SystemExit(main())
