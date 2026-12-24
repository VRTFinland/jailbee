import pytest

from jailbee.inbox.follow_render import render_event


@pytest.mark.parametrize(
    ("body", "excerpt"),
    [
        ("alpha " * 12 + "waiting-for-input forever", "alpha " * 11 + "alpha…"),
        (
            "[jailbee] child `proj-kid` has been waiting for input for 30m; last message was done",
            "[jailbee] child `proj-kid` has been waiting for input for 30m; last message was…",
        ),
        ("x" * 100, "x" * 79 + "…"),
        ("…", "…"),
    ],
)
def test_message_excerpt_prefers_words_but_keeps_an_overlong_first_word(
    body: str, excerpt: str
) -> None:
    assert render_event(
        {
            "kind": "message",
            "item": {"id": "m1", "from": "kid", "kind": "idle", "body": body},
        }
    ) == (f"JailBee inbox: m1 from kid (idle): {excerpt} — read it with: jailbee inbox read m1")


@pytest.mark.parametrize("kind", ["checkpoint-late", "checkpoint-not-used"])
def test_checkpoint_refusal_renders_safe_reason(kind: str) -> None:
    line = render_event({"kind": kind, "child": "kid", "detail": "deadline expired\x1b[31m"})
    assert line is not None
    assert "deadline expired" in line
    assert "\x1b" not in line


def test_checkpoint_not_used_does_not_assume_target_is_child() -> None:
    line = render_event({"kind": "checkpoint-not-used", "child": "orch", "detail": "unavailable"})
    assert line == "JailBee inbox: checkpoint not used for orch: unavailable"


@pytest.mark.parametrize(
    ("urgency", "reason"),
    [("optimize", "context optimization"), ("pressure", "context window nearly full")],
)
def test_context_events_name_the_reason(urgency: str, reason: str) -> None:
    context = {"tokens": 90_000, "window": 100_000, "level": "high", "urgency": urgency}
    high = render_event({"kind": "high-context", "child": "kid", "context": context})
    asked = render_event(
        {"kind": "checkpoint-requested", "child": "kid", "action": "none", "context": context}
    )
    assert f"({reason}; 90,000/100,000 tokens)" in str(high)
    assert f"({reason}; 90,000/100,000 tokens; action: none)" in str(asked)


def test_grant_changed_renders_the_diff_and_where_to_look() -> None:
    line = render_event(
        {
            "kind": "grant-changed",
            "changes": ["max_running_children: 2 -> 5", "publish.issues: false -> true"],
        }
    )
    assert line is not None
    assert "max_running_children: 2 -> 5; publish.issues: false -> true" in line
    assert "jailbee inbox grant" in line


def test_grant_changed_detail_is_cut_to_400_characters() -> None:
    line = render_event({"kind": "grant-changed", "changes": ["x" * 300, "y" * 300]})
    assert line is not None
    detail = line.split(" (", 1)[1].split(") — ", 1)[0]
    assert len(detail) == 400
    assert detail.startswith("x" * 300 + "; y")


def test_grant_revoked_does_not_point_at_the_grant_command() -> None:
    line = render_event({"kind": "grant-changed", "changes": ["grant revoked"]})
    assert line is not None
    assert "grant revoked" in line
    assert "jailbee inbox grant" not in line


# 2026-11-30T10:00:00Z; the stored rows below are from two days and five minutes before.
NOW = 1796032800.0


def _blocked(**event: object) -> dict[str, object]:
    return {
        "kind": "message",
        "item": {
            "version": 1,
            "id": "h-20261128T100000Z-1a2b",
            "type": "message",
            "from": "feat-192-notifications",
            "kind": "blocked",
            "body": "[jailbee] the agent `claude` exited with status 0 without accepted done",
            "in_reply_to": "spawn-1",
            "broker_generated": True,
        },
        **event,
    }


def test_backlog_announcement_names_age_and_destroyed_sender() -> None:
    line = render_event(
        _blocked(created_at="2026-11-28T10:00:00Z", child_state="destroyed"), now=NOW
    )
    assert line == (
        "JailBee inbox: h-20261128T100000Z-1a2b from feat-192-notifications (blocked): "
        "[jailbee] the agent `claude` exited with status 0 without accepted done "
        "(2d old; child destroyed) — read it with: jailbee inbox read h-20261128T100000Z-1a2b"
    )


@pytest.mark.parametrize(
    ("event", "suffix"),
    [
        ({"created_at": "2026-11-30T09:55:00Z"}, " (5m old)"),
        (
            {"created_at": "2026-11-30T07:00:00Z", "child_state": "running"},
            " (3h old; child running)",
        ),
        ({"child_state": "stopped"}, " (child stopped)"),
        ({"created_at": "not a time", "child_state": 7}, ""),
        ({}, ""),  # an older broker sends neither
    ],
)
def test_announcement_suffix_shows_only_what_is_known(
    event: dict[str, object], suffix: str
) -> None:
    line = render_event(_blocked(**event), now=NOW)
    assert line is not None
    assert line.split(" — read it with:")[0].endswith("accepted done" + suffix)


@pytest.mark.parametrize(
    ("stage", "uncertain", "step"),
    [
        ("start", False, "did not start"),
        ("start", True, "start uncertain, the action may have run"),
        ("completion", True, "compaction not confirmed"),
        ("completion", None, "compaction not confirmed"),
        ("completion", False, "compaction failed"),
        ("continuation", False, "compacted, but the continuation was not sent"),
        ("continuation", True, "compacted, but the continuation is uncertain"),
        ("later-stage", True, ""),
        (None, None, ""),
    ],
)
def test_failed_checkpoint_names_the_step(stage: object, uncertain: object, step: str) -> None:
    event = {"kind": "checkpoint-failed", "child": "kid", "action": "compact", "detail": "Why."}
    line = render_event({**event, "stage": stage, "uncertain": uncertain})
    suffix = f"{step}; Why." if step else "Why."
    assert line == f"JailBee inbox: checkpoint failed for child kid (compact): {suffix}"


@pytest.mark.parametrize(
    ("quiet", "announced"), [(True, False), (False, True), ("yes", True), (None, True)]
)
def test_only_a_quiet_event_is_not_announced(quiet: object, announced: bool) -> None:
    event = {"kind": "checkpoint-overdue", "child": "kid", "quiet": quiet}
    assert (render_event(event) is not None) is announced
