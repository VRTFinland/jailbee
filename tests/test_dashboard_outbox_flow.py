"""Tests for the Outbox manager controller (no terminal, a fake runner)."""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from dataclasses import replace

from jailbee.dashboard import outbox as dob
from jailbee.dashboard.accounts import CliResult
from jailbee.dashboard.jobs import JobResult
from jailbee.dashboard.outbox_flow import OutboxController

C = "alpha-x"


def _action(index: int = 0, **over: object) -> dict[str, object]:
    return {
        "index": index,
        "kind": "comment",
        "repo": "o/r",
        "target": "42",
        "title": None,
        "body": f"body {index}",
        "markdown": True,
        "reply_to": None,
        "state": "pending",
        "receipt": None,
        "delete_scope": [index],
        "delete_block": None,
        "comments": [],
        **over,
    }


def _comment(index: int, text: str | None = None) -> dict[str, object]:
    return {
        "index": index,
        "label": f"c{index}",
        "text": text or f"comment {index}",
        "path": "a.py",
        "line": index + 1,
    }


def _proposal(pid: str = "pr/a.json", **over: object) -> dict[str, object]:
    return {
        "id": pid,
        "kind": pid.split("/")[0],
        "state": "pending",
        "revision": "r1",
        "raw_text": "{}",
        "error": None,
        "edit_block": None,
        "draftable": False,
        "deletable": True,
        "delete_block": None,
        "delete_archive": False,
        "actions": [_action(0), _action(1)],
        **over,
    }


def _listing(*proposals: dict[str, object], name: str = C, **over: object) -> str:
    container = {
        "name": name,
        "available": True,
        "error": None,
        "stores": [],
        "proposals": list(proposals),
        **over,
    }
    return json.dumps({"schema": 1, "containers": [container]})


def _key(pid: str = "pr/a.json", action: int | None = None, comment: int | None = None):
    return (C, pid, action, comment)


class FakeRunner:
    def __init__(
        self,
        *listings: str | CliResult,
        allow: Callable[[Sequence[str]], bool] = lambda argv: True,
    ) -> None:
        self.listings = list(listings)
        self.allow = allow
        self.calls: list[tuple[str, list[str]]] = []
        self.jobs: list[tuple[str, list[str], Callable[[JobResult], None]]] = []
        self.progress: list[Callable[[int, int], None] | None] = []
        self.drop_results: list[CliResult] = []
        self.start_error: Exception | None = None
        # Fails only the starts whose job key contains the given text.
        self.start_errors: dict[str, Exception] = {}
        self.changes = 0
        self.hold_loads = False
        self.held: list[tuple[str, Callable[[], None]]] = []

    def permitted(self, argv: Sequence[str]) -> bool:
        return self.allow(argv)

    def run_quiet(self, argv: Sequence[str]) -> CliResult:
        self.calls.append(("quiet", list(argv)))
        if argv[1] == "ls":
            item = self.listings.pop(0) if len(self.listings) > 1 else self.listings[0]
            return CliResult(True, "", item) if isinstance(item, str) else item
        return self.drop_results.pop(0) if self.drop_results else CliResult(True, "")

    def run_quiet_later(
        self, key: str, label: str, argv: Sequence[str], on_done: Callable[[CliResult], None]
    ) -> None:
        """Delivered at once, unless `hold_loads`: then `finish_loads` delivers."""
        if self.start_error is not None:
            raise self.start_error
        if "--dry-run" in argv:
            plan_key = f"outbox-plan:{argv[2]}:{argv[3]}"
            self.calls.append(("quiet", list(argv)))
            for part, error in self.start_errors.items():
                if part in plan_key:
                    raise error
            self.jobs.append(
                (
                    plan_key,
                    list(argv),
                    lambda result: on_done(
                        CliResult(result.returncode == 0, result.stderr, result.stdout)
                    ),
                )
            )
            return
        result = self.run_quiet(argv)
        if self.hold_loads:
            self.held.append((key, lambda: on_done(result)))
        else:
            on_done(result)

    def finish_loads(self) -> None:
        held, self.held = self.held, []
        for _, deliver in held:
            deliver()

    def start(
        self,
        key: str,
        label: str,
        argv: Sequence[str],
        on_done: Callable[[JobResult], None],
        on_progress: Callable[[int, int], None] | None = None,
    ) -> None:
        if self.start_error is not None:
            raise self.start_error
        for part, error in self.start_errors.items():
            if part in key:
                raise error
        self.calls.append(("start", list(argv)))
        self.jobs.append((key, list(argv), on_done))
        self.progress.append(on_progress)

    def hand_off_diagnostic(self, argv: Sequence[str]) -> tuple[int | None, str | None]:
        return self.hand_off(argv), None

    def hand_off(self, argv: Sequence[str]) -> int | None:
        self.calls.append(("hand_off", list(argv)))
        return getattr(self, "hand_off_rc", 0)

    def changed(self) -> None:
        self.changes += 1

    def argvs(self, verb: str) -> list[list[str]]:
        return [argv for _, argv in self.calls if argv[1] == verb]

    def finish(self, result: JobResult) -> None:
        _, _, on_done = self.jobs[-1]
        on_done(result)


def _controller(runner: FakeRunner, *, standalone: bool = False) -> OutboxController:
    seen: list[dob.OutboxState] = []
    ctl = OutboxController(
        runner, title="Outbox", container=C, standalone=standalone, on_change=seen.append
    )
    ctl.seen = seen  # type: ignore[attr-defined]  # test-only record of notifications
    return ctl


def _plan(**over: object) -> str:
    plan: dict[str, object] = {
        "schema": 1,
        "proposal": "pr/a.json",
        "kind": "pr",
        "revision": "r1",
        "login": "octo",
        "foreign": False,
        "draftable": True,
        "total": 2,
        "total_draft": 1,
        "warnings": [],
        "refusals": [],
        "notes": [],
        "actions": [
            {"index": 0, "kind": "review", "target": "o/r#42", "will": "publish",
             "will_draft": "draft"},
            {"index": 1, "kind": "comment", "target": "o/r#42", "will": "publish",
             "will_draft": "held_back"},
        ],
        **over,
    }  # fmt: skip
    return json.dumps(plan)


def test_publish_check_runs_quietly_before_confirmation():
    runner = FakeRunner(_listing(_proposal()))
    ctl = _controller(runner)
    ctl.load()
    ctl.intent("publish-this", _key())
    assert ctl.state.busy == "Checking with GitHub…"
    runner.finish(JobResult(0, "", _plan()))
    assert [(kind, argv) for kind, argv in runner.calls if "--dry-run" in argv] == [
        ("quiet", dob.outbox_plan_argv(C, "pr/a.json", "r1"))
    ]
    assert ctl.state.question is not None
    assert any("octo publishes" in line for line in ctl.state.question.lines)


def test_inline_publish_checks_counts_keeps_marks_on_cancel_and_applies_on_confirm():
    review = _proposal(actions=[_action(kind="review", comments=[_comment(0)])])
    issue = _proposal("issue/b.json", actions=[_action(kind="create", title="New issue")])
    runner = FakeRunner(_listing(review, issue))
    ctl = OutboxController(
        runner,
        title="Outbox",
        container=C,
        standalone=False,
        on_change=lambda _: None,
        inline_publish=True,
    )
    ctl.load()
    issue_key = _key("issue/b.json")
    ctl.intent("mark", _key())
    ctl.intent("mark", issue_key)

    def plan_selection():
        ctl.intent("publish", None)
        assert_ignores_competing_intents()
        checking = ctl.state.publish_confirmation
        assert checking is not None
        assert checking.phase == "planning" and checking.count == 2
        jobs = list(runner.argvs("apply"))
        ctl.intent("answer", None, "publish")
        assert runner.argvs("apply") == jobs
        runner.finish(
            JobResult(
                0,
                "",
                _plan(
                    actions=[
                        {"index": 0, "kind": "review", "will": "publish"},
                        {"index": 1, "kind": "comment", "will": "publish"},
                        {"index": 2, "kind": "review", "will": "already_published"},
                    ]
                ),
            )
        )
        runner.finish(
            JobResult(
                0,
                "",
                stdout=_plan(
                    proposal="issue/b.json",
                    kind="issue",
                    draftable=False,
                    total=1,
                    actions=[{"index": 0, "kind": "create", "will": "publish"}],
                ),
            )
        )
        assert_ignores_competing_intents()
        confirm = ctl.state.publish_confirmation
        assert confirm is not None
        assert (confirm.phase, confirm.count, confirm.breakdown) == (
            "confirm",
            2,
            (("review", 1), ("new issue", 1), ("comment", 1)),
        )

    def assert_ignores_competing_intents():
        before = ctl.state
        jobs = list(runner.jobs)
        ctl.intent("mark", issue_key)
        ctl.intent("publish", None, "draft")
        ctl.intent("delete", issue_key)
        assert ctl.state == before
        assert runner.jobs == jobs

    marks = ctl.state.marks
    plan_selection()
    ctl.intent("cancel", None)
    assert ctl.state.publish_confirmation is None
    assert ctl.state.marks == marks
    assert all("--dry-run" in argv for argv in runner.argvs("apply"))

    plan_selection()
    ctl.intent("answer", None, "publish")
    assert ctl.state.publish_confirmation is None
    assert runner.argvs("apply")[-1] == [
        "outbox",
        "apply",
        C,
        "pr/a.json",
        "--revision",
        "r1",
        "-y",
    ]


def test_inline_draft_confirmation_uses_the_plan_not_the_listing():
    review = _proposal(draftable=True, actions=[_action(kind="review", comments=[_comment(0)])])
    for plan_draftable in (True, False):
        runner = FakeRunner(_listing(review))
        ctl = OutboxController(
            runner,
            title="Outbox",
            container=C,
            standalone=False,
            on_change=lambda _: None,
            inline_publish=True,
        )
        ctl.load()
        ctl.intent("mark", _key())
        ctl.intent("publish", None, "draft")
        runner.finish(JobResult(0, "", _plan(draftable=plan_draftable)))
        confirm = ctl.state.publish_confirmation
        assert confirm is not None
        assert confirm.draft is plan_draftable
        assert confirm.draft_fallback is not plan_draftable
        if plan_draftable:
            assert confirm.breakdown == (("review", 1),)
            assert confirm.held_back == 1
        ctl.intent("answer", None, confirm.answer)
        apply = runner.argvs("apply")[-1]
        assert "-y" in apply and ("--draft" in apply) is plan_draftable


def test_inline_normal_confirmation_does_not_accept_a_draft_answer():
    runner = FakeRunner(_listing(_proposal(draftable=True)))
    ctl = OutboxController(
        runner,
        title="Outbox",
        container=C,
        standalone=False,
        on_change=lambda _: None,
        inline_publish=True,
    )
    ctl.load()
    ctl.intent("mark", _key())
    ctl.intent("publish", None)
    runner.finish(JobResult(0, "", _plan()))
    assert ctl.state.publish_confirmation is not None
    ctl.intent("answer", None, "draft")
    assert ctl.state.publish_confirmation is None
    assert all("--dry-run" in argv for argv in runner.argvs("apply"))


def test_inline_draft_rejects_mixed_marks_before_checking_with_github():
    runner = FakeRunner(
        _listing(
            _proposal(draftable=True),
            _proposal("issue/b.json"),
        )
    )
    ctl = OutboxController(
        runner,
        title="Outbox",
        container=C,
        standalone=False,
        on_change=lambda _: None,
        inline_publish=True,
    )
    ctl.load()
    ctl.intent("mark", _key())
    ctl.intent("mark", _key("issue/b.json"))
    ctl.intent("publish", None, "draft")
    assert ctl.state.publish_confirmation is None
    assert not runner.argvs("apply")
    assert "cannot be published as drafts" in " ".join(ctl.state.status)


def test_inline_publish_keeps_new_receipts_when_pr_creation_refreshes_the_listing():
    from tests.test_dashboard_outbox_sent import _item

    review = _proposal()
    creation = _creation("pr/new.json")
    runner = FakeRunner(_listing(review, creation), _listing(creation), _listing())
    old = _item(id=1, instance=C, outbox="review", manifest="a.json")
    published = _item(id=2, instance=C, outbox="review", manifest="a.json")
    unrelated = _item(id=3, instance=C, outbox="review", manifest="other.json")
    created = _item(id=4, instance=C, outbox="source", manifest="new.json", kind="pr")
    records = [(old,)]
    ctl = OutboxController(
        runner,
        title="Outbox",
        container=C,
        standalone=False,
        on_change=lambda _: None,
        sent_loader=lambda: records[-1],
        inline_publish=True,
    )
    ctl.load()
    ctl.intent("tab", None)
    ctl.intent("tab", None)
    ctl.intent("mark", _key())
    ctl.intent("mark", _key("pr/new.json"))
    ctl.intent("publish", None)
    runner.finish(JobResult(0, "", _plan()))
    ctl.intent("answer", None, "publish")
    uncertain = _item(id=5, instance=C, outbox="review", manifest="a.json", state="uncertain")
    gone = _item(id=6, instance=C, outbox="review", manifest="a.json", gone="Earlier incarnation")
    records.append((uncertain, gone, unrelated, published, old))
    runner.hand_off_diagnostic = lambda argv: (  # type: ignore[method-assign]
        records.append((created, *records[-1])) or (0, None)
    )
    runner.finish(JobResult(0, "", "Published 1 action"))
    assert ctl.state.tab == "sent"
    assert ctl.state.published_keys == {dob.sent_key(published), dob.sent_key(created)}


def test_inline_publish_all_checks_failed_releases_the_footer():
    runner = FakeRunner(_listing(_proposal(), _proposal("issue/b.json")))
    ctl = OutboxController(
        runner,
        title="Outbox",
        container=C,
        standalone=False,
        on_change=lambda _: None,
        inline_publish=True,
    )
    ctl.load()
    ctl.intent("mark", _key())
    ctl.intent("mark", _key("issue/b.json"))
    ctl.intent("publish", None)
    runner.finish(JobResult(1, "Review target not found"))
    runner.finish(JobResult(1, "Issue access denied"))
    assert ctl.state.publish_confirmation is None
    assert ctl.state.status == (
        "pr/a.json: Review target not found",
        "issue/b.json: Issue access denied",
    )
    ctl.intent("mark", _key())
    assert _key() not in ctl.state.marks


def test_inline_partial_publish_stays_pending_and_later_delete_does_not_highlight_it():
    from tests.test_dashboard_outbox_sent import _item

    remaining = _proposal("pr/b.json")
    runner = FakeRunner(_listing(_proposal(), remaining), _listing(remaining), _listing())
    newly_sent = _item(instance=C, outbox="review", manifest="a.json")
    records = [()]
    ctl = OutboxController(
        runner,
        title="Outbox",
        container=C,
        standalone=False,
        on_change=lambda _: None,
        sent_loader=lambda: records[-1],
        inline_publish=True,
    )
    ctl.load()
    ctl.intent("mark", _key())
    ctl.intent("mark", _key("pr/b.json"))
    ctl.intent("publish", None)
    runner.finish(JobResult(0, "", _plan()))
    runner.finish(JobResult(0, "", _plan(proposal="pr/b.json")))
    ctl.intent("answer", None, "publish")
    runner.finish(JobResult(0, ""))
    records.append((newly_sent,))
    runner.finish(JobResult(1, "Publication refused"))
    assert ctl.state.tab == "outbox"
    assert ctl.state.published_keys == {dob.sent_key(newly_sent)}
    ctl.intent("delete-this", _key("pr/b.json"))
    ctl.intent("answer", None, "yes")
    assert ctl.state.tab == "sent"
    assert ctl.state.published_keys == frozenset()


# --- load ------------------------------------------------------------------


def test_load_parses_listing_and_sets_abilities():
    runner = FakeRunner(_listing(_proposal()), allow=lambda argv: argv[1] != "clear")
    ctl = _controller(runner, standalone=True)
    assert ctl.load() is True
    assert runner.calls[0] == ("quiet", dob.outbox_ls_argv(C))
    assert [p.id for p in ctl.state.containers[0].proposals] == ["pr/a.json"]
    ab = ctl.state.abilities
    assert (ab.delete, ab.publish, ab.publish_hand_off, ab.create_pr, ab.clear, ab.scope) == (
        True, True, False, True, False, True,
    )  # fmt: skip
    assert ctl.seen == [ctl.state]  # type: ignore[attr-defined]


def test_load_parses_listing_even_when_ls_fails():
    runner = FakeRunner(CliResult(False, "exit 2", _listing(_proposal())))
    ctl = _controller(runner)
    assert ctl.load() is True
    assert ctl.state.containers[0].proposals[0].id == "pr/a.json"


def test_load_error_keeps_previous_rows():
    runner = FakeRunner(_listing(_proposal()), CliResult(False, "boom", "not json"))
    ctl = _controller(runner)
    ctl.load()
    before = ctl.state.containers
    assert ctl.load() is False
    assert ctl.state.containers == before
    assert ctl.state.status == ("could not list the outbox: boom",)


def test_load_prunes_expanded_and_marks_that_disappeared():
    runner = FakeRunner(
        _listing(_proposal(), _proposal("pr/b.json")), _listing(_proposal("pr/b.json"))
    )
    ctl = _controller(runner)
    ctl.load()
    ctl.intent("expand", _key())
    ctl.intent("mark", _key("pr/b.json"))
    ctl.intent("mark", _key())
    ctl.load()
    assert ctl.state.expanded == frozenset()
    assert ctl.state.marks == frozenset(
        {_key("pr/b.json"), _key("pr/b.json", 0), _key("pr/b.json", 1)}
    )


def test_unavailable_container_has_no_mutation_abilities():
    runner = FakeRunner(_listing(available=False, error="stopped"))
    ctl = _controller(runner)
    ctl.load()
    ab = ctl.state.abilities
    assert not (ab.delete or ab.publish or ab.publish_hand_off or ab.create_pr or ab.clear)
    assert ctl.state.containers[0].error == "stopped"


# --- marks -----------------------------------------------------------------


def test_mark_toggles_markable_row():
    ctl = _controller(FakeRunner(_listing(_proposal())))
    ctl.load()
    ctl.intent("mark", _key())
    assert ctl.state.marks == frozenset({_key(), _key(action=0), _key(action=1)})
    ctl.intent("mark", _key())
    assert ctl.state.marks == frozenset()


def test_mark_proposal_marks_whole_subtree():
    ctl = _controller(FakeRunner(_listing(_tree())))
    ctl.load()
    ctl.intent("mark", _key())
    assert ctl.state.marks == {
        _key(),
        _key(action=0),
        _key(action=1),
        _key(action=2),
        *(_key(action=0, comment=i) for i in range(4)),
    }
    ctl.intent("mark", _key())
    assert ctl.state.marks == frozenset()


def test_mark_action_marks_its_comments():
    ctl = _controller(FakeRunner(_listing(_tree())))
    ctl.load()
    ctl.intent("mark", _key(action=0))
    assert ctl.state.marks == {_key(action=0), *(_key(action=0, comment=i) for i in range(4))}


def test_unmark_child_unmarks_ancestors_only():
    ctl = _controller(FakeRunner(_listing(_tree())))
    ctl.load()
    ctl.intent("mark", _key())
    ctl.intent("mark", _key(action=0, comment=2))
    assert _key() not in ctl.state.marks and _key(action=0) not in ctl.state.marks
    assert _key(action=0, comment=2) not in ctl.state.marks
    assert _key(action=0, comment=1) in ctl.state.marks and _key(action=1) in ctl.state.marks


def test_mark_allows_non_deletable_row_and_delete_refuses_it():
    ctl = _controller(
        FakeRunner(
            _listing(_proposal(deletable=False, delete_block="publication evidence recorded"))
        )
    )
    ctl.load()
    ctl.intent("mark", _key())
    assert _key() in ctl.state.marks
    ctl.intent("delete", None)
    assert ctl.state.question is None
    assert ctl.state.status == ("pr/a.json: publication evidence recorded",)


def test_delete_of_marked_proposal_is_one_whole_drop():
    # child actions with delete_scope=None would refuse if checked one by one
    runner = FakeRunner(
        _listing(_proposal(actions=[_action(0, delete_scope=None, delete_block="x")]))
    )
    ctl = _controller(runner)
    ctl.load()
    ctl.intent("mark", _key())
    ctl.intent("delete", None)
    q = ctl.state.question
    assert q is not None and q.lines == dob.delete_scope_lines(ctl.state, [_key()])
    ctl.intent("answer", None, "yes")
    assert runner.argvs("drop") == [dob.outbox_drop_argv(C, "pr/a.json", "r1")]


def test_relist_cascades_mark_onto_new_children():
    runner = FakeRunner(
        _listing(_proposal()),
        _listing(_proposal(actions=[_action(0), _action(1), _action(2)])),
    )
    ctl = _controller(runner)
    ctl.load()
    ctl.intent("mark", _key())
    ctl.load()
    assert _key(action=2) in ctl.state.marks


# --- delete ----------------------------------------------------------------


def test_confirm_delete_returns_busy_before_running_any_command():
    from threading import get_ident

    ui_thread = get_ident()

    class DeferredRunner(FakeRunner):
        defer = False

        def run_quiet(self, argv: Sequence[str]) -> CliResult:
            assert not self.defer or get_ident() != ui_thread, "outbox command blocks the UI thread"
            return super().run_quiet(argv)

        def run_quiet_later(self, key, label, argv, on_done):
            self.held.append((key, lambda: on_done(self.run_quiet(argv))))

    runner = DeferredRunner(_listing(_proposal()))
    ctl = _controller(runner)
    ctl.load()
    ctl.intent("delete", _key())
    runner.defer = True
    before = list(runner.calls)

    ctl.intent("answer", None, "yes")

    assert runner.calls == before
    assert ctl.state.busy == "Deleting 1/1… · Esc leaves; deletion continues"
    assert ctl.state.question is None
    assert runner.held


def test_delete_stays_busy_across_async_steps_and_refuses_concurrent_mutations():
    runner = FakeRunner(_listing(_proposal()))
    ctl = _controller(runner, standalone=True)
    ctl.load()
    ctl.intent("delete", _key())
    runner.hold_loads = True
    ctl.intent("answer", None, "yes")
    busy = ctl.state.busy
    assert busy == "Deleting 1/1…"
    before = list(runner.calls)
    ctl.intent("refresh", None)
    for intent in ("publish", "clear"):
        ctl.intent(intent, None)
        expected = (
            "pr/a.json: already in the delete queue"
            if intent == "publish"
            else "clear must wait for the delete queue to finish"
        )
        assert ctl.state.status == (expected,)
    ctl.intent("delete", None)
    assert ctl.state.status == ("pr/a.json: already in the delete queue",)
    ctl.intent("scope", None)
    assert ctl.state.status == (f"busy: {busy}",)
    assert runner.calls == before
    assert not ctl.state.all_repos
    runner.finish_loads()  # drop -> reload
    assert ctl.state.busy == busy
    runner.finish_loads()
    assert ctl.state.busy is None
    assert ctl.state.status == ("Deleted 1 from the outbox.",)
    assert runner.changes == 1
    assert [a[1] for _, a in runner.calls] == ["ls", "drop", "ls"]


def test_marks_added_during_delete_are_kept_for_next_action():
    runner = FakeRunner(_listing(_proposal(), _proposal("pr/b.json")))
    ctl = _controller(runner)
    ctl.load()
    ctl.intent("mark", _key())
    ctl.intent("delete", None)
    runner.hold_loads = True
    ctl.intent("answer", None, "yes")
    ctl.intent("mark", _key("pr/b.json"))
    while runner.held:
        runner.finish_loads()
    assert _key("pr/b.json") in ctl.state.marks
    assert _key() not in ctl.state.marks


def test_cursor_follows_surviving_action_after_delete():
    before = _proposal(actions=[_action(0), _action(1), _action(2)])
    after = _proposal(revision="r2", actions=[_action(0, body="body 1"), _action(1, body="body 2")])
    runner = FakeRunner(_listing(before), _listing(after))
    ctl = _controller(runner)
    ctl.load()
    ctl.intent("delete", _key(action=0))
    runner.hold_loads = True
    ctl.intent("answer", None, "yes")
    ctl.intent("expand", _key(action=1))
    while runner.held:
        runner.finish_loads()
    assert ctl.state.cursor == _key(action=0)
    ctl.intent("delete", None)
    assert ctl.state.question is not None
    assert ctl.state.question.lines == dob.delete_scope_lines(ctl.state, [_key(action=0)])


def test_comment_mark_does_not_move_to_another_action():
    comment = _comment(0)
    before = _proposal(actions=[_action(0, comments=[comment]), _action(1, comments=[comment])])
    after = _proposal(revision="r2", actions=[_action(0, body="body 1", comments=[comment])])
    runner = FakeRunner(_listing(before), _listing(after))
    ctl = _controller(runner)
    ctl.load()
    ctl.intent("delete", _key(action=1))
    runner.hold_loads = True
    ctl.intent("answer", None, "yes")
    ctl.intent("mark", _key(action=0, comment=0))
    while runner.held:
        runner.finish_loads()
    assert not ctl.state.marks


def test_comment_mark_survives_sibling_comment_deletion():
    before = _proposal(actions=[_action(0, comments=[_comment(0), _comment(1), _comment(2)])])
    after = _proposal(revision="r2", actions=[_action(0, comments=[{**_comment(1), "index": 0}])])
    runner = FakeRunner(_listing(before), _listing(after))
    ctl = _controller(runner)
    ctl.load()
    ctl.intent("delete", _key(action=0, comment=0))
    runner.hold_loads = True
    ctl.intent("answer", None, "yes")
    ctl.intent("mark", _key(action=0, comment=1))
    while runner.held:
        runner.finish_loads()
    assert ctl.state.marks == {_key(action=0, comment=0)}


def test_delete_exception_releases_reservations_and_reports_failure(mocker):
    runner = FakeRunner(_listing(_proposal(), _proposal("issue/b.json"), _proposal("pr/c.json")))
    ctl = _controller(runner)
    ctl.load()
    ctl.intent("delete", _key(action=0))
    runner.hold_loads = True
    ctl.intent("answer", None, "yes")
    ctl.intent("delete", _key("issue/b.json"))
    ctl.intent("answer", None, "yes")
    ctl.intent("delete", _key("pr/c.json"))
    ctl.intent("answer", None, "yes")
    mocker.patch.object(ctl, "_deleted_row", side_effect=RuntimeError("unexpected failure"))
    while runner.held:
        runner.finish_loads()
    assert ctl.state.busy is None
    assert not ctl.mutation_running
    assert "unexpected failure" in ctl.state.status[0]
    assert "issue/b.json" in ctl.state.status[0]
    assert "pr/c.json" in ctl.state.status[0]
    ctl.intent("delete", _key(action=1))
    assert ctl.state.question is not None


def test_delete_worker_start_failure_is_reported_and_clears_busy():
    runner = FakeRunner(_listing(_proposal()))
    ctl = _controller(runner)
    ctl.load()
    ctl.intent("delete", _key())
    runner.start_error = OSError("worker unavailable")
    ctl.intent("answer", None, "yes")
    assert ctl.state.busy is None
    assert ctl.state.question is None
    assert ctl.state.status == (
        "1 not deleted (pr/a.json: worker unavailable; "
        "could not list the outbox: worker unavailable); deleted 0",
    )
    assert runner.argvs("drop") == []
    assert runner.changes == 1


def test_publish_completion_reloads_without_blocking():
    runner = FakeRunner(_listing(_proposal()))
    ctl = _controller(runner)
    ctl.load()
    ctl.intent("publish", _key())
    runner.finish(JobResult(0, "", _plan()))
    ctl.intent("answer", None, "publish")
    runner.hold_loads = True
    runner.finish(JobResult(0, "", "Published 2 actions"))
    assert ctl.state.busy is not None
    assert not ctl.state.status
    runner.finish_loads()
    assert ctl.state.busy is None
    assert ctl.state.status == ("Published 2 actions",)


def test_pr_creation_checks_listing_asynchronously_before_terminal_handoff():
    runner = FakeRunner(_listing(_proposal(state="awaiting-pr", create_scope={"kind": "repo"})))
    ctl = _controller(runner)
    ctl.load()
    runner.hold_loads = True
    ctl.intent("publish", _key())
    assert ctl.state.busy is not None
    assert not any(kind == "hand_off" for kind, _ in runner.calls)
    runner.finish_loads()  # verification -> terminal -> reload
    assert runner.argvs("push") == [dob.create_pr_argv(C, {"kind": "repo"})]
    runner.finish_loads()
    assert ctl.state.busy is None


def test_delete_one_confirmation_lists_scope():
    runner = FakeRunner(_listing(_proposal()))
    ctl = _controller(runner)
    ctl.load()
    ctl.intent("delete", _key())
    q = ctl.state.question
    assert q is not None and q.purpose == "delete"
    assert q.title == "Delete from the outbox?"
    assert q.lines == dob.delete_scope_lines(ctl.state, [_key()])
    assert q.default == "no"
    assert q.choices == (("No", "no"), ("Yes, delete", "yes"))
    ctl.intent("answer", None, "no")
    assert ctl.state.question is None
    assert runner.argvs("drop") == []


def _tree() -> dict[str, object]:
    return _proposal(
        revision="r1",
        actions=[
            _action(0, kind="review", comments=[_comment(i) for i in range(4)]),
            _action(1),
            _action(2),
        ],
    )


def test_delete_marked_items_highest_index_first():
    proposal = _tree()

    class ShiftingRunner(FakeRunner):
        """Apply real list edits: every drop shifts indices and changes the revision."""

        def run_quiet(self, argv: Sequence[str]) -> CliResult:
            if argv[1] == "drop":
                actions = proposal["actions"]
                action = int(argv[argv.index("--action") + 1])
                if "--comment" in argv:
                    comment = int(argv[argv.index("--comment") + 1])
                    actions[action]["comments"].pop(comment)
                else:
                    actions.pop(action)
                for index, item in enumerate(actions):
                    item["index"] = index
                    item["delete_scope"] = [index]
                    for comment_index, item_comment in enumerate(item["comments"]):
                        item_comment["index"] = comment_index
                proposal["revision"] = f"r{int(proposal['revision'][1:]) + 1}"
            self.listings = [_listing(proposal)]
            return super().run_quiet(argv)

    runner = ShiftingRunner()
    ctl = _controller(runner)
    ctl.load()
    ctl.intent("expand", _key())
    ctl.intent("expand", _key(action=0))
    for key in (_key(action=0, comment=1), _key(action=0, comment=3), _key(action=1)):
        ctl.intent("mark", key)
    ctl.intent("delete", None)
    ctl.intent("answer", None, "yes")
    drops = runner.argvs("drop")
    assert drops == [
        dob.outbox_drop_argv(C, "pr/a.json", "r1", action=1),
        dob.outbox_drop_argv(C, "pr/a.json", "r2", action=0, comment=3),
        dob.outbox_drop_argv(C, "pr/a.json", "r3", action=0, comment=1),
    ]
    # The first drop uses the shown revision; subsequent child drops need fresh ones.
    order = [argv[1] for _, argv in runner.calls]
    assert order == ["ls", "drop", "ls", "drop", "ls", "drop", "ls", "ls"]
    assert ctl.state.marks == frozenset()
    assert runner.changes == 1
    remaining = ctl.state.containers[0].proposals[0].actions
    assert [a.body for a in remaining] == ["body 0", "body 2"]
    assert [c.text for c in remaining[0].comments] == ["comment 0", "comment 2"]
    assert [c.index for c in remaining[0].comments] == [0, 1]


def test_delete_mismatch_stops_that_proposal():
    a = _proposal("pr/x.json", actions=[_action(0), _action(1), _action(2)])
    b = _proposal("pr/y.json")
    changed = _proposal(
        "pr/x.json", revision="r2", actions=[_action(0, body="someone edited"), _action(1)]
    )
    runner = FakeRunner(
        _listing(a, b),  # initial load
        _listing(changed, b),  # after dropping x action 2: action 0 changed
        _listing(changed, b),  # final reload
    )
    ctl = _controller(runner)
    ctl.load()
    ctl.intent("expand", _key("pr/x.json"))
    ctl.intent("mark", _key("pr/x.json", 0))
    ctl.intent("mark", _key("pr/x.json", 2))
    ctl.intent("mark", _key("pr/y.json"))
    ctl.intent("delete", None)
    ctl.intent("answer", None, "yes")
    drops = runner.argvs("drop")
    assert drops == [
        dob.outbox_drop_argv(C, "pr/x.json", "r1", action=2),
        dob.outbox_drop_argv(C, "pr/y.json", "r1"),
    ]
    assert ctl.state.status == ("1 not deleted (pr/x.json: changed; refreshed); deleted 2",)


def test_delete_proposal_changed_before_first_drop_does_nothing_to_it():
    a = _proposal()
    runner = FakeRunner(_listing(a), _listing({**a, "revision": "r9"}))
    runner.drop_results = [CliResult(False, "proposal changed; refresh required")]
    ctl = _controller(runner)
    ctl.load()
    ctl.intent("delete", _key())
    ctl.intent("answer", None, "yes")
    assert runner.argvs("drop") == [dob.outbox_drop_argv(C, "pr/a.json", "r1")]
    assert ctl.state.status == (
        "1 not deleted (pr/a.json: proposal changed; refresh required); deleted 0",
    )
    assert ctl.state.containers[0].proposals[0].revision == "r9"


def test_delete_failure_reports_message():
    runner = FakeRunner(_listing(_proposal()))
    runner.drop_results = [CliResult(False, "proposal changed; refresh required")]
    ctl = _controller(runner)
    ctl.load()
    ctl.intent("delete", _key())
    ctl.intent("answer", None, "yes")
    assert ctl.state.status == (
        "1 not deleted (pr/a.json: proposal changed; refresh required); deleted 0",
    )


def test_delete_issue_create_passes_with_dependents():
    issue = _proposal(
        "issue/i.json",
        actions=[
            _action(0, kind="create", title="T", delete_scope=[0, 1]),
            _action(1, kind="comment", target="", delete_scope=[1]),
        ],
    )
    runner = FakeRunner(_listing(issue))
    ctl = _controller(runner)
    ctl.load()
    ctl.intent("expand", _key("issue/i.json"))
    ctl.intent("delete", _key("issue/i.json", 0))
    assert ctl.state.question is not None
    assert ctl.state.question.lines == ("issue/i.json action 0 (create) + dependent 1",)
    ctl.intent("answer", None, "yes")
    assert runner.argvs("drop") == [
        dob.outbox_drop_argv(C, "issue/i.json", "r1", action=0, with_dependents=True)
    ]


def test_delete_whole_settled_issue_archives_journal():
    issue = _proposal("issue/i.json", state="applied", delete_archive=True)
    runner = FakeRunner(_listing(issue))
    ctl = _controller(runner)
    ctl.load()
    ctl.intent("mark", _key("issue/i.json"))  # its cascaded children fold into the whole
    ctl.intent("delete", None)
    ctl.intent("answer", None, "yes")
    assert runner.argvs("drop") == [
        dob.outbox_drop_argv(C, "issue/i.json", "r1", archive_journal=True)
    ]


def test_delete_whole_takes_archive_consent_from_the_listing_shown():
    shown = _proposal("issue/i.json", state="applied", delete_archive=False)
    fresh = _proposal("issue/i.json", state="applied", delete_archive=True)
    runner = FakeRunner(_listing(shown), _listing(fresh))
    ctl = _controller(runner)
    ctl.load()
    ctl.intent("mark", _key("issue/i.json"))
    ctl.intent("delete", None)
    ctl.intent("answer", None, "yes")
    assert runner.argvs("drop") == [dob.outbox_drop_argv(C, "issue/i.json", "r1")]


# --- publish ---------------------------------------------------------------


def _publishing(plan: str, **proposal: object) -> tuple[FakeRunner, OutboxController]:
    runner = FakeRunner(_listing(_proposal(**proposal)))
    ctl = _controller(runner)
    ctl.load()
    ctl.intent("publish", _key())
    assert ctl.state.busy == "Checking with GitHub…"
    runner.finish(JobResult(0, "", plan))
    return runner, ctl


def test_publish_runs_plan_then_question():
    runner, ctl = _publishing(
        _plan(foreign=True, warnings=["PR #42 is not bound to container \x1b[31malpha"])
    )
    assert runner.jobs[0][0] == f"outbox-plan:{C}:pr/a.json"
    assert runner.jobs[0][1] == dob.outbox_plan_argv(C, "pr/a.json", "r1")
    q = ctl.state.question
    assert q is not None and q.purpose == "publish" and q.title == "Publish pr/a.json?"
    assert tuple(v for _, v in q.choices) == ("publish", "draft", "cancel")
    assert q.default == "cancel"
    assert q.lines[0] == "action 0 review → o/r#42: publish / draft: draft"
    assert "octo publishes 2 action(s)" in q.lines
    assert q.lines[-1] == "⚠ PR #42 is not bound to container [31malpha"
    assert ctl.state.busy is None


def test_publish_no_draft_choice_when_not_draftable():
    _, ctl = _publishing(_plan(draftable=False))
    assert ctl.state.question is not None
    assert tuple(v for _, v in ctl.state.question.choices) == ("publish", "cancel")


def test_publish_passes_foreign_only_when_plan_says_so():
    for foreign, choice in ((True, "publish"), (False, "draft")):
        runner, ctl = _publishing(_plan(foreign=foreign))
        ctl.intent("answer", None, choice)
        assert ctl.state.busy == "publishing…"
        key, argv, _ = runner.jobs[-1]
        assert key == f"outbox-apply:{C}:pr/a.json"
        assert argv == dob.outbox_apply_argv(
            C, "pr/a.json", "r1", yes=True, draft=choice == "draft", foreign=foreign
        )
        runner.finish(JobResult(0, "", "published 2 actions\n"))
        assert ctl.state.status == ("published 2 actions",)
        assert all("--force" not in argv for _, argv in runner.calls)
        assert runner.changes == 1


def test_publish_busy_shows_progress():
    runner, ctl = _publishing(_plan())
    ctl.intent("answer", None, "publish")
    progress = runner.progress[-1]
    assert progress is not None
    runner.finish(JobResult(0, "", "published"))
    assert ctl.state.busy is None
    ctl.intent("publish", _key())
    runner.finish(JobResult(0, "", _plan()))
    ctl.intent("answer", None, "publish")
    assert ctl.state.busy == "publishing…"
    progress(5, 5)
    assert ctl.state.busy == "publishing…"
    new_progress = runner.progress[-1]
    assert new_progress is not None
    new_progress(2, 5)
    assert ctl.state.busy == "publishing pr/a.json 2/5…"
    assert ctl.seen[-1].busy == ctl.state.busy


def test_publish_without_progress_keeps_plain_busy():
    _, ctl = _publishing(_plan())
    ctl.intent("answer", None, "publish")
    assert ctl.state.busy == "publishing…"


def test_publish_cancel_publishes_nothing():
    runner, ctl = _publishing(_plan())
    ctl.intent("cancel", None)
    assert ctl.state.question is None
    assert ctl.state.status == ("Nothing published.",)
    assert len(runner.jobs) == 1


def test_publish_stale_refusal_points_to_cli_force():
    _, ctl = _publishing(
        _plan(refusals=[{"reason": "the PR head moved", "stale": True}], actions=[])
    )
    assert ctl.state.question is None
    assert ctl.state.status == (
        "the PR head moved",
        "use `jailbee outbox apply --force` from a terminal",
    )


def test_publish_unparseable_plan_shows_failure_line():
    runner = FakeRunner(_listing(_proposal()))
    ctl = _controller(runner)
    ctl.load()
    ctl.intent("publish", _key())
    runner.finish(JobResult(1, "gh: not logged in\n", ""))
    assert ctl.state.status == ("gh: not logged in",)
    assert ctl.state.busy is None


def test_publish_revision_refused_refreshes():
    runner, ctl = _publishing(_plan())
    ctl.intent("answer", None, "publish")
    before = len(runner.argvs("ls"))
    runner.finish(JobResult(2, "proposal changed; refresh required\n"))
    assert "proposal changed; refresh required" in ctl.state.status
    assert len(runner.argvs("ls")) == before + 1


def test_publish_over_ssh_hands_off():
    runner = FakeRunner(
        _listing(_proposal()), allow=lambda argv: not (argv[1] == "apply" and "-y" in argv)
    )
    ctl = _controller(runner)
    ctl.load()
    assert ctl.state.abilities.publish is False
    assert ctl.state.abilities.publish_hand_off is True
    ctl.intent("publish", _key())
    assert runner.jobs == []
    assert runner.calls[-2] == (
        "hand_off", dob.outbox_apply_argv(C, "pr/a.json", "r1", yes=False)
    )  # fmt: skip
    assert runner.calls[-1][1][1] == "ls"
    assert runner.changes == 1


def test_publish_awaiting_pr_without_scope_says_why():
    runner = FakeRunner(_listing(_proposal(state="awaiting-pr")))
    ctl = _controller(runner)
    ctl.load()
    ctl.intent("publish", _key())
    assert ctl.state.status == ("pr/a.json awaits its PR: no PR to create from here",)
    assert runner.jobs == []
    assert not [c for c in runner.calls if c[0] == "hand_off"]


# --- publish creates the PR --------------------------------------------------


def test_publish_awaiting_pr_rechecks_listing():
    awaiting = _proposal(state="awaiting-pr", create_scope={"kind": "repo"})
    runner = FakeRunner(_listing(awaiting), _listing({**awaiting, "revision": "r2"}))
    ctl = _controller(runner)
    ctl.load()
    ctl.intent("publish", _key())
    assert [c for c in runner.calls if c[0] == "hand_off"] == []
    assert ctl.state.status == ("Proposal changed; refresh the outbox before creating a PR",)


def test_publish_awaiting_pr_hands_off_pr_push():
    awaiting = _proposal(state="awaiting-pr", create_scope={"kind": "repo"})
    runner = FakeRunner(_listing(awaiting))
    ctl = _controller(runner)
    ctl.load()
    ctl.intent("publish", _key())
    assert runner.jobs == [] and ctl.state.question is None
    assert ("hand_off", ["pr", "push", C]) in runner.calls
    assert runner.calls[-1][1][1] == "ls"
    assert runner.changes == 1


def test_publish_awaiting_pr_reports_failed_pr_push():
    awaiting = _proposal(state="awaiting-pr", create_scope={"kind": "repo"})
    runner = FakeRunner(_listing(awaiting))
    runner.hand_off_diagnostic = lambda argv: (1, None)  # type: ignore[method-assign]
    ctl = _controller(runner)
    ctl.load()
    ctl.intent("publish", _key())
    assert ctl.state.status == ("pr push exited 1",)


def test_publish_submodule_pr_hands_off_submodule_push():
    awaiting = _proposal(state="awaiting-pr", create_scope={"kind": "submodule", "path": "libs/x"})
    runner = FakeRunner(_listing(awaiting))
    ctl = _controller(runner)
    ctl.load()
    ctl.intent("publish", _key())
    assert ("hand_off", ["submodule", "pr", "push", C, "libs/x"]) in runner.calls


def test_publish_pr_creation_not_permitted():
    awaiting = _proposal(state="awaiting-pr", create_scope={"kind": "repo"})
    runner = FakeRunner(_listing(awaiting), allow=lambda argv: argv[:2] != ["pr", "push"])
    ctl = _controller(runner)
    ctl.load()
    ctl.intent("publish", _key())
    assert ctl.state.status == ("creating a PR is not available here",)
    assert not [c for c in runner.calls if c[0] == "hand_off"]


# --- clear -----------------------------------------------------------------


def _snapshot() -> str:
    from jailbee.outbox.clear_snapshot import encode_snapshot
    from jailbee.outbox.delete import ClearItem, ContainerClearPlan, DeleteSelection
    from jailbee.outbox.models import ProposalId

    item = ClearItem(ProposalId.parse("pr/a.json"), "a" * 64, "pending", DeleteSelection(), None)
    return encode_snapshot([ContainerClearPlan(C, True, None, (item,), (), ())])


def test_clear_prepares_then_asks_then_runs_approved():
    from jailbee.outbox.clear_snapshot import decode_snapshot
    from jailbee.outbox.delete import clear_plan_lines

    runner = FakeRunner(_listing(_proposal()))
    ctl = _controller(runner)
    ctl.load()
    ctl.intent("clear", _key())
    key, argv, _ = runner.jobs[-1]
    assert (key, argv) == (f"outbox-clear-prepare:{C}", dob.clear_prepare_argv(C))
    token = _snapshot()
    runner.finish(JobResult(0, "", token + "\n"))
    q = ctl.state.question
    assert q is not None and q.purpose == "clear"
    assert q.title == f"Clear the outbox of {C}?"
    assert q.lines == tuple(clear_plan_lines(decode_snapshot(token)))
    assert q.choices == (("No", "no"), ("Yes, clear 1", "yes"))
    assert q.default == "no"
    ctl.intent("answer", None, "yes")
    key, argv, _ = runner.jobs[-1]
    assert (key, argv) == (f"outbox-clear:{C}", dob.clear_approved_argv(C, token))
    runner.finish(JobResult(0, "", "deleted pr/a.json\nCleared 1 proposal.\n"))
    assert ctl.state.status == ("Cleared 1 proposal.",)
    assert runner.changes == 1


def test_clear_bad_snapshot_reports():
    runner = FakeRunner(_listing(_proposal()))
    ctl = _controller(runner)
    ctl.load()
    ctl.intent("clear", _key())
    runner.finish(JobResult(0, "", "garbage"))
    assert ctl.state.question is None
    assert ctl.state.status == (f"{C}: invalid approved clear snapshot",)
    assert ctl.state.busy is None


# --- busy / start failure --------------------------------------------------


def test_busy_blocks_second_action():
    runner = FakeRunner(_listing(_proposal()))
    ctl = _controller(runner)
    ctl.load()
    ctl.intent("publish", _key())
    for name in ("delete", "publish", "clear"):
        ctl.intent(name, _key())  # type: ignore[arg-type]  # loop over Intent names
        assert ctl.state.status == ("busy: Checking with GitHub…",)
        assert ctl.state.question is None
    assert len(runner.jobs) == 1


def test_start_failure_clears_busy():
    runner = FakeRunner(_listing(_proposal()))
    runner.start_error = OSError("no such file: jailbee")
    ctl = _controller(runner)
    ctl.load()
    ctl.intent("publish", _key())
    assert ctl.state.busy is None
    assert ctl.state.status == ("no such file: jailbee",)


# --- navigation -------------------------------------------------------------


def test_expand_collapse_preview_raw_scope():
    runner = FakeRunner(_listing(_proposal()))
    ctl = _controller(runner, standalone=True)
    ctl.load()
    ctl.intent("expand", _key())
    assert _key() in ctl.state.expanded and ctl.state.cursor == _key()
    ctl.intent("collapse", _key(action=1))
    assert ctl.state.expanded == frozenset() and ctl.state.cursor == _key()
    ctl.intent("toggle", _key())
    assert _key() in ctl.state.expanded
    ctl.intent("preview", None)
    assert ctl.state.preview == "off"
    ctl.intent("preview", None)
    assert ctl.state.preview == "on"
    ctl.intent("raw", None)
    assert ctl.state.raw is True
    ctl.intent("scope", None)
    assert ctl.state.all_repos is True
    assert runner.calls[-1] == ("quiet", dob.outbox_ls_argv(C, all_repos=True))


# --- fix round 1 -------------------------------------------------------------


def test_load_while_delete_question_open_withdraws_it():
    a = _proposal(actions=[_action(0), _action(1)])
    other = _proposal(revision="r2", actions=[_action(0, body="different"), _action(1)])
    runner = FakeRunner(_listing(a), _listing(other))
    ctl = _controller(runner)
    ctl.load()
    ctl.intent("delete", _key(action=0))
    assert ctl.state.question is not None
    ctl.load()
    assert ctl.state.question is None
    assert ctl.state.status == ("outbox refreshed; ask again",)
    ctl.intent("answer", None, "yes")
    assert runner.argvs("drop") == []


def test_delete_checks_against_the_listing_the_question_showed():
    # A refresh that keeps the question (a frontend bypassing load) cannot steer
    # the drops: the snapshot taken when the question opened is what is checked.
    a = _proposal(actions=[_action(0), _action(1)])
    other = _proposal(revision="r2", actions=[_action(0, body="different"), _action(1)])
    runner = FakeRunner(_listing(a), _listing(other))
    ctl = _controller(runner)
    ctl.load()
    ctl.intent("delete", _key(action=0))
    question = ctl.state.question
    ctl.load()
    ctl.state = replace(ctl.state, question=question)
    ctl._pending_delete = (frozenset({_key(action=0)}), dob.parse_outbox_listing(_listing(a)))
    runner.drop_results = [CliResult(False, "proposal changed; refresh required")]
    ctl.intent("answer", None, "yes")
    assert runner.argvs("drop") == [dob.outbox_drop_argv(C, "pr/a.json", "r1", action=0)]
    assert ctl.state.status == (
        "1 not deleted (pr/a.json: proposal changed; refresh required); deleted 0",
    )


def test_delete_surfaces_cli_disappearance_refusal():
    runner = FakeRunner(_listing(_proposal(), _proposal("pr/b.json")), _listing(_proposal()))
    ctl = _controller(runner)
    ctl.load()
    ctl.intent("delete", _key("pr/b.json"))
    runner.drop_results = [CliResult(False, "proposal disappeared")]
    ctl.intent("answer", None, "yes")
    assert runner.argvs("drop") == [dob.outbox_drop_argv(C, "pr/b.json", "r1")]
    assert ctl.state.status == ("1 not deleted (pr/b.json: proposal disappeared); deleted 0",)


def test_delete_stops_when_a_dependent_appears_between_drops():
    shown = _proposal(
        "issue/i.json",
        actions=[
            _action(0, kind="create", title="T", delete_scope=[0]),
            _action(1, kind="comment", target="9", delete_scope=[1]),
        ],
    )
    grown = _proposal(
        "issue/i.json",
        revision="r2",
        actions=[
            _action(0, kind="create", title="T", delete_scope=[0, 2]),
            _action(1, kind="comment", target="9", delete_scope=[1]),
            _action(2, kind="comment", target="", body="new dependent", delete_scope=[2]),
        ],
    )
    runner = FakeRunner(_listing(shown), _listing(grown))
    ctl = _controller(runner)
    ctl.load()
    ctl.intent("mark", _key("issue/i.json", 0))
    ctl.intent("mark", _key("issue/i.json", 1))
    ctl.intent("delete", None)
    ctl.intent("answer", None, "yes")
    drops = runner.argvs("drop")
    assert drops == [dob.outbox_drop_argv(C, "issue/i.json", "r1", action=1)]
    assert all("--with-dependents" not in argv for argv in drops)
    assert ctl.state.status == ("1 not deleted (issue/i.json: changed; refreshed); deleted 1",)


def test_delete_with_a_dependent_dropped_first_still_runs():
    shown = _proposal(
        "issue/i.json",
        actions=[
            _action(0, kind="create", title="T", delete_scope=[0, 1]),
            _action(1, kind="comment", target="", delete_scope=[1]),
        ],
    )
    after = _proposal(
        "issue/i.json",
        revision="r2",
        actions=[_action(0, kind="create", title="T", delete_scope=[0])],
    )
    runner = FakeRunner(_listing(shown), _listing(after))
    ctl = _controller(runner)
    ctl.load()
    ctl.intent("mark", _key("issue/i.json", 0))
    ctl.intent("mark", _key("issue/i.json", 1))
    ctl.intent("delete", None)
    ctl.intent("answer", None, "yes")
    assert runner.argvs("drop") == [
        dob.outbox_drop_argv(C, "issue/i.json", "r1", action=1),
        dob.outbox_drop_argv(C, "issue/i.json", "r2", action=0),
    ]


def test_delete_failure_in_one_proposal_still_deletes_the_other():
    runner = FakeRunner(_listing(_proposal(), _proposal("pr/b.json")))
    runner.drop_results = [CliResult(False, "locked"), CliResult(True, "")]
    ctl = _controller(runner)
    ctl.load()
    ctl.intent("mark", _key())
    ctl.intent("mark", _key("pr/b.json"))
    ctl.intent("delete", None)
    ctl.intent("answer", None, "yes")
    assert runner.argvs("drop") == [
        dob.outbox_drop_argv(C, "pr/a.json", "r1"),
        dob.outbox_drop_argv(C, "pr/b.json", "r1"),
    ]
    assert ctl.state.status == ("1 not deleted (pr/a.json: locked); deleted 1",)


def _planned_status(plan: str) -> dob.OutboxState:
    _, ctl = _publishing(plan)
    return ctl.state


def test_publish_rejects_malformed_or_mismatched_plan():
    for plan in (
        _plan(schema=2),
        _plan(proposal="pr/other.json"),
        _plan(revision="r9"),
        _plan(actions=[]),
        json.dumps({"schema": 1, "proposal": "pr/a.json", "revision": "r1"}),
        _plan(total="2"),
    ):
        state = _planned_status(plan)
        assert state.question is None
        assert state.status == ("unexpected plan output",)


def test_publish_foreign_without_foreign_warning_gets_fallback_line():
    _, ctl = _publishing(_plan(foreign=True, warnings=["the PR head has moved"]))
    q = ctl.state.question
    assert q is not None
    assert q.lines[-2:] == (
        "⚠ the PR head has moved",
        "⚠ foreign target: check where this will be published",
    )
    _, ctl = _publishing(_plan(foreign=False, warnings=[]))
    assert ctl.state.question is not None
    assert not any(line.startswith("⚠") for line in ctl.state.question.lines)


def test_start_failure_notifies_once():
    runner = FakeRunner(_listing(_proposal()))
    runner.start_error = ValueError("refused")
    ctl = _controller(runner)
    ctl.load()
    seen = ctl.seen  # type: ignore[attr-defined]
    before = len(seen)
    ctl.intent("publish", _key())
    assert len(seen) == before + 1
    assert seen[-1].busy is None and seen[-1].status == ("refused",)


def test_clear_with_nothing_to_delete_asks_nothing():
    from jailbee.outbox.clear_snapshot import encode_snapshot
    from jailbee.outbox.delete import ClearItem, ContainerClearPlan
    from jailbee.outbox.models import ProposalId

    kept = ClearItem(ProposalId.parse("pr/a.json"), "a" * 64, "partial", None, "published")
    token = encode_snapshot([ContainerClearPlan(C, True, None, (), (kept,), ())])
    runner = FakeRunner(_listing(_proposal()))
    ctl = _controller(runner)
    ctl.load()
    ctl.intent("clear", _key())
    runner.finish(JobResult(0, "", token))
    assert ctl.state.question is None
    assert ctl.state.status[-1] == "Delete 0 proposals in 0 containers."
    assert len(runner.jobs) == 1


def test_scope_ability_follows_the_all_repos_listing_permission():
    refuse_all = FakeRunner(_listing(_proposal()), allow=lambda argv: "--all-repos" not in argv)
    ctl = _controller(refuse_all, standalone=True)
    ctl.load()
    assert ctl.state.abilities.scope is False
    ctl.intent("scope", None)
    assert ctl.state.all_repos is False
    assert all("--all-repos" not in argv for _, argv in refuse_all.calls)
    allowed = _controller(FakeRunner(_listing(_proposal())), standalone=True)
    allowed.load()
    assert allowed.state.abilities.scope is True


def _held(*listings: str | CliResult) -> tuple[FakeRunner, OutboxController, list[dob.OutboxState]]:
    runner = FakeRunner(*listings)
    runner.hold_loads = True
    seen: list[dob.OutboxState] = []
    ctl = OutboxController(runner, title="t", container=C, standalone=False, on_change=seen.append)
    return runner, ctl, seen


def test_load_later_is_busy_until_the_listing_arrives():
    runner, ctl, seen = _held(_listing(_proposal()))
    ctl.load_later()
    assert ctl.state.busy == "reading the outbox…" and ctl.state.containers == ()
    assert seen == [ctl.state]  # on screen at once
    runner.finish_loads()
    assert ctl.state.busy is None
    assert ctl.state.cursor == _key()
    assert ctl.state.abilities.delete is True


def test_load_later_failure_is_a_status_line():
    runner, ctl, _ = _held(CliResult(False, "refused", ""))
    ctl.load_later()
    runner.finish_loads()
    assert ctl.state.busy is None
    assert ctl.state.status == ("could not list the outbox: refused",)


def test_refresh_while_listing_starts_no_second_listing():
    runner, ctl, _ = _held(_listing(_proposal()))
    ctl.load_later()
    ctl.intent("refresh", None)
    assert len(runner.held) == 1 and len(runner.argvs("ls")) == 1
    runner.finish_loads()
    assert ctl.state.busy is None and ctl.state.containers


def test_scope_switched_while_listing_lists_the_new_scope():
    runner = FakeRunner(_listing(_proposal()), allow=lambda argv: True)
    runner.hold_loads = True
    ctl = OutboxController(
        runner, title="t", container=None, standalone=True, on_change=lambda s: None
    )
    ctl.load_later()
    runner.finish_loads()
    assert ctl.state.abilities.scope
    ctl.intent("scope", None)  # lists --all-repos
    ctl.intent("scope", None)  # back, while that is on its way
    runner.finish_loads()  # the --all-repos result is stale: listed again
    assert ctl.state.busy == "reading the outbox…"
    runner.finish_loads()
    ls = runner.argvs("ls")
    assert "--all-repos" in ls[1] and "--all-repos" not in ls[2]
    assert ctl.state.busy is None and not ctl.state.all_repos


def test_load_later_while_another_child_runs_keeps_busy_without_listing():
    runner, ctl, seen = _held(_listing(_proposal()))
    ctl.state = replace(ctl.state, busy="publishing…")
    ctl.load_later()
    assert runner.held == [] and runner.calls == []
    assert ctl.state.busy == "publishing…"
    assert seen == [ctl.state]


def test_load_later_withdraws_an_open_question():
    runner, ctl, _ = _held(_listing(_proposal()))
    ctl.load_later()
    runner.finish_loads()
    ctl.intent("delete", _key())
    assert ctl.state.question is not None
    ctl.intent("refresh", None)
    assert ctl.state.question is None
    runner.finish_loads()
    assert ctl.state.status[0] == "outbox refreshed; ask again"


def test_publish_source_hands_off_source_push():
    row = _proposal(
        state="awaiting-push", create_scope={"kind": "source", "manifest": "a.json"}, actions=[]
    )
    runner = FakeRunner(_listing(row))
    ctl = _controller(runner)
    ctl.load()
    ctl.intent("publish", _key())
    assert runner.jobs == [] and ctl.state.question is None
    assert ("hand_off", ["pr", "push", C, "--source-manifest", "a.json"]) in runner.calls


def test_source_handoff_diagnostic_survives_refresh():
    row = _proposal(state="awaiting-push", create_scope={"kind": "source", "manifest": "a.json"})
    runner = FakeRunner(_listing(row))
    message = (
        "non-fast-forward update of topic; run: jailbee pr push alpha-x "
        "--source-manifest a.json --force"
    )
    runner.hand_off_diagnostic = lambda argv: (1, message)
    ctl = _controller(runner)
    ctl.load()
    ctl.intent("publish", _key())
    assert ctl.state.status == (message,)


def test_source_handoff_missing_or_failure_gets_status():
    row = _proposal(state="awaiting-push", create_scope={"kind": "source", "manifest": "a.json"})
    for result, expected in [
        ((None, None), "source push did not run"),
        ((2, None), "source push exited 2"),
    ]:
        runner = FakeRunner(_listing(row))
        runner.hand_off_diagnostic = lambda argv, result=result: result
        ctl = _controller(runner)
        ctl.load()
        ctl.intent("publish", _key())
        assert ctl.state.status == (expected,)


def test_source_failure_diagnostic_prioritized_when_refresh_fails():
    row = _proposal(state="awaiting-push", create_scope={"kind": "source", "manifest": "a.json"})
    runner = FakeRunner(_listing(row), _listing(row), CliResult(False, "listing failed"))
    message = "non-fast-forward update; run: jailbee pr push c --source-manifest a.json --force"
    runner.hand_off_diagnostic = lambda argv: (1, message)
    ctl = _controller(runner)
    ctl.load()
    ctl.intent("publish", _key())
    assert ctl.state.status[-1] == message


# --- publish the marked proposals --------------------------------------------


def _batch(
    *pids: str, plans: dict[str, str], runner: FakeRunner | None = None, **proposal: object
) -> tuple[FakeRunner, OutboxController]:
    runner = runner or FakeRunner(_listing(*(_proposal(pid, **proposal) for pid in pids)))
    ctl = _controller(runner)
    ctl.load()
    for pid in pids:
        ctl.intent("mark", _key(pid))
    ctl.intent("publish", None)
    for pid in pids:
        if pid in plans:
            runner.finish(JobResult(0, "", plans[pid]))
    return runner, ctl


def _two_plans(**over: object) -> dict[str, str]:
    return {
        "pr/a.json": _plan(proposal="pr/a.json", **over),
        "issue/b.json": _plan(proposal="issue/b.json", **over),
    }


def _plan_jobs(runner: FakeRunner) -> list[list[str]]:
    return [argv for key, argv, _ in runner.jobs if key.startswith("outbox-plan:")]


def _apply_jobs(runner: FakeRunner) -> list[list[str]]:
    return [argv for key, argv, _ in runner.jobs if key.startswith("outbox-apply:")]


def test_publish_marked_plans_each_then_one_question():
    runner, ctl = _batch("pr/a.json", "issue/b.json", plans=_two_plans())
    assert _plan_jobs(runner) == [
        dob.outbox_plan_argv(C, "pr/a.json", "r1"),
        dob.outbox_plan_argv(C, "issue/b.json", "r1"),
    ]
    q = ctl.state.question
    assert q is not None
    assert q.purpose == "publish-batch" and q.title == "Publish 2 proposals?"
    assert q.lines[0] == "pr/a.json" and "issue/b.json" in q.lines
    assert q.lines[1] == "action 0 review → o/r#42: publish / draft: draft"
    assert q.default == "cancel"
    assert ctl.state.busy is None


def test_publish_batch_planning_is_sequential_with_counter():
    runner = FakeRunner(_listing(_proposal("pr/a.json"), _proposal("issue/b.json")))
    ctl = _controller(runner)
    ctl.load()
    ctl.intent("mark", _key("pr/a.json"))
    ctl.intent("mark", _key("issue/b.json"))
    ctl.intent("publish", None)
    assert len(runner.jobs) == 1 and ctl.state.busy == "Checking 1 of 2…"
    runner.finish(JobResult(0, "", _plan(proposal="pr/a.json")))
    assert len(runner.jobs) == 2 and ctl.state.busy == "Checking 2 of 2…"
    assert ctl.state.question is None


def test_publish_batch_applies_each_and_clears_marks():
    runner, ctl = _batch(
        "pr/a.json",
        "issue/b.json",
        runner=FakeRunner(
            _listing(_proposal("pr/a.json"), _proposal("issue/b.json"), _proposal("other/z.json"))
        ),
        plans={
            "pr/a.json": _plan(proposal="pr/a.json", foreign=True),
            "issue/b.json": _plan(proposal="issue/b.json"),
        },
    )
    ctl.intent("mark", _key("other/z.json", 0))
    ctl.intent("answer", None, "publish")
    assert ctl.state.busy == "publishing 1/2 pr/a.json…"
    progress = runner.progress[-1]
    assert progress is not None
    progress(1, 2)
    assert ctl.state.busy == "publishing 1/2 pr/a.json 1/2…"
    runner.finish(JobResult(1, "boom\n"))
    assert ctl.state.busy == "publishing 2/2 issue/b.json…"
    runner.finish(JobResult(0, "", "published 2 actions\n"))
    assert _apply_jobs(runner) == [
        dob.outbox_apply_argv(C, "pr/a.json", "r1", yes=True, foreign=True),
        dob.outbox_apply_argv(C, "issue/b.json", "r1", yes=True, foreign=False),
    ]
    assert ctl.state.marks == frozenset({_key("other/z.json", 0)})
    assert ctl.state.busy is None
    assert ctl.state.status == ("pr/a.json: boom", "issue/b.json: published 2 actions")
    assert runner.changes == 1


def test_publish_batch_apply_start_error_continues():
    pids = ("pr/a.json", "issue/b.json", "issue/c.json")
    runner = FakeRunner(_listing(*(_proposal(pid) for pid in (*pids, "other/z.json"))))
    runner, ctl = _batch(*pids, runner=runner, plans={pid: _plan(proposal=pid) for pid in pids})
    ctl.intent("mark", _key("other/z.json", 0))
    runner.start_errors["outbox-apply:" + C + ":issue/b.json"] = ValueError(
        "job x is already running"
    )
    ctl.intent("answer", None, "publish")
    runner.finish(JobResult(0, "", "ok\n"))
    assert ctl.state.busy == "publishing 3/3 issue/c.json…"
    runner.finish(JobResult(0, "", "ok\n"))
    assert _apply_jobs(runner) == [
        dob.outbox_apply_argv(C, "pr/a.json", "r1", yes=True),
        dob.outbox_apply_argv(C, "issue/c.json", "r1", yes=True),
    ]
    assert ctl.state.busy is None
    assert ctl.state.status == (
        "pr/a.json: ok",
        "issue/b.json: job x is already running",
        "issue/c.json: ok",
    )
    assert ctl.state.marks == frozenset({_key("other/z.json", 0)})
    assert ctl._publish_token is None
    assert runner.changes == 1


def test_publish_batch_plan_start_error_excludes_target():
    pids = ("pr/a.json", "issue/b.json", "issue/c.json")
    runner = FakeRunner(_listing(*(_proposal(pid) for pid in pids)))
    runner.start_errors["outbox-plan:" + C + ":issue/b.json"] = OSError("no such file: jailbee")
    runner, ctl = _batch(
        *pids,
        runner=runner,
        plans={
            "pr/a.json": _plan(proposal="pr/a.json"),
            "issue/c.json": _plan(proposal="issue/c.json"),
        },
    )
    q = ctl.state.question
    assert q is not None and q.title == "Publish 2 proposals?"
    assert "⚠ issue/b.json: no such file: jailbee" in q.lines
    assert ctl.state.busy is None
    assert ctl._batch_token is None


def test_publish_batch_draft_only_when_all_draftable():
    blocked_runner, ctl = _batch(
        "pr/a.json",
        "issue/b.json",
        plans={
            "pr/a.json": _plan(proposal="pr/a.json"),
            "issue/b.json": _plan(proposal="issue/b.json", draftable=False),
        },
    )
    assert ctl.state.question is not None
    assert tuple(v for _, v in ctl.state.question.choices) == ("publish", "cancel")
    ctl.intent("answer", None, "draft")
    assert _apply_jobs(blocked_runner) == []
    runner, ctl = _batch("pr/a.json", "issue/b.json", plans=_two_plans())
    assert ctl.state.question is not None
    assert tuple(v for _, v in ctl.state.question.choices) == ("publish", "draft", "cancel")
    ctl.intent("answer", None, "draft")
    runner.finish(JobResult(0, "", "ok"))
    runner.finish(JobResult(0, "", "ok"))
    assert _apply_jobs(runner) == [
        dob.outbox_apply_argv(C, "pr/a.json", "r1", yes=True, draft=True),
        dob.outbox_apply_argv(C, "issue/b.json", "r1", yes=True, draft=True),
    ]


def test_publish_batch_skips_unpublishable_and_refused():
    runner = FakeRunner(
        _listing(
            _proposal("pr/a.json"),
            _proposal("issue/b.json"),
            _proposal("issue/c.json", state="awaiting-pr"),
        )
    )
    runner, ctl = _batch(
        "pr/a.json",
        "issue/b.json",
        "issue/c.json",
        runner=runner,
        plans={
            "pr/a.json": _plan(proposal="pr/a.json"),
            "issue/b.json": _plan(
                proposal="issue/b.json", refusals=[{"reason": "nope"}], actions=[]
            ),
        },
    )
    assert _plan_jobs(runner) == [
        dob.outbox_plan_argv(C, "pr/a.json", "r1"),
        dob.outbox_plan_argv(C, "issue/b.json", "r1"),
    ]
    q = ctl.state.question
    assert q is not None and q.title == "Publish 1 proposal?"
    assert "⚠ issue/c.json awaits its PR: no PR to create from here" in q.lines
    assert "⚠ issue/b.json: nope" in q.lines
    ctl.intent("answer", None, "publish")
    runner.finish(JobResult(0, "", "ok"))
    assert _apply_jobs(runner) == [dob.outbox_apply_argv(C, "pr/a.json", "r1", yes=True)]


def test_publish_batch_all_excluded_is_status_only():
    runner = FakeRunner(
        _listing(_proposal("pr/a.json"), _proposal("issue/c.json", state="awaiting-pr"))
    )
    _, ctl = _batch(
        "pr/a.json",
        "issue/c.json",
        runner=runner,
        plans={"pr/a.json": _plan(proposal="pr/a.json", refusals=[{"reason": "nope"}])},
    )
    assert ctl.state.question is None and ctl.state.busy is None
    assert ctl.state.status == (
        "issue/c.json awaits its PR: no PR to create from here",
        "pr/a.json: nope",
    )
    runner = FakeRunner(_listing(_proposal("issue/c.json", state="awaiting-pr")))
    _, ctl = _batch("issue/c.json", runner=runner, plans={})
    assert runner.jobs == [] and ctl.state.question is None
    assert ctl.state.status == ("issue/c.json awaits its PR: no PR to create from here",)


def test_publish_marks_without_proposal_level_key():
    runner = FakeRunner(_listing(_proposal()))
    ctl = _controller(runner)
    ctl.load()
    ctl.intent("mark", _key(action=1))
    ctl.intent("publish", _key())
    assert ctl.state.status == ("publishing works on whole proposals: mark the proposal row",)
    assert runner.jobs == []


def test_publish_batch_reload_during_planning_drops_stale_plans():
    runner = FakeRunner(_listing(_proposal("pr/a.json"), _proposal("issue/b.json")))
    ctl = _controller(runner)
    ctl.load()
    ctl.intent("mark", _key("pr/a.json"))
    ctl.intent("mark", _key("issue/b.json"))
    ctl.intent("publish", None)
    ctl.load()
    assert ctl.state.status == ("outbox refreshed; ask again",)
    seen = ctl.seen  # type: ignore[attr-defined]
    before = len(seen)
    runner.finish(JobResult(0, "", _plan(proposal="pr/a.json")))
    assert len(seen) == before + 1
    assert ctl.state.question is None and ctl.state.busy is None
    assert len(runner.jobs) == 1


def test_publish_batch_cancel_publishes_nothing():
    runner, ctl = _batch("pr/a.json", "issue/b.json", plans=_two_plans())
    marks = ctl.state.marks
    ctl.intent("cancel", None)
    assert ctl.state.status == ("Nothing published.",)
    assert _apply_jobs(runner) == []
    assert ctl.state.marks == marks


def test_publish_batch_over_ssh_hands_off_each():
    runner = FakeRunner(
        _listing(_proposal("pr/a.json"), _proposal("issue/b.json")),
        allow=lambda argv: not (argv[1] == "apply" and "-y" in argv),
    )
    runner, ctl = _batch("pr/a.json", "issue/b.json", runner=runner, plans={})
    assert runner.jobs == []
    assert [argv for kind, argv in runner.calls if kind == "hand_off"] == [
        dob.outbox_apply_argv(C, "pr/a.json", "r1", yes=False),
        dob.outbox_apply_argv(C, "issue/b.json", "r1", yes=False),
    ]
    assert ctl.state.marks == frozenset()
    assert runner.changes == 1


def _creation(pid: str, **scope: str) -> dict[str, object]:
    return _proposal(pid, state="awaiting-pr", create_scope=scope or {"kind": "repo"}, actions=[])


def _hand_offs(runner: FakeRunner) -> list[list[str]]:
    return [argv for kind, argv in runner.calls if kind == "hand_off"]


def test_publish_batch_mixes_manifests_and_pr_creations_under_one_question():
    source = _proposal(
        "pr/s.json", state="awaiting-push", create_scope={"kind": "source", "manifest": "s.json"}
    )
    runner = FakeRunner(_listing(_proposal("pr/a.json"), _creation("pr/c.json"), source))
    runner, ctl = _batch(
        "pr/a.json", "pr/c.json", "pr/s.json", runner=runner,
        plans={"pr/a.json": _plan(proposal="pr/a.json")},
    )  # fmt: skip
    assert _plan_jobs(runner) == [dob.outbox_plan_argv(C, "pr/a.json", "r1")]
    q = ctl.state.question
    assert q is not None and q.title == "Publish 3 proposals?"
    assert "pr/c.json" in q.lines and "pr/s.json" in q.lines
    assert f"pushes the branch of {C}, opens/updates its PR: jailbee pr push {C}" in q.lines
    assert (
        "pushes the pinned source of s.json, opens/updates its PR: "
        f"jailbee pr push {C} --source-manifest s.json"
    ) in q.lines
    assert _hand_offs(runner) == []
    assert q.choices[1][0].endswith("(PR creations as usual)")
    ctl.intent("answer", None, "publish")
    assert _hand_offs(runner) == []  # the non-interactive publish runs first
    runner.finish(JobResult(0, "applied\n"))
    assert _hand_offs(runner) == [
        ["pr", "push", C],
        ["pr", "push", C, "--source-manifest", "s.json"],
    ]
    assert "pr/a.json: applied" in ctl.state.status
    assert "pr/c.json: pr push finished" in ctl.state.status
    assert "pr/s.json: source push finished" in ctl.state.status
    assert ctl.state.marks == frozenset()
    assert runner.changes == 1


def test_publish_batch_of_pr_creations_only_asks_without_planning():
    runner = FakeRunner(_listing(_creation("pr/c.json"), _creation("pr/d.json")))
    runner, ctl = _batch("pr/c.json", "pr/d.json", runner=runner, plans={})
    assert runner.jobs == []
    q = ctl.state.question
    assert q is not None and q.title == "Publish 2 proposals?"
    assert [label for label, _ in q.choices] == ["Publish", "Cancel"]
    ctl.intent("answer", None, "publish")
    assert _hand_offs(runner) == [["pr", "push", C], ["pr", "push", C]]


def test_publish_batch_pr_creation_failure_stops_the_rest():
    runner = FakeRunner(
        _listing(_creation("pr/c.json"), _creation("pr/d.json"), _creation("pr/e.json"))
    )
    results = iter([(0, None), (1, "gh: rate limited"), (0, None)])
    runner.hand_off_diagnostic = lambda argv: (  # type: ignore[method-assign]
        runner.calls.append(("hand_off", list(argv))) or next(results)
    )
    runner, ctl = _batch("pr/c.json", "pr/d.json", "pr/e.json", runner=runner, plans={})
    ctl.intent("answer", None, "publish")
    assert len(_hand_offs(runner)) == 2
    assert ctl.state.status == (
        "pr/c.json: pr push finished",
        "pr/d.json: gh: rate limited",
        "stopped; not run: pr/e.json",
    )
    # What did not finish stays marked, to be published again.
    assert _key("pr/c.json") not in ctl.state.marks
    assert {_key("pr/d.json"), _key("pr/e.json")} <= ctl.state.marks


def test_publish_batch_pr_creation_cancelled_stops_the_rest():
    runner = FakeRunner(_listing(_creation("pr/c.json"), _creation("pr/d.json")))
    runner.hand_off_diagnostic = lambda argv: (  # type: ignore[method-assign]
        runner.calls.append(("hand_off", list(argv))) or (None, None)
    )
    runner, ctl = _batch("pr/c.json", "pr/d.json", runner=runner, plans={})
    ctl.intent("answer", None, "publish")
    assert len(_hand_offs(runner)) == 1
    assert ctl.state.status == ("pr/c.json: pr push did not run", "stopped; not run: pr/d.json")


def test_publish_batch_pr_creation_changed_since_question_is_not_run():
    row = _creation("pr/c.json")
    runner = FakeRunner(_listing(row))
    runner, ctl = _batch("pr/c.json", runner=runner, plans={})
    runner.listings = [_listing({**row, "revision": "r2"})]
    ctl.intent("answer", None, "publish")
    assert _hand_offs(runner) == []
    assert ctl.state.status == (
        "pr/c.json: Proposal changed; refresh the outbox before creating a PR",
    )


def test_publish_batch_cancel_runs_no_pr_creation():
    runner = FakeRunner(_listing(_proposal("pr/a.json"), _creation("pr/c.json")))
    runner, ctl = _batch(
        "pr/a.json", "pr/c.json", runner=runner, plans={"pr/a.json": _plan(proposal="pr/a.json")}
    )
    ctl.intent("cancel", None)
    assert _hand_offs(runner) == [] and _apply_jobs(runner) == []
    assert ctl.state.status == ("Nothing published.",)


def _ssh_batch(allow=None, rc=None):
    runner = FakeRunner(
        _listing(_creation("pr/c.json"), _proposal("pr/a.json")),
        allow=lambda argv: not (argv[1] == "apply" and "-y" in argv),
    )
    if rc is not None:
        runner.hand_off_rc = rc
    return _batch("pr/c.json", "pr/a.json", runner=runner, plans={})


def test_publish_batch_over_ssh_asks_once_then_hands_off_manifests_then_pr_creations():
    runner, ctl = _ssh_batch()
    assert runner.jobs == []
    assert _hand_offs(runner) == []  # nothing runs before the shared question
    q = ctl.state.question
    assert q is not None and "pr/c.json" in q.lines
    assert f"pushes the branch of {C}, opens/updates its PR: jailbee pr push {C}" in q.lines
    ctl.intent("answer", None, "publish")
    assert _hand_offs(runner) == [
        dob.outbox_apply_argv(C, "pr/a.json", "r1", yes=False),
        ["pr", "push", C],
    ]
    assert ctl.state.marks == frozenset()


def test_publish_batch_over_ssh_cancel_runs_nothing():
    runner, ctl = _ssh_batch()
    ctl.intent("answer", None, "cancel")
    assert _hand_offs(runner) == []
    assert "Nothing published." in ctl.state.status


def test_publish_batch_over_ssh_failed_manifest_stops_pr_creations():
    runner, ctl = _ssh_batch(rc=1)
    ctl.intent("answer", None, "publish")
    assert _hand_offs(runner) == [dob.outbox_apply_argv(C, "pr/a.json", "r1", yes=False)]
    assert any("not run" in line for line in ctl.state.status)


def test_publish_batch_across_containers_prefixes_headers():
    listing = json.dumps(
        {
            "schema": 1,
            "containers": [
                {"name": name, "available": True, "error": None, "stores": [],
                 "proposals": [_proposal(pid)]}
                for name, pid in (("alpha-x", "pr/a.json"), ("beta-y", "pr/b.json"))
            ],
        }
    )  # fmt: skip
    runner = FakeRunner(listing)
    ctl = _controller(runner)
    ctl.load()
    ctl.intent("mark", ("alpha-x", "pr/a.json", None, None))
    ctl.intent("mark", ("beta-y", "pr/b.json", None, None))
    ctl.intent("publish", None)
    runner.finish(JobResult(0, "", _plan(proposal="pr/a.json")))
    runner.finish(JobResult(0, "", _plan(proposal="pr/b.json")))
    q = ctl.state.question
    assert q is not None
    assert "alpha-x: pr/a.json" in q.lines and "beta-y: pr/b.json" in q.lines
    ctl.intent("answer", None, "publish")
    runner.finish(JobResult(0, "", "ok"))
    runner.finish(JobResult(0, "", "ok"))
    assert _apply_jobs(runner) == [
        dob.outbox_apply_argv("alpha-x", "pr/a.json", "r1", yes=True),
        dob.outbox_apply_argv("beta-y", "pr/b.json", "r1", yes=True),
    ]


def test_restored_mark_of_a_proposal_without_a_recorded_revision_is_dropped():
    # The revision filter itself (not the listing-key filter) must drop a mark whose
    # proposal is not in the recorded revisions: it cannot be shown unchanged.
    runner = FakeRunner(_listing(_proposal()))
    ctl = _controller(runner)
    key = (C, "pr/a.json", None, None)
    ctl.restore_marks(frozenset({key}), {"pr/other.json": "r1"})

    ctl.load()

    assert key not in ctl.state.marks
