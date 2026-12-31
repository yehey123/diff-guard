"""Deterministic lesson-derived shell command guard rules (SHG001-SHG004, SHG006)."""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

from diff_guard.models import Finding

_BREW_INSTALL_RE = re.compile(r"\bbrew\s+install\b")
_SED_DARWIN_RE = re.compile(r"\bsed\b[^\n;|&]*\s-i(?:\s+(?!''|\"\")|$)")
_LOOP_RE = re.compile(r"\b(?:for|while)\b")
_REDIR_2_TO_1_RE = re.compile(r"(?:>>?\s*\S+[^\n]*2>&1|2>&1[^\n]*>>?\s*\S+)")
_GIT_COMMIT_RE = re.compile(r"\bgit\b[^\n;|&]*\bcommit\b")
_GIT_C_RE = re.compile(r"\bgit\b[^\n;|&]*?\s-C\s+([^\s;|&'\"]+)")
_PY_SCRIPT_RE = re.compile(r"\bpython3?\s+(?:-[a-zA-Z]+\s+)*([^\s;|&'\"]+/[^\s;|&'\"]+\.py)\b")
_QUOTED_RE = re.compile(r"'(?:\\.|[^'\\])*'|\"(?:\\.|[^\"\\])*\"")
_GIT_COMMIT_NO_VERIFY_RE = re.compile(
    r"\bgit\b[^\n;|&]*\bcommit\b[^\n;|&]*(?:\s--no-verify(?:\s|$)|\s-[a-zA-Z]*n[a-zA-Z]*(?:\s|$))"
)
_GIT_PUSH_NO_VERIFY_RE = re.compile(r"\bgit\b[^\n;|&]*\bpush\b[^\n;|&]*\s--no-verify(?:\s|$)")


def _has_env_var(cmd: str, name: str, value: str | None = None) -> bool:
    if value is not None:
        if f"{name}={value}" in cmd:
            return True
        return os.environ.get(name) == value
    return f"{name}=" in cmd or name in os.environ


def _check_brew_and_sed(cmd: str, eff_platform: str) -> list[Finding]:
    findings: list[Finding] = []
    if _BREW_INSTALL_RE.search(cmd) and not (
        _has_env_var(cmd, "HOMEBREW_NO_INSTALL_CLEANUP", "1")
        and _has_env_var(cmd, "HOMEBREW_NO_AUTO_UPDATE", "1")
    ):
        findings.append(
            Finding(
                file_path="<bash>",
                line=1,
                col=1,
                rule="SHG001",
                severity="error",
                message=(
                    "Set HOMEBREW_NO_INSTALL_CLEANUP=1 and HOMEBREW_NO_AUTO_UPDATE=1 "
                    "before running brew install."
                ),
            )
        )
    if eff_platform == "darwin" and _SED_DARWIN_RE.search(cmd):
        findings.append(
            Finding(
                file_path="<bash>",
                line=1,
                col=1,
                rule="SHG002",
                severity="error",
                message="BSD sed on macOS requires -i '' (or use python/Edit tool instead).",
            )
        )
    return findings


def _check_git_and_scripts(cmd: str, eff_cwd: Path, eff_home: Path) -> list[Finding]:
    findings: list[Finding] = []
    if _GIT_COMMIT_RE.search(cmd):
        m_c = _GIT_C_RE.search(cmd)
        target = (eff_cwd / m_c.group(1)).resolve() if m_c else eff_cwd
        if not target.is_relative_to(eff_home) and not _has_env_var(cmd, "PYENV_VERSION"):
            findings.append(
                Finding(
                    file_path="<bash>",
                    line=1,
                    col=1,
                    rule="SHG004",
                    severity="error",
                    message=(
                        "Set PYENV_VERSION when running git commit in a worktree outside $HOME."
                    ),
                )
            )
    for m_py in _PY_SCRIPT_RE.finditer(cmd):
        script_path = (eff_cwd / m_py.group(1)).resolve()
        if script_path.is_file():
            content = script_path.read_text(encoding="utf-8", errors="replace")
            if "from src." in content or "import src." in content:
                findings.append(
                    Finding(
                        file_path="<bash>",
                        line=1,
                        col=1,
                        rule="SHG006",
                        severity="error",
                        message=(
                            "Run scripts importing src.* with python3 -m "
                            "from the repo root instead of by file path."
                        ),
                    )
                )
    return findings


def check_bash_command(
    cmd: str,
    cwd: Path | None = None,
    platform: str | None = None,
    home: Path | None = None,
) -> list[Finding]:
    """Check a shell command against SHG001-SHG004 and SHG006."""
    eff_cwd = (cwd if cwd is not None else Path.cwd()).resolve()
    eff_platform = platform if platform is not None else sys.platform
    eff_home = (home if home is not None else Path.home()).resolve()

    findings = _check_brew_and_sed(cmd, eff_platform)
    if _LOOP_RE.search(cmd) and _REDIR_2_TO_1_RE.search(cmd):
        findings.append(
            Finding(
                file_path="<bash>",
                line=1,
                col=1,
                rule="SHG003",
                severity="error",
                message=(
                    "Do not redirect 2>&1 into a data file inside a shell loop; "
                    "keep stderr separate and check exit codes."
                ),
            )
        )
    findings.extend(_check_git_and_scripts(cmd, eff_cwd, eff_home))
    unquoted = _QUOTED_RE.sub(" ", cmd)
    if _GIT_COMMIT_NO_VERIFY_RE.search(unquoted) or _GIT_PUSH_NO_VERIFY_RE.search(unquoted):
        findings.append(
            Finding(
                file_path="<bash>",
                line=1,
                col=1,
                rule="SHG007",
                severity="error",
                message="Do not bypass git hooks with --no-verify / -n.",
            )
        )
    return findings
