"""Shared pytest fixtures."""

from __future__ import annotations

import functools
import itertools
import os
import shlex
import shutil
import tempfile
import weakref
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.engine import Engine
from sqlmodel import Session, create_engine

from jailbee.config import Config, resolve_agents_raw
from jailbee.db import _ENGINE_LOCK, _ENGINES, _ensure_schema


def make_config(
    repo_root: Path,
    *,
    default_branch: str = "main",
    upstream_remote: str = "origin",
    shared_dir: Path | None = None,
    **overrides: Any,
) -> Config:
    """Build a fully-defaulted Config with computed fields wired up.

    Use in tests instead of constructing Config directly so that
    repo_root/default_branch/upstream_remote/container_prefix are always set.
    Extra keyword args are forwarded to ``Config.model_validate`` so callers
    can pass e.g. ``gpg={"enabled": False}`` or ``host_mounts=[...]``.

    Overrides are routed through ``resolve_agents_raw`` first — the same
    normalisation ``load_config`` applies to YAML — so a legacy ``claude={...}``
    override and a preset-backed ``agents={...}`` override resolve exactly as
    they would from a real config file.
    """
    cfg = Config.model_validate(resolve_agents_raw(overrides)) if overrides else Config()
    object.__setattr__(cfg, "repo_root", repo_root)
    object.__setattr__(cfg, "default_branch", default_branch)
    object.__setattr__(cfg, "upstream_remote", upstream_remote)
    if not cfg.container_prefix:
        object.__setattr__(cfg, "container_prefix", repo_root.name)
    if shared_dir is not None:
        object.__setattr__(cfg, "shared_dir", shared_dir)
    elif cfg.shared_dir is None:
        object.__setattr__(
            cfg,
            "shared_dir",
            Path.home() / ".local" / "share" / "jailbee" / "shared" / cfg.container_prefix,
        )
    return cfg


def flat_output(output: str) -> str:
    """`output` with every whitespace run collapsed to one space.

    Rich wraps a table's title to the *table's* width, not the terminal's, so
    pinning COLUMNS does not stop a title or a long info line from wrapping —
    and a wrapped line is still the right line. Assertions on such text go
    through this; assertions on cell content do not need it.
    """
    return " ".join(output.split())


_BOX = str.maketrans("", "", "│╭╮╰╯─")


def panel_text(output: str) -> str:
    """`output` with Rich panel borders removed and whitespace collapsed.

    A `prompting.MissingValue` / `Cancelled` is printed by Typer inside an
    `Error` panel that wraps long lines and draws a border at each line end;
    assertions on its message go through this.
    """
    return flat_output(output.translate(_BOX))


def claude_row(
    account: str | None,
    *,
    group: str | None = None,
    prefix: str | None = None,
    repos: tuple[str, ...] = (),
    containers: tuple[str, ...] = (),
    mine: bool = False,
    live: bool = True,
):
    """One `accounts.overview.Row`, built the way `build` builds them.

    Real `Row`s rather than mocks: the display properties (`state`, `account`,
    `org_hint`) are the module's own, and a stub of them would test nothing.
    Shared by the `account ls` and `account group ls` tests, which render the
    same rows through the same field specs and must not drift apart.
    """
    from jailbee.accounts import overview
    from jailbee.accounts.models import Slot

    slot = (
        None
        if account is None
        else Slot(
            account,
            Path("/h/.credentials.json") if live else Path(f"/s/{account}.json"),
            live=live,
        )
    )
    return overview.Row(
        agent="claude",
        slot=slot,
        group=group,
        prefix=prefix,
        holder=Path("/h"),
        repos=repos,
        containers=containers,
        mine=mine,
    )


def claude_overview_of(*rows, unreachable: tuple[str, ...] = (), containers_known: bool = True):
    """An `Overview` around `rows`, with nothing unreadable by default."""
    from jailbee.accounts import overview

    return overview.Overview(
        rows=tuple(rows), unreachable=unreachable, containers_known=containers_known
    )


def _cache_typer_command_tree() -> None:
    """Build each Typer app's Click command tree once per session.

    ``CliRunner.invoke(app, ...)`` calls ``typer.main.get_command(app)``,
    which walks every command and sub-app and reflects over each callback's
    signature — ``get_type_hints``, ``inspect.signature`` and a Click
    ``Parameter`` per argument, for the *whole* CLI, on every invocation. The
    suite invokes `jailbee.cli.app` ~1100 times, so it rebuilt ~100k commands
    and spent roughly two thirds of `tests/test_cli.py` doing it.

    The tree is a pure function of the app, and nothing here mutates an app
    after import: the only Typer instances in the suite are jailbee's own,
    registered at import time. Caching is therefore invisible to the tests —
    except in speed (full suite: 201s -> 150s).

    Patching ``typer.main.get_command`` covers the tests that call it directly
    (`test_cli_branch.py`, `test_completion_wiring.py`, ...) as well as
    ``Typer.__call__``; ``typer.testing`` needs its own assignment because it
    binds the function at import.

    Keyed weakly, so an app that goes away takes its entry with it and a
    later object cannot inherit a dead app's tree by reusing its ``id()``.
    """
    import typer.main
    import typer.testing

    real = typer.main.get_command
    cache: weakref.WeakKeyDictionary[Any, Any] = weakref.WeakKeyDictionary()

    @functools.wraps(real)
    def cached(typer_instance: Any) -> Any:
        try:
            tree = cache.get(typer_instance)
        except TypeError:  # unhashable / not weak-referenceable
            return real(typer_instance)
        if tree is None:
            tree = real(typer_instance)
            cache[typer_instance] = tree
        return tree

    typer.main.get_command = cached
    typer.testing._get_command = cached


_cache_typer_command_tree()


# Module-level alias for tests that prefer `from tests.conftest import make_cfg`
# over the pytest fixture form.
make_cfg = make_config


@pytest.fixture(name="make_cfg")
def make_cfg_fixture():
    """Pytest fixture wrapper for make_config."""
    return make_config


def with_agent(cfg: Config, name: str, **fields: Any) -> Config:
    """Return a copy of `cfg` with `agents[name]` updated by `fields`.

    Use instead of `cfg.model_copy(update={"claude": ...})`: `Config.claude` is
    a property, so that form is silently ignored rather than failing.

    Builds the model directly and does **not** run `resolve_agents_raw`, so
    presets are not applied here — pass `command=` explicitly when the agent
    is not already present in `cfg`. Presets resolve on the load path only.
    """
    from jailbee.config import AgentConfig, ClaudeAgentConfig

    model = ClaudeAgentConfig if name == "claude" else AgentConfig
    current = cfg.agents.get(name)
    base = current.model_dump() if current is not None else {}
    if name == "claude":
        base.setdefault("command", "claude")
    merged = model.model_validate({**base, **fields})
    return cfg.model_copy(update={"agents": {**cfg.agents, name: merged}})


def mock_pr_agent(cfg: Any, enabled: bool) -> None:
    """Make a MagicMock config resolve (or not resolve) a PR-writing agent.

    `pr_ai.resolve_pr_agent` reads `cfg.pr.agent`, `cfg.agents` and
    `cfg.litellm_view()`; on a bare MagicMock each of those is a truthy mock
    that would resolve to some agent by accident. This pins them: `enabled`
    gives an `auto`-resolved plain `claude`, otherwise there is no agent at all.
    Set `cfg.pr.ai_description` / `cfg.pr.ai_branch` separately.
    """
    from types import SimpleNamespace

    cfg.pr.agent = "auto"
    cfg.pr.ai_description = True
    cfg.pr.ai_branch = True
    cfg.litellm_view.return_value.config.enabled = False
    cfg.agents = (
        {
            "claude": SimpleNamespace(
                enabled=True, autostart=False, headless='claude -p "$JAILBEE_PR_PROMPT"'
            )
        }
        if enabled
        else {}
    )


def _raw_container(name: str, *profiles: str) -> dict[str, Any]:
    """One entry as `incus list --format json --fast` returns it (state: null).

    Shared between tests/test_completion.py (calls the completers directly)
    and tests/test_completion_e2e.py (drives them through the real Typer/Click
    command tree), so it lives here rather than in either test module.
    """
    return {
        "name": name,
        "status": "Running",
        "profiles": list(profiles),
        "config": {},
        "state": None,
    }


@pytest.fixture
def completion_repo(tmp_path, mocker):
    """Point `completion._load()` at a fabricated repo and a MagicMock Incus.

    `_load` imports load_repo_config/Incus lazily at call time, so patching
    them on their defining modules is enough. Shared by
    tests/test_completion.py and tests/test_completion_e2e.py.
    """
    repo_root = tmp_path / "myrepo"
    repo_root.mkdir()
    cfg = make_config(repo_root)
    assert cfg.container_prefix == "myrepo"

    mocker.patch("jailbee.config.load_repo_config", return_value=cfg)
    incus = mocker.MagicMock()
    incus.list_containers.return_value = [
        _raw_container("myrepo-feat-foo", "myrepo-base", "myrepo-net-strict"),
        _raw_container("myrepo-bugfix", "myrepo-base", "myrepo-net-strict"),
        _raw_container("other-thing", "other-base"),
        _raw_container("jailbee-registry-mirror", "jailbee-registry-mirror-profile"),
    ]
    mocker.patch("jailbee.incus.Incus", return_value=incus)
    return cfg, incus


@pytest.fixture(scope="session", autouse=True)
def _isolate_home(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    """Point ``HOME`` at a tmp dir for the whole test session.

    Sibling of ``_isolate_global_config`` / ``_isolate_state_dir``,
    covering what jailbee derives from ``Path.home()`` rather than from an
    XDG variable: the systemd units dir (``~/.config/systemd/user``), the
    default ``shared_dir`` under ``~/.local/share/jailbee/shared/``, and the
    gpg/ssh mount sources. Without it a plain ``uv run pytest`` litters
    the developer's real home with a ``shared/<pytest-tmp-name>/`` tree
    per test.

    Session-scoped, so residue still accumulates *within* one run the way
    it always has — only the escape into the real home is closed. A test
    that writes enough home-dir state to disturb others (or that wants to
    assert on an empty home) takes the function-scoped ``private_home``
    fixture instead.

    Note this does not isolate the host *session*: `systemctl --user` and
    `docker` calls that escape mocking still reach the real daemons. Those
    belong in the individual test's mocks. `incus` is the exception —
    ``_block_real_incus`` refuses to run it.
    """
    home = tmp_path_factory.mktemp("home", numbered=False)
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("HOME", str(home))
        yield home


@pytest.fixture(scope="session", autouse=True)
def isolated_xdg_data_home(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    """Point ``XDG_DATA_HOME`` at a tmp dir for the whole test session.

    Sibling of ``_isolate_home`` / ``_isolate_global_config`` /
    ``_isolate_state_dir``: without it, an account-store test on a developer
    machine that exports ``XDG_DATA_HOME`` can write into the real credential
    store (``engine.store_dir`` resolves under it). Session-scoped for the
    same reason as ``_isolate_home`` — a function-scoped fixture can leave
    module-import-time path caches pointing elsewhere.
    """
    data_home = tmp_path_factory.mktemp("xdg-data")
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("XDG_DATA_HOME", str(data_home))
        yield data_home


@pytest.fixture
def private_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Give this one test an empty ``HOME`` of its own.

    Overrides the session-wide ``_isolate_home`` for the duration of the
    test (``monkeypatch`` is function-scoped, so the session value comes
    back afterwards). Returns the directory, so tests can assert on the
    paths they expect to be created under it.
    """
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    return home


@pytest.fixture(autouse=True)
def _no_host_history_readings(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the host's real readings out of every state service in the suite."""
    monkeypatch.setattr("jailbee.state_service.host_history.read_load", lambda: None)
    monkeypatch.setattr("jailbee.state_service.host_history.read_memory", lambda: None)
    monkeypatch.setattr(
        "jailbee.dashboard.system.SystemReader.read_history_disks",
        lambda self, incus, names: ((), None),
    )


@pytest.fixture(autouse=True)
def _neutral_host_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    """Hide the developer's terminal from every test.

    Attaching to a container forwards `TERM` handling and the host's colour
    hints into `incus exec --env` (`jailbee.terminfo`). A test asserting on
    that env must not see whatever terminal ran the suite. Tests about the
    terminal set the variables themselves.
    """
    for key in ("TERM", "COLORTERM", "TERM_PROGRAM", "TERM_PROGRAM_VERSION"):
        monkeypatch.delenv(key, raising=False)


@pytest.fixture(autouse=True)
def _block_update_check(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the PyPI update check out of every test that is not about it.

    `cli._advise_update` decorates `ls` / `new` / `shell`, and the probe it
    can start is a real `subprocess.Popen` of a process that would really talk
    to PyPI — neither belongs in a suite that is otherwise fully mocked and
    offline. It also kept turning up as a second `Popen` call in tests that
    assert on the *worker* jailbee spawns.

    The env var rather than a patch, because it is the one switch both halves
    honour: the foreground path and the probe, which re-reads it in its own
    process. `tests/test_update_check.py` and `tests/test_cli_update_hint.py`
    delete it again for the tests that are about this feature.
    """
    monkeypatch.setenv("JAILBEE_NO_UPDATE_CHECK", "1")


@pytest.fixture(autouse=True)
def _no_egress_proxy_wiring(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Keep the egress proxy out of every test that is not about it.

    `egress_proxy.sync_container` opens the real state database and reads
    container config; `proxy_up` creates a container. The callers (apply, new,
    switch, start) only need to be asserted on, so the two entry points become
    mocks. The `test_egress_proxy*` modules test the real functions and keep
    them.

    Global rather than per-module on purpose: the callers are spread over a
    dozen unrelated modules (apply, lifecycle, work mode, the start/restart
    CLI, the pool refresh and the egress commands), and each would need the
    same four-line fixture or it silently opens the real state database.
    Every test that asserts on one of these calls overrides the attribute
    itself with `mocker.patch.object(egress_proxy, "<name>")`, which wins over
    this default and is the only place the assertion is made.
    """
    if request.module.__name__.rsplit(".", 1)[-1].startswith("test_egress_proxy"):
        return
    from unittest.mock import MagicMock

    from jailbee import egress_proxy

    monkeypatch.setattr(egress_proxy, "sync_container", MagicMock())
    monkeypatch.setattr(egress_proxy, "proxy_up", MagicMock())
    monkeypatch.setattr(egress_proxy, "sync_repo_rules", MagicMock())
    monkeypatch.setattr(egress_proxy, "drop_fragment", MagicMock())


@pytest.fixture(autouse=True)
def _no_host_display_attach(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Keep the host-display attach out of every test that is not about it.

    `apps.launch_env` calls `runtime_mounts.ensure_host_display` for every
    host-target launch, and the real one reads `$WAYLAND_DISPLAY` and the
    host filesystem — CI has neither, so every launch test would fail with
    `DisplayError`. Tests about the attach patch it themselves
    (`mocker.patch("jailbee.runtime_mounts.ensure_host_display")`), which
    wins over this default; `test_runtime_mounts` tests the real function.
    """
    if request.module.__name__.rsplit(".", 1)[-1] == "test_runtime_mounts":
        return
    from unittest.mock import MagicMock

    from jailbee import runtime_mounts

    monkeypatch.setattr(
        runtime_mounts,
        "ensure_host_display",
        MagicMock(return_value=runtime_mounts.EnsureResult.UNCHANGED),
    )


@pytest.fixture(autouse=True)
def _no_git_identity_sync(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the container git-identity write out of tests not about it.

    `new_container` and `boot_container` call `git_identity.sync`, whose real
    resolution shells out to host `git config` and whose write adds an
    `incus.exec` to every exec-call assertion. Tests about it patch it
    themselves (that wins over this default); `test_git_identity` runs the
    real one.
    """
    if request.module.__name__.rsplit(".", 1)[-1] == "test_git_identity":
        return
    from unittest.mock import MagicMock

    from jailbee import git_identity

    monkeypatch.setattr(git_identity, "sync", MagicMock())


@pytest.fixture(autouse=True)
def _no_container_binding_snapshot(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Isolate the new lifecycle disk mount from tests about other concerns.

    test_container_bindings runs the real host snapshot and PrState writers;
    test_container_outbox_pr runs the real container-side resolver.
    """
    if request.module.__name__.rsplit(".", 1)[-1] == "test_container_bindings":
        return
    from unittest.mock import MagicMock

    from jailbee import container_bindings

    monkeypatch.setattr(container_bindings, "sync", MagicMock())
    monkeypatch.setattr(container_bindings, "refresh", MagicMock(return_value=True))


@pytest.fixture(autouse=True)
def _interactive_by_default(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Keep a developer's `JAILBEE_NONINTERACTIVE` out of the suite.

    `prompting.is_interactive` reads it, so with it exported in the shell every
    test that expects a prompt would take the off-TTY branch instead. Tests
    about the override set it themselves; this runs first.
    """
    monkeypatch.delenv("JAILBEE_NONINTERACTIVE", raising=False)
    monkeypatch.delenv("JAILBEE_PROMPT_FD", raising=False)
    yield
    # A test that adopted a prompt channel must not leak it to the next one.
    from jailbee import prompting

    prompting.drop_channel()


@pytest.fixture
def typed_confirmations(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the process a terminal for `prompting`, whatever `is_interactive` says.

    The terminal's yes/no is `typer.confirm`, which reads stdin, so
    `CliRunner(input="y\n")` answers it as in production; this only pins the
    terminal backend so a test can still pretend there is no TTY for the code's
    own checks. Tests that patch `prompting._confirm` themselves override it.
    """
    from jailbee import prompting

    monkeypatch.setattr(
        prompting, "select_backend", lambda interactive=None: prompting.TerminalBackend()
    )


@pytest.fixture(autouse=True)
def _block_real_incus(monkeypatch: pytest.MonkeyPatch, _test_isolation_dir: Path) -> Iterator[None]:
    """Fail any test that runs the real ``incus`` binary.

    The unit suite is fully mocked, but nothing enforced it: a test whose
    mocks missed one ``Incus`` call ran the developer's own ``incus`` — and
    passed, because a ``check=False`` lookup of a container that doesn't
    exist answers nothing. The CI runner has no ``incus``, so the same test
    failed there with "`incus` not found in PATH", and nowhere else.

    Every exec of a bare ``incus`` (resolved via PATH) runs a shim that exits
    with status 127. The test is then failed at teardown even if the code
    under test swallowed the resulting failure — a leak that happens to
    exit the way a test expects is still a test that never ran what it
    names. A fake ``incus`` addressed by absolute path
    (``Incus(binary=str(tmp_path / "incus"))``, as ``test_incus.py``'s
    ``exec_lines`` tests do) is not blocked.

    A test-local PATH shim covers the parent and any child CLI process. It
    records attempted Incus invocations and fails; explicit fake binaries
    remain untouched.
    """
    import subprocess

    real_run = subprocess.run
    real_popen = subprocess.Popen

    def check_command(args: Any) -> None:
        if isinstance(args, (list, tuple)) and args and os.fspath(args[0]) == "incus":
            raise AssertionError("unmocked incus subprocess invocation")

    @functools.wraps(real_run)
    def guarded_run(args: Any, *a: Any, **kw: Any) -> Any:
        check_command(args)
        return real_run(args, *a, **kw)

    @functools.wraps(real_popen)
    def guarded_popen(args: Any, *a: Any, **kw: Any) -> Any:
        check_command(args)
        return real_popen(args, *a, **kw)

    monkeypatch.setattr(subprocess, "run", guarded_run)
    monkeypatch.setattr(subprocess, "Popen", guarded_popen)
    attempts: list[list[str]] = []
    shim_dir = _test_isolation_dir / "incus-guard"
    shim_dir.mkdir()
    marker = _test_isolation_dir / "incus-attempts"
    monkeypatch.setenv("JAILBEE_TEST_INCUS_ATTEMPTS", str(marker))
    shim = shim_dir / "incus"
    shim.write_text(
        "#!/bin/sh\n"
        'if [ -n "$JAILBEE_TEST_INCUS_ATTEMPTS" ]; then\n'
        '  printf \'%s\\n\' "$*" >> "$JAILBEE_TEST_INCUS_ATTEMPTS"\n'
        "fi\n"
        "exit 127\n"
    )
    shim.chmod(0o755)
    monkeypatch.setenv("PATH", f"{shim_dir}{os.pathsep}{os.environ['PATH']}")
    yield
    try:
        marker_text = marker.read_text()
    except FileNotFoundError:
        marker_text = ""
    attempts.extend(line.split() for line in marker_text.splitlines())
    if attempts:
        ran = "\n".join(f"  {shlex.join(a)}" for a in attempts)
        pytest.fail(
            f"test ran the real `incus` binary (unmocked):\n{ran}\n"
            "Mock the Incus call, or the jailbee function that makes it.",
            pytrace=False,
        )


@pytest.fixture
def short_tmp_path() -> Iterator[Path]:
    """A temp dir directly under /tmp, for tests that bind AF_UNIX sockets.

    A socket path may be at most 107 bytes. pytest's `tmp_path` sits under a
    basetemp whose length depends on the user name, run number and xdist
    worker, so a socket a few levels below it binds on one machine and fails
    with "AF_UNIX path too long" — or is refused by Jailbee's own length
    check — on another.
    """
    short = Path(tempfile.mkdtemp(prefix="jb-", dir="/tmp"))
    yield short
    shutil.rmtree(short, ignore_errors=True)


@pytest.fixture(scope="session")
def _runtime_root() -> Iterator[Path]:
    """The parent of every test's `$XDG_RUNTIME_DIR`: short, for the sockets inside."""
    root = Path(tempfile.mkdtemp(prefix="jb-", dir="/tmp"))
    yield root
    shutil.rmtree(root, ignore_errors=True)


@pytest.fixture(autouse=True)
def _isolate_runtime_dir(_runtime_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Give each test a runtime directory that no other process uses.

    The developer's real one holds the sockets of the running state service and the
    pane locks of `agent_input`. Those locks are named after the container and pane,
    which tests repeat, so parallel workers refused each other with `pane_busy`.
    Only the path is new here: the code under test creates the directory if it needs it.
    """
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(_runtime_root / str(next(_RUNTIME_COUNTER))))


_RUNTIME_COUNTER = itertools.count()


# Names the per-test isolation dirs. A counter rather than pytest's own
# numbering, which costs a directory listing per call — see `_isolation_root`.
_ISOLATION_COUNTER = itertools.count()


@pytest.fixture(scope="session")
def _isolation_root(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """One session-wide parent for the per-test XDG isolation dirs.

    Not a convenience: ``tmp_path_factory.mktemp(..., numbered=True)``
    picks its suffix by listing the *whole* base temp dir and taking the
    highest number it finds, so every call is O(entries) and the two
    autouse isolation fixtures below made the suite quadratic in its own
    test count — at 6475 tests that was ~42M directory-entry comparisons,
    over half the run. Numbering here is a counter instead (see
    ``_test_isolation_dir``), and moving the dirs one level down keeps
    the base temp dir small enough that pytest's own ``tmp_path``
    numbering stays cheap too.
    """
    return tmp_path_factory.mktemp("isolation", numbered=False)


@pytest.fixture
def _test_isolation_dir(_isolation_root: Path) -> Path:
    """This test's private corner of ``_isolation_root``, named by counter."""
    iso = _isolation_root / f"t{next(_ISOLATION_COUNTER)}"
    iso.mkdir()
    return iso


@pytest.fixture(autouse=True)
def _isolate_remote_terminal_environment(monkeypatch):
    """Tests opt into remote sessions instead of inheriting the caller's shell."""
    for key in (
        "SSH_CONNECTION",
        "SSH_TTY",
        "JAILBEE_REMOTE_SESSION",
        "JAILBEE_REMOTE_TRANSPORT",
        "JAILBEE_REMOTE_RESTRICTED",
    ):
        monkeypatch.delenv(key, raising=False)


@pytest.fixture(autouse=True)
def _isolate_global_config(_test_isolation_dir, monkeypatch):
    """Redirect ``default_global_config_path`` to an empty tmp dir.

    Without this, every ``load_config()`` call layers the developer's
    real ``~/.config/gie/global.yaml`` on top of the test fixture,
    leaking host_mounts / github tokens / apparmor settings into
    assertions that expect a clean default. Tests that exercise the
    global+repo layering set their own ``XDG_CONFIG_HOME`` later, which
    supersedes this fixture (monkeypatch.setenv keeps the most recent
    value).
    """
    iso = _test_isolation_dir / "xdg-config"
    iso.mkdir()
    monkeypatch.setenv("XDG_CONFIG_HOME", str(iso))


@pytest.fixture(autouse=True)
def _reset_deprecation_notices():
    """Clear the once-per-process deprecation caches between tests.

    The notices are `functools.cache`-guarded so a command that loads the
    config several times prints them once (none exists in 2.0; the hook
    stays for the next one). In one pytest process that cap spans
    the whole session, so without this fixture the first test to fold a
    legacy block would be the only one able to assert on the line, and
    every later test would read an empty stderr — a failure whose cause is
    an unrelated test that happened to run first.

    `notices.reset_caches()` joins them for the same reason and one more:
    both notices now go through `notices.emit`, whose dismissal lookup is
    itself cached for the life of the process, and whose registry of applied
    notices (`notices.active()`) would otherwise carry one test's notices
    into the next.
    """
    from jailbee import notices
    from jailbee.config.loader import _warn_insecure_perms

    _warn_insecure_perms.cache_clear()
    notices.clear_emit_caches()
    notices.reset_caches()
    yield
    _warn_insecure_perms.cache_clear()
    notices.clear_emit_caches()
    notices.reset_caches()


@pytest.fixture(autouse=True)
def _isolate_state_dir(_test_isolation_dir, monkeypatch):
    """Redirect XDG_STATE_HOME to a tmp dir so tests never touch ~/.local/state/jailbee/.

    _resolve_attachable always calls get_engine() (via
    list_containers(..., with_background=True) and wait_for_background_ready),
    which creates the DB at XDG_STATE_HOME/jailbee/state.sqlite. Per-test
    monkeypatch.setenv("XDG_STATE_HOME", ...) calls supersede this default
    because monkeypatch.setenv keeps the most recent value.

    Teardown disposes and clears `db._ENGINES`: `get_engine` caches one
    SQLAlchemy engine (and its open SQLite handles) per database path for the
    life of the process — correct in production, where that is one path, but
    here every test gets a fresh one, so the cache would grow an engine per
    test and never drop one. Those handles are what push the process past
    1024 open fds, at which point `select.select()` — which prompt_toolkit's
    posix input calls with a bare fd — starts raising "filedescriptor out of
    range". prompt_toolkit routes that into its event loop's exception
    handler, which awaits a "Press ENTER to continue" prompt that nothing can
    answer and allocates a fresh `PromptSession` per round: the checkbox
    tests in `test_tui.py` then consume every byte of RAM the machine has,
    and the suite OOMs around 96-97% with no summary and no per-test failure
    to point at. Dispose per test and the cache never grows. See the
    `pytest-fd-cliff-oom` memory note for the full chain.
    """
    iso = _test_isolation_dir / "xdg-state"
    iso.mkdir()
    monkeypatch.setenv("XDG_STATE_HOME", str(iso))
    yield
    # Snapshot and drain the cache under the same lock used by get_engine.
    with _ENGINE_LOCK:
        engines = tuple(_ENGINES.values())
        _ENGINES.clear()
    for engine in engines:
        engine.dispose()


@pytest.fixture(autouse=True)
def _disable_cli_color(monkeypatch):
    """Force Rich/Typer help output to be plain (no ANSI) and width-stable.

    Typer decides once, at import time, whether its help console is a
    terminal: ``rich_utils.FORCE_TERMINAL`` is True whenever ``GITHUB_ACTIONS``,
    ``FORCE_COLOR`` or ``PY_COLORS`` is set. On a CI runner that flips the help
    formatter into terminal mode, with two consequences for assertions:

    * ANSI style codes appear and split styled tokens apart — ``--pr 1234``
      renders as ``-`` + ``-pr`` + `` 1234`` with escapes interleaved.
    * Rich's ``Console.size`` takes its dumb-terminal short-circuit (a
      hard-coded 80x25) *before* it looks at ``COLUMNS``, so help text wraps at
      80 no matter what a test pins — and it takes that branch even when Typer
      passes an explicit width, because the branch only yields to a console
      with both width *and* height set. Assertions on help strings longer than
      the 80-column layout allows then pass locally and fail in CI.

    Clearing ``FORCE_TERMINAL`` puts CI back on the same path as a local run:
    ``CliRunner`` captures a plain, non-tty buffer, so the output has no colour
    and ``env={"COLUMNS": ...}`` decides the width. The colour env vars are
    neutralised too, for the Rich consoles jailbee builds itself.

    ``COLUMNS`` defaults to 1000. Without it Rich asks ``os.get_terminal_size``
    on the standard streams, so the width was the developer's terminal under
    ``make release`` and 80 elsewhere, and a message carrying a ``tmp_path``
    wrapped mid-path on hosts with a longer user name — asserting on the path
    then failed only there. A test that needs a narrow layout sets its own.
    """
    monkeypatch.setattr("typer.rich_utils.FORCE_TERMINAL", None, raising=False)
    monkeypatch.delenv("FORCE_COLOR", raising=False)
    monkeypatch.delenv("CLICOLOR_FORCE", raising=False)
    monkeypatch.delenv("PY_COLORS", raising=False)
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.setenv("TERM", "dumb")
    monkeypatch.setenv("COLUMNS", "1000")


@pytest.fixture(autouse=True)
def _mock_runtime_mounts(request, mocker):
    """Auto-mock runtime_mounts.attach/detach in all tests except its own.

    `attach_runtime_devices` polls `incus exec` for ~15 s when given a
    bare MagicMock — the polling loop never sees the dev UID. That kills
    the unit suite's runtime. Tests that exercise lifecycle / cli
    integration don't care about the polling mechanics; tests that *do*
    live in tests/test_runtime_mounts.py and skip this autouse via the
    `unmock_runtime_mounts` marker on the file.

    Plain callables rather than mocks: nothing asserts on the replacements
    this fixture installs (the tests that want a handle patch the same two
    names again themselves), and a `MagicMock` per patch per test is
    measurable at this suite's size — the two here cost ~0.6 ms of every
    test's setup.
    """
    if request.node.get_closest_marker("unmock_runtime_mounts"):
        return
    if request.module.__name__.endswith(".test_runtime_mounts"):
        return
    mocker.patch(
        "jailbee.runtime_mounts.attach_runtime_devices",
        new=lambda *a, **k: True,
    )
    mocker.patch(
        "jailbee.runtime_mounts.detach_runtime_devices",
        new=lambda *a, **k: None,
    )


@pytest.fixture(autouse=True)
def _neutralize_kitty_autodetect(request, mocker):
    """Force the kitty terminfo autodetect to find nothing by default.

    Without this, the host-side `_kitty_terminfo_candidates` paths get
    probed for real, and `effective_host_mounts()` returns a different
    mount list on developer machines with kitty installed vs. CI runners
    without it. Tests that exercise kitty autodetect explicitly re-patch
    `_kitty_terminfo_candidates` to inject their own paths and override
    this default.

    A plain callable rather than a mock, for the reason given in
    `_mock_runtime_mounts`.
    """
    # Exempt the one test whose subject IS this function (it asserts on
    # the real candidate list). Tests that exercise kitty autodetect
    # against fabricated paths re-patch this symbol themselves, which
    # supersedes our default.
    if request.node.name == "test_kitty_terminfo_candidates_includes_known_paths":
        return
    mocker.patch(
        "jailbee.config.models_tools._kitty_terminfo_candidates",
        new=lambda: [Path("/nonexistent/kitty-terminfo-sentinel")],
    )


def memory_engine() -> Engine:
    """In-memory SQLite engine with the jailbee schema applied.

    Stand in for `get_engine` with this, not a bare `MagicMock`: a `Session`
    over a mock engine sees a truthy `in_transaction()` and SQLAlchemy warns
    on every query.
    """
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
    )
    _ensure_schema(engine)
    return engine


@pytest.fixture
def db_engine() -> Engine:
    """In-memory SQLite engine with the jailbee schema applied. One per test."""
    return memory_engine()


@pytest.fixture
def db_session(db_engine: Engine) -> Iterator[Session]:
    """A session scoped to a single test against the in-memory DB."""
    with Session(db_engine) as session:
        yield session


@pytest.fixture
def frozen_now() -> datetime:
    """A stable timestamp for TTL math in tests."""
    return datetime(2026, 5, 19, 17, 25, 0, tzinfo=UTC)


class NamedAdapter:
    """A named account adapter stub.

    Shared by `test_cli_account.py` and `test_accounts_selection.py`: the
    selection rules read `.name`, and the holder line reads the two path
    methods. Lives here rather than in either file because the selection
    policy moved to `accounts/selection.py` while the CLI-level tests that
    exercise the same adapters stayed behind.
    """

    def __init__(self, name: str) -> None:
        self.name = name

    def config_home(self, cfg: Config) -> Path:
        return Path(f"/cfg/{self.name}")

    def holder_override(self, cfg: Config) -> Path | None:
        return None


def patch_list_slots(mocker: Any, by_agent: dict[str, list[Any]]) -> Any:
    """Patch `engine.list_slots` to answer per adapter name."""
    return mocker.patch(
        "jailbee.accounts.engine.list_slots",
        side_effect=lambda adapter, *args, **kwargs: by_agent[adapter.name],
    )


@pytest.fixture
def runtime_dir(monkeypatch):
    """A short private `$XDG_RUNTIME_DIR` for state-service sockets.

    Not `tmp_path`: a unix socket path must fit in ~104 bytes, and pytest's
    tmp paths do not reliably.
    """
    base = tempfile.mkdtemp(prefix="jb-", dir="/tmp")
    monkeypatch.setenv("XDG_RUNTIME_DIR", base)
    yield Path(base) / "jailbee"
    shutil.rmtree(base, ignore_errors=True)


@pytest.fixture
def no_real_branch_listing(mocker):
    """Keep the dashboard base prompt's branch listing from reaching a patched ``subprocess.run``.

    Opt-in (``pytestmark = pytest.mark.usefixtures("no_real_branch_listing")``):
    the git module's own tests need the real ``list_branches``.
    """
    mocker.patch("jailbee.git.list_branches", return_value=[])
