# Contributing to JailBee

Thanks for your interest in contributing to `jailbee`. This
document covers the dev setup, quality gates, and a few architecture rules
that keep the codebase consistent.

## Dev setup

`jailbee` is a Python 3.13 project (3.12+ supported), managed with
[`uv`](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/VRTFinland/jailbee.git
cd jailbee
uv sync --all-extras --dev
```

Run the CLI from source without installing:

```bash
uv run jailbee --help
```

You do **not** need a real Incus daemon, an Incus host, or network access to
develop or test `jailbee` — see "Test isolation" below.

## Quality gates

Before opening a PR, run `make check`. It covers the same Python checks as
[CI](.github/workflows/ci.yml): Ruff lint and format for `src/`, `tests/` and
`tests_e2e/`, strict mypy and the full ordinary pytest suite. CI checks Python
3.12 and 3.13. For changes to web build or test inputs, see the
[browser checks](CLAUDE.md#testing).

`make check` sizes the pytest worker pool for the machine. To inspect or
pin the run settings, use `python -m tests.load_env`,
`JAILBEE_TEST_TIME_SCALE`, and `JAILBEE_TEST_WORKERS`. Plain pytest stays
serial. See [browser test load controls](tests_e2e/README.md#load) for
reproducing CPU contention and running gallery comparisons.

> **Commit mechanical Ruff fixes separately.** If `ruff check --fix`
> or `ruff format` changes anything, commit that as its own `style:` (or
> `chore:`) commit, distinct from the behavioural change. This keeps diffs
> reviewable and bisect-friendly — a reviewer (or `git bisect`) shouldn't
> have to wade through mechanical reformatting to find the logic change.

### Optional Ruff pre-commit hook

After `uv sync`, the repo's [hook](.githooks/pre-commit) checks lint and format
of staged regular Python files (`.py`, `.pyi` and `.ipynb`) in `src/`, `tests/`
and `tests_e2e/`. It reads source from the index and uses the checkout's Ruff
configuration and local environment without syncing. It skips symlinks and
deletions and never rewrites files or stages fixes. It does not replace
`make check`.

To check once without installing anything, run `.githooks/pre-commit` from
the repo root before committing.

To enable it for ordinary commits, first run
`git config --show-origin --get-all core.hooksPath` and check for existing
hooks (other than Git's `.sample` files) in the directory reported by
`git rev-parse --git-path hooks`. If a path is configured or hooks are already
installed, keep that setup: use the one-off command or chain it from your
existing pre-commit hook. Only if no path is configured (exit status 1) and
there are no installed hooks, run:

```bash
git config --local core.hooksPath .githooks
```

This setting replaces the default hooks directory for the whole clone,
including linked worktrees. Git resolves `.githooks` from the root of the
worktree being committed, so removing one worktree does not break another.
On a branch without the hook Git silently skips it; use this setup only in
clones where you trust the checked-out branches to supply executable hooks.
To undo this setup, run `git config --local --unset core.hooksPath '^\.githooks$'`.
If a check fails, fix the indicated file and stage the intended changes again.

## Test isolation

Ordinary tests use no real Incus daemon, containers or network. Mock calls
that would reach external services and isolate filesystem operations with
`tmp_path`. Local process-boundary tests, such as the Git hook tests, run
real tools in temporary repositories.

Every module in `src/jailbee/` has a matching `tests/test_*.py`. If
you change behavior, update the corresponding test file in the same PR.

## Architecture rules

A few rules keep the codebase testable and easy to reason about — please
follow them in any change:

- **`src/jailbee/incus.py` is the only module that calls
  `subprocess` for `incus` CLI operations.** Every other module calls
  `Incus` wrapper methods instead, so it can be unit-tested with a mocked
  wrapper rather than a mocked subprocess call. (`gui.py` is the deliberate
  exception: it spawns a *detached* `incus exec` via `subprocess.Popen` so a
  GUI app outlives the CLI process.) Shelling out to *other* host binaries
  is fine and stays in one module per concern: `git.py` (`git`), `pr.py`
  (`git`, `gh`), `doctor.py` (`docker`, `systemctl`),
  `init_command.py` (`systemctl`), `maintenance.py` (`du`),
  `chrome_pool.py` (`rsync`), `macos.py` (`sh`), `cswap.py` (`cswap`).
- **`config.py` is read-only after load.** No module mutates the loaded
  `Config` object once `load_config()` has returned it.
- **`cli.py` stays thin.** It only parses arguments and delegates; business
  logic lives in plain functions that accept `Config` and `Incus` as
  explicit inputs.
- **No global state.** Command functions take their dependencies as
  parameters rather than reaching for module-level singletons.

The same rules as a picture — every arrow that reaches a real process goes
through exactly one module:

```mermaid
flowchart TB
    CLI["cli.py<br>parses arguments and delegates, no business logic"]
    MOD["command modules: lifecycle, sync, apply, ports, golden, ...<br>plain functions taking Config and Incus as arguments"]
    CFG["config.py<br>read-only once load_config has returned"]
    INC["incus.py<br>the only module that runs the incus CLI"]
    OTH["one module per other host binary<br>git.py, pr.py, doctor.py, init_command.py,<br>maintenance.py, chrome_pool.py, macos.py, cswap.py"]
    GUI["gui.py<br>detached incus exec via Popen"]
    SP["subprocess"]

    CLI --> MOD
    CFG -.->|"injected"| CLI
    CFG -.->|"injected"| MOD
    MOD --> INC
    MOD --> OTH
    MOD --> GUI
    INC --> SP
    OTH --> SP
    GUI --> SP
```

See [`CLAUDE.md`](CLAUDE.md) for the fuller set of conventions (import
style, config fixtures, manual smoke-test recipes, etc.) used when working
on this repo with an AI coding agent — most of it applies to human
contributors too.

## Commit conventions

Use [Conventional Commits](https://www.conventionalcommits.org/) prefixes:

- `feat:` — a new feature
- `fix:` — a bug fix
- `test:` — test-only changes
- `docs:` — documentation only
- `chore:` — tooling, CI, dependency bumps, and similar
- `refactor:` — code change that neither fixes a bug nor adds a feature
- `style:` — formatting-only changes (see the ruff note above)

Scope is optional but encouraged, e.g. `feat(lifecycle): add --background
flag to jailbee new`.

## Submitting a change

1. Fork the repo and create a branch for your change.
2. Make your change, keeping commits small and logically scoped.
3. Update or add tests under `tests/` alongside any behavioural change.
4. Run the quality gates above; fix everything they report.
5. Open a pull request describing the change and linking any relevant
   issue. The PR template will prompt you for the essentials.

## Releasing (maintainers)

Releases are cut locally from `main` with `make release VERSION=x.y.z`, which
builds, publishes to PyPI, and creates a GitHub Release in one interactive
step. See [`docs/releasing.md`](docs/releasing.md) for prerequisites (PyPI
token, `gh` auth), the TestPyPI dry run, and the full flow.

The CHANGELOG step of that flow (`docs/releasing.md`) is also where you check
`UPGRADE_NOTES` in `src/jailbee/upgrade.py` for a needed entry — see that
document for the procedure.

Contributors don't need to touch `CHANGELOG.md`: entries are drafted from the
commit log at release time. That draft describes the net difference from the
last release tag, so a good commit subject is what makes it into the changelog
— and a fix to something that has not shipped yet is folded into the entry for
the feature it belongs to rather than listed on its own. The rules are in
[What belongs in the Unreleased
section](docs/releasing.md#what-belongs-in-the-unreleased-section).

## Reporting bugs and proposing features

Please use the issue templates (`.github/ISSUE_TEMPLATE/`) — they ask for
the details (repro steps, `jailbee doctor` output, Incus version) that make
triage fast.

Security issues should **not** go through public issues — see
[`SECURITY.md`](SECURITY.md) for the private disclosure process.
