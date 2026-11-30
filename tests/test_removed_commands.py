"""Retired command paths: a hit in the removed-command table exits 2 and names the replacement."""

import re

import pytest
import typer.main
from typer._click import Command
from typer.testing import CliRunner

from jailbee import removed_commands
from jailbee.cli import app
from jailbee.constants import UPGRADE_URL

runner = CliRunner()


def _flat(output: str) -> str:
    """Strip Typer's panel borders and collapse wrapping."""
    return " ".join(output.replace("│", " ").split())


@pytest.mark.parametrize(
    ("argv", "old", "new"),
    [
        (["claude", "ls"], "jb claude ls", "jb account ls"),
        (["claude", "use", "alice"], "jb claude use alice", "jb account use alice"),
        (["claude", "park"], "jb claude park", "jb account park"),
        (["claude", "rm", "x", "--yes"], "jb claude rm x", "jb account rm x"),
        (["claude", "group", "ls"], "jb claude group ls", "jb account group ls"),
        (["claude", "login", "--x"], "jb claude login", "jb account"),
        (["claude", "login", "me"], "jb claude login me", "jb account"),
        (["claude"], "jb claude", "jb account"),
        (["chrome-pool", "ls"], "jb chrome-pool ls", "jb pool ls"),
        (["chrome-pool", "prune", "--foo"], "jb chrome-pool prune", "jb pool prune"),
        (
            ["submodule", "checkout", "feat", "-b", "x"],
            "jb submodule checkout feat",
            "jb branch [BRANCH] --container feat",
        ),
        (["submodule", "checkout"], "jb submodule checkout", "jb branch [BRANCH] --container NAME"),
        (["net", "unregister", "foo"], "jb net unregister foo", "jb repo rm"),
        (["net", "unregister", "--prefix", "p"], "jb net unregister", "jb repo rm"),
        (["net", "install"], "jb net install", "jb setup --yes --only timer"),
        (["gui"], "jb gui", "jb dashboard"),
        (["gui", "--foreground"], "jb gui", "jb dashboard"),
    ],
)
def test_removed_path_exits_2_and_names_replacement(argv: list[str], old: str, new: str) -> None:
    result = runner.invoke(app, argv)
    text = _flat(result.output)
    assert result.exit_code == 2, text
    assert f"`{old}` was removed in 2.0; use `{new}`" in text
    assert UPGRADE_URL in text


@pytest.mark.parametrize(
    "argv", [["claudee"], ["submodule", "nonesuch"], ["net", "nonesuch"], ["chrome-poolx"]]
)
def test_a_miss_keeps_the_normal_unknown_command_error(argv: list[str]) -> None:
    result = runner.invoke(app, argv)
    text = _flat(result.output)
    assert result.exit_code == 2
    assert "No such command" in text
    assert "was removed in 2.0" not in text


def _resolve(path: tuple[str, ...]) -> Command | None:
    command: Command | None = typer.main.get_command(app)
    for word in path:
        commands = getattr(command, "commands", None)
        if commands is None or word not in commands:
            return None
        command = commands[word]
    return command


_PATH_RE = re.compile(r"`jb ((?:[a-z][a-z-]*)(?: [a-z][a-z-]*)*)")


@pytest.mark.parametrize(
    "argv",
    [
        ["claude", "ls"],
        ["claude", "use", "alice"],
        ["claude", "group", "ls"],
        ["claude", "login"],
        ["claude", "nonesuch", "x"],
        ["chrome-pool", "prune"],
        ["submodule", "checkout", "feat"],
        ["net", "unregister", "foo"],
        ["net", "install"],
        ["gui"],
    ],
)
def test_every_suggested_command_in_a_message_resolves(argv: list[str]) -> None:
    text = _flat(runner.invoke(app, argv).output)
    suggestion = text.split("; use ", 1)[1].split(" See ", 1)[0]
    for chunk in re.findall(r"`([^`]+)`", suggestion):
        words = [w for w in chunk.split()[1:] if not w.startswith(("-", "["))]
        # Walk down while words are subcommands; the rest must be arguments.
        command: Command | None = typer.main.get_command(app)
        walked = 0
        for word in words:
            commands = getattr(command, "commands", None)
            if commands is None or word not in commands:
                break
            command = commands[word]
            walked += 1
        assert command is not None
        assert walked >= 1, chunk
        if not hasattr(command, "commands"):
            continue
        # A group with leftover words means a word was copied that is no command.
        assert walked == len(words), chunk


def test_table_is_not_empty() -> None:
    assert removed_commands.REMOVED_COMMANDS


@pytest.mark.parametrize("old", sorted(removed_commands.REMOVED_COMMANDS))
def test_every_replacement_resolves_to_a_real_command(old: tuple[str, ...]) -> None:
    replacement = removed_commands.REMOVED_COMMANDS[old]
    assert _resolve(replacement.command) is not None, replacement


@pytest.mark.parametrize("old", sorted(removed_commands.REMOVED_COMMANDS))
def test_no_table_key_is_still_a_registered_command(old: tuple[str, ...]) -> None:
    assert _resolve(old) is None, old


def test_removed_flags_are_plain_unknown_options() -> None:
    for argv in (
        ["dashboard", "--interval", "2"],
        ["dashboard", "-i", "2"],
        ["dashboard", "--git-interval", "2"],
        ["dashboard", "--no-git"],
        ["tui", "--interval", "2"],
        ["remote", "ssh", "serve", "--shell"],
        ["remote", "ssh", "serve", "--no-shell"],
        ["new", "--claude-group", "g"],
    ):
        result = runner.invoke(app, argv)
        assert result.exit_code == 2, argv
        assert "No such option" in _flat(result.output), argv


def test_kept_aliases_still_exist() -> None:
    assert _resolve(("list",)) is not None
    assert _resolve(("egress",)) is not None
    push = _resolve(("pr", "push"))
    assert push is not None
    assert any("--no-draft" in p.opts for p in push.params if hasattr(p, "opts"))


def test_group_entries_match_on_prefix() -> None:
    hit = removed_commands.lookup(("claude", "group", "ls"))
    assert hit is not None
    assert hit[0] == ("claude",)
    assert removed_commands.lookup(("net", "migrate")) is None


def test_gui_names_both_dashboards() -> None:
    result = runner.invoke(app, ["gui"])
    text = _flat(result.output)
    assert result.exit_code == 2, text
    assert "use `jb dashboard` or `jb serve`" in text


@pytest.mark.parametrize("argv", [["dashboard", "--gui"], ["dashboard", "--foreground"]])
def test_dashboard_has_no_gui_flags(argv: list[str]) -> None:
    result = runner.invoke(app, argv)
    assert result.exit_code == 2
    assert "No such option" in _flat(result.output)
