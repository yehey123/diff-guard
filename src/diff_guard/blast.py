"""Deterministic factual impact map (blast-radius manifest)."""

from __future__ import annotations

import ast
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from diff_guard.diff import git_show_file
from diff_guard.models import BlastManifest, SymbolChange
from diff_guard.rules import is_test_file

_EXCLUDE_DIRS = frozenset({".git", "node_modules", ".venv", "__pycache__"})
_SOURCE_EXTS = frozenset({".py", ".ts", ".tsx", ".js", ".jsx", ".go"})

_TS_JS_FN_RE = re.compile(
    r"^\s*(?:export\s+)?(?:async\s+)?function\s+([A-Za-z_]\w*)\s*(\([^)]*\)(?:\s*:\s*[^\{]+)?)"
)
_GO_FN_RE = re.compile(r"^\s*func\s+(?:\([^)]+\)\s+)?([A-Za-z_]\w*)\s*(\([^)]*\)(?:\s*[^{]+)?)")

_CONFIG_NAMES = frozenset({"pyproject.toml", "package.json", "go.mod"})


@dataclass(frozen=True, slots=True)
class _SigInfo:
    signature: str
    body_hash: str
    is_schema: bool = False


def _is_schema_file(rel_path: str) -> bool:
    norm = rel_path.replace("\\", "/")
    return (
        norm.endswith(".sql")
        or "/migrations/" in norm
        or norm.startswith("migrations/")
        or "/alembic/" in norm
        or norm.startswith("alembic/")
    )


def _is_config_file(rel_path: str) -> bool:
    norm = rel_path.replace("\\", "/")
    name = Path(norm).name
    if (
        name in _CONFIG_NAMES
        or name.startswith("Dockerfile")
        or name.startswith("nginx")
        or name.startswith(".env")
    ):
        return True
    if "compose" in name and (name.endswith(".yml") or name.endswith(".yaml")):
        return True
    return norm.startswith(".github/workflows/")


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


def _extract_python_symbols(source: str) -> dict[str, _SigInfo]:
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return {}

    symbols: dict[str, _SigInfo] = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            ret = f"->{ast.unparse(node.returns)}" if node.returns else ""
            sig = f"{_py_format_args(node.args)}{ret}"
            body = ast.dump(ast.Module(body=node.body, type_ignores=[]))
            symbols[node.name] = _SigInfo(signature=sig, body_hash=body)
        elif isinstance(node, ast.ClassDef):
            if _is_pydantic_model(node):
                fields = [
                    f"{stmt.target.id}:{ast.unparse(stmt.annotation)}"
                    for stmt in node.body
                    if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name)
                ]
                sig = f"schema({', '.join(sorted(fields))})"
                symbols[node.name] = _SigInfo(signature=sig, body_hash=sig, is_schema=True)
            for stmt in node.body:
                if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    ret = f"->{ast.unparse(stmt.returns)}" if stmt.returns else ""
                    sig = f"{_py_format_args(stmt.args)}{ret}"
                    body = ast.dump(ast.Module(body=stmt.body, type_ignores=[]))
                    symbols[f"{node.name}.{stmt.name}"] = _SigInfo(signature=sig, body_hash=body)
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


def _extract_symbols(rel_path: str, source: str | None) -> dict[str, _SigInfo]:
    if source is None:
        return {}
    ext = Path(rel_path).suffix
    if ext == ".py":
        return _extract_python_symbols(source)
    if ext in _SOURCE_EXTS:
        return _extract_regex_symbols(source, ext)
    return {}


def _find_unedited_callers(
    root: Path,
    defining_rel: str,
    symbol: str,
    changed_set: set[str],
    repo_files: list[Path],
) -> list[str]:
    leaf = symbol.split(".")[-1]
    stem = Path(defining_rel).stem
    parent_dir = Path(defining_rel).parent.as_posix()
    is_go = defining_rel.endswith(".go")
    sym_re = re.compile(rf"\b{re.escape(leaf)}\b")

    callers: list[str] = []
    for fpath in repo_files:
        rel = fpath.relative_to(root).as_posix()
        if rel in changed_set or rel == defining_rel:
            continue
        text = fpath.read_text(encoding="utf-8", errors="replace")
        if not sym_re.search(text):
            continue
        if is_go and rel.endswith(".go"):
            if Path(rel).parent.as_posix() == parent_dir or stem in text:
                callers.append(rel)
        elif stem in text:
            callers.append(rel)
    return sorted(callers)


def _changed_files_from_git(root: Path, base_ref: str) -> list[str]:
    proc = subprocess.run(
        ["git", "diff", "--name-only", base_ref],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or f"git diff --name-only failed for {base_ref}")
    return [line.strip() for line in proc.stdout.splitlines() if line.strip()]


def analyze_blast(root: Path, base_ref: str = "HEAD") -> BlastManifest:
    """Build a deterministic BlastManifest comparing working tree against *base_ref*."""
    changed_files = _changed_files_from_git(root, base_ref)
    changed_set = set(changed_files)
    tests_touched = [f for f in changed_files if is_test_file(f)]

    repo_files: list[Path] = [
        p
        for p in root.rglob("*")
        if p.is_file() and not (set(p.parts) & _EXCLUDE_DIRS) and p.suffix in _SOURCE_EXTS
    ]

    symbols: list[SymbolChange] = []
    for rel in changed_files:
        if _is_schema_file(rel):
            symbols.append(
                SymbolChange(
                    file_path=rel, symbol=Path(rel).name, kind="SCHEMA_CHANGED", unedited_callers=[]
                )
            )
            continue
        if _is_config_file(rel):
            symbols.append(
                SymbolChange(
                    file_path=rel, symbol=Path(rel).name, kind="CONFIG_CHANGED", unedited_callers=[]
                )
            )
            continue

        before_src = git_show_file(root, base_ref, rel)
        after_path = root / rel
        after_src = (
            after_path.read_text(encoding="utf-8", errors="replace")
            if after_path.is_file()
            else None
        )

        before_syms = _extract_symbols(rel, before_src)
        after_syms = _extract_symbols(rel, after_src)

        for sym_name, b_info in before_syms.items():
            if sym_name not in after_syms:
                callers = _find_unedited_callers(root, rel, sym_name, changed_set, repo_files)
                symbols.append(
                    SymbolChange(
                        file_path=rel,
                        symbol=sym_name,
                        kind="DELETED",
                        unedited_callers=callers,
                    )
                )
            else:
                a_info = after_syms[sym_name]
                if b_info.is_schema and a_info.signature != b_info.signature:
                    callers = _find_unedited_callers(root, rel, sym_name, changed_set, repo_files)
                    symbols.append(
                        SymbolChange(
                            file_path=rel,
                            symbol=sym_name,
                            kind="SCHEMA_CHANGED",
                            unedited_callers=callers,
                        )
                    )
                elif a_info.signature != b_info.signature:
                    callers = _find_unedited_callers(root, rel, sym_name, changed_set, repo_files)
                    symbols.append(
                        SymbolChange(
                            file_path=rel,
                            symbol=sym_name,
                            kind="SIGNATURE_CHANGED",
                            unedited_callers=callers,
                        )
                    )
                elif a_info.body_hash != b_info.body_hash:
                    callers = _find_unedited_callers(root, rel, sym_name, changed_set, repo_files)
                    symbols.append(
                        SymbolChange(
                            file_path=rel,
                            symbol=sym_name,
                            kind="BODY_ONLY",
                            unedited_callers=callers,
                        )
                    )

    return BlastManifest(
        base_ref=base_ref,
        changed_files=changed_files,
        tests_touched=tests_touched,
        symbols=symbols,
    )
