"""Unified diff parsing and git diff helpers."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from diff_guard.models import Hunk

_HUNK_HEADER_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def parse_unified_diff(diff_text: str) -> list[Hunk]:
    """Parse `git diff --unified=0` output into per-hunk added/removed lines."""
    hunks: list[Hunk] = []
    current_file: str | None = None
    old_start = 0
    old_count = 0
    new_start = 0
    new_count = 0
    added: list[tuple[int, str]] = []
    removed: list[tuple[int, str]] = []
    old_line = 0
    new_line = 0
    in_hunk = False

    def _flush() -> None:
        nonlocal in_hunk, added, removed
        if in_hunk and current_file is not None:
            hunks.append(
                Hunk(
                    file_path=current_file,
                    old_start=old_start,
                    old_count=old_count,
                    new_start=new_start,
                    new_count=new_count,
                    added_lines=added,
                    removed_lines=removed,
                )
            )
        in_hunk = False
        added = []
        removed = []

    for line in diff_text.splitlines():
        if line.startswith("diff --git "):
            _flush()
            current_file = None
        elif line.startswith("--- "):
            continue
        elif line.startswith("+++ b/"):
            _flush()
            current_file = line[6:]
        elif line.startswith("+++ /dev/null"):
            _flush()
            current_file = None
        elif line.startswith("@@ "):
            _flush()
            m = _HUNK_HEADER_RE.match(line)
            if m and current_file is not None:
                old_start = int(m.group(1))
                old_count = int(m.group(2)) if m.group(2) is not None else 1
                new_start = int(m.group(3))
                new_count = int(m.group(4)) if m.group(4) is not None else 1
                old_line = old_start
                new_line = new_start
                in_hunk = True
        elif in_hunk:
            if line.startswith("+"):
                added.append((new_line, line[1:]))
                new_line += 1
            elif line.startswith("-"):
                removed.append((old_line, line[1:]))
                old_line += 1
            elif line.startswith(" "):
                old_line += 1
                new_line += 1

    _flush()
    return hunks


def collect_git_diff(
    root: Path, base_ref: str | None = None, staged: bool = False
) -> list[Hunk]:
    """Run `git diff --unified=0` against *base_ref* (or HEAD), or staged index."""
    if staged:
        args = ["git", "diff", "--cached", "--unified=0", "--no-color"]
    else:
        ref = base_ref if base_ref is not None else "HEAD"
        args = ["git", "diff", "--unified=0", "--no-color", ref]
    proc = subprocess.run(
        args,
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or "git diff failed")
    return parse_unified_diff(proc.stdout)


def git_show_file(root: Path, ref: str, rel_path: str) -> str | None:
    """Return file contents at *ref*:*rel_path*, or None if the file did not exist."""
    proc = subprocess.run(
        ["git", "show", f"{ref}:{rel_path}"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return None
    return proc.stdout
