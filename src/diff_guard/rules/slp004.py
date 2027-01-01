"""SLP004: skipped tests and removed assertions in test files."""

from __future__ import annotations

import re

from diff_guard.models import Finding, Hunk

_TEST_FILE_RE = re.compile(
    r"(^|/)(test_[^/]+\.py|[^/]+_test\.py|[^/]+\.(test|spec)\.(ts|tsx|js|jsx)|[^/]+_test\.go)$"
)
_SKIP_MARKER_RE = re.compile(
    r"(@pytest\.mark\.skip(?!if\b)|pytest\.skip\(|@unittest\.skip(?!If\b)"
    r"|\.skip\(|\bxit\(|\bxdescribe\(|t\.Skip\()"
)
_ASSERTION_RE = re.compile(r"(assert\s|self\.assert|expect\(|t\.Error|t\.Fatal|require\.|assert\.)")


def is_test_file(file_path: str) -> bool:
    """Return True if *file_path* matches supported test file naming patterns."""
    return bool(_TEST_FILE_RE.search(file_path.replace("\\", "/")))


def check_test_hunk_slp004(hunk: Hunk) -> list[Finding]:
    findings: list[Finding] = []
    added_assertions = 0
    for line_no, text in hunk.added_lines:
        if _SKIP_MARKER_RE.search(text):
            msg = "Test skip marker added in diff."
            findings.append(Finding(hunk.file_path, line_no, 1, "SLP004", "error", msg))
        if _ASSERTION_RE.search(text):
            added_assertions += 1
    if added_assertions == 0:
        for line_no, text in hunk.removed_lines:
            if _ASSERTION_RE.search(text):
                msg = "Assertion removed without replacement in test hunk."
                findings.append(Finding(hunk.file_path, line_no, 1, "SLP004", "error", msg))
    return findings
