"""The removed-command table: old command paths retired in 2.0 and what replaces them.

This is the one place a later release empties. The table is consulted only when
a group fails to resolve a subcommand (see `RemovedAwareGroup`); a registered
command never reaches it. A key is a command path, and it matches by prefix, so
`jb claude login --x` hits the `claude` entry.
"""

from dataclasses import dataclass

from typer._click import Command, Context
from typer._click.exceptions import UsageError
from typer.core import TyperGroup

UPGRADE_URL = "https://jailbee.gisgro.io/docs/upgrading-to-2.0/"


@dataclass(frozen=True)
class Replacement:
    """The command that took over, plus fixed arguments it needs."""

    command: tuple[str, ...]
    extra: str = ""
    also: tuple[str, ...] = ()
    """A second command offered as an alternative (`jb serve` next to `jb dashboard`)."""


REMOVED_COMMANDS: dict[tuple[str, ...], Replacement] = {
    ("claude",): Replacement(("account",)),
    ("chrome-pool",): Replacement(("pool",)),
    ("submodule", "checkout"): Replacement(("branch",)),
    ("net", "unregister"): Replacement(("repo", "rm")),
    ("net", "install"): Replacement(("setup",), "--yes --only timer"),
    ("gui",): Replacement(("dashboard",), also=("serve",)),
}


def lookup(path: tuple[str, ...]) -> tuple[tuple[str, ...], Replacement] | None:
    """The longest table key that is a prefix of `path`, with its replacement."""
    best: tuple[str, ...] | None = None
    for key in REMOVED_COMMANDS:
        if path[: len(key)] == key and (best is None or len(key) > len(best)):
            best = key
    if best is None:
        return None
    return best, REMOVED_COMMANDS[best]


def message(path: tuple[str, ...], args: list[str]) -> str | None:
    """The removal notice for `path` followed by `args`, or None on a miss.

    Words after the matched key are carried over, up to the first option, so
    `jb claude use alice` is answered with `jb account use alice`.
    """
    hit = lookup(path)
    if hit is None:
        return None
    key, replacement = hit
    words = list(path[len(key) :])
    for arg in args:
        if arg.startswith("-"):
            break
        words.append(arg)
    old = " ".join(["jb", *key, *words])
    new = " ".join(["jb", *replacement.command, *words])
    if replacement.extra:
        new = f"{new} {replacement.extra}"
    if replacement.also:
        new = f"{new}` or `{' '.join(['jb', *replacement.also])}"
    return f"`{old}` was removed in 2.0; use `{new}`. See {UPGRADE_URL}"


class RemovedAwareGroup(TyperGroup):
    """A group that explains a removed subcommand instead of "No such command"."""

    def resolve_command(
        self, ctx: Context, args: list[str]
    ) -> tuple[str | None, Command | None, list[str]]:
        if args and self.get_command(ctx, args[0]) is None:
            parents: list[str] = []
            parent = ctx
            while parent.parent is not None:
                parents.append(parent.info_name or "")
                parent = parent.parent
            path = (*reversed(parents), args[0])
            text = message(path, args[1:])
            if text is not None:
                raise UsageError(text, ctx)
        return super().resolve_command(ctx, args)
