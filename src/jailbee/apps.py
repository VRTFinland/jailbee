"""The GUI application registry: what a container can launch, and how.

Builtin applications (browsers, JetBrains IDEs) and user-defined `apps:`
entries resolve to one `AppSpec` shape, so every surface — the CLI, autostart,
the dashboards — reads one list instead of naming Chrome and the IDE.

This module calls no `subprocess` of its own: container commands go through
the `Incus` wrapper, and GUI launches through `gui.launch_detached`.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from jailbee.config import Config
    from jailbee.incus import Incus

AppSource = Literal["builtin", "config"]


@dataclass(frozen=True)
class SingletonSpec:
    """How to find an app's one running instance per profile, and restart it.

    An app with a profile lock forwards a second launch to the running
    process, which draws on whatever display it started on. `lock` is the
    lock's container path (`~`-relative glob), `exe_names` the executable
    basenames that make a PID really this app's, `restore_args` what a
    restart after a move adds to bring the session back.
    """

    lock: str
    exe_names: tuple[str, ...]
    restore_args: tuple[str, ...] = ()


@dataclass(frozen=True)
class AppSpec:
    """One launchable application, whatever declared it."""

    name: str
    command: list[str]
    cwd: str = "repo"
    env: dict[str, str] = field(default_factory=dict)
    pool: str | None = None
    top_level: bool = False
    autostart: bool = False
    source: AppSource = "config"
    description: str = ""
    accepts_url: bool = False
    default_url: str | None = None
    """The URL to open when `launch` is called with no explicit `args`.

    Kept out of `command` itself so a caller-supplied URL *replaces* it
    instead of both ending up on the argv — see `launch`.
    """
    append_cwd_arg: bool = False
    """Pass the resolved `cwd` to the app as its first argument.

    A JetBrains launcher opens a *project* only when the project directory
    is on its command line; `--cwd` on the `incus exec` is not read for
    that. The path is only known at launch time (it comes from
    `_container_cwd`), so it cannot live in `command`, and it follows the
    same "only when the caller gave nothing" rule as `default_url`: an
    explicit argument list is the caller saying what to open.
    """
    resolve_command: Callable[[Incus, str], list[str]] | None = None
    """Container-side lookup for a command whose path is not fixed.

    JetBrains Toolbox app-ids vary by version and edition, so the IDE's
    binary is found by searching the container at launch time. `None` means
    `command` is already the final argv.
    """
    singleton: SingletonSpec | None = None
    """Set for apps whose second launch is forwarded to a running instance;
    `apps.launch` then moves that instance to the launching display."""


def app_log_path(name: str) -> str:
    """Where a launched app's stdout and stderr go, inside the container.

    A single naming scheme across every app: the user diagnosing "the window
    never appeared" needs to guess only the app's own name.
    """
    return f"/tmp/jailbee-app-{name}.log"


def resolve_apps(cfg: Config) -> list[AppSpec]:
    """Every app this config can launch: builtins first, then `apps:` by name.

    Order is deliberate and must not depend on YAML key order — `jailbee apps
    ls` and the dashboard action menu both render it.
    """
    from jailbee.browsers import builtin_specs as browser_specs
    from jailbee.ide import builtin_specs as ide_specs

    specs: list[AppSpec] = [*browser_specs(cfg), *ide_specs(cfg)]
    for name in sorted(cfg.apps):
        entry = cfg.apps[name]
        specs.append(
            AppSpec(
                name=name,
                command=[*entry.command, *entry.args],
                cwd=entry.cwd,
                env=dict(entry.env),
                top_level=entry.top_level,
                autostart=entry.autostart,
                source="config",
                description=entry.description,
            )
        )
    return specs


def get_app(cfg: Config, name: str) -> AppSpec:
    """The spec named `name`, or a `ValueError` naming what is available."""
    specs = resolve_apps(cfg)
    for spec in specs:
        if spec.name == name:
            return spec
    available = ", ".join(s.name for s in specs) or "none"
    raise ValueError(f"Unknown app: {name}. Available: {available}.")


def _container_cwd(cfg: Config, incus: Incus, container: str, cwd: str) -> str:
    """Resolve a spec's `cwd` keyword to a container path."""
    from jailbee.config import CONTAINER_USERNAME

    if cwd == "home":
        return f"/home/{CONTAINER_USERNAME}"
    if cwd == "repo":
        from jailbee.lifecycle import container_repo_dir

        return container_repo_dir(cfg, incus, container)
    return cwd


def probe(
    cfg: Config, incus: Incus, container: str, spec: AppSpec
) -> Literal["present", "missing"]:
    """Is this app's binary actually in this container?

    The question `jailbee apps ls` exists to answer: a browser enabled in
    config but absent from an image built before it was enabled looks
    identical to a working one until you try to launch it.

    Runs as the container user, not root: `profiles.py` maps only the dev
    user's uid/gid identically between host and container
    (`raw.idmap: uid <uid> <uid>`), so container root is an unprivileged
    subuid with no rights over host-owned files. Browsers and the JetBrains
    Toolbox arrive as read-only bind mounts from the host, so a root-run
    check can report "missing" for an app that is present and working.

    Deliberately shaped so the container command always exits 0 — the
    answer is on stdout, not in the exit status — so an absent binary is
    reported as "missing" rather than raised as a nonzero exit. This does
    *not* guarantee `probe` never raises: a stopped container or a broken
    Incus daemon still surfaces as whatever `incus.exec` itself raises,
    and that is deliberately not swallowed here — turning "the daemon is
    down" into a cheerful "missing" would hide a real failure.

    A spec with `resolve_command` set (currently only the JetBrains IDE
    entry) never reaches the `command -v`/`test -x` check below: `command`
    on such a spec is a display placeholder (`ide.builtin_specs` sets it to
    the bare launcher name, e.g. `"idea"`), not a real container path — the
    Toolbox installs launchers under
    `/opt/jetbrains-toolbox/apps/<app-id>/bin/`, never on `PATH`, so the
    shell check would always answer "missing" for a working install. Run
    the resolver instead and treat its `ValueError` (raised by
    `resolve_launcher` when nothing matches) as "missing" — the same
    "answer on stdout, not on a raised failure" contract as the shell
    check, just enforced in Python instead of by the script's own always-0
    exit.
    """
    if spec.resolve_command is not None:
        try:
            spec.resolve_command(incus, container)
        except ValueError:
            return "missing"
        return "present"

    import shlex as _shlex

    binary = _shlex.quote(spec.command[0])
    script = (
        f"if command -v {binary} >/dev/null 2>&1 || test -x {binary}; "
        f"then echo present; else echo missing; fi"
    )
    out = incus.exec(
        container,
        ["bash", "-lc", script],
        uid=cfg.container_user.uid,
        gid=cfg.container_user.gid,
    ).strip()
    return "present" if out == "present" else "missing"


def launch_env(
    cfg: Config, incus: Incus, container: str, extra: dict[str, str] | None = None
) -> dict[str, str]:
    """The environment for a GUI launch in ``container``.

    On the host the host compositor socket is attached to ``container`` (or a
    stale one replaced) first — see `runtime_mounts.ensure_host_display` — and
    the environment is `gui_env(cfg)`. From an SSH session whose server has
    `remote.ssh.rdp` on, the shared RDP display is prepared first (started,
    mounted into ``container``, an RDP client awaited) and the app is pointed
    at it. From a `waypipe ssh` session, the container's waypipe server is
    started in jailbee-display and the app is pointed at it; no RDP client is
    involved. `DisplayError` propagates: nothing is launched.
    """
    from jailbee.gui import display_target, gui_env
    from jailbee.remote_ssh.session import shared_display_port, waypipe_session
    from jailbee.tui import info

    target = display_target()
    session = waypipe_session()
    if target == "waypipe" and session is not None:
        from jailbee.remote_ssh.waypipe import start_container_server

        display = start_container_server(incus, session, container)
        return {**gui_env(cfg, target, wayland_display=display), **(extra or {})}
    port = shared_display_port()
    # `display_target() == "shared"` already implies a port; checking it here
    # narrows the type for `prepare_shared_display` without a fallback value.
    if target == "shared" and port is not None:
        from jailbee.remote_display import prepare_shared_display

        prepare_shared_display(
            incus,
            container,
            ssh_port=port,
            say=info,
            storage_pool=cfg.service_storage_pool(),
        )
    if target == "host":
        from jailbee.runtime_mounts import ensure_host_display

        ensure_host_display(cfg, incus, container)
    return {**gui_env(cfg, target), **(extra or {})}


def launch(
    cfg: Config,
    incus: Incus,
    container: str,
    spec: AppSpec,
    args: list[str] | None = None,
    *,
    move: bool | None = None,
    check_running: bool = True,
) -> None:
    """Start `spec` in `container`, logging inside the container.

    Detached, unless the `waypipe ssh` session's own command is this launch:
    then it runs attached, so the session lasts as long as the app.

    ``move`` and ``check_running``: see `app_instance.ensure_on_this_display`;
    autostart passes ``check_running=False`` and never moves an app.
    """
    import shlex as _shlex

    from jailbee.gui import launch_attached, launch_detached
    from jailbee.remote_ssh.session import waypipe_attach
    from jailbee.tui import info

    if spec.pool is not None:
        from jailbee.pool import allocate as pool_allocate
        from jailbee.pool import ensure_pool_dirs
        from jailbee.pool import get as pool_get

        handle = pool_get(cfg, spec.pool)
        if handle is not None:
            ensure_pool_dirs(cfg, handle)
            pool_allocate(cfg, incus, handle, container)

    if spec.resolve_command is not None:
        argv = [*spec.resolve_command(incus, container), *spec.command[1:]]
    else:
        argv = list(spec.command)

    cwd = _container_cwd(cfg, incus, container, spec.cwd)

    # Before the "Launching" line: a failed display preparation must print
    # nothing about launching.
    env = launch_env(cfg, incus, container, spec.env)

    moved = False
    if spec.singleton is not None and check_running:
        from jailbee.app_instance import ensure_on_this_display

        moved = ensure_on_this_display(cfg, incus, container, spec, env, move=move)
    if moved and spec.singleton is not None:
        argv += spec.singleton.restore_args

    call_args = list(args or [])
    if call_args:
        argv += call_args
    elif spec.default_url:
        # No explicit args: fall back to the configured URL. Never both —
        # an explicit URL must replace the configured one, not join it.
        argv.append(spec.default_url)
    elif spec.append_cwd_arg:
        # Same rule as `default_url`, for an app whose "what to open"
        # argument is the working directory itself (a JetBrains IDE opens
        # the project named on its command line; `--cwd` alone leaves it on
        # the Welcome screen). No spec sets both, and the ordering here
        # says which would win if one ever did.
        argv.append(cwd)

    log_path = app_log_path(spec.name)
    inner = " ".join(_shlex.quote(a) for a in argv)
    if waypipe_attach():
        info(f"Running {spec.name} in {container} until it exits (logs in container: {log_path})")
        launch_attached(
            container,
            cfg.container_user.uid,
            env,
            inner,
            log_path,
            gid=cfg.container_user.gid,
            cwd=cwd,
        )
        return
    info(f"Launching {spec.name} in {container} (background, logs in container: {log_path})")
    launch_detached(
        container,
        cfg.container_user.uid,
        env,
        inner,
        log_path,
        gid=cfg.container_user.gid,
        cwd=cwd,
    )


def launch_autostart_apps(cfg: Config, incus: Incus, container: str) -> None:
    """Start every app whose config asked to be started after autostart.

    Lives here rather than in `cli.py` so the two call sites (container
    create, container boot) share one implementation and `cli.py` stays a
    delegation layer.

    Each app is launched independently: a `ValueError` from one spec — the
    only case today is `resolve_command` (the JetBrains IDE entry) finding
    no matching Toolbox launcher in this image, e.g. a container built
    before the Toolbox mount existed, or `toolbox_host_path: null` — is
    reported and must not stop a later app in the list. By the time this
    runs the container is already up, so there is no CLI invocation left to
    exit non-zero from; skipping the rest of the list would also silently
    drop every app after the failing one, which is worse than one warning.

    A `DisplayError` (no host Wayland socket to attach, or a GUI-enabled SSH
    session whose shared display could not be prepared, e.g. no RDP client
    connected within the wait) is different:
    every later app would wait out the same budget and fail the same way, so
    the first one is reported and the remaining apps are skipped, once.
    """
    from jailbee.remote_display import DisplayError
    from jailbee.tui import error

    for spec in resolve_apps(cfg):
        if not spec.autostart:
            continue
        try:
            launch(cfg, incus, container, spec, check_running=False)
        except DisplayError as e:
            error(str(e))
            error("Skipping the remaining autostart apps: the display is not ready.")
            return
        except ValueError as e:
            error(str(e))


# The GUI autostart is the optional tail of a create or boot, and it can wait
# on a display: an RDP client to connect, the shared display container to
# provision. Past this it is abandoned so the command (or detached worker)
# always ends; the apps that did start keep running.
GUI_LAUNCH_TIMEOUT_SECONDS = 300.0
# How long past the deadline a launch gets to notice its killed call and end.
_GUI_LAUNCH_GRACE_SECONDS = 5.0


def launch_autostart_apps_bounded(cfg: Config, incus: Incus, container: str) -> None:
    """:func:`launch_autostart_apps` for at most :data:`GUI_LAUNCH_TIMEOUT_SECONDS`.

    Every `incus` call of the launch is bounded by the same deadline, so one
    still running at the limit (provisioning the shared display, a wait in
    the guest) is killed with it rather than left behind the process; the
    call fails and the launch ends. It runs on a daemon thread joined a little
    past the limit, so a launch that is between calls then (a sleep) cannot
    keep the process alive either. An app already started keeps running: that
    is what it was launched for. Says how it ended. A failure is reported,
    never raised: the container is up by now, and its job is already done
    (#210).
    """
    import threading
    import time

    from jailbee.tui import error_plain, info, warn

    outcome: list[Exception | None] = []

    def run() -> None:
        try:
            launch_autostart_apps(cfg, bounded, container)
        except Exception as e:  # reported below; the container is already up
            outcome.append(e)
        else:
            outcome.append(None)

    deadline = time.monotonic() + GUI_LAUNCH_TIMEOUT_SECONDS
    bounded = incus.with_deadline(deadline)
    thread = threading.Thread(target=run, name="jailbee-gui-autostart", daemon=True)
    thread.start()
    thread.join(GUI_LAUNCH_TIMEOUT_SECONDS + _GUI_LAUNCH_GRACE_SECONDS)
    # Ending at the deadline means the launch was cut off, however it reported it.
    if not outcome or time.monotonic() >= deadline:
        warn(
            f"GUI autostart: gave up after {GUI_LAUNCH_TIMEOUT_SECONDS:g}s "
            "waiting for the display; start the apps from the dashboard or `jailbee apps run`"
        )
    elif outcome[0] is not None:
        error_plain(f"GUI autostart: failed: {outcome[0]}")
    else:
        info("GUI autostart: done")
