"""Pure argv construction and completion for dashboard command input."""

from __future__ import annotations

import shlex
from collections.abc import Sequence
from typing import Literal

from typer._click.core import ParameterSource

from jailbee.config.models_remote import RemotePolicy, RemoteTransport
from jailbee.remote_ssh import router
from jailbee.remote_ssh.router import RouteError

# Where a dashboard runs: ``none`` is the local keyboard, ``ssh`` and ``web`` are
# remote transports, each checked against that transport's own `RemotePolicy`.
Transport = RemoteTransport | Literal["none"]


def requests_help(argv: Sequence[str]) -> bool:
    """Whether a help option occurs before the opaque argument payload."""
    options = argv[: argv.index("--")] if "--" in argv else argv
    return "--help" in options or "-h" in options


def dashboard_action_argv(verb: str, name: str, *, force: bool = False) -> list[str]:
    """Build canonical user-visible argv for one dashboard container action."""
    if verb.startswith("merge-from:"):
        return ["git", "merge", verb.removeprefix("merge-from:"), "--into", name, "--confirm"]
    if verb.startswith("merge-into:"):
        return ["git", "merge", name, "--into", verb.removeprefix("merge-into:"), "--confirm"]
    return [*verb.split(), name, *(["--force"] if force else [])]


# Only these leaf positionals are unambiguously a container selector/source.
# In particular, branch-creating commands and multi-container commands are
# intentionally absent.
_CONTAINER_POSITIONALS: dict[str, str] = {
    "shell": "name",
    "tmux": "name",
    "git diff": "name",
    "pr bind": "name",
    "pr unbind": "name",
    "merge": "sources",
    "git merge": "sources",
}


def remote_unlocks(policy: RemotePolicy | None, transport: Transport) -> router.RemoteUnlocks:
    """The unlock switches of ``policy`` for ``transport`` (refusals name it)."""
    if policy is None or transport == "none":
        return router.RemoteUnlocks()
    return router.RemoteUnlocks.of(policy, transport=transport)


def _approved_outbox_policy_argv(argv: Sequence[str]) -> Sequence[str]:
    """Exempt only the exact revision-pinned apply the Outbox controller builds."""
    from jailbee.dashboard.outbox import outbox_apply_argv

    args = list(argv)
    if len(args) >= 7 and args[:2] == ["outbox", "apply"]:
        _, _, name, proposal, _, revision, *_ = args
        if (
            revision
            and all(value and not value.startswith("-") for value in (name, proposal, revision))
            and args
            == outbox_apply_argv(
                name,
                proposal,
                revision,
                yes=True,
                draft="--draft" in args[7:],
                foreign="--foreign" in args[7:],
            )
        ):
            return [*args[:6], *args[7:]]
    return argv


def check_dashboard_command(
    argv: Sequence[str],
    policy: RemotePolicy | None,
    *,
    transport: Transport,
    excluded_prefixes: frozenset[str] | None = None,
    approved_outbox: bool = False,
) -> None:
    """Refuse dashboard-launched remote commands outside the transport's policy.

    ``none`` is local and always passes; ``ssh`` and ``web`` are checked against
    ``policy``, which must be that transport's `RemotePolicy`.
    """
    if transport == "none":
        return
    if policy is None:
        raise RouteError(f"remote {transport} dashboard has no server policy")
    from jailbee.remote_ssh.repo_scope import RemoteRepoScope, scope_for_session

    excluded = scope_for_session().excluded if excluded_prefixes is None else excluded_prefixes
    router.policy_allows(
        _approved_outbox_policy_argv(argv) if transport == "web" and approved_outbox else argv,
        policy.commands,
        restrict_host=policy.restrict_host,
        scope=RemoteRepoScope(excluded | frozenset(policy.excluded_repos)),
        unlocks=remote_unlocks(policy, transport),
    )


def refusal_reason(
    argv: Sequence[str],
    policy: RemotePolicy | None,
    *,
    transport: Transport,
    excluded_prefixes: frozenset[str] | None = None,
) -> str | None:
    """Why the transport's policy refuses ``argv``, worded for a disabled menu leaf.

    ``None`` when :func:`check_dashboard_command` passes. A host command that a
    ``remote.<transport>`` switch would unlock names that switch, e.g.
    "disabled for remote use: remote.web.network is off"; a command refused only
    because repository exclusions are active says so. Both are read from the
    router's error type, not its text.
    """
    try:
        check_dashboard_command(
            argv, policy, transport=transport, excluded_prefixes=excluded_prefixes
        )
    except router.RepoScopeRouteError:
        return "unavailable while repositories are hidden from this session"
    except router.HostCommandRouteError as error:
        try:
            path = router.command_path(argv)
        except RouteError:
            path = ""
        if path in router.network_widening_commands():
            return f"disabled for remote use: remote.{transport}.network is off"
        if path in router.mount_commands():
            return f"disabled for remote use: remote.{transport}.mounts is off"
        if path == "repo rm":
            return f"disabled for remote use: remote.{transport}.repo_remove is off"
        if path in router.credential_group_commands():
            return f"disabled for remote use: remote.{transport}.credential_groups is off"
        return f"disabled for remote use: {error}"
    except RouteError as error:
        return f"disabled for remote use: {error}"
    return None


def permitted(argv: Sequence[str], policy: RemotePolicy | None, *, transport: Transport) -> bool:
    """Whether the dashboard may run ``jailbee <argv>`` under the transport's policy.

    The visibility twin of :func:`check_dashboard_command`: a dashboard entry
    is offered exactly when its command would pass, so a session never sees an
    entry that can only fail. Always true locally (``transport`` is ``none``).
    """
    try:
        check_dashboard_command(argv, policy, transport=transport)
    except RouteError:
        return False
    return True


def command_argv(text: str, selected_container: str | None) -> list[str]:
    """Parse command text as argv and fill a safe omitted container positional."""
    try:
        argv = shlex.split(text)
    except ValueError as error:
        raise ValueError(f"cannot parse command: {error}") from error
    if not argv:
        raise ValueError("command cannot be empty")
    try:
        typed, command = router.command_leaf(argv)
    except RouteError:
        # Locally, unknown well-formed commands belong to Click's own error
        # formatter. Remote callers still fail closed in check_dashboard_command.
        return argv
    positional = _CONTAINER_POSITIONALS.get(typed)
    if selected_container is None or positional is None:
        return argv
    context = command.make_context(
        typed.split()[-1], argv[len(typed.split()) :], resilient_parsing=True
    )
    with context:
        if context.get_parameter_source(positional) is ParameterSource.DEFAULT:
            argv.append(selected_container)
    return argv


def apply_completion(text: str, candidate: str) -> str:
    """Replace only the current quote-aware token, retaining its command prefix."""
    quote: str | None = None
    escaped = False
    token_start = 0
    for index, char in enumerate(text):
        if escaped:
            escaped = False
        elif char == "\\" and quote != "'":
            escaped = True
        elif quote:
            if char == quote:
                quote = None
        elif char in ("'", '"'):
            quote = char
            if token_start == 0 or text[index - 1].isspace():
                token_start = index
        elif char.isspace():
            token_start = index + 1
    current = text[token_start:]
    opening = current[0] if current[:1] in ("'", '"') else ""
    value = candidate
    if opening:
        closing = quote is not None or current.endswith(opening)
        value = candidate.replace(opening, "\\" + opening) + (opening if closing else "")
        value = opening + value
    elif any(char.isspace() for char in candidate):
        value = shlex.quote(candidate)
    return text[:token_start] + value


def insert_options_before_separator(argv: list[str], options: Sequence[str]) -> list[str]:
    """Insert injected CLI options before `--`, where Click can still parse them."""
    result = list(argv)
    index = result.index("--") if "--" in result else len(result)
    result[index:index] = options
    return result


def _partial_words(text: str) -> tuple[list[str], str]:
    """Split completed words from the current fragment, tolerating open quotes."""
    words: list[str] = []
    token: list[str] = []
    quote: str | None = None
    escaped = False
    ended_with_separator = False
    for char in text:
        if escaped:
            token.append(char)
            escaped = False
            ended_with_separator = False
        elif char == "\\" and quote != "'":
            escaped = True
            ended_with_separator = False
        elif quote is not None:
            if char == quote:
                quote = None
            else:
                token.append(char)
            ended_with_separator = False
        elif char in ("'", '"'):
            quote = char
            ended_with_separator = False
        elif char.isspace():
            if token:
                words.append("".join(token))
                token.clear()
            ended_with_separator = True
        else:
            token.append(char)
            ended_with_separator = False
    if escaped:
        token.append("\\")
    if ended_with_separator and quote is None:
        return words, ""
    return words, "".join(token)


def completion_candidates(
    text: str,
    containers: Sequence[str],
    allowed_paths: frozenset[str] | None = None,
    *,
    restrict_host: bool = False,
    unlocks: router.RemoteUnlocks = router.NO_UNLOCKS,
) -> tuple[str, ...]:
    """Complete cached command paths, Click options, or selected-repo containers."""
    words, fragment = _partial_words(text)
    paths = set(router.known_command_paths())
    aliases = router.known_command_aliases()
    paths.update(aliases)
    candidates: set[str] = set()
    for path in paths:
        canonical = aliases.get(path, path)
        if allowed_paths is not None and canonical not in allowed_paths:
            continue
        if restrict_host and router.is_host_command(canonical, unlocks=unlocks):
            continue
        pieces = path.split()
        prefix_words = words
        if pieces[: len(prefix_words)] != prefix_words:
            continue
        next_piece = pieces[len(prefix_words)] if len(pieces) > len(prefix_words) else ""
        if next_piece.startswith(fragment):
            candidates.add(" ".join((*prefix_words, next_piece)))
        if not words and len(pieces) > 1 and pieces[0].startswith(fragment):
            candidates.add(pieces[0])

    try:
        typed, command = router.command_leaf(words)
    except ValueError:
        typed = ""
        command = None
    permitted = False
    if command is not None:
        canonical = router.command_path(words)
        permitted = allowed_paths is None or canonical in allowed_paths
    if command is not None and permitted:
        for param in command.params:
            for option in param.opts:
                if not option.startswith("-") or not option.startswith(fragment):
                    continue
                if restrict_host:
                    probe = [*typed.split(), option]
                    if not getattr(param, "is_flag", False):
                        probe.append("/tmp/host-path")
                    try:
                        router.check_arguments(probe)
                    except RouteError:
                        continue
                candidates.add(option)
        positional = _CONTAINER_POSITIONALS.get(typed)
        if positional is not None and not fragment.startswith("-"):
            candidates.update(name for name in containers if name.startswith(fragment))
    return tuple(sorted(candidates))
