"""Retired command paths: a hit in the removed-command table exits 2 and names the replacement."""

import pytest
import typer.main
from typer._click import Command
from typer.testing import CliRunner

from jailbee import removed_commands
from jailbee.cli import app

runner = CliRunner()

UPGRADE_URL = "https://jailbee.gisgro.io/docs/upgrading-to-2.0/"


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
        (["claude", "login", "--x"], "jb claude login", "jb account login"),
        (["claude"], "jb claude", "jb account"),
        (["chrome-pool", "ls"], "jb chrome-pool ls", "jb pool ls"),
        (["chrome-pool", "prune", "--foo"], "jb chrome-pool prune", "jb pool prune"),
        (["submodule", "checkout", "feat"], "jb submodule checkout feat", "jb branch feat"),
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
