"""The shared inbox-waiter classification: which background jobs are only the follower."""

from __future__ import annotations

from pathlib import Path

import pytest

from jailbee.inbox_waiters import settle_state, statusline, waiter_shell

HOME = Path("/home/dev")
FOLLOWER = ["/opt/jailbee/venv/bin/python", "-P", "-m", "jailbee.container_main", "inbox", "follow"]
# The wrapper Claude Code's Monitor tool runs the follower under (2.1.330).
WRAPPER = [
    "/bin/bash",
    "-c",
    "source /home/dev/.claude/shell-snapshots/snapshot-bash-1795467655565-mv64l7.sh"
    " 2>/dev/null || true && \\builtin shopt -u extglob 2>/dev/null || true && "
    "{ \\builtin unalias -- 'which'; \\builtin unset -f -- 'which'; } >/dev/null 2>&1 || true"
    " && eval 'jailbee inbox follow' < /dev/null && pwd -P >| /tmp/claude-ab19-cwd",
]


def test_follower_only_is_idle() -> None:
    assert settle_state("shell", [FOLLOWER], home=HOME) == "idle"


def test_wrapper_around_follower_is_idle() -> None:
    assert settle_state("shell", [WRAPPER, FOLLOWER], home=HOME) == "idle"


def test_follower_and_dev_server_stays_shell() -> None:
    assert settle_state("shell", [FOLLOWER, ["npm", "run", "dev"]], home=HOME) == "shell"


@pytest.mark.parametrize("other", [["sleep", "600"], ["bash", "-c", "pytest; jailbee inbox wait"]])
def test_any_other_job_stays_shell(other: list[str]) -> None:
    assert settle_state("shell", [WRAPPER, FOLLOWER, other], home=HOME) == "shell"


def test_no_children_keeps_claudes_state() -> None:
    assert settle_state("shell", [], home=HOME) == "shell"
    assert settle_state("idle", [], home=HOME) == "idle"


@pytest.mark.parametrize("state", ["busy", "waiting", "idle", "odd"])
def test_other_states_are_untouched(state: str) -> None:
    assert settle_state(state, [FOLLOWER], home=HOME) == state


def test_snapshot_outside_home_is_not_trusted() -> None:
    assert settle_state("shell", [WRAPPER, FOLLOWER], home=Path("/home/other")) == "shell"


# Claude Code 2.1.345 adds an LD_LIBRARY_PATH sanitizer `eval` to the prelude (#257).
CAPTURED_WRAPPER = (
    (Path(__file__).parent / "fixtures" / "claude_monitor_wrapper_2_1_345.argv")
    .read_bytes()
    .rstrip(b"\0")
    .decode()
    .split("\0")
)


def test_captured_sanitizing_wrapper_around_follower_is_idle() -> None:
    assert settle_state("shell", [CAPTURED_WRAPPER, FOLLOWER], home=HOME) == "idle"


def test_sanitizing_wrapper_with_altered_eval_stays_shell() -> None:
    altered = [*CAPTURED_WRAPPER[:2], CAPTURED_WRAPPER[2].replace("/dev/null/none", "/tmp/x")]
    assert settle_state("shell", [altered, FOLLOWER], home=HOME) == "shell"


# Bash-tool argv captured from /proc on 2.1.352, replacing only the eval payload.
BASH_WRAPPER = (
    (Path(__file__).parent / "fixtures" / "claude_bash_wrapper_2_1_352.argv")
    .read_bytes()
    .rstrip(b"\0")
    .decode()
    .split("\0")
)


@pytest.mark.parametrize("subcommand", ["follow", "wait --timeout none"])
@pytest.mark.parametrize("guard_hash", ["12fbd7e74df64398ae219001dbf28100", "a" * 32])
def test_captured_rm_guard_wrapper_around_waiter(subcommand: str, guard_hash: str) -> None:
    script = BASH_WRAPPER[2].replace("inbox follow", f"inbox {subcommand}")
    script = script.replace("12fbd7e74df64398ae219001dbf28100", guard_hash)
    assert waiter_shell([*BASH_WRAPPER[:2], script], HOME)


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (" -s checkhash;", " -s checkhash; make deploy;"),
        ("|| :; } && eval 'jailbee", "|| :; }; eval 'jailbee"),
        ("-cwd", "-cwd; make deploy"),
        ('"${PATH:+:$PATH}"', '/other"${PATH:+:$PATH}"'),
        (
            "rm-guard/12fbd7e74df64398ae219001dbf28100/rm -f",
            "rm-guard/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa/rm -f",
        ),
    ],
)
def test_rm_guard_wrapper_requires_the_exact_block_and_no_extra_work(
    before: str, after: str
) -> None:
    assert before in BASH_WRAPPER[2]
    altered = BASH_WRAPPER[2].replace(before, after)
    assert not waiter_shell([*BASH_WRAPPER[:2], altered], HOME)


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        (["/bin/sh", "-c", "jailbee hook statusline"], True),
        (["python3", "-P", "-m", "jailbee.container_main", "hook", "statusline"], True),
        (["/usr/local/bin/jailbee", "hook", "statusline"], True),
        (["/bin/sh", "-c", "jailbee hook statusline; make"], False),
        (["/bin/sh", "-c", "jailbee hook statusline", "x"], False),
        (["python3", "-m", "jailbee", "hook", "statusline"], False),
        (["jailbee", "hook", "statusline", "x"], False),
        ([], False),
    ],
)
def test_only_the_exact_statusline_command_is_recognised(argv, expected) -> None:
    assert statusline(argv) is expected
