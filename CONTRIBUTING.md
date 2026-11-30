# Contributing to cordage

This document describes how to set up a development environment, what
contributions should look like, and how the process works.

Cordage is in early development (pre-0.1). Expect occasional breaking changes.

## Ways to contribute

- **Bug reports** — welcome; a minimal reproduction helps.
- **Feature requests** — open an issue first to discuss scope and
  approach before writing code. Unsolicited large PRs are likely to be
  redirected to an issue.
- **Documentation fixes, small bug fixes** — go straight to a pull request.
- **Larger changes** (refactoring, new subsystems) — issue first, agree on
  scope and approach, then PR.

## Before you start

1. Check the [issues](https://github.com/plonerma/cordage/issues) — your bug or
   idea may already be tracked.
2. For anything beyond a small fix, open an issue describing the problem and
   your proposed approach. Wait for a maintainer to acknowledge the scope
   before investing significant work.

## Setting up a development environment

Requirements: Python 3.10–3.15 and [Hatch](https://hatch.pypa.io/)
(`pip install hatch`, or `pipx install hatch`). Hatch manages the virtual
environment and dependencies; you do not need to create a venv yourself.

```bash
git clone https://github.com/plonerma/cordage.git
cd cordage
hatch run test
```

The `hatch run test` command runs the full test suite. CI runs the same suite
across Python 3.10–3.15 (`.github/workflows/tests.yml`). The default
environment installs the dev dependencies (`pytest`, `coverage`,
`pytest-timeout`, `mkdocs`, …) automatically.

> If you prefer `uv`: `uv run pytest` also works and resolves the same
> dependency set from `pyproject.toml`. Hatch remains the reference setup
> used by CI.

Useful commands:

| Command                    | Purpose                                  |
| -------------------------- | ---------------------------------------- |
| `hatch run test`           | Run the test suite                       |
| `hatch run cov`            | Tests + coverage report                  |
| `hatch run lint:all`       | `ruff format --check`, `ruff check`, `ty check` |
| `hatch run lint:fmt`       | Auto-format and auto-fix with ruff       |
| `hatch run lint:typing`    | Type-check with `ty`                     |
| `hatch run serve-docs`     | Serve the docs locally                   |

## What CI checks

Every push and PR runs, on Python 3.10–3.15 (`.github/workflows/tests.yml`):

- `ruff format --check .` — formatting
- `ruff check .` — lint
- `ty check src/cordage tests` — type checking
- `pytest` — the test suite

Your PR must pass all of these. Run `hatch run lint:all` before pushing.

## Code style

- Line length 99; docstring lines ≤ 72 characters (enforced by ruff).
- Type annotations on new public functions. The codebase is type-checked with
  `ty`; keep it green.
- Lint rules are in `pyproject.toml` (`[tool.ruff]`); read them before
  suppressing anything, and prefer fixing over `# noqa`.
- Tests live in `tests/`; fixtures and shared config classes in
  `tests/conftest.py` / `tests/config_classes.py`; file-based fixtures in
  `tests/resources/`.

Rules specific to this codebase (see `docs/implementation.md` for the
underlying architecture invariants):

- Public API lives in `cordage/__init__.py`; keep it minimal and deliberate.
- New or changed behavior needs tests. Bug fixes need a regression test that
  fails without the fix.
- Don't use bare `assert` for input validation that users can trigger —
  raise a `cordage.exceptions.CordageError` subclass instead. `assert` is for
  internal invariants only.
- Log through `logging.getLogger("cordage")`; never touch the root logger.
- The `cordage.json` manifest is the run's record; `annotations.json` is a
  separate, user-editable file. Keep that separation.
- Avoid new third-party dependencies; if one is unavoidable, open an issue
  first.

## Commits and pull requests

- Keep commits focused; a PR should do one thing, and contain no unrelated
  reformatting or drive-by "improvements".
- PR description: what changed and why; link the issue (`Closes #123`).
- CI must be green before merge; maintainers squash-merge.
- No generated files or lock files in PRs (`uv.lock` is git-ignored on purpose).
- Run the full suite (`hatch run test`) and `hatch run lint:all` before pushing.

## Project context

Known issues and in-flight work are tracked in the [issues](https://github.com/plonerma/cordage/issues). Architectural
direction is agreed in issues and PRs.

## Reporting bugs

Include:

- what you did (minimal reproducer: the config dataclass, the config file, the
  exact command),
- what you expected and what happened,
- Python version, OS, cordage version (`python -c "import importlib.metadata as m; print(m.version('cordage'))"`),
- the relevant part of `cordage.json` / `annotations.json` / `cordage.log` if present.

## License

By contributing, you agree that your contributions are licensed under the
MIT license, same as the project.
