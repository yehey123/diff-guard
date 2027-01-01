"""Symbol signature extraction for the blast-radius manifest."""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass
from pathlib import Path

SOURCE_EXTS = frozenset({".py", ".ts", ".tsx", ".js", ".jsx", ".go"})
_TS_JS_FN_RE = re.compile(
    r"^\s*(?:export\s+)?(?:async\s+)?function\s+([A-Za-z_]\w*)\s*(\([^)]*\)(?:\s*:\s*[^\{]+)?)"
)
_GO_FN_RE = re.compile(r"^\s*func\s+(?:\([^)]+\)\s+)?([A-Za-z_]\w*)\s*(\([^)]*\)(?:\s*[^{]+)?)")


@dataclass(frozen=True, slots=True)
class _SigInfo:
    signature: str
    body_hash: str
    is_schema: bool = False


def _py_format_args(args: ast.arguments) -> str:
    parts: list[str] = []
    for a in args.posonlyargs:
        ann = f":{ast.unparse(a.annotation)}" if a.annotation else ""
        parts.append(f"{a.arg}{ann}")
    if args.posonlyargs:
        parts.append("/")
    for a in args.args:
        ann = f":{ast.unparse(a.annotation)}" if a.annotation else ""
        parts.append(f"{a.arg}{ann}")
    if args.vararg:
        parts.append(f"*{args.vararg.arg}")
    for a in args.kwonlyargs:
        ann = f":{ast.unparse(a.annotation)}" if a.annotation else ""
        parts.append(f"{a.arg}{ann}")
    if args.kwarg:
        parts.append(f"**{args.kwarg.arg}")
    return f"({', '.join(parts)})"


def _is_pydantic_model(cls: ast.ClassDef) -> bool:
    for base in cls.bases:
        if isinstance(base, ast.Name) and base.id == "BaseModel":
            return True
        if isinstance(base, ast.Attribute) and base.attr == "BaseModel":
            return True
    return False


def _py_fn_sig(node: ast.FunctionDef | ast.AsyncFunctionDef) -> _SigInfo:
    ret = f"->{ast.unparse(node.returns)}" if node.returns else ""
    sig = f"{_py_format_args(node.args)}{ret}"
    body = ast.dump(ast.Module(body=node.body, type_ignores=[]))
    return _SigInfo(signature=sig, body_hash=body)


def _pydantic_schema_sig(node: ast.ClassDef) -> _SigInfo:
    fields = [
        f"{stmt.target.id}:{ast.unparse(stmt.annotation)}"
        for stmt in node.body
        if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name)
    ]
    sig = f"schema({', '.join(sorted(fields))})"
    return _SigInfo(signature=sig, body_hash=sig, is_schema=True)


def _extract_python_symbols(source: str) -> dict[str, _SigInfo]:
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return {}

    symbols: dict[str, _SigInfo] = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            symbols[node.name] = _py_fn_sig(node)
        elif isinstance(node, ast.ClassDef):
            if _is_pydantic_model(node):
                symbols[node.name] = _pydantic_schema_sig(node)
            for stmt in node.body:
                if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    symbols[f"{node.name}.{stmt.name}"] = _py_fn_sig(stmt)
    return symbols


def _extract_regex_symbols(source: str, ext: str) -> dict[str, _SigInfo]:
    pattern = _GO_FN_RE if ext == ".go" else _TS_JS_FN_RE
    symbols: dict[str, _SigInfo] = {}
    lines = source.splitlines()
    for idx, line in enumerate(lines):
        m = pattern.match(line)
        if m:
            name = m.group(1)
            sig = re.sub(r"\s+", " ", m.group(2).strip())
            body_slice = "\n".join(lines[idx : min(idx + 20, len(lines))])
            symbols[name] = _SigInfo(signature=sig, body_hash=body_slice)
    return symbols


def extract_symbols(rel_path: str, source: str | None) -> dict[str, _SigInfo]:
    if source is None:
        return {}
    ext = Path(rel_path).suffix
    if ext == ".py":
        return _extract_python_symbols(source)
    if ext in SOURCE_EXTS:
        return _extract_regex_symbols(source, ext)
    return {}
