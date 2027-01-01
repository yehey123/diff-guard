"""SLP003: debug leftovers and stray print or log calls added in a diff."""

from __future__ import annotations

import ast
import re
from pathlib import Path

from diff_guard.models import Finding

_ALWAYS_DEBUG_RE = re.compile(
    r"(breakpoint\s*\(|pdb\.set_trace\s*\(|ipdb\.set_trace\s*\(|\bdebugger\b|dbg!\s*\()"
)
_PRINT_RE = re.compile(r"(\bprint\s*\(|\bconsole\.log\s*\(|\bfmt\.Println\s*\()")
_QUOTED_RE = re.compile(r"'(?:\\.|[^'\\])*'|\"(?:\\.|[^\"\\])*\"")
_PRINT_ALLOWLIST = ("cli.py", "__main__.py", "cmd/", "scripts/", "tests/", "test_", "_test.")


def _is_comment_line(line: str) -> bool:
    stripped = line.lstrip()
    return stripped.startswith("#") or stripped.startswith("//") or stripped.startswith("/*")


def is_print_allowed(file_path: str) -> bool:
    norm = file_path.replace("\\", "/")
    return any(tok in norm for tok in _PRINT_ALLOWLIST)


_CLI_IMPORT_RE = re.compile(
    r"\b(?:import\s+(?:argparse|click|typer)|from\s+(?:argparse|click|typer)\b)"
)


def is_python_cli_entrypoint(source: str) -> bool:
    if 'if __name__ == "__main__"' in source or "if __name__ == '__main__'" in source:
        return True
    return bool(_CLI_IMPORT_RE.search(source))


def check_slp003_line(
    file_path: str, line_no: int, text: str, *, allow_print: bool | None = None
) -> Finding | None:
    if _is_comment_line(text):
        return None
    clean = _QUOTED_RE.sub(" ", text)
    m_dbg = _ALWAYS_DEBUG_RE.search(clean)
    if m_dbg:
        return Finding(
            file_path=file_path,
            line=line_no,
            col=m_dbg.start() + 1,
            rule="SLP003",
            severity="error",
            message=f"Debug leftover '{m_dbg.group(1).strip()}' added in diff.",
        )
    print_allowed = allow_print if allow_print is not None else is_print_allowed(file_path)
    if not print_allowed:
        m_prt = _PRINT_RE.search(clean)
        if m_prt:
            return Finding(
                file_path=file_path,
                line=line_no,
                col=m_prt.start() + 1,
                rule="SLP003",
                severity="error",
                message=f"Stray print/log '{m_prt.group(1).strip()}' added outside CLI/tests.",
            )
    return None


def _check_call_slp003(file_path: str, node: ast.Call, *, allow_print: bool) -> Finding | None:
    func = node.func
    if isinstance(func, ast.Name) and func.id == "breakpoint":
        msg = "Debug leftover 'breakpoint()' added in diff."
        return Finding(file_path, node.lineno, node.col_offset + 1, "SLP003", "error", msg)
    if (
        isinstance(func, ast.Attribute)
        and func.attr == "set_trace"
        and isinstance(func.value, ast.Name)
        and func.value.id in ("pdb", "ipdb")
    ):
        msg = f"Debug leftover '{func.value.id}.set_trace()' added in diff."
        return Finding(file_path, node.lineno, node.col_offset + 1, "SLP003", "error", msg)
    if not allow_print and isinstance(func, ast.Name) and func.id == "print":
        msg = "Stray print/log 'print(' added outside CLI/tests."
        return Finding(file_path, node.lineno, node.col_offset + 1, "SLP003", "error", msg)
    return None


def _check_slp003_fallback(
    file_path: str, source: str, target_lines: set[int] | None, *, allow_print: bool
) -> list[Finding]:
    findings: list[Finding] = []
    for idx, line in enumerate(source.splitlines(), start=1):
        if target_lines is None or idx in target_lines:
            f3 = check_slp003_line(file_path, idx, line, allow_print=allow_print)
            if f3 is not None:
                findings.append(f3)
    return findings


def check_python_slp003(
    file_path: str,
    source: str,
    target_lines: set[int] | None,
    *,
    allow_print: bool,
) -> list[Finding]:
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return _check_slp003_fallback(file_path, source, target_lines, allow_print=allow_print)

    findings: list[Finding] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and (target_lines is None or node.lineno in target_lines):
            f3 = _check_call_slp003(file_path, node, allow_print=allow_print)
            if f3 is not None:
                findings.append(f3)
    return findings


def is_print_allowed_for_file(root: Path, fp: str) -> bool:
    if is_print_allowed(fp):
        return True
    if Path(fp).suffix != ".py":
        return False
    full_p = root / fp
    if not full_p.is_file():
        return False
    return is_python_cli_entrypoint(full_p.read_text(encoding="utf-8", errors="replace"))
