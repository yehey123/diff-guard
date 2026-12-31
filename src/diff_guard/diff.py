"""Unified diff parsing and git diff helpers."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from diff_guard.models import Hunk

_HUNK_HEADER_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def _make_hunk(
    current_file: str,
    header: tuple[int, int, int, int],
    added: list[tuple[int, str]],
    removed: list[tuple[int, str]],
) -> Hunk:
    return Hunk(
        file_path=current_file,
        old_start=header[0],
        old_count=header[1],
        new_start=header[2],
        new_count=header[3],
        added_lines=added,
        removed_lines=removed,
    )


def _parse_hunk_body_line(
    line: str,
    old_line: int,
    new_line: int,
    added: list[tuple[int, str]],
    removed: list[tuple[int, str]],
) -> tuple[int, int]:
    if line.startswith("+"):
        added.append((new_line, line[1:]))
        return old_line, new_line + 1
    if line.startswith("-"):
        removed.append((old_line, line[1:]))
        return old_line + 1, new_line
    if line.startswith(" "):
        return old_line + 1, new_line + 1
    return old_line, new_line


def _parse_hunk_header(line: str) -> tuple[int, int, int, int] | None:
    m = _HUNK_HEADER_RE.match(line)
    if not m:
        return None
    return (
        int(m.group(1)),
        int(m.group(2)) if m.group(2) is not None else 1,
        int(m.group(3)),
        int(m.group(4)) if m.group(4) is not None else 1,
    )


def _flush_hunk(
    hunks: list[Hunk],
    current_file: str | None,
    header: tuple[int, int, int, int] | None,
    added: list[tuple[int, str]],
    removed: list[tuple[int, str]],
) -> None:
    if header is not None and current_file is not None:
        hunks.append(_make_hunk(current_file, header, added, removed))


def parse_unified_diff(diff_text: str) -> list[Hunk]:
    """Parse `git diff --unified=0` output into per-hunk added/removed lines."""
    hunks: list[Hunk] = []
    current_file: str | None = None
    header: tuple[int, int, int, int] | None = None
    added: list[tuple[int, str]] = []
    removed: list[tuple[int, str]] = []
    old_line, new_line = 0, 0

    for line in diff_text.splitlines():
        if line.startswith(("diff --git ", "+++ /dev/null")):
            _flush_hunk(hunks, current_file, header, added, removed)
            current_file, header, added, removed = None, None, [], []
        elif line.startswith("+++ b/"):
            _flush_hunk(hunks, current_file, header, added, removed)
            current_file, header, added, removed = line[6:], None, [], []
        elif line.startswith("@@ "):
            _flush_hunk(hunks, current_file, header, added, removed)
            added, removed = [], []
            header = _parse_hunk_header(line) if current_file is not None else None
            if header is not None:
                old_line, new_line = header[0], header[2]
        elif header is not None:
            old_line, new_line = _parse_hunk_body_line(line, old_line, new_line, added, removed)

    _flush_hunk(hunks, current_file, header, added, removed)
    return hunks


def collect_git_diff(root: Path, base_ref: str | None = None, staged: bool = False) -> list[Hunk]:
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
