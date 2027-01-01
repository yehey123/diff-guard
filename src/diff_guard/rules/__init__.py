"""Deterministic, zero-calibration lint rules (SLP003, SLP004, SLP005)."""

from __future__ import annotations

from pathlib import Path

from diff_guard.models import Finding, Hunk
from diff_guard.rules.slp003 import (
    check_python_slp003,
    check_slp003_line,
    is_print_allowed,
    is_print_allowed_for_file,
    is_python_cli_entrypoint,
)
from diff_guard.rules.slp004 import check_test_hunk_slp004, is_test_file
from diff_guard.rules.slp005 import JS_GO_EXTS, JS_GO_SILENT_CATCH_RE, check_python_slp005

__all__ = ["check_file", "check_hunks", "is_test_file"]


def _check_non_py_added_line(
    fp: str, line_no: int, text: str, *, allow_print: bool
) -> list[Finding]:
    out: list[Finding] = []
    if Path(fp).suffix != ".py" and (
        f3 := check_slp003_line(fp, line_no, text, allow_print=allow_print)
    ):
        out.append(f3)
    if Path(fp).suffix in JS_GO_EXTS and JS_GO_SILENT_CATCH_RE.search(text):
        out.append(Finding(fp, line_no, 1, "SLP005", "error", "Silent catch block swallows error."))
    return out


def check_hunks(root: Path, hunks: list[Hunk]) -> list[Finding]:
    """Run SLP003, SLP004, and SLP005 over parsed diff hunks."""
    findings: list[Finding] = []
    added_lines_by_file: dict[str, set[int]] = {}
    py_cli_cache: dict[str, bool] = {}

    for hunk in hunks:
        fp = hunk.file_path
        if fp not in py_cli_cache:
            py_cli_cache[fp] = is_print_allowed_for_file(root, fp)
        added_set = added_lines_by_file.setdefault(fp, set())
        for line_no, text in hunk.added_lines:
            added_set.add(line_no)
            findings.extend(
                _check_non_py_added_line(fp, line_no, text, allow_print=py_cli_cache[fp])
            )
        if is_test_file(fp):
            findings.extend(check_test_hunk_slp004(hunk))

    for fp, target_lines in added_lines_by_file.items():
        if Path(fp).suffix == ".py" and (full_path := root / fp).is_file():
            source = full_path.read_text(encoding="utf-8", errors="replace")
            allow_print = py_cli_cache.get(fp, is_print_allowed(fp))
            findings.extend(check_python_slp003(fp, source, target_lines, allow_print=allow_print))
            findings.extend(check_python_slp005(fp, source, target_lines))

    return findings


def check_file(path: Path, root: Path | None = None) -> list[Finding]:
    """Run single-file SLP003 and SLP005 checks (used by PostToolUse hook)."""
    if not path.is_file():
        return []
    rel = path.as_posix()
    if root is not None:
        try:
            rel = path.resolve().relative_to(root.resolve()).as_posix()
        except ValueError:
            rel = path.as_posix()

    source = path.read_text(encoding="utf-8", errors="replace")
    findings: list[Finding] = []
    ext = path.suffix
    allow_print = is_print_allowed(rel) or (ext == ".py" and is_python_cli_entrypoint(source))
    if ext == ".py":
        findings.extend(check_python_slp003(rel, source, None, allow_print=allow_print))
        findings.extend(check_python_slp005(rel, source, None))
        return findings

    for idx, line in enumerate(source.splitlines(), start=1):
        f3 = check_slp003_line(rel, idx, line, allow_print=allow_print)
        if f3 is not None:
            findings.append(f3)
        if ext in JS_GO_EXTS and JS_GO_SILENT_CATCH_RE.search(line):
            findings.append(
                Finding(
                    file_path=rel,
                    line=idx,
                    col=1,
                    rule="SLP005",
                    severity="error",
                    message="Silent catch block swallows error.",
                )
            )
    return findings
