# diff-guard

Zero-dependency Python >=3.11 diff linter, blast-radius manifest, and isolated worktree verifier.

## Rules

- `SLP003`: Debug leftovers (`breakpoint()`, `pdb.set_trace()`, `debugger`, `dbg!(`) and stray `print()` / `console.log()` / `fmt.Println()` outside CLI/scripts/tests.
- `SLP004`: Test weakening or skipping (`@pytest.mark.skip`, `pytest.skip(`, `.skip(`, `t.Skip(`, or removing assertions without replacement).
- `SLP005`: Silent error-swallowing (`except ...: pass / ... / return None` in Python, empty or literal-return `catch` in JS/TS/Go).

## Usage

```bash
diff-guard check --root . --format text
diff-guard blast --root . --format json --fail-on-deleted-caller
diff-guard verify --root . --cmd "pytest -q" --require-repro
```
