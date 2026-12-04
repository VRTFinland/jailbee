"""Rich-based output helpers."""

from __future__ import annotations

import os
import string
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from rich.console import Console
from rich.text import Text

if TYPE_CHECKING:
    from rich.status import Status

    from jailbee.accounts.adapters.base import AccountAdapter
    from jailbee.accounts.models import Slot
    from jailbee.config import Config
    from jailbee.destroy_guard import RiskSummary
    from jailbee.incus import Incus
    from jailbee.lifecycle import ContainerInfo
    from jailbee.prompting import Option
    from jailbee.submodule_pr import SubCandidate, SubmodulePrPlan
    from jailbee.sync import BridgePlan, RefSummary

console = Console()
err_console = Console(stderr=True, style="bold red")
hint_console = Console(stderr=True)

#: Names a file that every warning and error line appends its kind to. Set by
#: a caller that runs jailbee as a child and wants to know whether it warned:
#: the dashboard keeps a command's output on screen only then.
DIAGNOSTICS_ENV = "JAILBEE_DIAGNOSTICS_FILE"
DIAGNOSTIC_TEXT_ENV = "JAILBEE_DIAGNOSTIC_TEXT_FILE"


def _record_diagnostic(kind: Literal["warn", "error"]) -> None:
    """Append ``kind`` to the :data:`DIAGNOSTICS_ENV` file, if one is named.

    Best effort: the line itself has already been printed, and a file that
    cannot be written must not turn a warning into a crash.
    """
    path = os.environ.get(DIAGNOSTICS_ENV)
    if not path:
        return
    try:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(f"{kind}\n")
    except OSError:
        pass


def format_elapsed(seconds: float) -> str:
    """`90.4` -> `1m30s`, `9.2` -> `9s`."""
    minutes, secs = divmod(int(seconds), 60)
    return f"{minutes}m{secs:02d}s" if minutes else f"{secs}s"


#: Below this many seconds an elapsed counter is flicker rather than
#: information. Shared with `cli`'s live doctor row so both hide it alike.
SHOW_ELAPSED_AFTER_SECONDS = 5.0


class ElapsedStatus:
    """The live line driven by :func:`status_with_elapsed`.

    ``update`` switches to a new step and restarts the clock, so the number
    on screen always answers "how long has *this* been going", not "how long
    since the command started".
    """

    def __init__(self, status: Status, message: str) -> None:
        self._status = status
        self._lock = threading.Lock()
        self._message = message
        self._started = time.monotonic()

    def update(self, message: str) -> None:
        with self._lock:
            self._message = message
            self._started = time.monotonic()
        self.refresh()

    def relabel(self, message: str) -> None:
        """Change the current step's text; unlike ``update``, keep its clock.

        For progress within one step, which arrives far more often than steps
        change.
        """
        with self._lock:
            self._message = message
        self.refresh()

    def refresh(self) -> None:
        """Re-render with the current elapsed time. Called from the ticker."""
        with self._lock:
            message, started = self._message, self._started
        elapsed = time.monotonic() - started
        suffix = f" — {format_elapsed(elapsed)}" if elapsed >= SHOW_ELAPSED_AFTER_SECONDS else ""
        self._status.update(f"⏳ {message}…{suffix}")


@contextmanager
def status_with_elapsed(message: str) -> Iterator[ElapsedStatus]:
    """A spinner that also counts, for steps with no progress to report.

    Rich's spinner animates by itself, which answers "is it alive?" but not
    "how long have I been waiting?" — the question that matters when a step
    can legitimately run for ten minutes (a golden-image provision, an apt
    run inside the registry mirror). A daemon thread relabels the line once
    a second; callers only ever touch `update`.
    """
    stop = threading.Event()
    with console.status(f"⏳ {message}…") as status:
        handle = ElapsedStatus(status, message)

        def tick() -> None:
            while not stop.wait(1.0):
                handle.refresh()

        ticker = threading.Thread(target=tick, daemon=True, name="jailbee-status-elapsed")
        ticker.start()
        try:
            yield handle
        finally:
            stop.set()
            ticker.join(timeout=2.0)


def info(msg: str) -> None:
    console.print(msg)


def info_plain(msg: str) -> None:
    """Like `info`, but the body is never reinterpreted as Rich markup.

    The `warn` / `warn_plain` hazard, on the info path: a `jailbee git fetch`
    placement line embeds a submodule's filesystem path
    (`SubBranchPlacement.path`), which has no git ref-format restriction — a
    submodule directory named ``vendor[legacy]`` has its ``[legacy]`` read as
    a style tag and *silently deleted* by `info`'s Rich markup parsing.
    Highlighting is off too, so Rich doesn't recolour paths or numbers inside
    the body.

    `info` has no styled marker, so the body here is the whole message.
    """
    console.print(Text(msg), highlight=False)


def success(msg: str) -> None:
    console.print(f"[green]✓[/green] {msg}")


def success_plain(msg: str) -> None:
    """Like `success`, but the body is never reinterpreted as Rich markup.

    The `warn` / `warn_plain` hazard, on the success path: a port-forward
    endpoint's bracketed IPv6 display (``[fd00::1]:5037``) is read as a style
    tag and *silently deleted*, so a `jailbee port to-container`/`to-host`
    success line reports connecting to ``:5037`` instead of the real address.
    Highlighting is off too, so Rich doesn't recolour paths or numbers inside
    the body.

    Only the ``✓`` marker is styled; the body is emitted verbatim.
    """
    console.print(Text.assemble(("✓ ", "green"), msg), highlight=False)


def warn(msg: str) -> None:
    console.print(f"[yellow]⚠[/yellow] {msg}")
    _record_diagnostic("warn")


def warn_plain(msg: str, *, stderr: bool = False) -> None:
    """Like `warn`, but the body is never reinterpreted as Rich markup.

    For warnings whose text embeds data that legitimately contains square
    brackets: trigger-qualified autostart step names (``on_create[build]``),
    branch names (``feat/[wip]``), pydantic v2 error detail
    (``[type=int_parsing, input_value=...]``). `warn` runs the message through
    Rich's markup parser, which reads those as style tags and *silently
    deletes* them. Same hazard and same remedy as `render_bridge_plan` and its
    ``markup=False`` call site.

    Only the ``⚠`` marker is styled; the body is emitted verbatim, with
    highlighting off so Rich doesn't recolour paths or numbers inside it.
    Set `stderr` for warnings accompanying machine-readable stdout.
    """
    output_console = hint_console if stderr else console
    output_console.print(Text.assemble(("⚠ ", "yellow"), msg), highlight=False)
    _record_diagnostic("warn")


def hint(lines: Sequence[str]) -> None:
    """Print an advisory block on stderr, marking only its first line.

    stderr rather than stdout because hints share a terminal with output that
    is parsed by scripts — `jailbee ls`'s table, `--format json`. `err_console`
    is unsuitable: it is styled `bold red`, which is for failures.

    Bodies are emitted as `Text`, never as Rich markup, so a reason
    containing square brackets survives verbatim — the same reason
    `warn_plain` exists alongside `warn`.
    """
    if not lines:
        return
    hint_console.print(Text.assemble(("⚠ ", "yellow"), lines[0]), highlight=False)
    for line in lines[1:]:
        hint_console.print(Text(line), highlight=False)
    _record_diagnostic("warn")


def error(msg: str) -> None:
    err_console.print(f"✗ {msg}")
    _record_diagnostic("error")


def error_plain(msg: str) -> None:
    """Like `error`, but the body is never reinterpreted as Rich markup.

    The `warn` / `warn_plain` hazard, on the error path: a message carrying
    square brackets — a pip extra (``jailbee[ssh]``), a bracketed container
    name in a batch summary — has them read as style tags and *silently
    deleted*, so the user is told to install ``'jailbee'`` or sees which
    container failed replaced by nothing. Highlighting is off too, so Rich
    doesn't recolour paths or numbers inside the body.

    The console's own ``bold red`` style still applies to the whole line.
    """
    err_console.print(Text(f"✗ {msg}"), highlight=False)
    path = os.environ.get(DIAGNOSTIC_TEXT_ENV)
    if path:
        try:
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(msg + "\n")
        except OSError:
            pass
    _record_diagnostic("error")


ConfirmFn = Callable[[str], bool]


def default_confirm(msg: str) -> bool:
    """Ask the user a yes/no question, defaulting to "no".

    The default `ConfirmFn` for modules that need to confirm a destructive or
    privilege-widening action. Callers inject their own in tests and in
    non-interactive contexts (e.g. the detached background worker, which must
    never block on stdin); the callers that use this default check
    `prompting.is_interactive()` first.

    A thin call into `prompting.ask_confirm`: off a terminal it is
    `MissingValue` (exit 2), never a silent "no"; Ctrl-C / Esc is `Cancelled`
    (exit 1), never "no" either, so `run_apply` cannot finish normally having
    skipped half its job.
    """
    from jailbee import prompting

    return prompting.ask_confirm(msg, default=False)


CredentialSide = Literal["group", "repo"]
"""Which of two competing Claude logins the credential group keeps."""


def choose_shared_credential(
    group_dir: Path,
    repo_cred: Path,
    container_prefix: str,
) -> CredentialSide | None:
    """Ask which login a credential group should keep; ``None`` to cancel.

    Reached only from `ClaudeAdapter.prepare_config_home`, and only
    in the one ambiguous case: the group directory and the joining repo both
    already hold a `.credentials.json`. Exactly one can survive — the loser is
    an independent grant that nothing would ever read again — and this is the
    prompt that used to be a hard refusal. That refusal fired on every repo
    but the first on any host that adopted a group after already logging in
    per-repo, and it fired from the middle of `run_apply`, leaving the profiles
    unwritten.

    Returns ``None`` without rendering anything when stdin is not a TTY. The
    caller turns that into the original refusal, so a piped or CI `jailbee
    apply` still fails loudly instead of blocking on a prompt no one can
    answer.

    The printed note names the local `credentials.group: null` opt-out, because
    "keep this repo on its own login" is a *config* answer, not a runtime one:
    it is not offered as a third choice (jailbee does not edit config files),
    so without the note a user who wants neither shared login sees no way out.
    `container_prefix` is there only to make that note copy-pasteable — it is
    the prefix makes the suggested file path copy-pasteable.
    """
    from jailbee import prompting

    if not prompting.is_interactive():
        return None

    # warn_plain, not warn: the body is two filesystem paths, and `warn`
    # would read any square bracket in one as a Rich style tag and silently
    # delete it — leaving the user a path that does not exist.
    warn_plain(
        f"Both the credential group at {group_dir} and this repo "
        f"({repo_cred}) hold a Claude login. Only one can be shared; the "
        f"other becomes unused and is deleted."
    )
    from jailbee.config.local_layer import local_config_path

    hint(
        [
            "To keep this repo on its own login instead, cancel and add it "
            "to its host-local config file:",
            "  credentials:",
            "    group: null",
            f"File: {local_config_path(container_prefix)}",
            "then re-run `jailbee apply`.",
        ]
    )
    # The "cancel" row is an explicit value, not a cancel: it reads as a
    # choice to the caller, and maps to the same None as Ctrl-C does below.
    options = [
        prompting.Option(
            "group",
            f"the group's login ({group_dir.name}) — delete this repo's copy",
            "the group's login",
        ),
        prompting.Option(
            "repo",
            "this repo's login — replaces the group's for every member repo",
            "this repo's login",
        ),
        prompting.Option("cancel", "cancel — change nothing", "cancel"),
    ]
    question = "Which login should the group keep?"
    try:
        side = prompting.choose_one(
            "login",
            options,
            question=question,
            picker=lambda opts: _render_choice(question, opts),
        )
    except prompting.Cancelled:
        return None
    if side == "cancel":
        return None
    # Spelled out rather than `return side`: the answer is typed `Any` by the
    # backend, and narrowing here keeps the Literal return honest.
    assert side in ("group", "repo"), f"unexpected picker answer: {side!r}"
    return "group" if side == "group" else "repo"


def _render_choice(question: str, options: Sequence[Any]) -> Any | None:
    """Render a single-choice question as an arrow-key list; None on Ctrl-C / Esc.

    The renderer behind `prompting.choose_one` for a question whose text is
    not the generic "Select <noun>:". Each option's value is the answer.
    """
    import questionary

    choices = [questionary.Choice(title=o.title, value=o.value) for o in options]
    return questionary.select(question, choices=choices).ask()


def confirm_destroy_risk(
    unknown: Sequence[str],
    summaries: Sequence[RiskSummary],
    *,
    question: str | None = None,
) -> bool:
    """Print what a destroy would discard and ask; return True to proceed.

    Shared "print the summary and confirm" step for every destroy path
    (`jailbee destroy`'s single-name/`--all`/interactive-picker flavors, and
    `jailbee git pull`'s post-merge cleanup) so "risky to destroy" has one
    rendering and one confirmation instead of several that could drift.
    Each caller does its own gather-and-assess (`destroy_guard.assess` needs
    a `ContainerInfo` with a probed `GitStatus`, which differs per caller)
    and hands the results here.

    Returns True immediately when there is nothing to report, so the
    caller's own confirmation stays the only prompt in the common case. A
    container whose git status is unknown still gets a note — silence is
    never rendered as safety. That note's wording comes from
    `destroy_guard.unknown_status_warning` so the dashboards' confirm
    dialog says the same thing about the same container. Never refuses
    outright: the worst outcome is one more prompt.

    With ``question`` (the caller's own "Destroy …?"), the summary is
    printed first and ``question`` is the one prompt, asked whether or not
    anything is at risk — so a caller that has not asked yet never stacks
    its confirmation on top of this one.
    """
    from jailbee import prompting

    lines: list[str] = []
    if unknown:
        from jailbee.destroy_guard import unknown_status_warning

        lines.append(f"⚠ {unknown_status_warning(unknown)}")
    lines.extend(f"⚠ {summary.line}" for summary in summaries)
    if question is None and not summaries:
        # Nothing to ask: the note, if any, is all there is.
        for line in lines:
            warn_plain(line.removeprefix("⚠ "))
        return True
    if question is not None and summaries:
        lines.append("   Destroying loses this.")
    # The summary travels with the question (`detail`): the terminal prints it
    # above, a dashboard shows it in the confirmation itself.
    return prompting.ask_confirm(
        question or "   Destroying loses this. Continue?",
        default=False,
        destructive=True,
        detail="\n".join(lines) or None,
    )


def _choice_base(c: ContainerInfo) -> str:
    """BASE text for picker rows, including a tracking-ref fallback marker."""
    if not c.base_branch:
        return "—"
    if c.git_status is not None and c.git_status.base_source == "tracking":
        return f"{c.base_branch} (tracking)"
    return c.base_branch


def _behind_text(behind_count: str) -> str:
    """The picker's ↓ text: "↓•" when the container lacks the target commit."""
    return "↓•" if behind_count == "•" else behind_count


def _choice_widths(containers: list[ContainerInfo]) -> dict[str, int]:
    # Function-local import: `background` pulls in sqlmodel, and `tui` sits
    # on the `jailbee --help` path, which stays fast deliberately. `lifecycle`
    # also imports `tui`, so a module-level `lifecycle`/`background` import
    # here would risk a circular import too.
    from jailbee import background
    from jailbee.git_status import merge_label

    return {
        "name": max(len(c.shown_name) for c in containers),
        "state": max(len(c.state) for c in containers),
        "net": max(len(c.network or "-") for c in containers),
        "ip": max(len(c.ip or "-") for c in containers),
        "base": max(len(_choice_base(c)) for c in containers),
        "wt": max(len(c.git_status.wt if c.git_status else "—") for c in containers),
        "ahead": max(len(c.git_status.target_diff if c.git_status else "—") for c in containers),
        "count": max(len(_marked(c, "ahead_count")) for c in containers),
        "behind": max(len(_marked(c, "behind_count")) for c in containers),
        "conflict": max(len(merge_label(c.git_status)[0]) for c in containers),
        "job": max(
            len(
                background.job_label_or_empty(
                    c.job_phase, c.job_pid, kind=c.job_kind, live=c.job_live
                )
            )
            for c in containers
        ),
    }


def _marked(c: ContainerInfo, field: str) -> str:
    """A git count as the picker shows it: followed by the sync-target marker."""
    from jailbee.lifecycle import plain_sync_marker

    if c.git_status is None:
        return "—"
    value = getattr(c.git_status, field)
    if field == "behind_count":
        value = _behind_text(value)
    return f"{value} {plain_sync_marker(c.git_status)}".strip()


def _format_choice_title(c: ContainerInfo, widths: dict[str, int]) -> str:
    from jailbee import background
    from jailbee.git_status import merge_label

    base = _choice_base(c)
    if c.git_status is None:
        wt = "—"
        ahead = "—"
        count = "—"
        behind = "—"
    else:
        wt = c.git_status.wt
        ahead = c.git_status.target_diff
        count = _marked(c, "ahead_count")
        behind = _marked(c, "behind_count")
    conflict = merge_label(c.git_status)[0]
    line = (
        f"{c.shown_name:<{widths['name']}}  "
        f"{c.state:<{widths['state']}}  "
        f"{(c.network or '-'):<{widths['net']}}  "
        f"{(c.ip or '-'):<{widths['ip']}}  "
        f"{base:<{widths['base']}}  "
        f"{wt:<{widths['wt']}}  "
        f"{ahead:<{widths['ahead']}}  "
        f"{count:>{widths['count']}}  "
        f"{behind:>{widths['behind']}}  "
        f"{conflict:<{widths['conflict']}}"
    )
    if widths["job"]:
        label = background.job_label_or_empty(
            c.job_phase, c.job_pid, kind=c.job_kind, live=c.job_live
        )
        line += f"  {label:<{widths['job']}}"
    return line


def checkbox(
    message: str,
    choices: Sequence[Any],
    *,
    default: str | None = None,
    validate: Callable[[list[Any]], bool | str] = lambda _a: True,
    qmark: str | None = None,
    pointer: str | None = None,
    style: Any = None,
    initial_choice: Any = None,
    use_arrow_keys: bool = True,
    use_jk_keys: bool = True,
    use_emacs_keys: bool = True,
    use_search_filter: str | bool | None = False,
    instruction: str | None = None,
    show_description: bool = True,
    default_to_pointed: bool = True,
    **kwargs: Any,
) -> list[Any] | None:
    """Multi-select prompt with a single-select fallback on bare Enter.

    Forked from ``questionary.checkbox`` (2.1.1). Behaviour matches the
    upstream prompt except for the Enter key:

    * Space toggles items as usual.
    * If the user presses Enter without ever toggling anything (i.e.
      ``selected_options`` is empty) and ``default_to_pointed`` is True,
      the currently highlighted row is returned as a single-item list.
    * If at least one item has been toggled, Enter returns those
      selections — unchanged from upstream behaviour.

    Returns the selected values, or ``None`` on Ctrl+C / Ctrl+Q.
    """
    from prompt_toolkit.application import Application
    from prompt_toolkit.formatted_text import FormattedText
    from prompt_toolkit.key_binding import KeyBindings
    from prompt_toolkit.keys import Keys
    from prompt_toolkit.styles import Style
    from questionary import utils
    from questionary.constants import (
        DEFAULT_QUESTION_PREFIX,
        DEFAULT_SELECTED_POINTER,
        INVALID_INPUT,
    )
    from questionary.prompts import common
    from questionary.prompts.common import InquirerControl, Separator
    from questionary.question import Question
    from questionary.styles import merge_styles_default

    if qmark is None:
        qmark = DEFAULT_QUESTION_PREFIX
    if pointer is None:
        pointer = DEFAULT_SELECTED_POINTER

    if not (use_arrow_keys or use_jk_keys or use_emacs_keys):
        raise ValueError(
            "Some option to move the selection is required. Arrow keys or j/k or Emacs keys."
        )
    if use_jk_keys and use_search_filter:
        raise ValueError(
            "Cannot use j/k keys with prefix filter search, since j/k can be part of the prefix."
        )
    if not callable(validate):
        raise ValueError("validate must be callable")

    merged_style = merge_styles_default([Style([("bottom-toolbar", "noreverse")]), style])

    ic = InquirerControl(
        choices,
        default,
        pointer=pointer,
        initial_choice=initial_choice,
        show_description=show_description,
    )

    def get_prompt_tokens() -> list[tuple[str, str]]:
        tokens: list[tuple[str, str]] = []
        tokens.append(("class:qmark", qmark))
        tokens.append(("class:question", f" {message} "))

        if ic.is_answered:
            nbr_selected = len(ic.selected_options)
            if nbr_selected == 0:
                tokens.append(("class:answer", "done"))
            elif nbr_selected == 1:
                title = ic.get_selected_values()[0].title
                if isinstance(title, list):
                    tokens.append(
                        (
                            "class:answer",
                            "".join([t[1] for t in title]),
                        )
                    )
                else:
                    tokens.append(("class:answer", f"[{title}]"))
            else:
                tokens.append(("class:answer", f"done ({nbr_selected} selections)"))
        else:
            if instruction is not None:
                tokens.append(("class:instruction", instruction))
            else:
                hint_enter = "<enter> on highlighted, " if default_to_pointed else ""
                tokens.append(
                    (
                        "class:instruction",
                        "(Use arrow keys to move, "
                        f"{hint_enter}"
                        "<space> to select, "
                        f"<{'ctrl-a' if use_search_filter else 'a'}> to toggle, "
                        f"<{'ctrl-a' if use_search_filter else 'i'}> to invert"
                        f"{', type to filter' if use_search_filter else ''})",
                    )
                )
        return tokens

    def get_selected_values() -> list[Any]:
        return [c.value for c in ic.get_selected_values()]

    def perform_validation(selected_values: list[Any]) -> bool:
        verdict = validate(selected_values)
        valid = verdict is True
        error_message: FormattedText | None = None
        if not valid:
            if verdict is False:
                error_text = INVALID_INPUT
            else:
                error_text = str(verdict)
            error_message = FormattedText([("class:validation-toolbar", error_text)])
        # InquirerControl.error_message is untyped in questionary (set to None in
        # __init__), so mypy infers it as None. Mirrors the upstream cast in
        # questionary.prompts.checkbox.
        ic.error_message = (
            error_message if not valid and ic.submission_attempted else None  # type: ignore[assignment]
        )
        return valid

    layout = common.create_inquirer_layout(ic, get_prompt_tokens, **kwargs)

    bindings = KeyBindings()

    @bindings.add(Keys.ControlQ, eager=True)
    @bindings.add(Keys.ControlC, eager=True)
    def _quit(event: Any) -> None:
        event.app.exit(exception=KeyboardInterrupt, style="class:aborting")

    @bindings.add(" ", eager=True)
    def _toggle(_event: Any) -> None:
        pointed_choice = ic.get_pointed_at().value
        if pointed_choice in ic.selected_options:
            ic.selected_options.remove(pointed_choice)
        else:
            ic.selected_options.append(pointed_choice)
        perform_validation(get_selected_values())

    @bindings.add(Keys.ControlI if use_search_filter else "i", eager=True)
    def _invert(_event: Any) -> None:
        inverted_selection = [
            c.value
            for c in ic.choices
            if not isinstance(c, Separator)
            and c.value not in ic.selected_options
            and not c.disabled
        ]
        ic.selected_options = inverted_selection
        perform_validation(get_selected_values())

    @bindings.add(Keys.ControlA if use_search_filter else "a", eager=True)
    def _all(_event: Any) -> None:
        all_selected = True
        for c in ic.choices:
            if (
                not isinstance(c, Separator)
                and c.value not in ic.selected_options
                and not c.disabled
            ):
                ic.selected_options.append(c.value)
                all_selected = False
        if all_selected:
            ic.selected_options = []
        perform_validation(get_selected_values())

    def move_cursor_down(_event: Any) -> None:
        ic.select_next()
        while not ic.is_selection_valid():
            ic.select_next()

    def move_cursor_up(_event: Any) -> None:
        ic.select_previous()
        while not ic.is_selection_valid():
            ic.select_previous()

    if use_search_filter:

        def _search_filter(event: Any) -> None:
            ic.add_search_character(event.key_sequence[0].key)

        for character in string.printable:
            if character in string.whitespace:
                continue
            bindings.add(character, eager=True)(_search_filter)
        bindings.add(Keys.Backspace, eager=True)(_search_filter)

    if use_arrow_keys:
        bindings.add(Keys.Down, eager=True)(move_cursor_down)
        bindings.add(Keys.Up, eager=True)(move_cursor_up)
    if use_jk_keys:
        bindings.add("j", eager=True)(move_cursor_down)
        bindings.add("k", eager=True)(move_cursor_up)
    if use_emacs_keys:
        bindings.add(Keys.ControlN, eager=True)(move_cursor_down)
        bindings.add(Keys.ControlP, eager=True)(move_cursor_up)

    @bindings.add(Keys.ControlM, eager=True)
    def _set_answer(event: Any) -> None:
        # Fallback to pointed-at row when no item has been toggled with space.
        # This lets users single-select by just moving with arrows and hitting Enter.
        if default_to_pointed and not ic.selected_options:
            pointed = ic.get_pointed_at()
            if pointed is not None and not getattr(pointed, "disabled", False):
                ic.selected_options.append(pointed.value)

        selected_values = get_selected_values()
        ic.submission_attempted = True
        if perform_validation(selected_values):
            ic.is_answered = True
            event.app.exit(result=selected_values)

    @bindings.add(Keys.Any)
    def _other(_event: Any) -> None:
        """Disallow inserting other text."""

    question = Question(
        Application(
            layout=layout,
            key_bindings=bindings,
            style=merged_style,
            **utils.used_kwargs(kwargs, Application.__init__),
        )
    )
    result = question.ask()
    if result is None:
        return None
    return list(result)


def container_options(containers: Sequence[ContainerInfo]) -> list[Option[str]]:
    """Prompt options for `containers`: the value is the full name and the title
    is the table row `pick_container` draws, so a dashboard lists what a terminal
    lists. Pair with `pick_container` as the `picker=`."""
    from jailbee import prompting

    if not containers:
        return []
    widths = _choice_widths(list(containers))
    return [
        prompting.Option(c.name, _format_choice_title(c, widths), c.display_name)
        for c in containers
    ]


def pick_container(
    containers: list[ContainerInfo], *, message: str = "Select a container:"
) -> str | None:
    """Interactive arrow-key picker for managed containers.

    Returns the chosen container's name, or None if the user cancels
    (Ctrl+C / ESC). Caller is responsible for the TTY check — this
    function unconditionally renders the picker.

    `message` lets a caller name what it is picking *for*. The default keeps
    every general-purpose call site unchanged; `jailbee git merge` runs this
    picker twice in one command (source, then target), where a generic
    question cannot tell the two prompts apart.
    """
    import questionary

    widths = _choice_widths(containers)
    choices = [
        questionary.Choice(title=_format_choice_title(c, widths), value=c.name) for c in containers
    ]
    result = questionary.select(
        message,
        choices=choices,
        use_shortcuts=True,
    ).ask()
    if result is None:
        return None
    return str(result)


# A unique object, never `None` and never a string: questionary falls back to a
# Choice's *title* when its value is None, so a `value=None` cancel row would
# answer the label text and be used as a submodule path. Same hazard the
# credential picker documents above.
_CANCEL_SUBMODULE = object()


def pick_submodule(candidates: list[SubCandidate]) -> str | None:
    """Interactive arrow-key picker over a container's submodules.

    Offers every submodule, not only the ones ahead of their base: a submodule
    with nothing to publish is still a legitimate target (`jailbee submodule
    pr` accepts an explicit path regardless), and hiding it would force the
    user to retype the command. The caller orders the list — see
    `submodule_pr.order_candidates` — and does the TTY check, exactly as for
    `pick_container`.

    Returns the chosen submodule's path, or None if the user cancels.
    """
    import questionary

    from jailbee.submodule_pr import describe_candidate

    width = max((len(c.path) for c in candidates), default=0)
    choices = [
        questionary.Choice(title=describe_candidate(c, width=width), value=c.path)
        for c in candidates
    ]
    choices.append(questionary.Choice(title="cancel — open no PR", value=_CANCEL_SUBMODULE))
    result = questionary.select(
        "Which submodule should the PR be for?",
        choices=choices,
        use_shortcuts=True,
    ).ask()
    if result is None or result is _CANCEL_SUBMODULE:
        return None
    return str(result)


def pick_submodules_multi(candidates: list[SubCandidate]) -> list[str] | None:
    """Select submodule PRs to publish before the superproject PR."""
    from jailbee import prompting
    from jailbee.submodule_pr import describe_candidate

    width = max((len(c.path) for c in candidates), default=0)
    options = [
        prompting.Option(c.path, describe_candidate(c, width=width), c.path) for c in candidates
    ]

    def render(opts: Sequence[prompting.Option[str]]) -> list[str] | None:
        import questionary

        # Every submodule starts ticked: publishing them first is the default.
        choices = [questionary.Choice(title=o.title, value=o.value, checked=True) for o in opts]
        return checkbox("Publish these submodule PRs first?", choices=choices)

    try:
        return prompting.choose_many(
            "submodule",
            options,
            picker=render,
            question="Publish these submodule PRs first?",
            default=[c.path for c in candidates],
        )
    except prompting.Cancelled:
        return None


def pick_containers_multi(
    containers: list[ContainerInfo],
    *,
    message: str = "Select containers to destroy:",
    initial: str | None = None,
    purpose: str | None = None,
) -> list[str] | None:
    """Interactive checkbox picker for managed containers.

    ``initial`` is the full name of the row the cursor starts on; it must be
    one of ``containers`` (questionary raises otherwise). Nothing is ticked.

    Returns the chosen containers' full names (possibly empty), or None
    if the user cancels (Ctrl+C / ESC). Caller is responsible for the
    TTY check — this function unconditionally renders the picker.

    Bare Enter (no space-toggles) selects the highlighted row — see
    :func:`checkbox`.
    """
    from jailbee import prompting

    widths = _choice_widths(containers)
    options = [
        prompting.Option(c.name, _format_choice_title(c, widths), c.shown_name) for c in containers
    ]

    def render(opts: Sequence[prompting.Option[str]]) -> list[str] | None:
        import questionary

        choices = [questionary.Choice(title=o.title, value=o.value) for o in opts]
        return checkbox(message, choices=choices, initial_choice=initial)

    try:
        context = prompting.PromptContext(purpose=purpose) if purpose else None
        picked = prompting.choose_many(
            "container", options, picker=render, question=message, context=context
        )
    except prompting.Cancelled:
        return None
    return [str(v) for v in picked]


def choose_account(
    choices: Sequence[tuple[AccountAdapter, Slot]], message: str
) -> tuple[str, str] | None:
    """Ask which stored login, through `prompting` so a dashboard is asked too.

    Returns `(agent name, slot name)`, or None if the user cancels. The
    terminal draws `pick_account`; both show the same rows and `message`.
    """
    from jailbee import prompting

    widths = _account_choice_widths(choices)
    options = [
        prompting.Option(
            (adapter.name, slot.name),
            _account_choice_title((adapter, slot), widths),
            f"{adapter.name} {slot.display_name}",
        )
        for adapter, slot in choices
    ]
    try:
        return prompting.choose_one(
            "login",
            options,
            question=message,
            picker=lambda _opts: pick_account(choices, message),
        )
    except prompting.Cancelled:
        return None


def _account_choice_widths(choices: Sequence[tuple[AccountAdapter, Slot]]) -> dict[str, int]:
    """Column widths over every choice, so the picker rows line up.

    `org` is zero when no choice carries an organization: the column is then
    dropped rather than rendered as a column of dashes — the same rule
    `jailbee account ls` uses for its ORG field.
    """
    return {
        "agent": max(len(a.name) for a, _ in choices),
        "account": max(len(s.display_name) for _, s in choices),
        "org": (
            max(len(s.org_hint or "-") for _, s in choices)
            if any(s.org_hint for _, s in choices)
            else 0
        ),
    }


def _account_choice_title(choice: tuple[AccountAdapter, Slot], widths: dict[str, int]) -> str:
    """One picker line: the agent, the account, then its organization.

    `display_name`, not `name`: the account column carries the email and any
    disambiguator, and the organization follows in its own column rather than
    being repeated inside the account. Trailing padding is stripped so a row
    with no organization ends where its text does.
    """
    adapter, slot = choice
    line = f"{adapter.name:<{widths['agent']}}  {slot.display_name:<{widths['account']}}"
    if widths["org"]:
        line += f"  {(slot.org_hint or '-'):<{widths['org']}}"
    return line.rstrip()


def pick_account(
    choices: Sequence[tuple[AccountAdapter, Slot]], message: str
) -> tuple[str, str] | None:
    """Arrow-key picker over stored logins. Returns `(agent name, slot name)`.

    Names, not the live `Slot` objects: the engine re-resolves under its own
    credential locks, and a slot handed out here is a snapshot of a store
    another process may have changed since.

    Each row names its agent, because with no `-a` the list spans every pooled
    agent's slots and one email can be parked under two of them.

    Returns None if the user cancels (Ctrl+C / ESC). Caller is responsible for
    the TTY check — this function unconditionally renders the picker.
    """
    import questionary

    widths = _account_choice_widths(choices)
    rows = [
        questionary.Choice(
            title=_account_choice_title((adapter, slot), widths),
            value=(adapter.name, slot.name),
        )
        for adapter, slot in choices
    ]
    result = questionary.select(message, choices=rows, use_shortcuts=True).ask()
    if result is None:
        return None
    agent, name = result
    return str(agent), str(name)


GROUP_PICKER_QUESTION = "Change the group of:"


def container_group_options(cfg: Config, incus: Incus, names: Sequence[str]) -> list[Option[str]]:
    """Prompt options over this repo's containers, each row carrying the
    container's current credential group: the fact the user is about to change."""
    from jailbee import prompting
    from jailbee.accounts import groups

    width = max((len(n) for n in names), default=0)
    options = []
    for name in names:
        group = groups.effective_group(cfg, incus, name)
        label = "no group" if group is None else group
        options.append(prompting.Option(name, f"{name:<{width}}  {label}", name))
    return options


def pick_container_for_group(options: Sequence[Any]) -> str | None:
    """Arrow-key picker over `container_group_options`. Returns the name.

    Returns None if the user cancels; the caller does the TTY check.
    """
    result = _render_choice(GROUP_PICKER_QUESTION, options)
    return None if result is None else str(result)


_PLAN_HEADINGS = {
    "push": "Push  host ──▶ container",
    "pull": "Pull  container ──▶ host",
    "checkout": "Checkout  container ──▶ host",
}


def _plan_ref_line(summary: RefSummary, width: int) -> str:
    """One ref as 'label  <short-oid> "subject"', absent parts dropped.

    ``width`` pads the label so the source and target OIDs line up in a column;
    a summary with no tip at all renders as the bare label, unpadded.
    """
    tip = summary.oid[:7] if summary.oid else ""
    if summary.subject:
        tip = f'{tip} "{summary.subject}"'.strip()
    if not tip:
        return summary.label
    return f"{summary.label.ljust(width)}  {tip}"


def render_bridge_plan(plan: BridgePlan) -> str:
    """Render a `BridgePlan` as the block shown before a bridge operation.

    Plain text on purpose: branch names may contain Rich markup characters
    (``feat/[wip]``), so callers print this with ``markup=False`` rather than
    letting Rich reinterpret user data. Lines whose value is unavailable are
    dropped instead of showing a placeholder.
    """
    width = max(len(plan.source.label), len(plan.target.label))
    lines = [
        _PLAN_HEADINGS[plan.direction],
        f"  container : {plan.container_short}  ({plan.container_full}, {plan.container_state})",
        f"  source    : {_plan_ref_line(plan.source, width)}",
        f"  target    : {_plan_ref_line(plan.target, width)}",
    ]
    if plan.incoming is not None:
        lines.append(f"            : {plan.incoming} commit(s) to apply")
    lines.append(f"  action    : {plan.action}")
    lines.extend(f"  ⚠ {note}" for note in plan.notes)
    return "\n".join(lines)


_UNRESOLVED_SUB_FIELD = "(resolved once the submodule is on the host)"


def render_submodule_pr_plan(plan: SubmodulePrPlan) -> str:
    """Render a `SubmodulePrPlan` as the block shown before publishing.

    Plain text on purpose, like `render_bridge_plan`: branch names and commit
    subjects are user data and may contain Rich markup characters, so callers
    print this with ``markup=False``.
    """
    source = plan.source_branch or "(detached)"
    count = "?" if plan.commits is None else str(plan.commits)
    action = "create a PR" if plan.action == "create" else "update the existing PR"
    if plan.draft is None:
        action_line = action
    else:
        state = "draft" if plan.draft else "ready for review"
        action_line = f"{action} ({state})"
    lines = [
        "Submodule PR  container ──▶ GitHub",
        f"  container : {plan.container_short}  ({plan.container_full})",
        f"  submodule : {plan.subpath}",
        f"  source    : {source}  ({count} commits ahead of base)",
        f"  base      : {plan.base or _UNRESOLVED_SUB_FIELD}",
        f"  remote    : {plan.remote or _UNRESOLVED_SUB_FIELD}",
        f"  action    : {action_line}",
    ]
    lines.extend(f"  ⚠ {note}" for note in plan.notes)
    return "\n".join(lines)
