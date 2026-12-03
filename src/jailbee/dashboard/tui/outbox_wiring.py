"""The terminal dashboard's `OutboxRunner`: the Outbox box's children, run for one container.

`jailbee.dashboard.outbox_flow.OutboxController` decides what to run; this
runs it the way every other dashboard child runs: addressed at the container's
repo (``--config``, never over SSH), checked against the remote-SSH policy
before anything starts, quiet children through `run_cli_quiet`, long ones as
detached `JobRunner` jobs, and terminal hand-offs through
`DashboardSession.run_dashboard_command`.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING

from jailbee.dashboard import accounts as da
from jailbee.dashboard import actions as dact
from jailbee.dashboard.commands import check_dashboard_command, permitted
from jailbee.dashboard.jobs import JobResult
from jailbee.remote_ssh.router import RouteError

if TYPE_CHECKING:
    from jailbee.dashboard.model import RepoTarget
    from jailbee.dashboard.tui.session import DashboardSession


class SessionOutboxRunner:
    """`OutboxRunner` for ``container``'s box in ``session``."""

    def __init__(self, session: DashboardSession, container: str) -> None:
        self.session = session
        self.container = container

    def _addressed(self, argv: Sequence[str]) -> tuple[RepoTarget, list[str]]:
        """``argv`` pointed at the container's repo and checked; RouteError when it may not run."""
        session = self.session
        repo = session.repo_for(self.container, "container")
        if repo is None:
            raise RouteError(f"'{self.container}' is gone")
        full = dact.addressed(argv, repo.flags(), transport=session.transport)
        check_dashboard_command(full, session.ssh_policy, transport=session.transport)
        return repo, full

    def refusal(self, argv: Sequence[str]) -> str | None:
        """Why ``argv`` may not run for this container, or None."""
        try:
            self._addressed(argv)
        except RouteError as exc:
            return str(exc)
        return None

    def permitted(self, argv: Sequence[str]) -> bool:
        return permitted(argv, self.session.ssh_policy, transport=self.session.transport)

    def run_quiet(self, argv: Sequence[str]) -> da.CliResult:
        try:
            repo, full = self._addressed(argv)
        except RouteError as exc:
            return da.CliResult(False, str(exc))
        return da.run_cli_quiet(full, cwd=repo.cwd())

    def run_quiet_later(
        self, key: str, label: str, argv: Sequence[str], on_done: Callable[[da.CliResult], None]
    ) -> None:
        self.session.jobs.call(key, label, lambda: self.run_quiet(argv), on_done)

    def start(
        self,
        key: str,
        label: str,
        argv: Sequence[str],
        on_done: Callable[[JobResult], None],
        on_progress: Callable[[int, int], None] | None = None,
    ) -> None:
        """Start a detached job; a refused or unaddressable argv raises ValueError, unstarted.

        The controller turns the ValueError (as an OSError from a vanished cwd,
        or a job already running under ``key``) into a status line.
        """
        try:
            repo, full = self._addressed(argv)
        except RouteError as exc:
            raise ValueError(str(exc)) from None
        self.session.jobs.start(
            key,
            label,
            ["jailbee", *full],
            repo.cwd(),
            on_done,
            capture_stdout=True,
            on_progress=on_progress,
        )

    def hand_off(self, argv: Sequence[str]) -> int | None:
        # Foreground: the publish flow needs the exit code before it goes on.
        return self.session.run_dashboard_command(
            self.container, "container", list(argv), foreground=True
        )

    def hand_off_diagnostic(self, argv: Sequence[str]) -> tuple[int | None, str | None]:
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory(prefix="jailbee-outbox-") as tmp:
            path = Path(tmp) / "diagnostic"
            rc = self.session.run_dashboard_command(
                self.container, "container", list(argv), diagnostic_path=path
            )
            from jailbee.dashboard.dispatch import read_diagnostic_text

            return rc, read_diagnostic_text(path)

    def publish(self, argv: Sequence[str], done: Callable[[JobResult], None]) -> None:
        from jailbee.dashboard.outbox import OutboxState
        from jailbee.dashboard.outbox_publish import publish
        from jailbee.dashboard.runner import ActionRun

        def route(command: Sequence[str]) -> ActionRun:
            repo, full = self._addressed(command)
            return ActionRun(full, repo.cwd())

        publish(
            argv,
            route=route,
            target=self.container,
            queue=self.session.queue,
            run_questions=self.session.terminal.run_actions,
            changed=self.session.queue_changed,
            done=done,
            dispatched=lambda entry: self.session.questions.dispatched(
                [entry],
                surface=(
                    f"outbox:{id(self.session.outbox)}"
                    if isinstance(self.session.overlay, OutboxState)
                    else None
                ),
            ),
            finished=self.session.questions.finished,
        )

    def changed(self) -> None:
        self.session.client.refresh()
