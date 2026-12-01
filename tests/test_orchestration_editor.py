"""The orchestration grant editor core: rows, the command each edit runs, and remote bounds."""

from __future__ import annotations

from typing import Any

import pytest

from jailbee.config.models_remote import RemoteWebConfig
from jailbee.dashboard.orchestration_editor import GrantEdit, GrantEditError, edit_argv, editor_view
from jailbee.orchestration.view import ChildView, GrantView
from tests.web_fakes import container, repo_group

GRANT = GrantView(4, ("import",), ("aws",), False, ("api.example",), publish_rate=30)


def _group(grant: GrantView | None = GRANT, **fields: Any) -> Any:
    orch = container("alpha-orch", grant=grant)
    child = container("alpha-kid", child=ChildView("alpha-orch", "working", (), False, ()))
    free = container("alpha-free")
    group = repo_group("alpha", orch, child, free)
    group.optional_mounts = ("aws", "gcp")
    group.orchestration_profiles = ("worker",)
    for key, value in fields.items():
        setattr(group, key, value)
    return group


def _web(**fields: Any) -> Any:
    base: dict[str, Any] = {"commands": {"mode": "full"}, "orchestration": "ssh"}
    return RemoteWebConfig(**{**base, **fields}).policy


def _argv(edit: dict[str, Any], policy: Any = None, *, group: Any = None) -> list[str]:
    group = group or _group()
    info = group.containers[0]
    transport = "none" if policy is None else "web"
    return edit_argv(group, info, GrantEdit(**edit), policy, transport=transport)


# ---- every editor row runs the terminal editor's command -------------------


@pytest.mark.parametrize(
    ("edit", "argv"),
    [
        ({"kind": "grant"}, ["orchestrate", "grant", "--", "alpha-orch"]),
        (
            {"kind": "grant", "name": "worker"},
            ["orchestrate", "grant", "--profile", "worker", "--", "alpha-orch"],
        ),
        (
            {"kind": "limit", "value": 8},
            ["orchestrate", "grant", "--children", "8", "--", "alpha-orch"],
        ),
        (
            {"kind": "operation", "name": "stop", "on": True},
            ["orchestrate", "grant", "--allow", "stop", "--", "alpha-orch"],
        ),
        (
            {"kind": "operation", "name": "import", "on": False},
            ["orchestrate", "grant", "--deny", "import", "--", "alpha-orch"],
        ),
        ({"kind": "loose", "on": True}, ["orchestrate", "grant", "--loose", "--", "alpha-orch"]),
        (
            {"kind": "mount", "name": "gcp", "on": True},
            ["orchestrate", "grant", "--mount", "aws", "--mount", "gcp", "--", "alpha-orch"],
        ),
        (
            {"kind": "mount", "name": "aws", "on": False},
            ["orchestrate", "grant", "--clear-mounts", "--", "alpha-orch"],
        ),
        (
            {"kind": "egress", "items": ["a.example, ", "b.example"]},
            [
                "orchestrate",
                "grant",
                "--egress",
                "a.example,",
                "--egress",
                "b.example",
                "--",
                "alpha-orch",
            ],
        ),
        (
            {"kind": "egress", "items": []},
            ["orchestrate", "grant", "--clear-egress", "--", "alpha-orch"],
        ),
        ({"kind": "runner"}, ["orchestrate", "grant", "--clear-runner", "--", "alpha-orch"]),
        (
            {"kind": "runner", "agent": "claude", "model": "opus"},
            [
                "orchestrate",
                "grant",
                "--runner-agent",
                "claude",
                "--runner-model",
                "opus",
                "--",
                "alpha-orch",
            ],
        ),
        (
            {"kind": "publish_issues", "items": ["edit", "create"]},
            ["orchestrate", "grant", "--publish-issues", "create,edit", "--", "alpha-orch"],
        ),
        (
            {"kind": "publish_issues", "items": []},
            ["orchestrate", "grant", "--publish-issues", "none", "--", "alpha-orch"],
        ),
        (
            {"kind": "publish_project", "name": "Acme/3", "items": ["set"]},
            ["orchestrate", "grant", "--publish-project", "acme/3=set", "--", "alpha-orch"],
        ),
        (
            {"kind": "publish_foreign", "text": "Acme/Web: comment"},
            [
                "orchestrate",
                "grant",
                "--publish-foreign-issues",
                "acme/web:comment",
                "--",
                "alpha-orch",
            ],
        ),
        (
            {"kind": "publish_prs", "on": True},
            ["orchestrate", "grant", "--publish-prs", "--", "alpha-orch"],
        ),
        (
            {"kind": "publish_pr_reviews", "on": False},
            ["orchestrate", "grant", "--no-publish-pr-reviews", "--", "alpha-orch"],
        ),
        (
            {"kind": "publish_pr_comment_edits", "on": True},
            ["orchestrate", "grant", "--publish-pr-comment-edits", "--", "alpha-orch"],
        ),
        (
            {"kind": "publish_rate", "value": 60},
            ["orchestrate", "grant", "--publish-rate", "60", "--", "alpha-orch"],
        ),
        (
            {"kind": "save_profile", "name": "lead"},
            ["orchestrate", "profile", "save", "--", "alpha-orch", "lead"],
        ),
        (
            {"kind": "save_profile", "name": "worker", "force": True},
            ["orchestrate", "profile", "save", "--force", "--", "alpha-orch", "worker"],
        ),
        ({"kind": "revoke"}, ["orchestrate", "revoke", "--", "alpha-orch"]),
        (
            {"kind": "adopt", "name": "alpha-free"},
            ["orchestrate", "adopt", "--", "alpha-orch", "alpha-free"],
        ),
        ({"kind": "release", "name": "alpha-kid"}, ["orchestrate", "release", "--", "alpha-kid"]),
    ],
)
def test_each_edit_runs_the_terminal_editors_command(edit: dict[str, Any], argv: list[str]) -> None:
    assert _argv(edit) == argv


@pytest.mark.parametrize(
    "edit",
    [
        {"kind": "limit", "value": 0},
        {"kind": "limit", "value": 65},
        {"kind": "publish_rate", "value": 501},
        {"kind": "operation", "name": "spawn", "on": True},
        {"kind": "mount", "name": "nfs", "on": True},
        {"kind": "grant", "name": "nonexistent"},
        {"kind": "save_profile", "name": "Bad Name"},
        {"kind": "save_profile", "name": "worker"},
        {"kind": "adopt", "name": "alpha-kid"},
        {"kind": "release", "name": "alpha-free"},
        {"kind": "publish_project", "name": "not-a-board", "items": ["set"]},
        {"kind": "publish_foreign", "text": "acme/web"},
        {"kind": "runner", "agent": "codex"},
    ],
)
def test_malformed_or_stale_edits_are_refused(edit: dict[str, Any]) -> None:
    with pytest.raises(GrantEditError):
        _argv(edit)


def test_an_unknown_edit_kind_is_refused_not_read_as_a_publish_rate() -> None:
    # Validation keeps such a kind out; the editor still must not fall through.
    group = _group()
    edit = GrantEdit.model_construct(kind="bogus", value=5)  # type: ignore[arg-type]  # deliberately invalid kind
    with pytest.raises(GrantEditError, match="Unknown edit 'bogus'"):
        edit_argv(group, group.containers[0], edit, None, transport="none")


def test_field_edits_need_a_grant() -> None:
    group = _group(grant=None)
    with pytest.raises(GrantEditError, match="not granted"):
        _argv({"kind": "limit", "value": 3}, group=group)
    with pytest.raises(GrantEditError, match="not granted"):
        _argv({"kind": "revoke"}, group=group)
    assert _argv({"kind": "grant"}, group=group) == ["orchestrate", "grant", "--", "alpha-orch"]


# ---- remote policy bounds (mutation-tested) --------------------------------


def test_web_refuses_grant_edits_when_orchestration_is_off() -> None:
    policy = _web(orchestration="off")
    with pytest.raises(GrantEditError):
        _argv({"kind": "limit", "value": 3}, policy)
    with pytest.raises(GrantEditError):
        _argv({"kind": "grant"}, policy, group=_group(grant=None))


def test_web_loose_needs_the_network_unlock_but_turning_it_off_never_does() -> None:
    with pytest.raises(GrantEditError, match="beyond"):
        _argv({"kind": "loose", "on": True}, _web(network=False))
    assert _argv({"kind": "loose", "on": True}, _web(network=True))[-3] == "--loose"
    loose = _group(grant=GrantView(4, (), (), True, ()))
    assert "--no-loose" in _argv({"kind": "loose", "on": False}, _web(network=False), group=loose)


def test_web_mount_needs_the_mounts_unlock_but_removing_one_never_does() -> None:
    with pytest.raises(GrantEditError, match="beyond"):
        _argv({"kind": "mount", "name": "gcp", "on": True}, _web(mounts=False))
    assert "gcp" in _argv({"kind": "mount", "name": "gcp", "on": True}, _web(mounts=True))
    assert "--clear-mounts" in _argv(
        {"kind": "mount", "name": "aws", "on": False}, _web(mounts=False)
    )


def test_web_egress_beyond_the_bound_is_refused_but_kept_hosts_pass() -> None:
    with pytest.raises(GrantEditError, match=r"new\.example"):
        _argv({"kind": "egress", "items": ["api.example", "new.example"]}, _web(network=False))
    assert _argv({"kind": "egress", "items": ["api.example"]}, _web(network=False))[2:4] == [
        "--egress",
        "api.example",
    ]
    assert "new.example" in _argv({"kind": "egress", "items": ["new.example"]}, _web(network=True))


def _publishless() -> Any:
    """A web policy that may grant but never publish by hand."""
    return _web(
        commands={
            "mode": "allowlist",
            "allow": [
                "orchestrate grant",
                "orchestrate revoke",
                "orchestrate profile save",
                "orchestrate adopt",
                "orchestrate release",
            ],
        }
    )


def test_web_publish_rights_are_added_only_when_the_session_could_publish_them() -> None:
    policy = _publishless()
    held = _group(
        grant=GrantView(4, (), (), False, (), publish_issues=("comment",), publish_prs=True)
    )
    for edit in (
        {"kind": "publish_issues", "items": ["comment", "create"]},
        {"kind": "publish_project", "name": "acme/3", "items": ["set"]},
        {"kind": "publish_foreign", "text": "acme/web: comment"},
        {"kind": "publish_pr_reviews", "on": True},
    ):
        with pytest.raises(GrantEditError, match="permission"):
            _argv(edit, policy, group=held)
    # narrowing and keeping are always allowed
    assert "none" in _argv({"kind": "publish_issues", "items": []}, policy, group=held)
    assert "--no-publish-prs" in _argv({"kind": "publish_prs", "on": False}, policy, group=held)
    assert "--publish-prs" in _argv({"kind": "publish_prs", "on": True}, policy, group=held)
    # with manual publish permission the same additions pass
    assert "comment,create" in _argv(
        {"kind": "publish_issues", "items": ["comment", "create"]}, _web(), group=held
    )


def test_web_publish_rate_raise_needs_every_held_right_publishable() -> None:
    policy = _publishless()
    held = _group(grant=GrantView(4, (), (), False, (), publish_prs=True, publish_rate=30))
    with pytest.raises(GrantEditError, match="rate"):
        _argv({"kind": "publish_rate", "value": 31}, policy, group=held)
    assert "10" in _argv({"kind": "publish_rate", "value": 10}, policy, group=held)
    assert "31" in _argv({"kind": "publish_rate", "value": 31}, _web(), group=held)


def test_web_revoke_adopt_release_follow_their_own_command_policy() -> None:
    policy = _web(commands={"mode": "allowlist", "allow": ["orchestrate grant"]})
    for edit in (
        {"kind": "revoke"},
        {"kind": "adopt", "name": "alpha-free"},
        {"kind": "release", "name": "alpha-kid"},
    ):
        with pytest.raises(GrantEditError):
            _argv(edit, policy)


# ---- the rows the editor shows ---------------------------------------------


def _view(policy: Any = None, group: Any = None) -> dict[str, Any]:
    group = group or _group()
    view = editor_view(
        group, group.containers[0], policy, transport="none" if policy is None else "web"
    )
    assert view is not None
    return view


def test_view_lists_every_terminal_row_locally() -> None:
    view = _view()
    grant = view["grant"]
    assert grant["limit"] == 4
    assert [o["name"] for o in grant["operations"]] == [
        "import",
        "refresh",
        "restart",
        "stop",
        "destroy",
    ]
    assert grant["operations"][0]["on"] is True and grant["operations"][1]["on"] is False
    assert grant["loose"] == {"on": False}
    assert grant["mounts"] == [{"name": "aws", "on": True}, {"name": "gcp", "on": False}]
    assert grant["egress"] == ["api.example"]
    assert grant["runner"]["label"].startswith("inherit")
    assert grant["runner"]["choices"][0]["agent"] is None
    publish = grant["publish"]
    assert [k["name"] for k in publish["issues"]][:2] == ["create", "edit"]
    assert publish["prs"] == {"on": False} and publish["rate"]["value"] == 30
    assert view["save_profile"] and view["revoke"]
    assert view["adopt"] == [{"name": "alpha-free", "label": "free"}]
    assert view["release"] == [{"name": "alpha-kid", "label": "kid"}]
    assert view["profiles"] == ["worker"]


def test_view_hides_widening_rows_beyond_the_web_bound() -> None:
    grant = _view(_web(network=False, mounts=False))["grant"]
    assert grant["loose"] is None
    # the held mount stays (it can be turned off), the unheld one is hidden
    assert grant["mounts"] == [{"name": "aws", "on": True}]
    publish = _view(_publishless())["grant"]["publish"]
    assert publish["issues"] is None and publish["prs"] is None and publish["projects"] is None
    assert publish["rate"]["can_raise"] is True  # nothing held


def test_view_without_grant_offers_the_grant_rows_only() -> None:
    view = _view(group=_group(grant=None))
    assert view["granted"] is False and view["grant"] is None
    assert view["profiles"] == ["worker"] and view["revoke"] is False


def test_view_is_none_when_orchestration_is_not_offered() -> None:
    group = _group()
    child = group.containers[1]
    assert editor_view(group, child, None, transport="none") is None
    assert (
        editor_view(group, group.containers[0], _web(orchestration="off"), transport="web")
        is not None
    )  # revoke stays offered for a granted container
    assert (
        editor_view(group, group.containers[0], _web(orchestration="off"), transport="web")["grant"]
        is None
    )


def test_a_child_container_is_no_orchestration_candidate() -> None:
    group = _group()
    child = group.containers[1]
    with pytest.raises(GrantEditError, match="not available"):
        edit_argv(group, child, GrantEdit(kind="grant"), None, transport="none")
