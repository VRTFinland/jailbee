# CLAUDE.md

Guidance for Claude Code when working in this repository.

## Project overview

`jailbee` (CLI: `jailbee`, short form `jb`) is a Python tool that manages
isolated per-branch development environments using Incus system containers. See
[`README.md`](README.md) for the user-facing overview and
[`docs/architecture.md`](docs/architecture.md) for the design rationale and architecture.

## Source of truth

- **Code is the source of truth** — read the code for current behavior;
  docs describe intent, not the guaranteed current state.
- **Tests document behavior** — every module in `src/jailbee/` has
  a matching `tests/test_*.py` with mocked subprocess. If you change behavior,
  update the tests.

## Stack

- Python 3.13 (>= 3.12 supported), managed with [`uv`](https://docs.astral.sh/uv/)
- Typer (CLI), Rich (TUI), Pydantic v2 (config validation), PyYAML
- pytest + pytest-mock for tests
- mypy `--strict` for type checking, ruff for lint
- Wraps the [`incus`](https://linuxcontainers.org/incus/) CLI via `subprocess`

## Architecture rules (from spec)

- **`incus.py` is the only module that calls `subprocess`** for `incus` CLI ops.
  All other modules use `Incus` wrapper methods so they're unit-testable.
- **`config.py` is read-only after load.** No module mutates the loaded
  `Config` object. Tests construct their own with `make_cfg(tmp_path)` from
  `tests/conftest.py`. Note: `Config` carries computed attributes
  (`repo_root`, `upstream_remote`, `default_branch`, `credential_group`) set
  during `load_config()` — these are intentionally not YAML keys.
  `credential_group` is the host-level, agent-agnostic group *name* from the
  `credentials` block; the one function that turns it into a per-adapter holder
  directory lives in `accounts/engine.py` (`engine.group_dir`), reached by
  `accounts/groups.py`, `ClaudeAdapter.holder_override` and the overview. The
  derivation is never defined in `Config`, the CLI or the overview.
- **Inbox behaviour modules are stdlib-only and run no subprocess.**
  `inbox/container_cmd.py` is the Typer adapter; command logic and manifest
  validation stay in `inbox/cli.py` and `inbox/send.py`.
- **The container command tree imports config lazily.** Keep `jailbee.config`,
  Pydantic and YAML imports inside command bodies so inbox and version stay fast.
- **Container CLI dispatch:** `entry.py` selects `container_cli` before importing
  the host CLI. Container-side modules use only the standard library or baked
  dependencies. `services/local_proc.py` is the container-only exception for
  subprocess calls to `tmux` and `bash`.
- **`cli.py` is thin** — argument parsing + delegation only. Business logic
  lives in module functions accepting `Config` + `Incus` as inputs.
- **No global state.** All command functions accept dependencies explicitly.
  The one named exception is `prompting._CHANNELS`: a process has exactly one
  prompt channel (adopted from `JAILBEE_PROMPT_FD`), reused by every question.
- **Shelling out to non-incus binaries is intentional** and stays one module
  per concern: `services/local_proc.py` (`tmux`, `bash`, inside a container only),
  `container_outbox/gh.py` (`gh`, read-only GitHub metadata inside a container),
  `issue_projects.py` (`gh`, GitHub Projects GraphQL on the host), `git.py` (`git`), `pr.py` (`git`, `gh`), `doctor.py` (`docker`,
  `systemctl`), `init_command.py` (`systemctl`), `maintenance.py`
  (`du`), `terminfo.py` (`infocmp`, on the host; the container side goes through
  `Incus`), `pool.py` (`rsync`), `macos.py` (`sh`), `mac_container.py`
  (Apple's `container`, for `jailbee mac setup`; the setup steps in
  `macsetup/` call no `container` of their own), `macsetup/steps_wiring.py`
  (`ssh-keygen`), `macsetup/steps_gui.py` (`brew`), `cswap.py` (`cswap`),
  `dashboard/notify_send.py` (`notify-send` for terminal dashboard desktop
  notifications; optional `gdbus` for capability/close calls and `wmctrl` for
  best-effort X11 terminal focus; bounded calls on its own worker),
  `remote_ssh/service.py` (`systemctl`, to install/enable/disable/restart/
  inspect the SSH user unit), `web/service.py` (`systemctl`, to
  install/enable/disable/inspect the web dashboard user unit), `orchestration/service.py` (`systemctl`, to
  install/enable/inspect the broker user unit; the broker itself starts
  creation workers through `create_flow.launch_background` and subscribes to
  the shared state service through `StateClient`; it calls no `subprocess`
  directly). `remote_ssh/console.py` and `remote_ssh/pty.py`
  are a second, narrower exception to "subprocess only in `incus.py`": they
  start Jailbee itself, not `incus` — `console.py` via `subprocess.run` on a
  re-exec (`python -m jailbee ...`), `pty.py` via `pty.fork()`/`os.execvpe`
  for the PTY case and `asyncio.create_subprocess_exec` for the non-PTY case.
  `state_service/client.py` is a third: `spawn_server` starts
  `python -m jailbee _state-service` detached (`subprocess.Popen`), the shared
  dashboard state service. The broker's active subscription keeps the dashboard
  gather running while children run, even with no dashboard connected.
  `create_flow.py` is a fourth: `launch_background`
  starts the detached `python -m jailbee _new-worker` (`subprocess.Popen`)
  for a background `jailbee new`.
  `claude_statusline.py` is a fifth (container-only, `jailbee hook statusline`): it replaces
  its own process with the user's statusline command via `os.execve` of
  `/bin/sh`, after recording Claude's context window; it starts no child.
  `dashboard/runner.py` is a sixth: `popen_spawn` starts JailBee's own CLI
  (`python -m jailbee`, `subprocess.Popen`) with a prompt-channel socket end
  passed via `pass_fds`, for the shared dashboard action runner.
  The terminal dashboard's open-in-browser calls Textual `App.open_url`
  (stdlib `webbrowser`, which may start `xdg-open`), only locally with a display.
  `web/open_link.py` (`jailbee remote web open`) likewise calls stdlib
  `webbrowser.open`, which may start `xdg-open`.
  `gui.py` is the one module that runs `incus` outside `incus.py`: a *detached*
  `subprocess.Popen` of `incus exec` (`launch_detached`), so a GUI app outlives
  the CLI, or — for a `waypipe ssh` session's own command — `launch_attached`,
  a foreground `subprocess.run` that waits for the app.
  `apps.py` / `browsers.py` / `ide.py` — the GUI application registry — call
  no `subprocess` of their own: they resolve an `AppSpec` and hand it to
  `gui.launch_detached` / `gui.launch_attached`, deliberately not adding a second exception to the
  "one module runs `incus` outside `incus.py`" rule above.
  `registry.py` runs the mirror through the `Incus` wrapper and calls no
  `subprocess` of its own. `litellm.py` likewise runs the proxy through the
  `Incus` wrapper and calls no `subprocess` of its own.
- **The dashboards gather nothing themselves.** `state_service/` holds the only
  gather loop (`gatherer.Gatherer`), run by one on-demand per-user server;
  `jailbee.dashboard.tui.app` (a `DashboardSession` in a Textual app) and the web
  server render what `StateClient` holds. The state service also hosts background
  dashboard actions through `dashboard.runner` (the existing subprocess boundary),
  publishes their notification entries/output, and persists entries in the state
  database. The service owns prompt-channel waits, first-answer arbitration,
  remote authorization and live-work lifetime; dashboard disconnection never
  cancels its questions. Frontends keep presentation state only; attach-style
  terminal hand-offs stay local. The interaction-based deferral rule stays in
  the frontend-agnostic dashboard core and is applied by the originating
  dashboard, not by observers. See `docs/architecture.md#dashboard-state-service`
  for persistence, retention and upgrade-drain semantics.
- **`jailbee.dashboard` is a package: shared core first, terminal frontend
  in `tui/`.** `model`, `columns`, `menus`, `dispatch` and the moved
  `accounts`/`egress`/`overlays`/… modules are frontend-agnostic; the state
  service and the web server import those and never `jailbee.dashboard.tui`.
  The package `__init__` stays import-free.
- **`accounts/` is the agent account pool: the engine knows no agent, an
  adapter knows one.** `accounts/engine.py` is the generic store —
  park/switch/remove, slot naming, member resolution — driven only through
  the `AccountAdapter` protocol in `accounts/adapters/base.py` (also home to
  `Wiring` and the `ADAPTERS` registry); `accounts/models.py` carries the
  agent-agnostic types (`Identity`, `Slot`, `Member`, `LiveAccount`);
  `accounts/groups.py` resolves a container's credential group;
  `accounts/overview.py` renders every login on the host, across holders;
  `accounts/selection.py` decides *which* login, and whose, a command acts
  on when several agents are pooled — the TTY test and the picker are
  injected, so it never imports the terminal and `cli.py` stays thin.
  `accounts/adapters/claude.py` is the only adapter so far, holding
  everything Claude-specific. A second agent's pool is a new adapter module,
  not a change to `engine.py`. Not to be confused with the container pool,
  `pool.py`, above — same word, unrelated concern.

## Essential commands

All commands run from the repo root.

### Testing
On a loaded host, suites self-scale (`python -m tests.load_env` shows the time scale and worker count); see [browser test load controls](tests_e2e/README.md#load).

```bash
uv run pytest                # run all tests (fast, all mocked)
uv run pytest -n auto        # same, across every core (~2x, messier output)
uv run pytest -xvs           # stop on first failure, verbose
uv run pytest tests/test_X.py # single file
make web-test                # browser app unit tests (Vitest; needs Node)
make web-e2e E2E_FILES="tests_e2e/test_x.py ..."  # only the named e2e files (needs Node)
make web-e2e                 # web dashboard e2e suite in Chrome, everyday tier
make web-e2e-full            # every e2e test, incl. the gallery pixel snapshots (CI runs this)
```

A change to the browser app (`frontend/`) or the web server package
(`src/jailbee/web/`) runs `make web-test` and `make web-e2e-related` (set
`BASE=` to your starting commit in a child); review its best-effort selection
and add tests as needed. The ordinary
pytest suite does not cover the browser. A visual change (styles, design
tokens, primitives, `GalleryView.vue`) or a change to the gallery capture or
comparison code also runs the snapshot cases for the touched area:
`make web-e2e-full E2E_FILES=tests_e2e/test_gallery_snapshots.py
E2E_ARGS='-k ...'` (the `snapshots` marker keeps that module out of
`make web-e2e`). The whole everyday tier (`make web-e2e`) runs once per batch
of merged work, at the orchestrator's gate, not per change. The full tier
(`make web-e2e-full`) runs in CI, and before a release only if
`git diff <last tag> -- frontend src/jailbee/web` is non-empty (see
[`docs/releasing.md`](docs/releasing.md#cutting-a-release)). Outside CI,
`make check` and `make web-e2e` size their worker pools automatically.
Override the pool with `JAILBEE_TEST_WORKERS` or, for e2e, `E2E_ARGS='-n N'`.

Browser app UI work follows [`frontend/DESIGN.md`](frontend/DESIGN.md). List its
headings first and read the sections for the components being changed.

### Lint and type-check
```bash
uv run ruff check src/ tests/        # lint
uv run ruff check --fix src/ tests/  # auto-fix
uv run ruff format src/ tests/       # format
uv run mypy src/                     # type check (strict)
```

> **Run ruff last, commit fixes separately.** Before wrapping up any
> change, run both `uv run ruff check src/ tests/` and
> `uv run ruff format --check src/ tests/`. If either reports issues,
> apply the fixes (`ruff check --fix`, `ruff format`) and commit them as
> a **separate** `style:` (or `chore:`) commit, distinct from the
> behavioural change — keeps diffs reviewable and bisect-friendly.

### Run the CLI in dev
```bash
uv run jailbee --help            # uses local source via uv
uv run jailbee config validate
uv run jailbee doctor
uv run jailbee init              # first-time setup only (errors if profiles exist)
uv run jailbee apply             # re-apply config after edits
```

### Install for daily use
```bash
uv tool install -e .         # editable install — `jailbee` works globally
uv tool uninstall jailbee
```

### The documentation site

`docs/*.md` is published twice: on github.com as Markdown, and at
`jailbee.gisgro.io/docs/` as HTML built by [Zensical](https://zensical.org).
Same files, no second copy.

```bash
make site          # assemble _site/ (docs + landing page)
make site-check    # enforce the no-CDN rule on the built docs
make docs-serve    # preview the docs alone
```

- **`nav` in `zensical.toml` is the publication whitelist.** Zensical cannot
  exclude a file, so `scripts/docs_site.py stage` copies exactly the pages
  `nav` names into `_build/docs/` and builds from there. A new page in `docs/`
  must be added to `nav`, or to `UNPUBLISHED` in `tests/docs_links.py` —
  the suite fails until it is in one of them.
- **Cross-page links stay relative** (`config.md#scratch`): they work on GitHub
  and the build rewrites them. Anchors follow GitHub's slug rule, which
  `toc.slugify` reproduces.
- Links *into* the docs from `README.md`, `website/` and `llms.txt` use
  `https://jailbee.gisgro.io/docs/<page>/`; `tests/docs_links.py` resolves each
  one against `docs/*.md` without running the generator.

### Making narrated videos

Before making or editing a YouTube video or Short, read
[`website/video/README.md`](website/video/README.md). It covers the render
pipeline, pinning scene beats to spoken words, the burned-in Short captions
and the layout band they need, and the new-episode checklist. For seeded web
clips, or a screenshot of the current web dashboard before mocking it up, read
[`website/webshots/README.md`](website/webshots/README.md).

### Writing news articles

Before drafting or editing a blog or news article, read
[`website/news/README.md`](website/news/README.md). It is the authoritative
guide to article metadata, images, links, previewing, and publishing.

## Coding patterns

### Always use `incus.list_containers()`, not `incus.list()`
The wrapper method is named `list_containers()` to avoid shadowing Python's
builtin `list` in type annotations (mypy strict catches this). The original
plan called it `list()`; we deviated.

### Missing required values are asked for, never usage errors
Every command runs with no arguments. A value the command needs but was not
given is resolved through `jailbee.prompting`: on an interactive terminal it
is picked from the candidates (`choose_one`) or typed (`ask_text`);
otherwise the command exits 2 naming the missing value and its candidates. A
single candidate is taken with an info line on stderr, except for destructive
actions (`destructive=True`; for a container, `_resolve_existing(...,
always_prompt=True)`), which always show the picker. Listing commands (`ls`,
`export`, …) treat an omitted value as "all" and never prompt. Positional
order is unchanged — only trailing omitted values are asked. Declare such a
positional `= None` and resolve it in the body, container first.
`prompting.is_interactive()` is the only TTY test for prompts (it honours
`JAILBEE_NONINTERACTIVE`, and is true under a prompt channel);
`tests/test_cli_prompt_policy.py` fails on any required positional, on any
direct prompt library (typer/click confirm, questionary, Rich prompt, `input()`)
outside `prompting.py`, on any `stdin.isatty` outside it (bar the few non-prompt uses
it names), and on a `tui` picker used anywhere but as a `picker=`.

Every question goes through one `prompting` function and one backend, chosen by
`prompting.select_backend()` (the only place): terminal, non-interactive, or the
**prompt channel**. A command run by a dashboard (`dashboard/runner.py`) inherits
one end of a socketpair named by `JAILBEE_PROMPT_FD`; the entry point adopts it
once (`prompting.adopt_channel`, then unsets the variable), and its questions
travel to the UI (`prompt_channel.py`, ADR 0003) instead of a terminal. A site
whose terminal picker draws its own header, rows or pre-ticked defaults passes
`question=`, the rows' titles and `default=` too, so the modal asks what the
terminal asks; `prompting.displayed_question` is the one builder of that text.
A yes/no is `typer.confirm` at the terminal (Ctrl-C is typer's `Abort`, also for a
channel cancel); the other kinds raise `Cancelled`.
Tests patch `jailbee.prompting.is_interactive` and the terminal seams
(`prompting._confirm`, `_select`, `_select_many`, `_ask`, `_ask_secret`), or
monkeypatch `prompting.select_backend` with a fake; a confirmation is answered by
`CliRunner(input="y\n")`. A channel is tested with a socketpair, `JAILBEE_PROMPT_FD`
set to the command end and a `prompt_channel.UiEnd(...).serve(handler)` thread
(`tests/test_prompt_channel.py`); `prompting.drop_channel()` ends it.
`tests/test_prompt_channel_commands.py` runs a command at the terminal and at a
dashboard and compares what each actually renders.

### Follow the existing import style
- Lazy imports inside command functions in `cli.py` keep `jailbee --help` fast.
- Type-only imports go under `if TYPE_CHECKING:` at module top.
- Module-level imports use absolute paths (`from jailbee.x import ...`).

### Config tests use the fixtures
`tests/fixtures/full_config.yaml` and `minimal_config.yaml` are the canonical
test configs. To test custom variations, use `cfg.model_copy(update={...})`
rather than constructing dicts from scratch.

### No `# type: ignore` without comment
mypy strict is on. If you must suppress, add a comment explaining why.

### Changing the golden image or profiles requires an `UPGRADE_NOTES` entry

`src/jailbee/upgrade.py` holds `UPGRADE_NOTES` — the hand-maintained list of
which releases need `jb base build` or `jb apply` re-run. Users who upgrade
between released versions are advised from it on `jb ls` / `jb new` /
`jb shell` (a non-blocking hint on stderr) and in `jb doctor`.

Add an entry whenever a change alters:

- what `jb base build` produces — `provision/install.sh`,
  `provision/install.d.available/`, the provisioning env assembled in
  `golden.build_golden_image`, or the default stacks (`Stacks` in `config.py`)
- what `jb apply` writes — profile rendering in `profiles.py`, the ACL in
  `egress.py`, `/etc/hosts` pinning, the dockerd proxy config

Use the **upcoming** release's version number. An entry above the running
version is invisible until that version ships, so adding it early is safe —
but if the release number changes before publication, the entry is wrong and
must be corrected. A forgotten entry is silent: nothing fails, the advice
simply never arrives.

## Test isolation

- All tests are **fully mocked** — none spin up a real Incus daemon, real
  container, or hit the network.
- `subprocess.run` is mocked via `pytest-mock`.
- Filesystem operations use `tmp_path`.
- If you find yourself wanting to run a real `incus` command in a test, that
  test belongs in a future integration test suite, not the unit suite.

## Test strength

- **Every new test must fail when the behaviour it covers is broken.** A test
  that still passes with its implementation removed or inverted is not done.
  For guards, authorization, scope and other safety checks, demonstrate this
  by mutation (break the check, see the test fail, restore from a backup copy;
  never use `git checkout` to restore uncommitted edits).
- **A test must fail by assertion, not by hanging.** A mutant caught only
  through a timeout needs an explicit assertion on the refusal or error.
- **Fixtures reflect real formats.** Parsers of agent transcripts, tool output
  or protocol messages are tested with realistic records, including trailing,
  interleaved and unknown ones, not only the minimal happy shape.
- **Code that runs elsewhere is executed in tests.** Scripts sent into a
  container are run against `tmp_path` (with `sys.executable` or `bash`), not
  only replaced by canned output.

## Manual testing

End-to-end smoke-test recipes (require a real Incus daemon) live in
[`docs/manual-testing.md`](docs/manual-testing.md).

## Repo conventions

- Branch model: work on `main`, one commit per logical step. Bisect-friendly.
- Conventional commit prefixes: `feat:`, `fix:`, `test:`, `docs:`, `chore:`,
  `refactor:`. Scope optional but encouraged: `feat(lifecycle): ...`.
- **Commits are free; pushes are not.** Make local commits as soon as
  a logical step is done — no need to ask. `git push` (and anything
  that mutates upstream: force-push, branch delete on the remote, PR
  creation, etc.) requires explicit user approval each time.
- **The CHANGELOG records released-to-released differences, not work
  done.** Entries are drafted from the commit log at release time
  (`scripts/changelog.py draft`), and the range starts at the last `v*`
  tag — so everything in `## Unreleased` is work no user has ever run. A
  commit that fixes something introduced *after* that tag therefore gets
  no entry of its own: its outcome is folded into the entry for the
  feature it belongs to, and `### Fixed` stays reserved for regressions
  against a released version. Same for reverted work (omitted) and
  internal churn (omitted). Full rules in
  [`docs/releasing.md`](docs/releasing.md#what-belongs-in-the-unreleased-section);
  already-released sections are historical records and are never edited
  to match.
- Don't run `git commit` with `-c user.name=...` — repo-local config is set.
- Run git commands one at a time (not chained with `&&`) for cleaner
  permission prompts.
- **Don't use `git -C <path>` when the cwd is already the repo root.**
  Bash tool keeps cwd persistent and starts at the repo root — `git`
  alone already operates on the right tree. User flagged this after a
  `git -C <repo-root> diff` invocation.
- **Read files with the `Read` tool, not `sed`/`cat`/`head`/`tail`/`awk`.**
  `grep` via Bash is fine for pattern searches, but read actual content
  through `Read` (with `offset`/`limit` for large files). Bound searches by
  path and output, read only needed ranges, and reuse them until changed.
- **Use `Edit` for targeted file changes** with the smallest unique match;
  avoid heredoc patch scripts that repeat large blocks in the transcript.
- **Prose artifacts (GitHub issues, PR descriptions, longer comments)
  are written in concise technical English in Claude's own voice, not
  by mimicking the user's casual Finnish issue titles.** Lead with the
  background, then the proposed fix with concrete file/symbol
  references, then tests and dependencies. Short titles, descriptive
  bodies. The user noted this explicitly after a first attempt copied
  their terse Finnish style.
- **Planning artifacts stay out of the tree.** Design specs go in
  `.local/superpowers/specs/`, implementation plans in
  `.local/superpowers/plans/`, named `YYYY-MM-DD-<topic>-design.md` /
  `-plan.md`. `.local/` is gitignored (it also holds scratch scripts,
  probe output and working notes), so the artifacts never reach *this*
  repo — they are working notes for one change, not project
  documentation, so never `git add -f` them. This overrides the planning
  skills' own default of `docs/superpowers/` (that path is gitignored
  too, but `.local/` is where this repo keeps such notes). Anything worth
  keeping goes into `docs/` proper, the CHANGELOG, or a GitHub issue.
- **`.local/superpowers/` is its own git repository**, local-only and
  with no remote — nested inside the ignored `.local/`, so it is
  invisible here. **Commit there after each meaningful edit to a spec or
  plan.** These documents are amended in place over long sessions (a
  merged commit invalidates a section, a self-review finds a
  contradiction), and without history a scripted edit that truncates one
  is unrecoverable — which has happened. Commit from inside the
  directory, and never add a remote or push it.
- **Conversation language is Finnish; code and written artifacts are
  English.** The user prefers chatting in Finnish (explanations,
  questions, brainstorming dialogue), while all code, comments, commit
  messages, specs, and other committed prose stay in concise technical
  English. Respond in Finnish in the chat even though the deliverables
  are English.

## Gotchas

- **Typer vendors Click** (`typer._click`). A top-level `click.ClickException`
  subclass is not handled (exit 1, traceback), and `isinstance(cmd, click.Group)`
  is always False. Import `ClickException`/`Group`/`Context` from `typer._click`
  and duck-type groups (`hasattr(cmd, "list_commands")`). Typer's `Error` panel
  wraps lines and draws `│` borders, so strip them before substring asserts.
- **Typer command names:** `app.registered_commands[].name` is `None` and
  `registered_groups[].name` a `DefaultPlaceholder`; only
  `typer.main.get_command(app).commands` lists real names (import it lazily).
- **`questionary.Choice(value=None)` answers its title**, so a "cancel" row
  returns the string `"cancel"`. Use an explicit sentinel and test with a real
  `Choice`, not a mocked picker.
- **Never `mocker.patch("...subprocess.Popen")` in CLI tests.** `cli.subprocess`
  is the shared module, so the patch is process-wide and `subprocess.run`
  (including real host-git calls in `load_config`) breaks with a confusing
  `ValueError`. Assert on an already-mocked function that marks the path taken.
- **`docs/skills/` is the only jailbee knowledge inside a container.** When a
  command, flag or config field changes, update `docs/skills/jailbee-usage/`
  and `docs/skills/jailbee-repo-setup/references/config-schema.md` in the same
  change, then `make install-skill` for the host copy.
  Keep shipped skills and the child preamble workflow-neutral: describe JailBee mechanisms there and put workflow-specific guidance in repo-local `.claude/skills/`.
- **Sandbox writes:** Claude Code's sandbox blocks writes outside the current
  working directory. Most Bash commands here need `dangerouslyDisableSandbox: true`.
- **`uv run` vs installed `jailbee`:** Tests and dev work use `uv run jailbee`.
  Installed `jailbee` (via `uv tool install -e .`) uses the same source via
  editable install.
- **Pyright LSP false positives:** Pyright in the IDE often shows
  `jailbee.* could not be resolved` because it doesn't auto-find
  the `.venv`. mypy and pytest are the source of truth — both pass cleanly.
- **`incus list` JSON format:** the wrapper expects Incus 1.x JSON. If a
  future Incus version changes the schema, `lifecycle.list_containers` will
  need adjusting (unit tests use synthetic payloads).

## Related context

- `jailbee` is project-agnostic, but was built to wrap a private application
  codebase into containers; `cfg.repo_root` points at whichever repo it's
  run against.
- The project was built spec-first with the `superpowers:writing-plans` /
  `superpowers:executing-plans` skills. Those specs and plans are not in
  the tree (see Repo conventions) — `docs/` plus the code are the record.

## Agent skills

**Orchestration defaults for this repo:** In orchestration sessions, use independent PRs, stage PR manifests, or set `--on-done keep` only on explicit user request. Planning-only containers do not spawn children.

### Issue tracker

GitHub Issues on `VRTFinland/jailbee` for umbrella issues and specs; read with `gh`, write through the JailBee issue outbox (an orchestrator may self-publish within its grant). Tickets split from a spec live in the shared beads database at `.local/beads/` (`bd`; `.local/tickets/` is a read-only archive). See `docs/agents/issue-tracker.md`.

### Triage labels

Default vocabulary: `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: root `GLOSSARY.md` + `docs/adr/`. See `docs/agents/domain.md`.
