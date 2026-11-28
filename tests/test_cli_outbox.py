"""Unified outbox contracts exercised through the real root Typer app."""

import json

import pytest
from rich.text import Text
from typer.testing import CliRunner

from jailbee import prompting
from jailbee.cli import app
from jailbee.incus import Incus
from jailbee.outbox import service
from jailbee.outbox.models import ContainerView, ProposalId
from jailbee.outbox.service import issue_snapshot as real_issue_snapshot
from jailbee.outbox.service import pr_journals as real_pr_journals
from jailbee.outbox.service import pr_snapshot as real_pr_snapshot
from tests.conftest import panel_text
from tests.issue_store_support import UUID, StoreJournals, StoreSnapshots, broker
from tests.outbox_support import IDENTITY, issue_files, pr_files, route_issue_snapshot, store
from tests.pr_store_support import seed_pr_store


class OutboxSnapshots(StoreSnapshots):
    """``snapshots["pr"]`` is the host outbox store too: assigning stages exactly
    those proposals (a ``<manifest>.progress.json`` becomes an applied journal),
    reading it back is the host's own view of what publication left there."""

    def __setitem__(self, kind, snapshot):
        if kind != "pr":
            return super().__setitem__(kind, snapshot)
        with broker().transaction() as con:
            for table in ("outbox_body", "outbox_proposal", "outbox_journal_action"):
                con.execute(f"DELETE FROM {table} WHERE uuid=? AND kind='pr'", (UUID,))
            con.execute("DELETE FROM outbox_journal WHERE uuid=? AND kind='pr'", (UUID,))
        seed_pr_store(snapshot.as_dict(), uuid=UUID, container=IDENTITY.full_name)

    def __getitem__(self, kind):
        if kind != "pr":
            return super().__getitem__(kind)
        return service.pr_snapshot(IDENTITY.full_name, UUID)


@pytest.fixture
def env(mocker, make_cfg, tmp_path):
    cfg = make_cfg(tmp_path, container_prefix="acme")
    mocker.patch("jailbee.config.load_repo_config", return_value=cfg)
    mocker.patch("jailbee.config.load_config", return_value=cfg)
    incus = mocker.Mock(spec=Incus)
    raw = {
        "name": IDENTITY.full_name,
        "created_at": IDENTITY.created_at,
        "profiles": ["acme-base"],
        "status": "Running",
        "config": {"volatile.uuid": UUID},
    }
    incus.list_containers.return_value = [raw]
    incus.exists.side_effect = lambda name: name == IDENTITY.full_name
    mocker.patch("jailbee.incus.Incus", return_value=incus)
    # Issue and PR proposals both live in the host outbox store (broker.db).
    snapshots = OutboxSnapshots()
    snapshots["pr"] = store("pr", pr_files())
    snapshots["issue"] = store("issue", issue_files())
    reader = mocker.patch.object(
        service, "read_store", create=True, side_effect=lambda i, c, k, **kw: snapshots[k]
    )
    mutation = mocker.patch.object(
        service, "mutate_store", create=True, side_effect=lambda *a, **kw: kw["delete_names"]
    )
    # Issue drops observed through `mutate_store` (the deletion scope); the real
    # store path is tested in tests/test_outbox_service_issue_store.py.
    issue_snapshot = service.issue_snapshot
    route_issue_snapshot(mocker, service)
    mocker.patch.object(service, "issue_snapshot", side_effect=issue_snapshot)
    # ...but PR proposals and journals are read from the real store, not routed.
    mocker.patch.object(service, "pr_snapshot", side_effect=real_pr_snapshot)
    mocker.patch.object(service, "pr_journals", side_effect=real_pr_journals)
    journals = StoreJournals(IDENTITY)
    return cfg, incus, snapshots, reader, mutation, journals, raw


@pytest.mark.parametrize(
    ("args", "code"),
    [(["ls"], 0), (["show", "feature", "pr/001.json"], 2), (["browse"], 0)],
)
def test_inspection_missing_registry_does_not_bootstrap_state(
    env, monkeypatch, tmp_path, args, code
):
    # A fresh state directory holds no outbox store: inspection reports nothing
    # pending (`show` of a named proposal is a validation error) and creates nothing.
    state = tmp_path / "fresh-state"
    monkeypatch.setenv("XDG_STATE_HOME", str(state))
    result = CliRunner().invoke(app, ["outbox", *args])
    assert result.exit_code == code, result.output
    assert not state.exists()


@pytest.mark.parametrize("leaf", [None, "browse", "ls", "show", "drop", "apply"])
def test_public_help(leaf):
    args = ["outbox"] + ([leaf] if leaf else []) + ["--help"]
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 0, result.output
    if leaf is None:
        assert all(name in result.output for name in ("browse", "ls", "show", "drop", "apply"))
    if leaf == "drop":
        assert "zero-based" in result.output
        assert "--revision" in result.output


@pytest.mark.parametrize(
    "argv, expected",
    [
        (["outbox"], ["outbox", "browse"]),
        (["outbox", "feature"], ["outbox", "browse", "feature"]),
        (["outbox", "ls", "feature"], ["outbox", "ls", "feature"]),
        (["outbox", "--help"], ["outbox", "--help"]),
        (
            ["outbox", "--config", "ls", "feature"],
            ["outbox", "--config", "ls", "browse", "feature"],
        ),
        (["outbox", "--config=x", "ls"], ["outbox", "--config=x", "ls"]),
        (["--version"], ["--version"]),
    ],
)
def test_normalize(argv, expected):
    from jailbee.cli_outbox import normalize_outbox_argv

    assert normalize_outbox_argv(argv) == expected


@pytest.mark.parametrize("args", [[], ["feature"], ["browse", "feature"]])
def test_browser_overview_without_prompt(env, mocker, args):
    prompt = mocker.patch(
        "jailbee.prompting._confirm", side_effect=AssertionError("inspection prompted")
    )
    result = CliRunner().invoke(app, ["outbox", *args])
    assert result.exit_code == 0, result.output
    assert "issue/001.json" in result.output and "pr/001.json" in result.output
    prompt.assert_not_called()


def _app(mocker, *, read_only=False):
    mocker.patch("jailbee.prompting.is_interactive", return_value=True)
    mocker.patch("jailbee.cli_outbox.browser_read_only", return_value=read_only)
    return mocker.patch("jailbee.dashboard.tui.outbox_app.run_outbox_app", return_value=0)


@pytest.mark.parametrize(
    ("args", "container", "all_repos"),
    [
        (["browse", "feature"], "feature", False),
        (["browse", "--all-repos"], None, True),
        (["browse"], None, False),
    ],
)
def test_browse_tty_runs_app(env, mocker, args, container, all_repos):
    from jailbee.dashboard.model import RepoTarget

    run_app = _app(mocker)
    overview = mocker.patch("jailbee.outbox.commands.show_overview", return_value=0)
    result = CliRunner().invoke(app, ["outbox", *args])
    assert result.exit_code == 0, result.output
    run_app.assert_called_once_with(
        RepoTarget(env[0].repo_root, None),
        container=container,
        all_repos=all_repos,
        read_only=False,
    )
    overview.assert_not_called()


def test_browse_tty_passes_config_path_and_read_only(env, mocker, tmp_path):
    from jailbee.dashboard.model import RepoTarget

    config = tmp_path / "repo" / ".jailbee" / "config.yaml"
    config.parent.mkdir(parents=True)
    config.write_text("{}\n")
    run_app = _app(mocker, read_only=True)
    result = CliRunner().invoke(app, ["outbox", "--config", str(config), "browse"])
    assert result.exit_code == 0, result.output
    run_app.assert_called_once_with(
        RepoTarget(env[0].repo_root, config.resolve()),
        container=None,
        all_repos=False,
        read_only=True,
    )
    # The read-only line is the app's now, not the command's.
    assert "read-only" not in result.output.lower()


def test_browse_container_and_all_repos_is_usage_error(env, mocker):
    run_app = _app(mocker)
    result = CliRunner().invoke(app, ["outbox", "browse", "feature", "--all-repos"])
    assert result.exit_code == 2, result.output
    assert "not both" in result.output
    run_app.assert_not_called()


def test_browse_all_repos_over_ssh_is_refused_before_the_app(env, mocker):
    run_app = _app(mocker, read_only=True)
    result = CliRunner().invoke(app, ["outbox", "browse", "--all-repos"])
    assert result.exit_code == 2, result.output
    assert "--all-repos is unavailable in the outbox manager over SSH" in result.output
    run_app.assert_not_called()


@pytest.mark.parametrize("all_repos", [False, True])
def test_browse_off_tty_prints_overview(env, mocker, all_repos):
    mocker.patch("jailbee.prompting.is_interactive", return_value=False)
    run_app = mocker.patch("jailbee.dashboard.tui.outbox_app.run_outbox_app")
    overview = mocker.patch("jailbee.outbox.commands.show_overview", return_value=0)
    args = ["outbox", "browse", *(["--all-repos"] if all_repos else ["feature"])]
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 0, result.output
    run_app.assert_not_called()
    assert overview.call_args.args[2] == (None if all_repos else "feature")
    assert overview.call_args.kwargs["all_repos"] is all_repos
    assert overview.call_args.kwargs["output"] == "table"


@pytest.mark.parametrize(("args", "container"), [([], None), (["feature"], "feature")])
def test_bare_outbox_shorthand_still_browse(env, mocker, args, container):
    run_app = _app(mocker)
    result = CliRunner().invoke(app, ["outbox", *args])
    assert result.exit_code == 0, result.output
    assert run_app.call_args.kwargs["container"] == container


def test_browse_prompt_channel_prints_proposal_list_without_starting_terminal_app(
    env, mocker, monkeypatch
):
    import socket

    run_app = mocker.patch(
        "jailbee.dashboard.tui.outbox_app.run_outbox_app",
        side_effect=AssertionError("terminal app started"),
    )
    command, ui = socket.socketpair()
    monkeypatch.setenv("JAILBEE_PROMPT_FD", str(command.fileno()))
    try:
        result = CliRunner().invoke(app, ["outbox", "browse", "feature"])
        assert result.exit_code == 0, result.exception
        payload = json.loads(result.output)
        assert payload["schema"] == 1
        proposals = payload["containers"][0]["proposals"]
        assert {p["id"] for p in proposals} == {"pr/001.json", "issue/001.json"}
        run_app.assert_not_called()
    finally:
        prompting.drop_channel()
        command.close()
        ui.close()


def test_questionary_browser_removed():
    import importlib.util

    assert importlib.util.find_spec("jailbee.outbox.browser") is None


@pytest.mark.parametrize("option", ["--format", "--output", "-o"])
@pytest.mark.parametrize("leaf", ["ls", "show"])
def test_json_aliases(env, option, leaf):
    args = ["outbox", leaf, "feature"] + (["issue/001.json"] if leaf == "show" else [])
    result = CliRunner().invoke(app, [*args, option, "json"])
    assert result.exit_code == 0, result.output
    data = json.loads(result.stdout)
    assert data["schema"] == 1
    if leaf == "show":
        assert data["proposal"]["actions"][0]["index"] == 0
    else:
        assert data["containers"][0]["name"] == IDENTITY.full_name


@pytest.mark.parametrize(
    "args",
    [
        ["--config", "fixture.yaml", "ls"],
        ["ls", "--config", "fixture.yaml"],
        ["--config=fixture.yaml", "feature"],
    ],
)
def test_group_and_leaf_config_placement(env, mocker, args):
    loader = mocker.patch("jailbee.config.load_config", return_value=env[0])
    result = CliRunner().invoke(app, ["outbox", *args])
    assert result.exit_code == 0, result.output
    assert loader.call_args.args[0].name == "fixture.yaml"


@pytest.mark.parametrize(
    "args",
    [
        ["ls", "-o", "xml"],
        ["show", "feature", "issue/001.json", "-o", "xml"],
        ["drop", "feature", "../001.json", "-y"],
        ["apply", "feature", "issue/001.json", "--force", "-y"],
        ["drop", "feature", "issue/001.json", "--comment", "0", "-y"],
        ["drop", "feature", "issue/001.json", "--action", "0", "-y"],
        ["ls", "feature", "--all-repos"],
    ],
)
def test_validation_never_mutates(env, args):
    result = CliRunner().invoke(app, ["outbox", *args])
    assert result.exit_code == 2, result.output
    env[4].assert_not_called()
    env[1].start.assert_not_called()


@pytest.mark.parametrize("leaf", ["drop", "apply"])
def test_stale_revision_is_validation_error(env, leaf):
    result = CliRunner().invoke(
        app, ["outbox", leaf, "feature", "issue/001.json", "--revision", "stale", "-y"]
    )
    assert result.exit_code == 2, result.output
    assert "refresh" in result.output
    env[4].assert_not_called()


def test_drop_cancel_and_exact_confirmed_cascade(env, typed_confirmations):
    args = ["outbox", "drop", "feature", "issue/001.json", "--action", "0", "--with-dependents"]
    result = CliRunner().invoke(app, args, input="n\n")
    assert result.exit_code == 0, result.output
    assert "(0, 1)" in result.output
    env[4].assert_not_called()
    result = CliRunner().invoke(app, [*args, "-y"])
    assert result.exit_code == 0, result.output
    payload = json.loads(env[4].call_args.kwargs["new_manifest"][1])
    assert payload["actions"] == [
        {"type": "comment", "repo": ".", "issue": 42, "body": "Independent"}
    ]


def test_drop_execution_error_maps_to_one(env):
    from jailbee.outbox.models import OutboxExecutionError

    env[4].side_effect = OutboxExecutionError("write failed")
    result = CliRunner().invoke(app, ["outbox", "drop", "feature", "issue/001.json", "-y"])
    assert result.exit_code == 1, result.output
    assert "write failed" in result.output


@pytest.mark.parametrize("name", [[], ["feature"]])
def test_a_stopped_container_is_inspected_from_the_store(env, name):
    env[6]["status"] = "Stopped"
    result = CliRunner().invoke(app, ["outbox", "ls", *name, "-o", "json"])
    assert result.exit_code == 0, result.output
    row = json.loads(result.stdout)["containers"][0]
    assert row["available"] is True and row["error"] is None
    assert {p["id"] for p in row["proposals"]} == {"pr/001.json", "issue/001.json"}
    env[1].exec.assert_not_called()


def test_literal_untrusted_detail(env):
    files = issue_files()
    files["body.md"] = "[bold]literal[/bold]\x1b\r‮ tail"
    env[2]["issue"] = store("issue", files)
    result = CliRunner().invoke(app, ["outbox", "show", "feature", "issue/001.json"])
    assert result.exit_code == 0, result.output
    assert "[bold]literal[/bold]" in result.output
    assert "\x1b" not in result.output and "‮" not in result.output


def test_jb_outbox_lists_and_shows_a_proposal_staged_through_the_broker(env, mocker):
    from jailbee.outbox import service as service_module
    from jailbee.outbox import store_db as outbox_store
    from tests.test_outbox_service import _stage_in_host_store

    name = _stage_in_host_store("uuid-1")
    env[6]["config"] = {"volatile.uuid": "uuid-1"}
    env[2]["pr"] = store("pr", {})
    mocker.patch.object(
        service_module,
        "issue_snapshot",
        side_effect=lambda c, u: real_issue_snapshot(c, u),
    )
    reads = mocker.spy(outbox_store, "read_proposals")
    listed = CliRunner().invoke(app, ["outbox", "ls", "feature", "-o", "json"])
    assert listed.exit_code == 0, listed.output
    (row,) = json.loads(listed.stdout)["containers"]
    assert [p["id"] for p in row["proposals"]] == [f"issue/{name}"]
    shown = CliRunner().invoke(app, ["outbox", "show", "feature", f"issue/{name}"])
    assert shown.exit_code == 0, shown.output
    assert "Original body" in shown.output
    assert reads.call_count >= 2
    assert not [c for c in env[1].mock_calls if c[0].startswith("exec")]


def test_typo_is_missing_container_not_silent_overview(env):
    result = CliRunner().invoke(app, ["outbox", "lss"])
    assert result.exit_code == 2
    assert "no such container" in result.output
    env[3].assert_not_called()


@pytest.fixture
def publication_env(env, mocker, tmp_path):
    from jailbee import issue_github, pr
    from jailbee.outbox.io import PrManagement

    # Neither kind reads or writes through `incus exec`: both are host store rows.
    mocker.patch("subprocess.run", side_effect=AssertionError("unexpected subprocess"))
    mocker.patch("jailbee.git.get_remote_url", return_value="https://github.com/acme/repo.git")
    mocker.patch("jailbee.submodules.declared_submodule_remotes", return_value=())
    mocker.patch("jailbee.submodules.host_submodule_paths", return_value=[])
    mocker.patch.object(issue_github, "current_login", return_value="alice")
    mocker.patch.object(issue_github, "list_labels", return_value={})
    mocker.patch.object(
        issue_github,
        "get_issue",
        return_value=issue_github.IssueSnapshot(42, "Old", "Body", (), "open", "url", False),
    )
    create = mocker.patch.object(
        issue_github,
        "create_issue",
        return_value=issue_github.MutationReceipt(
            issue=73, url="https://github.com/acme/repo/issues/73"
        ),
    )
    comment = mocker.patch.object(
        issue_github,
        "add_comment",
        return_value=issue_github.MutationReceipt(
            issue=42, url="https://github.com/acme/repo/issues/42#issuecomment-1"
        ),
    )
    review = mocker.patch.object(
        pr, "submit_review", return_value="https://github.com/acme/repo/pull/42#pullrequestreview-1"
    )
    mocker.patch.object(pr, "gh_login", return_value="alice")
    mocker.patch.object(
        pr,
        "resolve_pr",
        return_value=pr.PrInfo(
            number=42, head_ref="feature", head_sha="a" * 40, state="OPEN", base_ref="main"
        ),
    )
    env[1].config_get.side_effect = lambda c, key: "42" if key == "user.jailbee.pr" else None
    env[1].exec.return_value = ""
    payload = json.loads(env[2]["pr"].as_dict()["001.json"])
    payload["repo"] = "acme/repo"
    env[2]["pr"] = store("pr", {"001.json": json.dumps(payload), "002.json": json.dumps(payload)})
    files = env[2]["issue"].as_dict()
    env[2]["issue"] = store("issue", files | {"002.json": files["001.json"]})
    manager = PrManagement(tmp_path / "pr-locks")
    mocker.patch("jailbee.outbox.publish.PrManagement", return_value=manager)
    return env, create, comment, review


@pytest.mark.parametrize("kind", ["issue", "pr"])
@pytest.mark.parametrize("mode", ["yes", "cancel", "dry-run"])
def test_apply_real_domain_orchestration(publication_env, mocker, kind, mode, typed_confirmations):
    env, create, comment, review = publication_env
    prompt = mocker.spy(prompting, "_confirm")
    args = ["outbox", "apply", "feature", f"{kind}/001.json"]
    if mode == "yes":
        args += ["-y"]
    elif mode == "dry-run":
        args += ["--dry-run"]
    result = CliRunner().invoke(app, args, input="n\n")
    assert result.exit_code == 0, result.output
    assert "alice" in result.output
    if mode == "cancel":
        prompt.assert_called_once_with(
            f"Publish {3 if kind == 'issue' else 1} pending actions?", False
        )
    else:
        prompt.assert_not_called()
    if mode != "yes":
        create.assert_not_called()
        comment.assert_not_called()
        review.assert_not_called()
        env[1].exec.assert_not_called()
    elif kind == "issue":
        create.assert_called_once()
        assert [call.args[2] for call in comment.call_args_list] == [73, 42]
        assert "fully applied" in result.output
        from jailbee.outbox import sent

        receipts = sorted(sent.list_records(), key=lambda r: r.index)
        assert [(r.manifest, r.index, r.target) for r in receipts] == [
            ("001.json", 0, 73),
            ("001.json", 1, 42),
            ("001.json", 2, 42),
        ]
        assert all(r.repo == "acme/repo" and r.url for r in receipts)
    else:
        review.assert_called_once()
    if mode == "yes":
        assert "001.json" not in env[2][kind].as_dict()
        assert "002.json" in env[2][kind].as_dict()


def _unowned(env):
    env[1].config_get.side_effect = lambda c, key: "43" if key == "user.jailbee.pr" else None


def test_apply_refuses_an_unowned_pr_with_yes_and_names_foreign(publication_env, mocker):
    env, _create, _comment, review = publication_env
    _unowned(env)
    mocker.patch("jailbee.prompting.is_interactive", return_value=True)

    result = CliRunner().invoke(app, ["outbox", "apply", "feature", "pr/001.json", "-y"])

    assert result.exit_code == 2, result.output
    assert "--foreign" in result.output
    review.assert_not_called()


def test_apply_publishes_to_an_unowned_pr_with_foreign(publication_env, mocker):
    env, _create, _comment, review = publication_env
    _unowned(env)
    mocker.patch("jailbee.prompting.is_interactive", return_value=False)

    result = CliRunner().invoke(
        app, ["outbox", "apply", "feature", "pr/001.json", "-y", "--foreign"]
    )

    assert result.exit_code == 0, result.output
    assert "not bound to container" in result.output
    review.assert_called_once()


def test_apply_at_a_terminal_warns_and_asks_about_an_unowned_pr(publication_env, mocker):
    env, _create, _comment, review = publication_env
    _unowned(env)
    mocker.patch("jailbee.prompting.is_interactive", return_value=True)
    mocker.patch(
        "jailbee.prompting._select",
        side_effect=lambda noun, options, question=None, default=None: print(question) or "publish",
    )

    result = CliRunner().invoke(app, ["outbox", "apply", "feature", "pr/001.json"])

    assert result.exit_code == 0, result.output
    assert result.output.index("not bound to container") < result.output.index("Publish 1")
    review.assert_called_once()


@pytest.mark.parametrize("accepted", [False, True], ids=["decline", "approve"])
def test_dashboard_description_publish_warns_before_consent(
    publication_env, mocker, accepted, typed_confirmations
):
    from jailbee import pr
    from jailbee.dashboard import outbox as dashboard_outbox

    env = publication_env[0]
    _unowned(env)
    files = env[2]["pr"].as_dict()
    payload = json.loads(files["001.json"])
    payload["actions"] = [{"type": "description", "body": "Updated PR description"}]
    files["001.json"] = json.dumps(payload)
    env[2]["pr"] = store("pr", files)
    edit = mocker.patch.object(pr, "edit_pr")
    mocker.patch.object(pr, "pr_body", return_value="Old description")
    mocker.patch("jailbee.prompting.is_interactive", return_value=True)
    shown = CliRunner().invoke(app, ["outbox", "show", "feature", "pr/001.json", "-o", "json"])
    assert shown.exit_code == 0, shown.output
    revision = json.loads(shown.stdout)["proposal"]["revision"]

    result = CliRunner().invoke(
        app,
        dashboard_outbox.outbox_apply_argv("feature", "pr/001.json", revision, yes=False),
        input="y\n" if accepted else "n\n",
    )

    assert result.exit_code == 0, result.output
    assert result.output.index("not bound to container") < result.output.index("Publish 1")
    if accepted:
        edit.assert_called_once_with(
            env[0].repo_root, 42, title=None, body="Updated PR description", repo="acme/repo"
        )
        assert "001.json" not in env[2]["pr"].as_dict()
    else:
        edit.assert_not_called()
        assert "001.json" in env[2]["pr"].as_dict()


def test_apply_at_a_terminal_publishes_an_issue_without_foreign(
    publication_env, mocker, typed_confirmations
):
    _env, create, _comment, _review = publication_env
    mocker.patch("jailbee.prompting.is_interactive", return_value=True)

    result = CliRunner().invoke(app, ["outbox", "apply", "feature", "issue/001.json"], input="y\n")

    assert result.exit_code == 0, result.output
    assert "only valid for PR" not in result.output
    create.assert_called_once()


def _foreign_issue(env):
    from tests.outbox_support import store

    env[2]["issue"] = store(
        "issue",
        {
            "001.json": json.dumps(
                {
                    "version": 1,
                    "actions": [
                        {
                            "type": "create",
                            "repo": "github:BerriAI/litellm",
                            "ref": "bug",
                            "title": "Upstream bug",
                            "body": "Details",
                        }
                    ],
                }
            )
        },
    )


@pytest.mark.parametrize(("answer", "published"), [("n\n", False), ("y\n", True)])
def test_apply_at_a_terminal_asks_once_for_a_foreign_issue_repo(
    publication_env,
    mocker,
    answer,
    published,
    typed_confirmations,
):
    env, create, _comment, _review = publication_env
    _foreign_issue(env)
    mocker.patch("jailbee.prompting.is_interactive", return_value=True)

    result = CliRunner().invoke(app, ["outbox", "apply", "feature", "issue/001.json"], input=answer)

    assert result.exit_code == 0, result.output
    question = "Publish 1 pending action to foreign repositories BerriAI/litellm?"
    assert result.output.index("⚠ foreign repository") < result.output.index(question)
    assert result.output.count("Publish ") == 1
    assert create.called is published
    assert ("001.json" in env[2]["issue"].as_dict()) is not published
    if published:
        # create_issue(repo_root, slug, ...) — the slug is the second positional.
        assert create.call_args.args[1] == "BerriAI/litellm"


def test_apply_yes_refuses_a_foreign_issue_repo_without_foreign(publication_env, mocker):
    env, create, _comment, _review = publication_env
    _foreign_issue(env)
    mocker.patch("jailbee.prompting.is_interactive", return_value=True)

    result = CliRunner().invoke(app, ["outbox", "apply", "feature", "issue/001.json", "-y"])

    assert result.exit_code == 2, result.output
    # error_plain wraps at the console width, so the refusal may split a line.
    assert "without --foreign" in " ".join(result.output.split())
    create.assert_not_called()


def test_apply_yes_foreign_publishes_a_foreign_issue_repo(publication_env, mocker):
    env, create, _comment, _review = publication_env
    _foreign_issue(env)
    mocker.patch("jailbee.prompting.is_interactive", return_value=False)

    result = CliRunner().invoke(
        app, ["outbox", "apply", "feature", "issue/001.json", "-y", "--foreign"]
    )

    assert result.exit_code == 0, result.output
    create.assert_called_once()


def test_apply_still_rejects_force_for_an_issue(publication_env):
    result = CliRunner().invoke(
        app, ["outbox", "apply", "feature", "issue/001.json", "-y", "--force"]
    )

    assert result.exit_code == 2, result.output
    assert "force" in result.output


@pytest.mark.parametrize("kind", ["issue", "pr"])
def test_apply_domain_validation_exit_two(publication_env, mocker, kind):
    env, create, comment, review = publication_env
    mocker.patch("jailbee.git.get_remote_url", return_value="https://example.org/not-github.git")
    result = CliRunner().invoke(app, ["outbox", "apply", "feature", f"{kind}/001.json", "-y"])
    assert result.exit_code == 2, result.output
    create.assert_not_called()
    comment.assert_not_called()
    review.assert_not_called()
    env[1].exec.assert_not_called()


@pytest.mark.parametrize("kind", ["pr", "issue"])
def test_apply_first_store_read_timeout_is_execution(publication_env, mocker, kind):
    from jailbee.incus import IncusTimeoutError
    from jailbee.outbox import service
    from jailbee.outbox.models import OutboxExecutionError

    original = IncusTimeoutError("first reader timeout")
    failure = OutboxExecutionError("reader transport failed")
    failure.__cause__ = original
    mocker.patch.object(service, f"{kind}_snapshot", side_effect=failure)
    result = CliRunner().invoke(app, ["outbox", "apply", "feature", f"{kind}/001.json", "-y"])
    assert result.exit_code == 1, result.output
    assert "reader transport failed" in result.output
    assert_publication_refused(publication_env)


def test_apply_pr_execution_read_error_is_one(publication_env, mocker):
    from jailbee import pr

    mocker.patch.object(pr, "resolve_pr", side_effect=pr.PrError("GitHub read failed"))
    result = CliRunner().invoke(app, ["outbox", "apply", "feature", "pr/001.json", "-y"])
    assert result.exit_code == 1
    assert "GitHub read failed" in result.output
    publication_env[3].assert_not_called()


def assert_publication_refused(publication_env):
    for mutation in publication_env[1:]:
        mutation.assert_not_called()
    env = publication_env[0]
    env[1].exec.assert_not_called()
    env[4].assert_not_called()


def issue_edit(env):
    files = env[2]["issue"].as_dict()
    files["001.json"] = json.dumps(
        {
            "version": 1,
            "actions": [
                {
                    "type": "edit",
                    "repo": ".",
                    "issue": 42,
                    "body": "New",
                    "expected": {"body": "Body"},
                }
            ],
        }
    )
    env[2]["issue"] = store("issue", files)


@pytest.mark.parametrize("kind", ["issue", "pr"])
@pytest.mark.parametrize("late", [False, True])
def test_apply_target_staleness_is_validation(
    publication_env, mocker, kind, late, typed_confirmations
):
    from dataclasses import replace

    from jailbee import issue_github

    env = publication_env[0]
    if kind == "issue":
        issue_edit(env)

    def change():
        if kind == "issue":
            issue_github.get_issue.return_value = replace(
                issue_github.get_issue.return_value, body="Moved"
            )
        else:
            env[1].config_get.side_effect = lambda c, key: (
                "43" if key == "user.jailbee.pr" else None
            )

    if not late:
        change()

    def confirm(*args, **kwargs):
        change()
        return True

    prompt = mocker.patch("jailbee.prompting._confirm", side_effect=confirm)
    result = CliRunner().invoke(app, ["outbox", "apply", "feature", f"{kind}/001.json"])
    assert result.exit_code == 2, result.output
    assert result.stderr
    assert prompt.call_count == int(late)
    assert_publication_refused(publication_env)


@pytest.mark.parametrize("kind", ["issue", "pr"])
def test_apply_content_changed_during_confirmation_is_validation(
    publication_env, mocker, kind, typed_confirmations
):
    env = publication_env[0]

    def confirm(*args, **kwargs):
        files = env[2][kind].as_dict()
        payload = json.loads(files["001.json"])
        payload["actions"][0]["body"] = "Changed after approval"
        files["001.json"] = json.dumps(payload)
        env[2][kind] = store(kind, files)
        return True

    mocker.patch("jailbee.prompting._confirm", side_effect=confirm)
    result = CliRunner().invoke(app, ["outbox", "apply", "feature", f"{kind}/001.json"])
    assert result.exit_code == 2, result.output
    assert "refresh" in result.output
    assert_publication_refused(publication_env)


@pytest.mark.parametrize("change", ["body", "missing", "identity"])
def test_apply_final_domain_validation_is_two(publication_env, mocker, change, typed_confirmations):
    from dataclasses import replace

    from jailbee import issue_outbox

    env = publication_env[0]
    armed = False
    reached = []
    from jailbee.outbox import service

    read = issue_outbox.store_outbox
    identify = service.instance_identity

    def final_read(*args, **kwargs):
        if armed and change != "identity":
            reached.append(change)
            files = env[2]["issue"].as_dict()
            if change == "missing":
                files.pop("001.json")
            else:
                files["body.md"] = "Changed at final authoritative read"
            env[2]["issue"] = store("issue", files)
        return read(*args, **kwargs)

    def final_identity(*args, **kwargs):
        value, uuid = identify(*args, **kwargs)
        if armed and change == "identity":
            reached.append(change)
            return replace(value, created_at="replacement"), uuid
        return value, uuid

    def confirm(*args, **kwargs):
        nonlocal armed
        armed = True
        return True

    mocker.patch.object(issue_outbox, "store_outbox", side_effect=final_read)
    mocker.patch.object(service, "instance_identity", side_effect=final_identity)
    mocker.patch("jailbee.prompting._confirm", side_effect=confirm)
    result = CliRunner().invoke(app, ["outbox", "apply", "feature", "issue/001.json"])
    assert result.exit_code == 2, result.output
    assert reached == [change]
    assert result.stderr
    assert_publication_refused(publication_env)


@pytest.mark.parametrize(
    "boundary, late",
    [
        ("login", False),
        ("issue", False),
        ("labels", False),
        ("outbox", False),
        ("pr-read", False),
        ("pr-login", False),
        ("issue", True),
        ("outbox", True),
        ("pr-read", True),
    ],
)
def test_apply_transport_failure_has_safe_execution_diagnostic(
    publication_env,
    mocker,
    boundary,
    late,
    typed_confirmations,
):
    from jailbee import issue_github, issue_outbox, pr
    from jailbee.orchestration.store import StoreError

    env = publication_env[0]
    kind = "pr" if boundary.startswith("pr-") else "issue"
    if boundary == "issue":
        issue_edit(env)
    failure = "transport [bold]down[/bold]\x1b\r"
    owner, name, error = {
        "login": (issue_github, "current_login", issue_github.IssueGithubReadError),
        "issue": (issue_github, "get_issue", issue_github.IssueGithubReadError),
        "labels": (issue_github, "list_labels", issue_github.IssueGithubReadError),
        "outbox": (issue_outbox, "store_outbox", StoreError),
        "pr-read": (pr, "resolve_pr", pr.PrError),
        "pr-login": (pr, "gh_login", pr.PrError),
    }[boundary]

    def fail():
        mocker.patch.object(owner, name, side_effect=error(failure))

    if not late:
        fail()

    def confirm(*args, **kwargs):
        fail()
        return True

    prompt = mocker.patch("jailbee.prompting._confirm", side_effect=confirm)
    result = CliRunner().invoke(app, ["outbox", "apply", "feature", f"{kind}/001.json"])
    assert result.exit_code == 1, result.output
    assert "transport [bold]down[/bold]" in result.stderr
    assert "\x1b" not in result.stderr and "\r" not in result.stderr
    assert prompt.call_count == int(late)
    assert_publication_refused(publication_env)


@pytest.mark.parametrize("kind", ["issue", "pr"])
def test_apply_mutation_failure_is_execution_and_retains_progress(publication_env, kind):
    from jailbee import issue_github, pr
    from tests.outbox_journal_fake import journal_key

    env, create, comment, review = publication_env
    if kind == "issue":
        create.side_effect = issue_github.IssueGithubMutationError("secret detail", uncertain=True)
    else:
        review.side_effect = pr.PrError("write [bold]failed[/bold]\x1b")
    result = CliRunner().invoke(app, ["outbox", "apply", "feature", f"{kind}/001.json", "-y"])
    assert result.exit_code == 1, result.output
    assert "\x1b" not in result.stderr
    env[1].exec.assert_not_called()
    if kind == "issue":
        assert "secret detail" not in result.output
        assert "outcome is uncertain" in result.stderr
        assert env[5].load(journal_key(IDENTITY, "001.json")).actions[0].state == "uncertain"
        comment.assert_not_called()
        review.assert_not_called()
    else:
        assert "write [bold]failed[/bold]" in result.stderr
        assert "re-running skips what landed" in result.output
        # A PrError leaves the action pending (nothing prepared or applied) and
        # the proposal in the store, so a rerun retries it.
        from tests.pr_store_support import journal

        assert "001.json" in env[2]["pr"].as_dict()
        current = journal("001.json", uuid=UUID)
        assert current is None or [a for a in current.actions if a.state != "pending"] == []
        create.assert_not_called()
        comment.assert_not_called()


@pytest.mark.parametrize("kind", ["issue", "pr"])
def test_apply_confirmation_rechecks_scope(publication_env, mocker, kind):
    from jailbee.remote_ssh.repo_scope import RemoteRepoScope

    scope = mocker.patch(
        "jailbee.remote_ssh.repo_scope.scope_for_session", return_value=RemoteRepoScope(frozenset())
    )

    def confirm(*args, **kwargs):
        scope.return_value = RemoteRepoScope(frozenset({"acme"}))
        return True

    mocker.patch("jailbee.prompting._confirm", side_effect=confirm)
    result = CliRunner().invoke(app, ["outbox", "apply", "feature", f"{kind}/001.json"])
    assert result.exit_code == 2, result.output
    for mutation in publication_env[1:]:
        mutation.assert_not_called()
    publication_env[0][1].exec.assert_not_called()


@pytest.mark.parametrize("kind", ["issue", "pr"])
def test_apply_scope_refusal_precedes_local_reads(publication_env, mocker, kind):
    from jailbee.remote_ssh.repo_scope import RemoteRepoScope

    mocker.patch(
        "jailbee.remote_ssh.repo_scope.scope_for_session",
        return_value=RemoteRepoScope(frozenset({"acme"})),
    )
    result = CliRunner().invoke(app, ["outbox", "apply", "feature", f"{kind}/001.json", "-y"])
    assert result.exit_code == 2, result.output
    publication_env[0][3].assert_not_called()
    assert_publication_refused(publication_env)


@pytest.mark.parametrize("kind", ["issue", "pr"])
def test_apply_confirmation_reloads_target_config(
    publication_env, mocker, kind, typed_confirmations
):
    env = publication_env[0]
    changed = env[0].model_copy(
        update={"container_user": env[0].container_user.model_copy(update={"uid": 2345})}
    )
    loader = mocker.patch("jailbee.config.load_repo_config", return_value=env[0])

    def confirm(*args, **kwargs):
        loader.return_value = changed
        return True

    mocker.patch("jailbee.prompting._confirm", side_effect=confirm)
    result = CliRunner().invoke(app, ["outbox", "apply", "feature", f"{kind}/001.json"])
    assert result.exit_code == 2, result.output
    assert "target config changed" in result.stderr
    assert_publication_refused(publication_env)


@pytest.mark.parametrize("kind", ["issue", "pr"])
def test_apply_inspected_revision_refuses_drift_before_remote_gate(publication_env, mocker, kind):
    from jailbee import issue_github, pr

    shown = CliRunner().invoke(app, ["outbox", "show", "feature", f"{kind}/001.json", "-o", "json"])
    assert shown.exit_code == 0, shown.output
    token = json.loads(shown.stdout)["proposal"]["revision"]
    env = publication_env[0]
    files = env[2][kind].as_dict()
    payload = json.loads(files["001.json"])
    payload["actions"][0]["body"] = "Changed since inspection"
    files["001.json"] = json.dumps(payload)
    env[2][kind] = store(kind, files)
    prompt = mocker.patch(
        "jailbee.prompting._confirm", side_effect=AssertionError("stale token prompted")
    )
    result = CliRunner().invoke(
        app, ["outbox", "apply", "feature", f"{kind}/001.json", "--revision", token, "-y"]
    )
    assert result.exit_code == 2, result.output
    assert "refresh" in result.stderr
    issue_github.current_login.assert_not_called()
    pr.resolve_pr.assert_not_called()
    prompt.assert_not_called()
    assert_publication_refused(publication_env)


@pytest.mark.parametrize("kind", ["issue", "pr"])
def test_apply_read_only_plan_runs_one_domain_preflight(publication_env, kind):
    from jailbee import issue_github, pr

    result = CliRunner().invoke(
        app, ["outbox", "apply", "feature", f"{kind}/001.json", "--dry-run"]
    )
    assert result.exit_code == 0, result.output
    assert "Dry run" in result.output
    if kind == "issue":
        issue_github.current_login.assert_called_once()
        issue_github.get_issue.assert_called_once()
        issue_github.list_labels.assert_called_once()
    else:
        pr.resolve_pr.assert_called_once()
    assert_publication_refused(publication_env)


@pytest.mark.parametrize("kind", ["issue", "pr"])
def test_apply_uses_target_owned_config_before_local_reads(
    publication_env,
    mocker,
    make_cfg,
    tmp_path,
    kind,
):
    from jailbee import git
    from tests.test_outbox_commands import register

    env = publication_env[0]
    caller_root = tmp_path / "caller"
    caller_root.mkdir()
    caller = make_cfg(caller_root, container_prefix="caller")
    target = env[0].model_copy(
        update={"container_user": env[0].container_user.model_copy(update={"uid": 2345})}
    )
    register("acme", target.repo_root)
    mocker.patch(
        "jailbee.config.load_repo_config",
        side_effect=lambda root: caller if root == caller_root else target,
    )
    mocker.patch("jailbee.config.load_config", return_value=caller)
    result = CliRunner().invoke(
        app,
        [
            "outbox",
            "apply",
            "acme-feature",
            f"{kind}/001.json",
            "--config",
            "caller.yaml",
            "--dry-run",
        ],
    )
    assert result.exit_code == 0, result.output
    assert {call.args[0] for call in git.get_remote_url.call_args_list} == {target.repo_root}
    assert_publication_refused(publication_env)


@pytest.mark.parametrize("kind", ["issue", "pr"])
def test_apply_retry_preserves_recorded_receipt_and_only_confirms_pending(
    publication_env,
    mocker,
    kind,
    typed_confirmations,
):
    from jailbee import issue_github, pr
    from tests.outbox_journal_fake import journal_key

    env, create, comment, review = publication_env
    if kind == "issue":
        comment.side_effect = issue_github.IssueGithubMutationError("timeout", uncertain=True)
        first = CliRunner().invoke(app, ["outbox", "apply", "feature", "issue/001.json", "-y"])
        assert first.exit_code == 1, first.output
        journal = env[5].load(journal_key(IDENTITY, "001.json"))
        assert [(a.index, a.state, a.issue) for a in journal.actions] == [
            (0, "applied", 73),
            (1, "uncertain", None),
        ]
        create.reset_mock()
        comment.reset_mock()
        retry = CliRunner().invoke(app, ["outbox", "apply", "feature", "issue/001.json", "-y"])
        assert retry.exit_code == 2, retry.output
        assert "uncertain" in retry.stderr
        create.assert_not_called()
        comment.assert_not_called()
        env[1].exec.assert_not_called()
        assert env[5].load(journal_key(IDENTITY, "001.json")) == journal
    else:
        files = env[2][kind].as_dict()
        payload = json.loads(files["001.json"])
        payload["actions"].append({"type": "comment", "body": "Still pending"})
        files["001.json"] = json.dumps(payload)
        files["001.json.progress.json"] = json.dumps(
            {"applied": [0], "urls": {"0": "https://github.com/acme/repo/pull/42#review-1"}}
        )
        env[2][kind] = store(kind, files)
        pending = mocker.patch.object(pr, "add_issue_comment", return_value="receipt")
        prompt = mocker.spy(prompting, "_confirm")
        retry = CliRunner().invoke(app, ["outbox", "apply", "feature", "pr/001.json"], input="y\n")
        assert retry.exit_code == 0, retry.output
        prompt.assert_called_once_with("Publish 1 pending actions?", False)
        review.assert_not_called()
        pending.assert_called_once_with(env[0].repo_root, 42, "Still pending", repo="acme/repo")
        assert "Already published (skipped): [0]" in retry.output


@pytest.mark.parametrize("name", ["ls", "show", "drop", "apply", "browse"])
def test_colliding_container_uses_public_browse_leaf(env, name):
    env[6]["name"] = f"acme-{name}"
    env[1].exists.side_effect = lambda value: value == env[6]["name"]
    result = CliRunner().invoke(app, ["outbox", "browse", name])
    assert result.exit_code == 0, result.output
    assert f"acme-{name}" in result.output


# --- omitted container / proposal -------------------------------------------

_ISSUE = ProposalId("issue", "001.json")


def _only_issue(env):
    """Leave the issue proposal as the single pending one in the single container."""
    env[2]["pr"] = store("pr", {})


def _off_tty(mocker):
    mocker.patch("jailbee.prompting.is_interactive", return_value=False)


def _on_tty(mocker):
    mocker.patch("jailbee.prompting.is_interactive", return_value=True)


def test_show_without_arguments_takes_the_only_proposal(env, mocker):
    _off_tty(mocker)
    _only_issue(env)
    result = CliRunner().invoke(app, ["outbox", "show", "-o", "json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["proposal"]["actions"][0]["index"] == 0
    assert "Using container acme-feature" in result.stderr
    assert "Using proposal issue/001.json" in result.stderr


def test_show_with_several_proposals_off_a_tty_names_them(env, mocker):
    _off_tty(mocker)
    result = CliRunner().invoke(app, ["outbox", "show", "feature"])
    assert result.exit_code == 2
    text = panel_text(result.output)
    assert "issue/001.json" in text and "pr/001.json" in text


def test_drop_without_arguments_asks_even_for_one(env, mocker):
    _on_tty(mocker)
    _only_issue(env)
    select = mocker.patch("jailbee.prompting._select", side_effect=[IDENTITY.full_name, _ISSUE])
    result = CliRunner().invoke(app, ["outbox", "drop", "-y"])
    assert result.exit_code == 0, result.output
    assert [c.args[0] for c in select.call_args_list] == ["container", "proposal"]
    env[4].assert_called_once()


def test_drop_with_a_named_container_asks_only_for_the_proposal(env, mocker):
    _on_tty(mocker)
    select = mocker.patch("jailbee.prompting._select", return_value=_ISSUE)
    result = CliRunner().invoke(app, ["outbox", "drop", "feature", "-y"])
    assert result.exit_code == 0, result.output
    assert [c.args[0] for c in select.call_args_list] == ["proposal"]
    env[4].assert_called_once()


def test_drop_with_both_given_never_asks(env, mocker):
    _on_tty(mocker)
    select = mocker.patch("jailbee.prompting._select", side_effect=AssertionError("asked"))
    result = CliRunner().invoke(app, ["outbox", "drop", "feature", "issue/001.json", "-y"])
    assert result.exit_code == 0, result.output
    select.assert_not_called()


@pytest.mark.parametrize("answers", [[None], [IDENTITY.full_name, None]])
def test_drop_cancel_at_either_prompt_drops_nothing(env, mocker, answers):
    _on_tty(mocker)
    _only_issue(env)
    mocker.patch("jailbee.prompting._select", side_effect=answers)
    result = CliRunner().invoke(app, ["outbox", "drop", "-y"])
    assert result.exit_code == 1, result.output
    env[4].assert_not_called()


@pytest.mark.parametrize("answers", [[None], [IDENTITY.full_name, None]])
def test_apply_cancel_at_either_prompt_applies_nothing(env, mocker, answers):
    _on_tty(mocker)
    _only_issue(env)
    mocker.patch("jailbee.prompting._select", side_effect=answers)
    applied = mocker.patch("jailbee.outbox.commands.apply_selected", return_value=0)
    result = CliRunner().invoke(app, ["outbox", "apply", "-y"])
    assert result.exit_code == 1, result.output
    applied.assert_not_called()


def test_apply_asks_even_for_one_and_passes_the_choice(env, mocker):
    _on_tty(mocker)
    _only_issue(env)
    select = mocker.patch("jailbee.prompting._select", side_effect=[IDENTITY.full_name, _ISSUE])
    applied = mocker.patch("jailbee.outbox.commands.apply_selected", return_value=0)
    result = CliRunner().invoke(app, ["outbox", "apply", "-y"])
    assert result.exit_code == 0, result.output
    assert select.call_count == 2
    assert applied.call_args.args[2:4] == (IDENTITY.full_name, _ISSUE)


def test_apply_without_arguments_off_a_tty_names_candidates(env, mocker):
    _off_tty(mocker)
    _only_issue(env)
    applied = mocker.patch("jailbee.outbox.commands.apply_selected", return_value=0)
    result = CliRunner().invoke(app, ["outbox", "apply"])
    assert result.exit_code == 2
    assert "acme-feature" in panel_text(result.output)
    applied.assert_not_called()


@pytest.mark.parametrize("leaf", ["show", "drop", "apply"])
def test_no_pending_proposals_is_a_reason_with_no_side_effect(env, mocker, leaf):
    _on_tty(mocker)
    env[2]["pr"] = store("pr", {})
    env[2]["issue"] = store("issue", {})
    select = mocker.patch("jailbee.prompting._select", side_effect=AssertionError("asked"))
    result = CliRunner().invoke(app, ["outbox", leaf])
    assert result.exit_code == 2, result.output
    assert "no container has pending proposals" in panel_text(result.output)
    select.assert_not_called()
    env[4].assert_not_called()


def test_drop_named_container_without_proposals_is_a_reason(env, mocker):
    _on_tty(mocker)
    env[2]["pr"] = store("pr", {})
    env[2]["issue"] = store("issue", {})
    select = mocker.patch("jailbee.prompting._select", side_effect=AssertionError("asked"))
    result = CliRunner().invoke(app, ["outbox", "drop", "feature", "-y"])
    assert result.exit_code == 2, result.output
    assert "no pending proposals in feature" in panel_text(result.output)
    select.assert_not_called()
    env[4].assert_not_called()


def test_drop_named_unavailable_container_reports_the_error_not_none(env, mocker):
    _on_tty(mocker)
    broken = ContainerView(
        None, "acme-feature", False, "container acme-feature is not running", (), ()
    )
    mocker.patch("jailbee.outbox.commands.discover", return_value=(broken,))
    select = mocker.patch("jailbee.prompting._select", side_effect=AssertionError("asked"))
    result = CliRunner().invoke(app, ["outbox", "drop", "feature", "-y"])
    assert result.exit_code == 2, result.output
    text = panel_text(result.output)
    assert "acme-feature is not running" in text
    assert "no pending proposals" not in text
    select.assert_not_called()
    env[4].assert_not_called()


def test_drop_named_container_with_one_proposal_still_asks(env, mocker):
    """`destructive=True` must hold on the named path: a lone proposal is not auto-taken."""
    _on_tty(mocker)
    _only_issue(env)
    select = mocker.patch("jailbee.prompting._select", return_value=_ISSUE)
    result = CliRunner().invoke(app, ["outbox", "drop", "feature", "-y"])
    assert result.exit_code == 0, result.output
    assert select.call_count == 1
    env[4].assert_called_once()


def _description_store():
    manifest = {
        "version": 1,
        "repo": ".",
        "pr": 42,
        "head_sha": "a" * 40,
        "actions": [
            {
                "type": "description",
                "title": "**Not** bold",
                "body": "## Summary\n\n- **first** item\n- second item\n",
            }
        ],
    }
    return store("pr", {"001.json": json.dumps(manifest)})


def test_show_pipe_keeps_markdown_bodies_verbatim(env):
    env[2]["pr"] = _description_store()
    result = CliRunner().invoke(app, ["outbox", "show", "feature", "pr/001.json"])
    assert result.exit_code == 0, result.output
    assert "## Summary" in result.stdout and "- **first** item" in result.stdout
    assert "\x1b[" not in result.stdout


def test_show_color_renders_markdown_bodies_into_a_pipe(env, mocker, monkeypatch):
    # The dashboard's pager reads a pipe; the width comes from stderr's terminal.
    monkeypatch.delenv("NO_COLOR")
    monkeypatch.setenv("TERM", "xterm-256color")
    mocker.patch("jailbee.outbox.markdown_view.os.get_terminal_size").return_value.columns = 60
    env[2]["pr"] = _description_store()
    result = CliRunner().invoke(app, ["outbox", "show", "feature", "pr/001.json", "--color"])
    assert result.exit_code == 0, result.output
    shown, raw = result.stdout.split("Raw manifest:")
    assert "\x1b[" in shown
    plain = Text.from_ansi(shown).plain
    assert "## Summary" not in plain and "**first**" not in plain
    assert "Summary" in plain and "first item" in plain
    # A title is published as plain text, so it is shown as one.
    assert "Title: **Not** bold" in plain
    # The raw manifest stays the exact input to compare the rendering against.
    assert "\x1b[" not in raw and "**first** item" in raw


def test_show_no_color_keeps_bodies_verbatim_on_a_terminal(env, mocker):
    mocker.patch("jailbee.outbox.markdown_view._terminal_width", return_value=60)
    env[2]["pr"] = _description_store()
    result = CliRunner().invoke(app, ["outbox", "show", "feature", "pr/001.json", "--no-color"])
    assert result.exit_code == 0, result.output
    assert "- **first** item" in result.stdout.split("Raw manifest:")[0]


@pytest.mark.parametrize(
    "interactive,flags,draft,chooser",
    [
        (True, ["--draft"], True, False),
        (True, [], False, True),
        (True, ["-y"], False, False),
        (False, ["-y", "--draft"], True, False),
        (False, [], False, False),
    ],
)
def test_outbox_apply_draft_wiring(
    env, mocker, interactive, flags, draft, chooser, typed_confirmations
):
    from jailbee.outbox.publish import ask_publish_mode

    mocker.patch("jailbee.prompting.is_interactive", return_value=interactive)
    applied = mocker.patch("jailbee.outbox.commands.apply_selected", return_value=0)
    confirm = mocker.patch("jailbee.prompting._confirm", return_value=False)
    result = CliRunner().invoke(app, ["outbox", "apply", "feature", "pr/001.json", *flags])
    assert result.exit_code == 0, result.output
    kw = applied.call_args.kwargs
    assert kw["options"].draft is draft
    assert kw.get("choose_mode") is (ask_publish_mode if chooser else None)
    if draft:
        assert kw["confirm"](3) is ("-y" in flags)
        if "-y" not in flags:
            assert "as a draft review" in confirm.call_args.args[0]
            assert confirm.call_args.args[1] is False


def test_outbox_apply_draft_off_tty_refuses(publication_env, mocker):
    mocker.patch("jailbee.prompting.is_interactive", return_value=False)
    picker = mocker.patch("jailbee.prompting._select", side_effect=AssertionError("picker"))
    draft = mocker.patch("jailbee.pr_draft.DraftSession")
    result = CliRunner().invoke(app, ["outbox", "apply", "feature", "pr/001.json", "--draft"])
    assert result.exit_code != 0, result.output
    assert "confirmation" in result.output or "Aborted" in result.output
    picker.assert_not_called()
    draft.assert_not_called()


def test_apply_dry_run_json_one_line(env, mocker):
    def fake(cfg, incus, name, pid, **kwargs):
        kwargs["plan_sink"]({"schema": 1, "proposal": str(pid), "note": "café [red]x"})
        return 0

    mocker.patch("jailbee.outbox.commands.apply_selected", side_effect=fake)
    result = CliRunner().invoke(
        app, ["outbox", "apply", "feature", "issue/001.json", "--dry-run", "-o", "json"]
    )
    assert result.exit_code == 0, result.output
    lines = result.stdout.splitlines()
    assert len(lines) == 1
    assert json.loads(lines[0])["proposal"] == "issue/001.json"
    assert json.loads(lines[0])["note"] == "café [red]x"


def test_apply_json_requires_dry_run(env, mocker):
    apply = mocker.patch("jailbee.outbox.commands.apply_selected")
    result = CliRunner().invoke(app, ["outbox", "apply", "feature", "issue/001.json", "-o", "json"])
    assert result.exit_code == 2
    assert "--dry-run" in result.output
    apply.assert_not_called()


def test_apply_dry_run_json_never_prompts(env, mocker):
    mocker.patch("jailbee.prompting.is_interactive", return_value=True)
    apply = mocker.patch("jailbee.outbox.commands.apply_selected", return_value=0)
    prompt = mocker.spy(prompting, "_confirm")
    result = CliRunner().invoke(
        app, ["outbox", "apply", "feature", "pr/001.json", "--dry-run", "-o", "json"]
    )
    assert result.exit_code == 0, result.output
    kwargs = apply.call_args.kwargs
    assert kwargs["choose_mode"] is None
    assert kwargs["confirm_foreign"] is None
    assert kwargs["plan_sink"] is not None
    assert kwargs["options"].foreign is False
    prompt.assert_not_called()


def test_apply_real_dry_run_json_is_parseable(publication_env, capsys):
    result = CliRunner().invoke(
        app, ["outbox", "apply", "feature", "issue/001.json", "--dry-run", "-o", "json"]
    )
    assert result.exit_code == 0, result.output
    (line,) = result.stdout.splitlines()
    data = json.loads(line)
    assert data["kind"] == "issue" and len(data["actions"]) == 3


# `jb review apply` / `jb issue apply` are kind-scoped aliases of `jb outbox apply`:
# one publish path, so the same proposal must yield the same output, exit code,
# prompts and GitHub effects whichever spelling published it.

_ALIAS = {"pr": "review", "issue": "issue"}


@pytest.mark.parametrize("kind", ["issue", "pr"])
@pytest.mark.parametrize(
    ("flags", "answer"), [(["-y"], ""), ([], "n\n"), ([], "y\n"), (["--dry-run"], "")]
)
def test_kind_alias_apply_matches_outbox_apply(
    publication_env, mocker, kind, flags, answer, typed_confirmations
):
    env, create, comment, review = publication_env
    originals = {k: env[2][k].as_dict() for k in ("pr", "issue")}

    def run(args):
        # Each spelling starts from the same store: proposals and no journals.
        with broker().transaction() as con:
            for table in ("outbox_journal", "outbox_journal_action"):
                con.execute(f"DELETE FROM {table} WHERE uuid=?", (UUID,))
        for k, files in originals.items():
            env[2][k] = store(k, files)
        for mock in (create, comment, review):
            mock.reset_mock()
        prompt = mocker.spy(prompting, "_confirm")
        result = CliRunner().invoke(app, args, input=answer, env={"COLUMNS": "200"})
        effects = (
            result.exit_code,
            result.output,
            [c.args for c in prompt.call_args_list],
            create.call_count,
            comment.call_count,
            review.call_count,
            sorted(env[2][kind].as_dict()),
        )
        mocker.stop(prompt)
        return effects

    unified = run(["outbox", "apply", "feature", f"{kind}/001.json", *flags])
    alias = run([_ALIAS[kind], "apply", "feature", "001.json", *flags])
    assert alias == unified


@pytest.mark.parametrize("kind", ["issue", "pr"])
def test_kind_alias_apply_offers_only_its_own_kind(env, mocker, kind):
    _on_tty(mocker)
    select = mocker.patch("jailbee.prompting._select", return_value=ProposalId(kind, "001.json"))
    applied = mocker.patch("jailbee.outbox.commands.apply_selected", return_value=0)
    result = CliRunner().invoke(app, [_ALIAS[kind], "apply", "feature", "-y"])
    assert result.exit_code == 0, result.output
    (call,) = select.call_args_list
    offered = [o.value for o in call.args[1]]
    assert offered and all(p.kind == kind for p in offered)
    assert applied.call_args.args[3] == ProposalId(kind, "001.json")


@pytest.mark.parametrize("kind", ["issue", "pr"])
def test_kind_alias_apply_without_its_kind_pending_is_a_reason(env, mocker, kind):
    _on_tty(mocker)
    env[2][kind] = store(kind, {})
    applied = mocker.patch("jailbee.outbox.commands.apply_selected", return_value=0)
    result = CliRunner().invoke(app, [_ALIAS[kind], "apply"])
    assert result.exit_code == 2, result.output
    assert "no container has pending proposals" in panel_text(result.output)
    applied.assert_not_called()


@pytest.mark.parametrize(
    "args",
    [["review", "ls"], ["review", "show"], ["review", "drop"], ["issue", "show"]],
)
def test_deprecated_review_and_issue_leaves_are_removed(args):
    result = CliRunner().invoke(app, [*args, "--help"])
    assert result.exit_code == 2
    assert "No such command" in result.output


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        (["--manifest", "001.json"], ProposalId("issue", "001.json")),
        (["issue/001.json"], ProposalId("issue", "001.json")),
        (["001.json", "--manifest", "001.json"], ProposalId("issue", "001.json")),
    ],
)
def test_issue_apply_takes_the_manifest_as_argument_or_option(env, mocker, args, expected):
    applied = mocker.patch("jailbee.outbox.commands.apply_selected", return_value=0)
    result = CliRunner().invoke(app, ["issue", "apply", "feature", *args, "-y"])
    assert result.exit_code == 0, result.output
    assert applied.call_args.args[3] == expected


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (
            ["issue", "apply", "feature", "001.json", "--manifest", "002.json"],
            "give the manifest once",
        ),
        (["issue", "apply", "feature", "pr/001.json"], "not an issue proposal"),
        (["review", "apply", "feature", "issue/001.json"], "not a pr proposal"),
    ],
)
def test_kind_alias_apply_refuses_an_ambiguous_or_other_kind_manifest(env, mocker, args, message):
    applied = mocker.patch("jailbee.outbox.commands.apply_selected", return_value=0)
    result = CliRunner().invoke(app, [*args, "-y"])
    assert result.exit_code == 2, result.output
    assert message in " ".join(result.output.split())
    applied.assert_not_called()


@pytest.mark.parametrize(
    ("kind", "flags"),
    [("pr", ["--force"]), ("pr", ["--draft"]), ("pr", ["--foreign"]), ("issue", ["--foreign"])],
)
def test_kind_alias_apply_passes_its_flags_as_outbox_apply_does(env, mocker, kind, flags):
    mocker.patch("jailbee.prompting.is_interactive", return_value=False)
    applied = mocker.patch("jailbee.outbox.commands.apply_selected", return_value=0)
    calls = []
    for args in (
        ["outbox", "apply", "feature", f"{kind}/001.json", *flags, "-y"],
        [_ALIAS[kind], "apply", "feature", "001.json", *flags, "-y"],
    ):
        result = CliRunner().invoke(app, args)
        assert result.exit_code == 0, result.output
        calls.append(applied.call_args)
    assert calls[0].args[2:] == calls[1].args[2:]
    assert calls[0].kwargs["options"] == calls[1].kwargs["options"]
    assert getattr(calls[1].kwargs["options"], flags[0].lstrip("-")) is True


# --- a PR creation is published by `pr push` ---------------------------------


def _source_manifest() -> str:
    return json.dumps(
        {
            "version": 1,
            "repo": "acme/repo",
            "pr": 7,
            "head_sha": None,
            "source": "refs/heads/topic",
            "source_sha": "a" * 40,
            "actions": [],
        }
    )


def test_apply_on_a_source_manifest_runs_its_source_push(env, mocker):
    env[2]["pr"] = store("pr", {"002.json": _source_manifest()})
    push = mocker.patch("jailbee.pr_push_run.run_pr_push")
    applied = mocker.patch("jailbee.outbox.commands.apply_selected")
    result = CliRunner().invoke(app, ["outbox", "apply", "feature", "pr/002.json", "-y"])
    assert result.exit_code == 0, result.output
    push.assert_called_once()
    assert push.call_args.args[2] == "acme-feature"
    assert push.call_args.kwargs == {"source_manifest": "002.json", "yes": True}
    applied.assert_not_called()
    assert "jailbee pr push feature --source-manifest 002.json" in result.output


@pytest.mark.parametrize(
    ("scope", "target", "kwargs"),
    [
        ({"kind": "repo"}, "jailbee.pr_push_run.run_pr_push", {}),
        (
            {"kind": "submodule", "path": "libs/x"},
            "jailbee.pr_push_run.run_submodule_pr_push",
            {"path": "libs/x", "yes": False},
        ),
    ],
)
def test_apply_on_a_proposal_awaiting_its_pr_runs_pr_push(env, mocker, scope, target, kwargs):
    mocker.patch("jailbee.outbox.commands.pr_creation", return_value=scope)
    push = mocker.patch(target)
    applied = mocker.patch("jailbee.outbox.commands.apply_selected")
    result = CliRunner().invoke(app, ["outbox", "apply", "feature", "pr/001.json"])
    assert result.exit_code == 0, result.output
    push.assert_called_once()
    assert push.call_args.args[2] == "acme-feature"
    assert push.call_args.kwargs == kwargs
    applied.assert_not_called()


@pytest.mark.parametrize(
    ("scope", "target", "kwargs"),
    [
        ({"kind": "repo"}, "jailbee.pr_push_run.run_pr_push", {}),
        ({"kind": "source", "manifest": "s.json"}, "jailbee.pr_push_run.run_pr_push",
         {"source_manifest": "s.json", "yes": True}),
        ({"kind": "submodule", "path": "libs/x"}, "jailbee.pr_push_run.run_submodule_pr_push",
         {"path": "libs/x", "yes": True}),
    ],
)  # fmt: skip
def test_apply_yes_skips_only_the_publish_confirmation_of_a_pr_creation(
    env, mocker, scope, target, kwargs
):
    """`-y` is never forwarded to the choices `pr push` makes (foreign head, submodules)."""
    mocker.patch("jailbee.outbox.commands.pr_creation", return_value=scope)
    push = mocker.patch(target)
    result = CliRunner().invoke(app, ["outbox", "apply", "feature", "pr/001.json", "-y"])
    assert result.exit_code == 0, result.output
    assert push.call_args.kwargs == kwargs


def test_apply_pr_creation_keeps_pr_push_exit_status(env, mocker):
    import typer

    mocker.patch("jailbee.outbox.commands.pr_creation", return_value={"kind": "repo"})
    mocker.patch("jailbee.pr_push_run.run_pr_push", side_effect=typer.Exit(1))
    result = CliRunner().invoke(app, ["outbox", "apply", "feature", "pr/001.json"])
    assert result.exit_code == 1, result.output


def test_apply_pr_creation_dry_run_names_the_command_and_runs_nothing(env, mocker):
    mocker.patch("jailbee.outbox.commands.pr_creation", return_value={"kind": "repo"})
    push = mocker.patch("jailbee.pr_push_run.run_pr_push")
    result = CliRunner().invoke(app, ["outbox", "apply", "feature", "pr/001.json", "--dry-run"])
    assert result.exit_code == 0, result.output
    assert "jailbee pr push feature" in result.output
    push.assert_not_called()


@pytest.mark.parametrize(
    "extra", [["--draft"], ["--force"], ["--foreign"], ["--dry-run", "-o", "json"]]
)
def test_apply_pr_creation_refuses_manifest_only_options(env, mocker, extra):
    mocker.patch("jailbee.outbox.commands.pr_creation", return_value={"kind": "repo"})
    push = mocker.patch("jailbee.pr_push_run.run_pr_push")
    result = CliRunner().invoke(app, ["outbox", "apply", "feature", "pr/001.json", *extra])
    assert result.exit_code == 2, result.output
    push.assert_not_called()
