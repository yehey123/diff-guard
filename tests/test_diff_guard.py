"""Comprehensive pytest suite for diff-guard."""

from __future__ import annotations

import io
import json
import subprocess
import sys
from pathlib import Path

import pytest

from diff_guard.bash_rules import check_bash_command
from diff_guard.cli import main


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout


def _init_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test User")
    (repo / "app.py").write_text(
        "def greet(name: str) -> str:\n    return f'hi {name}'\n", encoding="utf-8"
    )
    (repo / "caller.py").write_text(
        "from app import greet\n\nprint(greet('world'))\n", encoding="utf-8"
    )
    (repo / "test_app.py").write_text(
        "from app import greet\n\ndef test_greet():\n    assert greet('a') == 'hi a'\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "-c", "core.hooksPath=/dev/null", "commit", "-m", "init")
    return repo


def test_slp003_debug_and_stray_print(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    (repo / "app.py").write_text(
        "def greet(name: str) -> str:\n"
        "    breakpoint()\n"
        "    print(name)\n"
        "    return f'hi {name}'\n",
        encoding="utf-8",
    )
    rc = main(["check", "--root", str(repo), "--format", "json"])
    assert rc == 1

    (repo / "app.py").write_text(
        "def greet(name: str) -> str:\n    return f'hi {name}'\n", encoding="utf-8"
    )
    (repo / "cli.py").write_text("print('ok')\n", encoding="utf-8")
    _git(repo, "add", "cli.py")
    assert main(["check", "--root", str(repo)]) == 0


def test_slp004_test_skip_and_removed_assertion(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    (repo / "test_app.py").write_text(
        "import pytest\nfrom app import greet\n\n@pytest.mark.skip\ndef test_greet():\n    pass\n",
        encoding="utf-8",
    )
    rc = main(["check", "--root", str(repo)])
    assert rc == 1


def test_slp005_silent_except_python_and_js(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    (repo / "app.py").write_text(
        "def greet(name: str) -> str:\n"
        "    try:\n"
        "        return name\n"
        "    except Exception:\n"
        "        pass\n",
        encoding="utf-8",
    )
    assert main(["check", "--root", str(repo)]) == 1

    (repo / "app.py").write_text(
        "def greet(name: str) -> str:\n    return f'hi {name}'\n", encoding="utf-8"
    )
    (repo / "web.ts").write_text("try { x(); } catch (e) {}\n", encoding="utf-8")
    _git(repo, "add", "web.ts")
    assert main(["check", "--root", str(repo)]) == 1


def test_blast_manifest_and_fail_on_deleted_caller(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _init_repo(tmp_path)
    (repo / "app.py").write_text("def other(x: int) -> int:\n    return x\n", encoding="utf-8")
    (repo / "pyproject.toml").write_text("[project]\nname='x'\n", encoding="utf-8")
    _git(repo, "add", "pyproject.toml")

    rc = main(["blast", "--root", str(repo), "--format", "json", "--fail-on-deleted-caller"])
    assert rc == 1
    out = json.loads(capsys.readouterr().out)
    kinds = {s["symbol"]: s["kind"] for s in out["symbols"]}
    assert kinds["greet"] == "DELETED"
    assert kinds["pyproject.toml"] == "CONFIG_CHANGED"
    deleted = next(s for s in out["symbols"] if s["symbol"] == "greet")
    assert "caller.py" in deleted["unedited_callers"]


def test_verify_worktree_repro_and_cleanup(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _init_repo(tmp_path)
    (repo / "app.py").write_text(
        "def greet(name: str) -> str:\n    return f'hello {name}'\n", encoding="utf-8"
    )
    rc = main(
        [
            "verify",
            "--root",
            str(repo),
            "--cmd",
            'python3 -c \'import app; assert app.greet("x") == "hello x"\'',
            "--require-repro",
            "--format",
            "json",
        ]
    )
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["reproduced"] is True
    wt_list = _git(repo, "worktree", "list")
    assert "diff-guard-wt-" not in wt_list


def test_hook_claude_and_agy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    bad_file = tmp_path / "mod.py"
    bad_file.write_text("def f():\n    breakpoint()\n", encoding="utf-8")

    agy_payload = json.dumps({"toolCall": {"args": {"Path": str(bad_file)}}})
    monkeypatch.setattr(sys, "stdin", io.StringIO(agy_payload))
    assert main(["hook", "--target", "agy"]) == 0
    agy_out = json.loads(capsys.readouterr().out)
    assert "overwriteResult" in agy_out
    assert "SLP003" in agy_out["overwriteResult"]

    claude_payload = json.dumps({"tool_input": {"file_path": str(bad_file)}})
    monkeypatch.setattr(sys, "stdin", io.StringIO(claude_payload))
    assert main(["hook", "--target", "claude"]) == 2
    assert "SLP003" in capsys.readouterr().err


def test_slp003_cli_entrypoint_allows_print_but_flags_breakpoint(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    (repo / "run_tool.py").write_text(
        'if __name__ == "__main__":\n    print("starting")\n',
        encoding="utf-8",
    )
    _git(repo, "add", "run_tool.py")
    assert main(["check", "--root", str(repo)]) == 0

    (repo / "run_tool.py").write_text(
        'if __name__ == "__main__":\n    print("starting")\n    breakpoint()\n',
        encoding="utf-8",
    )
    assert main(["check", "--root", str(repo)]) == 1


def test_slp004_skipif_allowed_but_unconditional_skip_flagged(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    (repo / "test_app.py").write_text(
        "import sys\nimport pytest\nfrom app import greet\n\n"
        "@pytest.mark.skipif(sys.platform == 'win32', reason='posix only')\n"
        "def test_greet():\n    assert greet('a') == 'hi a'\n",
        encoding="utf-8",
    )
    assert main(["check", "--root", str(repo)]) == 0

    (repo / "test_app.py").write_text(
        "import pytest\nfrom app import greet\n\n"
        "@pytest.mark.skip(reason='broken')\n"
        "def test_greet():\n    assert greet('a') == 'hi a'\n",
        encoding="utf-8",
    )
    assert main(["check", "--root", str(repo)]) == 1


def test_slp005_broad_vs_specific_typed_except(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    (repo / "app.py").write_text(
        "def parse(s: str) -> list[str]:\n"
        "    try:\n"
        "        return [s]\n"
        "    except SyntaxError:\n"
        "        return []\n",
        encoding="utf-8",
    )
    assert main(["check", "--root", str(repo)]) == 0

    (repo / "app.py").write_text(
        "def parse(s: str) -> list[str] | None:\n"
        "    try:\n"
        "        return [s]\n"
        "    except Exception:\n"
        "        return None\n",
        encoding="utf-8",
    )
    assert main(["check", "--root", str(repo)]) == 1


def test_shg001_brew_install(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("HOMEBREW_NO_INSTALL_CLEANUP", raising=False)
    monkeypatch.delenv("HOMEBREW_NO_AUTO_UPDATE", raising=False)
    assert [f.rule for f in check_bash_command("brew install jq")] == ["SHG001"]
    ok = "HOMEBREW_NO_INSTALL_CLEANUP=1 HOMEBREW_NO_AUTO_UPDATE=1 brew install jq"
    assert check_bash_command(ok) == []


def test_shg002_sed_darwin_vs_linux() -> None:
    assert [f.rule for f in check_bash_command("sed -i 's/a/b/' f.txt", platform="darwin")] == [
        "SHG002"
    ]
    assert check_bash_command("sed -i '' 's/a/b/' f.txt", platform="darwin") == []
    assert check_bash_command("sed -i 's/a/b/' f.txt", platform="linux") == []


def test_shg003_loop_redir_2_to_1() -> None:
    bad = "for f in *.log; do cmd > out.txt 2>&1; done"
    assert [f.rule for f in check_bash_command(bad)] == ["SHG003"]
    assert check_bash_command("for f in *.log; do cmd > out.txt 2> err.txt; done") == []


def test_shg004_git_commit_outside_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PYENV_VERSION", raising=False)
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    assert [f.rule for f in check_bash_command("git commit -m x", cwd=outside, home=fake_home)] == [
        "SHG004"
    ]
    assert check_bash_command("git commit -m x", cwd=fake_home, home=fake_home) == []
    assert (
        check_bash_command("PYENV_VERSION=3.11 git commit -m x", cwd=outside, home=fake_home) == []
    )


def test_shg006_python_script_importing_src(tmp_path: Path) -> None:
    sub = tmp_path / "scripts"
    sub.mkdir()
    (sub / "run.py").write_text("from src.app import run\nrun()\n", encoding="utf-8")
    (sub / "standalone.py").write_text("print('ok')\n", encoding="utf-8")
    assert [f.rule for f in check_bash_command("python3 scripts/run.py", cwd=tmp_path)] == [
        "SHG006"
    ]
    assert check_bash_command("python3 scripts/standalone.py", cwd=tmp_path) == []


def test_hook_bash_claude_and_agy(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("HOMEBREW_NO_INSTALL_CLEANUP", raising=False)
    monkeypatch.delenv("HOMEBREW_NO_AUTO_UPDATE", raising=False)

    agy_bad = json.dumps({"toolCall": {"args": {"CommandLine": "brew install jq"}}})
    monkeypatch.setattr(sys, "stdin", io.StringIO(agy_bad))
    assert main(["hook", "--target", "agy", "--event", "bash"]) == 0
    agy_out = json.loads(capsys.readouterr().out)
    assert "SHG001" in agy_out["overwriteResult"]

    claude_bad = json.dumps({"tool_input": {"command": "brew install jq"}})
    monkeypatch.setattr(sys, "stdin", io.StringIO(claude_bad))
    assert main(["hook", "--target", "claude", "--event", "bash"]) == 2
    assert "SHG001" in capsys.readouterr().err

    assert main(["bash-check", "--cmd", "sed -i 's/a/b/' f", "--platform", "darwin"]) == 1
    assert main(["bash-check", "--cmd", "echo ok"]) == 0


def test_check_staged_ignores_unstaged(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    (repo / "app.py").write_text(
        "def greet(name: str) -> str:\n    return f'hi {name}'\n",
        encoding="utf-8",
    )
    (repo / "caller.py").write_text(
        "from app import greet\n\nbreakpoint()\nprint(greet('world'))\n",
        encoding="utf-8",
    )
    _git(repo, "add", "app.py")
    assert main(["check", "--root", str(repo), "--staged"]) == 0

    (repo / "app.py").write_text(
        "def greet(name: str) -> str:\n    breakpoint()\n    return f'hi {name}'\n",
        encoding="utf-8",
    )
    _git(repo, "add", "app.py")
    assert main(["check", "--root", str(repo), "--staged"]) == 1


def test_shg007_no_verify_bypass(tmp_path: Path) -> None:
    assert [
        f.rule
        for f in check_bash_command('git commit --no-verify -m "x"', cwd=tmp_path, home=tmp_path)
    ] == ["SHG007"]
    assert [
        f.rule for f in check_bash_command('git commit -n -m "x"', cwd=tmp_path, home=tmp_path)
    ] == ["SHG007"]
    push = check_bash_command("git push --no-verify", cwd=tmp_path, home=tmp_path)
    assert [f.rule for f in push] == ["SHG007"]
    assert (
        check_bash_command('git commit -m "avoid --no-verify"', cwd=tmp_path, home=tmp_path) == []
    )
    assert check_bash_command('git commit -m "new feature"', cwd=tmp_path, home=tmp_path) == []


def test_slp003_ignores_string_literals_in_python(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    (repo / "app.py").write_text(
        'def msg() -> str:\n    return "do not leave breakpoint()"\n',
        encoding="utf-8",
    )
    assert main(["check", "--root", str(repo)]) == 0

    (repo / "app.py").write_text(
        "def msg() -> str:\n    breakpoint()\n    return 'x'\n",
        encoding="utf-8",
    )
    assert main(["check", "--root", str(repo)]) == 1


def _breakpoint_app(repo: Path) -> None:
    (repo / "app.py").write_text(
        "def greet(name: str) -> str:\n    breakpoint()\n    return f'hi {name}'\n",
        encoding="utf-8",
    )
    _git(repo, "add", "app.py")


def test_path_arg_absolute_inside_root_matches(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    _breakpoint_app(repo)
    assert main(["check", str(repo / "app.py"), "--root", str(repo)]) == 1


def test_path_arg_absolute_through_symlinked_folder_matches(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    _breakpoint_app(repo)
    link = tmp_path / "linked"
    link.symlink_to(repo, target_is_directory=True)
    assert main(["check", str(link / "app.py"), "--root", str(repo)]) == 1


def test_path_arg_relative_is_root_relative(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _init_repo(tmp_path)
    _breakpoint_app(repo)
    (repo / ".github").mkdir()
    (repo / ".github" / "x.py").write_text("def f() -> None:\n    breakpoint()\n", encoding="utf-8")
    _git(repo, "add", ".github/x.py")
    assert main(["check", "--root", str(repo), "app.py"]) == 1
    assert main(["check", "--root", str(repo), "./app.py"]) == 1
    assert main(["check", "--root", str(repo), ".github/x.py"]) == 1
    monkeypatch.chdir(repo / ".github")
    assert main(["check", "--root", str(repo), ".github/x.py"]) == 1


def test_path_arg_tracked_symlink_and_deleted_file_match_by_repo_path(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _init_repo(tmp_path)
    (repo / "gone.py").write_text("x = 1\n", encoding="utf-8")
    _git(repo, "add", "gone.py")
    _git(repo, "commit", "-m", "add gone")
    _git(repo, "rm", "-q", "gone.py")
    assert main(["check", "--root", str(repo), "gone.py"]) == 0
    assert capsys.readouterr().err == ""

    _breakpoint_app(repo)
    (repo / "alias.py").symlink_to("app.py")
    _git(repo, "add", "alias.py")
    assert main(["check", "--root", str(repo), "alias.py"]) == 0
    assert main(["check", "--root", str(repo), "app.py"]) == 1


def test_path_arg_outside_root_exits_2(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    repo = _init_repo(tmp_path)
    _breakpoint_app(repo)
    outside = tmp_path / "outside.py"
    outside.write_text("x = 1\n", encoding="utf-8")
    assert main(["check", str(outside), "--root", str(repo)]) == 2
    err_lines = capsys.readouterr().err.splitlines()
    assert len(err_lines) == 1
    assert str(outside) in err_lines[0]
    assert str(repo.resolve()) in err_lines[0]
    assert main(["check", "--root", str(repo), "../outside.py"]) == 2


def test_path_arg_clean_file_inside_root_is_silent_zero(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _init_repo(tmp_path)
    assert main(["check", "--root", str(repo), "app.py"]) == 0
    out = capsys.readouterr().out
    assert "diff-guard: 0 errors, 0 warnings" in out
    assert main(["check", str(repo / "app.py"), "--root", str(repo)]) == 0
