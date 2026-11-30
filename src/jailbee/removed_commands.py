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

from jailbee.constants import UPGRADE_URL


@dataclass(frozen=True)
class Replacement:
    """The command that took over, plus fixed arguments it needs."""

    command: tuple[str, ...]
    extra: str = ""
    also: tuple[str, ...] = ()
    """A second command offered as an alternative (`jb serve` next to `jb dashboard`)."""
    carry_args: bool = False
    """Whether the old command's trailing positionals mean the same to the new one."""
    text: str = ""
    """A dedicated replacement text, `{arg}` standing for the first trailing word."""


REMOVED_COMMANDS: dict[tuple[str, ...], Replacement] = {
    ("claude",): Replacement(("account",), carry_args=True),
    ("chrome-pool",): Replacement(("pool",), carry_args=True),
    ("submodule", "checkout"): Replacement(
        ("branch",),
        text="jb branch [BRANCH] --container {arg}",
    ),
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


def _command(path: tuple[str, ...]) -> object | None:
    """The command or group of the root app at `path`, or None."""
    import typer.main

    from jailbee.cli import app

    command: object = typer.main.get_command(app)
    for word in path:
        commands = getattr(command, "commands", None)
        if commands is None or word not in commands:
            return None
        command = commands[word]
    return command


def _carried(replacement: Replacement, typed: list[str]) -> list[str]:
    """The typed words worth repeating after the replacement.

    Words carry while they name a real sub-command of the replacement. Once a
    leaf command is reached the rest are its positionals, carried only when the
    replacement is flagged as taking the same arguments. A word that is no
    sub-command of a group (`claude login`) ends the carrying.
    """
    carried: list[str] = []
    for index, word in enumerate(typed):
        here = _command((*replacement.command, *carried))
        if not hasattr(here, "commands"):
            return [*carried, *typed[index:]] if replacement.carry_args else carried
        if _command((*replacement.command, *carried, word)) is None:
            return carried
        carried.append(word)
    return carried


def message(path: tuple[str, ...], args: list[str]) -> str | None:
    """The removal notice for `path` followed by `args`, or None on a miss.

    Words after the matched key are carried over only while they resolve to a
    real command and mean the same, so `jb claude use alice` is answered with
    `jb account use alice` but `jb claude login` with `jb account`.
    """
    hit = lookup(path)
    if hit is None:
        return None
    key, replacement = hit
    typed = list(path[len(key) :])
    for arg in args:
        if arg.startswith("-"):
            break
        typed.append(arg)
    old = " ".join(["jb", *key, *typed])
    if replacement.text:
        new = replacement.text.format(arg=typed[0] if typed else "NAME")
    else:
        carried = _carried(replacement, typed)
        new = " ".join(["jb", *replacement.command, *carried])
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
