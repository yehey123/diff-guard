# diff-guard

Zero-dependency Python >=3.11 diff linter, blast-radius manifest, and isolated worktree verifier.

## Rules

- `SLP003`: Debug leftovers (`breakpoint()`, `pdb.set_trace()`, `debugger`, `dbg!(`) and stray `print()` / `console.log()` / `fmt.Println()` outside CLI/scripts/tests.
- `SLP004`: Test weakening or skipping (`@pytest.mark.skip`, `pytest.skip(`, `.skip(`, `t.Skip(`, or removing assertions without replacement).
- `SLP005`: Silent error-swallowing (`except ...: pass / ... / return None` in Python, empty or literal-return `catch` in JS/TS/Go).
- `SHG001`–`SHG004`, `SHG006`, `SHG007`: Shell command guards for `brew install` env vars, BSD `sed -i ''`, `2>&1` inside loops, `git commit` outside `$HOME` without `PYENV_VERSION`, direct `python3 path/to/script.py` importing `src.*`, and `--no-verify` / `-n` hook bypasses.

## Usage

```bash
diff-guard check --root . --format text
diff-guard blast --root . --format json --fail-on-deleted-caller
diff-guard verify --root . --cmd "pytest -q" --require-repro
diff-guard bash-check --cmd "brew install jq"
```
