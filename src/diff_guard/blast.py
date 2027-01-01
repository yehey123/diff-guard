"""Deterministic factual impact map (blast-radius manifest)."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Literal

from diff_guard.blast_symbols import SOURCE_EXTS, extract_symbols
from diff_guard.diff import git_show_file
from diff_guard.models import BlastManifest, SymbolChange
from diff_guard.rules import is_test_file

_EXCLUDE_DIRS = frozenset({".git", "node_modules", ".venv", "__pycache__"})
_CONFIG_NAMES = frozenset({"pyproject.toml", "package.json", "go.mod"})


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


def _diff_file_symbols(
    root: Path, base_ref: str, rel: str, changed_set: set[str], repo_files: list[Path]
) -> list[SymbolChange]:
    before_src = git_show_file(root, base_ref, rel)
    after_path = root / rel
    after_src = (
        after_path.read_text(encoding="utf-8", errors="replace") if after_path.is_file() else None
    )
    before_syms = extract_symbols(rel, before_src)
    after_syms = extract_symbols(rel, after_src)
    out: list[SymbolChange] = []
    for sym_name, b_info in before_syms.items():
        kind: Literal[
            "DELETED",
            "SIGNATURE_CHANGED",
            "SCHEMA_CHANGED",
            "CONFIG_CHANGED",
            "BODY_ONLY",
        ]
        if sym_name not in after_syms:
            kind = "DELETED"
        elif b_info.is_schema and after_syms[sym_name].signature != b_info.signature:
            kind = "SCHEMA_CHANGED"
        elif after_syms[sym_name].signature != b_info.signature:
            kind = "SIGNATURE_CHANGED"
        elif after_syms[sym_name].body_hash != b_info.body_hash:
            kind = "BODY_ONLY"
        else:
            continue
        callers = _find_unedited_callers(root, rel, sym_name, changed_set, repo_files)
        out.append(
            SymbolChange(file_path=rel, symbol=sym_name, kind=kind, unedited_callers=callers)
        )
    return out


def analyze_blast(root: Path, base_ref: str = "HEAD") -> BlastManifest:
    """Build a deterministic BlastManifest comparing working tree against *base_ref*."""
    changed_files = _changed_files_from_git(root, base_ref)
    changed_set = set(changed_files)
    tests_touched = [f for f in changed_files if is_test_file(f)]

    repo_files: list[Path] = [
        p
        for p in root.rglob("*")
        if p.is_file() and not (set(p.parts) & _EXCLUDE_DIRS) and p.suffix in SOURCE_EXTS
    ]

    symbols: list[SymbolChange] = []
    for rel in changed_files:
        if _is_schema_file(rel):
            symbols.append(
                SymbolChange(
                    file_path=rel, symbol=Path(rel).name, kind="SCHEMA_CHANGED", unedited_callers=[]
                )
            )
        elif _is_config_file(rel):
            symbols.append(
                SymbolChange(
                    file_path=rel, symbol=Path(rel).name, kind="CONFIG_CHANGED", unedited_callers=[]
                )
            )
        else:
            symbols.extend(_diff_file_symbols(root, base_ref, rel, changed_set, repo_files))

    return BlastManifest(
        base_ref=base_ref,
        changed_files=changed_files,
        tests_touched=tests_touched,
        symbols=symbols,
    )
