"""Isolated git worktree verification runner."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from diff_guard.models import VerifyResult


def _make_verify_result(
    cmd: str, proc: subprocess.CompletedProcess[str], start: float, *, reproduced: bool
) -> VerifyResult:
    return VerifyResult(
        cmd=cmd,
        exit_code=proc.returncode,
        reproduced=reproduced,
        duration_ms=int((time.monotonic() - start) * 1000),
        stdout=proc.stdout,
        stderr=proc.stderr,
    )


def verify_in_worktree(root: Path, cmd: str, timeout: int = 60) -> VerifyResult:
    """Apply current working-tree diff to a detached worktree and run *cmd*."""
    wt_dir = Path(tempfile.mkdtemp(prefix="diff-guard-wt-"))
    start = time.monotonic()
    try:
        add_proc = subprocess.run(
            ["git", "worktree", "add", "--detach", str(wt_dir), "HEAD"],
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
        )
        if add_proc.returncode != 0:
            return _make_verify_result(cmd, add_proc, start, reproduced=False)

        diff_proc = subprocess.run(
            ["git", "diff", "HEAD"], cwd=root, capture_output=True, text=True, check=False
        )
        if diff_proc.stdout:
            apply_proc = subprocess.run(
                ["git", "apply", "--allow-empty", "-"],
                cwd=wt_dir,
                input=diff_proc.stdout,
                capture_output=True,
                text=True,
                check=False,
            )
            if apply_proc.returncode != 0:
                return _make_verify_result(cmd, apply_proc, start, reproduced=False)

        run_proc = subprocess.run(
            cmd,
            shell=True,
            cwd=wt_dir,
            timeout=timeout,
            capture_output=True,
            text=True,
            check=False,
        )
        return _make_verify_result(cmd, run_proc, start, reproduced=run_proc.returncode == 0)
    finally:
        subprocess.run(
            ["git", "worktree", "remove", "--force", str(wt_dir)],
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
        )
        shutil.rmtree(wt_dir, ignore_errors=True)
