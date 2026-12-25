"""Data models for diff-guard."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True, slots=True)
class Hunk:
    """A single unified diff hunk with 1-indexed added and removed lines."""

    file_path: str
    old_start: int
    old_count: int
    new_start: int
    new_count: int
    added_lines: list[tuple[int, str]]
    removed_lines: list[tuple[int, str]]


@dataclass(frozen=True, slots=True)
class Finding:
    """A single lint finding."""

    file_path: str
    line: int
    col: int
    rule: str
    severity: Literal["error", "warning"]
    message: str


@dataclass(frozen=True, slots=True)
class SymbolChange:
    """A changed symbol and its unedited callers."""

    file_path: str
    symbol: str
    kind: Literal[
        "DELETED",
        "SIGNATURE_CHANGED",
        "SCHEMA_CHANGED",
        "CONFIG_CHANGED",
        "BODY_ONLY",
    ]
    unedited_callers: list[str]


@dataclass(frozen=True, slots=True)
class BlastManifest:
    """Factual impact map of a diff."""

    base_ref: str
    changed_files: list[str]
    tests_touched: list[str]
    symbols: list[SymbolChange]


@dataclass(frozen=True, slots=True)
class VerifyResult:
    """Result of running a verification command in an isolated worktree."""

    cmd: str
    exit_code: int
    reproduced: bool
    duration_ms: int
    stdout: str
    stderr: str
