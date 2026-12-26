"""Deterministic, zero-calibration lint rules (SLP003, SLP004, SLP005)."""

from __future__ import annotations

import ast
import re
from pathlib import Path

from diff_guard.models import Finding, Hunk

_ALWAYS_DEBUG_RE = re.compile(
    r"(breakpoint\s*\(|pdb\.set_trace\s*\(|ipdb\.set_trace\s*\(|\bdebugger\b|dbg!\s*\()"
)
_PRINT_RE = re.compile(r"(\bprint\s*\(|\bconsole\.log\s*\(|\bfmt\.Println\s*\()")
_QUOTED_RE = re.compile(r"'(?:\\.|[^'\\])*'|\"(?:\\.|[^\"\\])*\"")
_PRINT_ALLOWLIST = ("cli.py", "__main__.py", "cmd/", "scripts/", "tests/", "test_", "_test.")

_TEST_FILE_RE = re.compile(
    r"(^|/)(test_[^/]+\.py|[^/]+_test\.py|[^/]+\.(test|spec)\.(ts|tsx|js|jsx)|[^/]+_test\.go)$"
)
_SKIP_MARKER_RE = re.compile(
    r"(@pytest\.mark\.skip(?!if\b)|pytest\.skip\(|@unittest\.skip(?!If\b)"
    r"|\.skip\(|\bxit\(|\bxdescribe\(|t\.Skip\()"
)
_ASSERTION_RE = re.compile(r"(assert\s|self\.assert|expect\(|t\.Error|t\.Fatal|require\.|assert\.)")

_JS_GO_SILENT_CATCH_RE = re.compile(
    r"\bcatch\s*\([^)]*\)\s*\{\s*(return\s+(null|undefined|\"\"|''|false|\[\]|\{\})\s*;?\s*)?\}"
)

_JS_GO_EXTS = frozenset({".ts", ".tsx", ".js", ".jsx", ".go"})


def _is_comment_line(line: str) -> bool:
    stripped = line.lstrip()
    return stripped.startswith("#") or stripped.startswith("//") or stripped.startswith("/*")


def _is_print_allowed(file_path: str) -> bool:
    norm = file_path.replace("\\", "/")
    return any(tok in norm for tok in _PRINT_ALLOWLIST)


def is_test_file(file_path: str) -> bool:
    """Return True if *file_path* matches supported test file naming patterns."""
    return bool(_TEST_FILE_RE.search(file_path.replace("\\", "/")))


_CLI_IMPORT_RE = re.compile(
    r"\b(?:import\s+(?:argparse|click|typer)|from\s+(?:argparse|click|typer)\b)"
)


def _is_python_cli_entrypoint(source: str) -> bool:
    if 'if __name__ == "__main__"' in source or "if __name__ == '__main__'" in source:
        return True
    return bool(_CLI_IMPORT_RE.search(source))


def _check_slp003_line(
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
    print_allowed = allow_print if allow_print is not None else _is_print_allowed(file_path)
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


def _check_python_slp003(
    file_path: str,
    source: str,
    target_lines: set[int] | None,
    *,
    allow_print: bool,
) -> list[Finding]:
    try:
        tree = ast.parse(source)
    except SyntaxError:
        findings: list[Finding] = []
        for idx, line in enumerate(source.splitlines(), start=1):
            if target_lines is None or idx in target_lines:
                f3 = _check_slp003_line(file_path, idx, line, allow_print=allow_print)
                if f3 is not None:
                    findings.append(f3)
        return findings

    findings = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if target_lines is not None and node.lineno not in target_lines:
            continue
        func = node.func
        if isinstance(func, ast.Name) and func.id == "breakpoint":
            findings.append(
                Finding(
                    file_path=file_path,
                    line=node.lineno,
                    col=node.col_offset + 1,
                    rule="SLP003",
                    severity="error",
                    message="Debug leftover 'breakpoint()' added in diff.",
                )
            )
        elif (
            isinstance(func, ast.Attribute)
            and func.attr == "set_trace"
            and isinstance(func.value, ast.Name)
            and func.value.id in ("pdb", "ipdb")
        ):
            findings.append(
                Finding(
                    file_path=file_path,
                    line=node.lineno,
                    col=node.col_offset + 1,
                    rule="SLP003",
                    severity="error",
                    message=f"Debug leftover '{func.value.id}.set_trace()' added in diff.",
                )
            )
        elif not allow_print and isinstance(func, ast.Name) and func.id == "print":
            findings.append(
                Finding(
                    file_path=file_path,
                    line=node.lineno,
                    col=node.col_offset + 1,
                    rule="SLP003",
                    severity="error",
                    message="Stray print/log 'print(' added outside CLI/tests.",
                )
            )
    return findings


def _is_silent_return_value(node: ast.expr | None) -> bool:
    if node is None:
        return True
    if isinstance(node, ast.Constant) and node.value in (None, False, 0, ""):
        return True
    if (
        isinstance(node, (ast.List, ast.Dict)) and not node.elts
        if isinstance(node, ast.List)
        else False
    ):
        return True
    return isinstance(node, ast.Dict) and len(node.keys) == 0


def _is_broad_except_type(exc_type: ast.expr | None) -> bool:
    if exc_type is None:
        return True
    if isinstance(exc_type, ast.Name) and exc_type.id in ("Exception", "BaseException"):
        return True
    if isinstance(exc_type, ast.Tuple):
        return any(_is_broad_except_type(elt) for elt in exc_type.elts)
    return False


def _is_silent_except_handler(handler: ast.ExceptHandler) -> bool:
    if not _is_broad_except_type(handler.type):
        return False
    if len(handler.body) != 1:
        return False
    stmt = handler.body[0]
    if isinstance(stmt, ast.Pass):
        return True
    if (
        isinstance(stmt, ast.Expr)
        and isinstance(stmt.value, ast.Constant)
        and stmt.value.value is ...
    ):
        return True
    if isinstance(stmt, ast.Return):
        return _is_silent_return_value(stmt.value)
    return False


def _check_python_slp005(
    file_path: str, source: str, target_lines: set[int] | None
) -> list[Finding]:
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    findings: list[Finding] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ExceptHandler) and _is_silent_except_handler(node):
            start = node.lineno
            end = node.end_lineno or start
            if target_lines is None or any(ln in target_lines for ln in range(start, end + 1)):
                findings.append(
                    Finding(
                        file_path=file_path,
                        line=start,
                        col=node.col_offset + 1,
                        rule="SLP005",
                        severity="error",
                        message=(
                            "Silent except handler swallows error without logging or re-raising."
                        ),
                    )
                )
    return findings


def check_hunks(root: Path, hunks: list[Hunk]) -> list[Finding]:
    """Run SLP003, SLP004, and SLP005 over parsed diff hunks."""
    findings: list[Finding] = []
    added_lines_by_file: dict[str, set[int]] = {}
    py_cli_cache: dict[str, bool] = {}

    for hunk in hunks:
        fp = hunk.file_path
        if fp not in py_cli_cache:
            allow_print = _is_print_allowed(fp)
            if not allow_print and Path(fp).suffix == ".py":
                full_p = root / fp
                if full_p.is_file():
                    src = full_p.read_text(encoding="utf-8", errors="replace")
                    allow_print = _is_python_cli_entrypoint(src)
            py_cli_cache[fp] = allow_print

        added_set = added_lines_by_file.setdefault(fp, set())
        is_py = Path(fp).suffix == ".py"
        for line_no, text in hunk.added_lines:
            added_set.add(line_no)
            if not is_py:
                f3 = _check_slp003_line(fp, line_no, text, allow_print=py_cli_cache[fp])
                if f3 is not None:
                    findings.append(f3)

            if Path(fp).suffix in _JS_GO_EXTS and _JS_GO_SILENT_CATCH_RE.search(text):
                findings.append(
                    Finding(
                        file_path=fp,
                        line=line_no,
                        col=1,
                        rule="SLP005",
                        severity="error",
                        message="Silent catch block swallows error.",
                    )
                )

        if is_test_file(fp):
            added_assertions = 0
            for line_no, text in hunk.added_lines:
                if _SKIP_MARKER_RE.search(text):
                    findings.append(
                        Finding(
                            file_path=fp,
                            line=line_no,
                            col=1,
                            rule="SLP004",
                            severity="error",
                            message="Test skip marker added in diff.",
                        )
                    )
                if _ASSERTION_RE.search(text):
                    added_assertions += 1
            if added_assertions == 0:
                for line_no, text in hunk.removed_lines:
                    if _ASSERTION_RE.search(text):
                        findings.append(
                            Finding(
                                file_path=fp,
                                line=line_no,
                                col=1,
                                rule="SLP004",
                                severity="error",
                                message="Assertion removed without replacement in test hunk.",
                            )
                        )

    for fp, target_lines in added_lines_by_file.items():
        if Path(fp).suffix != ".py":
            continue
        full_path = root / fp
        if not full_path.is_file():
            continue
        source = full_path.read_text(encoding="utf-8", errors="replace")
        allow_print = py_cli_cache.get(fp, _is_print_allowed(fp))
        findings.extend(_check_python_slp003(fp, source, target_lines, allow_print=allow_print))
        findings.extend(_check_python_slp005(fp, source, target_lines))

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
    allow_print = _is_print_allowed(rel) or (ext == ".py" and _is_python_cli_entrypoint(source))
    if ext == ".py":
        findings.extend(_check_python_slp003(rel, source, None, allow_print=allow_print))
        findings.extend(_check_python_slp005(rel, source, None))
        return findings

    for idx, line in enumerate(source.splitlines(), start=1):
        f3 = _check_slp003_line(rel, idx, line, allow_print=allow_print)
        if f3 is not None:
            findings.append(f3)
        if ext in _JS_GO_EXTS and _JS_GO_SILENT_CATCH_RE.search(line):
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
