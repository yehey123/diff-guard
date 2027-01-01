"""SLP005: silent exception handlers that swallow errors."""

from __future__ import annotations

import ast
import re

from diff_guard.models import Finding

JS_GO_SILENT_CATCH_RE = re.compile(
    r"\bcatch\s*\([^)]*\)\s*\{\s*(return\s+(null|undefined|\"\"|''|false|\[\]|\{\})\s*;?\s*)?\}"
)
JS_GO_EXTS = frozenset({".ts", ".tsx", ".js", ".jsx", ".go"})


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


def check_python_slp005(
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
