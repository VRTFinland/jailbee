"""The small command tree available inside a jailbee container."""

from pathlib import Path
from typing import Annotated

import typer
from typer._click import Command, Context
from typer.core import TyperGroup

from jailbee import __version__, cli_context
from jailbee.container_outbox.issue_cmds import issue_app
from jailbee.container_outbox.outbox_cmds import outbox_app
from jailbee.container_outbox.pr_cmds import pr_app
from jailbee.inbox.container_cmd import inbox_app
from jailbee.services.container_cmd import service_app
from jailbee.version_info import display_version

VERSION_FILE = Path(__file__).resolve().parent.parent / "VERSION"

# Explicit host-only branches: unknown names must still be reported as typos.
HOST_SUBCOMMANDS = {
    "agent": frozenset({"use", "show", "open", "say", "close", "restart"}),
    "config": frozenset({"show", "migrate", "edit", "init"}),
    "pr": frozenset({"push", "bind", "unbind", "ls", "open", "fetch"}),
    "issue": frozenset({"apply", "resolve"}),
    "litellm": frozenset({"up", "down", "status", "ls", "login", "logout", "logs"}),
    # `outbox sent` exists on both sides: the container lists only its own records.
    # `outbox drop` is host-only; the container verb is `outbox discard`.
    "outbox": frozenset(
        {"apply", "browse", "clear", "attachment-resolve", "attachments", "drop", "resolve"}
    ),
}


class SharedGroup(TyperGroup):
    def get_command(self, ctx: Context, cmd_name: str) -> Command | None:
        if cmd_name in HOST_SUBCOMMANDS.get(ctx.info_name or "", frozenset()):
            if (ctx.info_name, cmd_name) == ("outbox", "drop"):
                typer.echo(
                    "`jailbee outbox drop` is gone here: use `jailbee outbox discard "
                    "issue/NAME` (or pr/NAME), or `outbox discard --draft NAME` for a draft.",
                    err=True,
                )
                raise typer.Exit(2)
            typer.echo(
                f"`jailbee {ctx.info_name} {cmd_name}` runs on the host, not inside a container.",
                err=True,
            )
            raise typer.Exit(2)
        return super().get_command(ctx, cmd_name)


class ContainerGroup(TyperGroup):
    def parse_args(self, ctx: Context, args: list[str]) -> list[str]:
        # Click handles eager help/version before the root callback, regardless
        # of option order. Check the root handshake before parsing either.
        for index, arg in enumerate(args):
            if arg == "--" or not arg.startswith("-"):
                break
            if arg == "--expect-version" and index + 1 < len(args):
                _check_version(args[index + 1])
                break
            if arg.startswith("--expect-version="):
                _check_version(arg.partition("=")[2])
                break
        return super().parse_args(ctx, args)


def _check_version(expected: str) -> None:
    try:
        actual = VERSION_FILE.read_text().strip()
    except OSError:
        actual = "unknown"
    if expected != actual:
        typer.echo(f"jailbee version mismatch: {actual}", err=True)
        raise typer.Exit(cli_context.EXIT_SKEW)


container_app = typer.Typer(
    no_args_is_help=True,
    cls=ContainerGroup,
    help=(
        "JailBee inside a container. Issue, PR and outbox writes are staged for the host "
        "operator to publish (gh here is read-only); other management runs on the host."
    ),
)
agent_app = typer.Typer(no_args_is_help=True, help="Read live agent model guidance from the host.")
container_app.add_typer(agent_app, name="agent", cls=SharedGroup)
host_app = typer.Typer(no_args_is_help=True, help="Read live host state over the broker socket.")
container_app.add_typer(host_app, name="host")
hook_app = typer.Typer(no_args_is_help=True)
container_app.add_typer(hook_app, name="hook", hidden=True)
artifact_app = typer.Typer(no_args_is_help=True, help="Publish local HTML preview revisions.")
container_app.add_typer(artifact_app, name="artifact")
config_app = typer.Typer(no_args_is_help=True, help="Check the repository configuration.")
container_app.add_typer(config_app, name="config", cls=SharedGroup)
litellm_app = typer.Typer(
    no_args_is_help=True, help="Read the LiteLLM proxy's subscription usage limits."
)
container_app.add_typer(litellm_app, name="litellm", cls=SharedGroup)
container_app.add_typer(
    service_app, name="service", help="List, start, stop, refresh and read logs of services."
)
container_app.add_typer(
    inbox_app, name="inbox", help="Wait for, list, read and send orchestration messages."
)
container_app.add_typer(
    issue_app,
    name="issue",
    cls=SharedGroup,
    help="Stage issue changes in the outbox for the host operator to publish.",
)
container_app.add_typer(
    pr_app,
    name="pr",
    cls=SharedGroup,
    help="Stage PR comments, reviews and descriptions for the host operator to publish.",
)
container_app.add_typer(
    outbox_app,
    name="outbox",
    cls=SharedGroup,
    help="Inspect, submit and discard staged issue and PR proposals.",
)


def _version(value: bool) -> None:
    if value:
        typer.echo(display_version(__version__))
        raise typer.Exit()


@container_app.callback()
def root(
    version: Annotated[
        bool,
        typer.Option(
            "--version", callback=_version, is_eager=True, help="Print the version and exit."
        ),
    ] = False,
    expect_version: Annotated[str | None, typer.Option("--expect-version", hidden=True)] = None,
) -> None:
    """Commands available inside a JailBee container."""
    if expect_version is not None:
        _check_version(expect_version)


@container_app.command()
def version() -> None:
    """Print the JailBee version."""
    typer.echo(display_version(__version__))


@artifact_app.command("update")
def artifact_update(
    path: Annotated[Path | None, typer.Argument(help="Local HTML entry point.")] = None,
) -> None:
    """Publish the current HTML and its declared assets as one local revision."""
    from jailbee.artifact_preview import PreviewError
    from jailbee.artifact_revision import publish

    if path is None:
        from jailbee.prompting import ask_text

        path = Path(
            ask_text("HTML entry point", validate=lambda value: None if value else "Path is empty")
        )
    try:
        link = publish(path)
    except PreviewError as exc:
        typer.echo(f"Artifact update failed: {exc.code.replace('_', ' ')}", err=True)
        raise typer.Exit(1) from exc
    typer.echo(link)


@container_app.command()
def notify(
    title: Annotated[
        str | None, typer.Argument(help="Short plain-text notification title.")
    ] = None,
    body: Annotated[str | None, typer.Option("--body", help="Optional plain-text detail.")] = None,
) -> None:
    """Queue a notification for the user; delivery does not block this command."""
    from jailbee.notify import notify as send_notify

    if title is None:
        from jailbee.prompting import ask_text

        title = ask_text(
            "notification title",
            validate=lambda value: None if value.strip() else "Title must not be empty",
        )
    raise typer.Exit(send_notify(title, body))


@hook_app.command("notification", hidden=True)
def notification_hook() -> None:
    """Handle the agent notification hook without delaying the session."""
    from jailbee.notification_hook import main

    raise typer.Exit(main())


@hook_app.command("push-notification", hidden=True)
def push_notification_hook() -> None:
    """Handle an agent's PushNotification tool call."""
    from jailbee.notification_hook import main

    raise typer.Exit(main(push=True))


@hook_app.command("statusline", hidden=True)
def statusline_hook() -> None:
    """Record Claude's live context window, then run the user's own statusline."""
    from jailbee.claude_statusline import main

    raise typer.Exit(main())


@agent_app.command()
def models(
    as_json: Annotated[bool, typer.Option("--json", help="Print machine-readable JSON.")] = False,
) -> None:
    """Show the effective model map and model selection policy for this repo."""
    from jailbee.agent_models import models as agent_models

    raise typer.Exit(agent_models(as_json=as_json))


@host_app.command()
def status(
    as_json: Annotated[bool, typer.Option("--json", help="Print machine-readable JSON.")] = False,
) -> None:
    """Show current host load, memory, storage space and running container count."""
    from jailbee.host_status import status as host_status

    raise typer.Exit(host_status(as_json=as_json))


@config_app.command()
def validate(
    config: Annotated[
        Path | None, typer.Option("--config", help="Path to repository config.yaml.")
    ] = None,
) -> None:
    """Validate the repository's .jailbee/config.yaml; exit nonzero on errors."""
    from jailbee.config_validate_cmd import validate_repo_config

    raise typer.Exit(validate_repo_config(config))


@container_app.command("quota")
def container_quota(
    profile: Annotated[
        str | None,
        typer.Option(
            "--profile", "-P", help="Use this LiteLLM profile instead of the current agent."
        ),
    ] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Print machine-readable JSON.")] = False,
) -> None:
    """Show this container's agent usage limits."""
    from jailbee.container_quota import quota as show_quota

    raise typer.Exit(show_quota(profile=profile, as_json=as_json))


@litellm_app.command()
def quota(
    profile: Annotated[
        str | None,
        typer.Option(
            "--profile",
            "-P",
            help="claude-jb profile (default: $JAILBEE_LITELLM_PROFILE, then the default).",
        ),
    ] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Print machine-readable JSON.")] = False,
) -> None:
    """Show the ChatGPT subscription's usage limits (one 1-token request via the proxy)."""
    from jailbee.litellm_quota import quota as litellm_quota

    raise typer.Exit(litellm_quota(profile=profile, as_json=as_json))
