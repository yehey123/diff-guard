"""Isolated git worktree verification runner."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from diff_guard.models import VerifyResult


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
            duration_ms = int((time.monotonic() - start) * 1000)
            return VerifyResult(
                cmd=cmd,
                exit_code=add_proc.returncode,
                reproduced=False,
                duration_ms=duration_ms,
                stdout=add_proc.stdout,
                stderr=add_proc.stderr,
            )

        diff_proc = subprocess.run(
            ["git", "diff", "HEAD"],
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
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
                duration_ms = int((time.monotonic() - start) * 1000)
                return VerifyResult(
                    cmd=cmd,
                    exit_code=apply_proc.returncode,
                    reproduced=False,
                    duration_ms=duration_ms,
                    stdout=apply_proc.stdout,
                    stderr=apply_proc.stderr,
                )

        run_proc = subprocess.run(
            cmd,
            shell=True,
            cwd=wt_dir,
            timeout=timeout,
            capture_output=True,
            text=True,
            check=False,
        )
        duration_ms = int((time.monotonic() - start) * 1000)
        return VerifyResult(
            cmd=cmd,
            exit_code=run_proc.returncode,
            reproduced=run_proc.returncode == 0,
            duration_ms=duration_ms,
            stdout=run_proc.stdout,
            stderr=run_proc.stderr,
        )
    finally:
        subprocess.run(
            ["git", "worktree", "remove", "--force", str(wt_dir)],
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
        )
        shutil.rmtree(wt_dir, ignore_errors=True)
