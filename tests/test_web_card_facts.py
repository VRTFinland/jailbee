"""The structured facts behind the web container card, through the state wire and the projection."""

from __future__ import annotations

import re
import time
from datetime import timedelta
from typing import Any

import pytest

pytest.importorskip("fastapi")

from jailbee.agent_status import AgentSummary, SessionMark
from jailbee.config.models_litellm import LiteLLMConfig, LiteLLMRepoView
from jailbee.dashboard.model import RepoGroup
from jailbee.git_status import GitStatus
from jailbee.host_target import SyncTarget
from jailbee.lifecycle import ContainerInfo
from jailbee.litellm_render import alias_routes
from jailbee.orchestration.view import ChildView
from jailbee.remote_ssh.repo_scope import RemoteRepoScope
from jailbee.state_service.gatherer import Cadence, Gatherer
from jailbee.state_service.protocol import Snapshot, decode, encode
from jailbee.web import error_text
from jailbee.web.protocol import (
    CardGit,
    CardSession,
    ContainerCard,
    ContainerJob,
    ContainerRow,
    FrontPageView,
)
from jailbee.web.view import front_page_view
from tests.load_env import scaled
from tests.web_fakes import START, container, repo_group, snapshot_of

ALL = RemoteRepoScope(frozenset())


def page(*groups: RepoGroup, excluded: tuple[str, ...] = (), **options: Any) -> FrontPageView:
    return front_page_view(
        snapshot_of(*groups), RemoteRepoScope(frozenset(excluded)), START, **options
    )


def rows(view: FrontPageView) -> dict[str, ContainerRow]:
    return {row.name: row for repo in view.repos for row in repo.containers}


def card(view: FrontPageView, name: str = "alpha-one") -> ContainerCard:
    return rows(view)[name].card


def claude(*marks: SessionMark) -> tuple[AgentSummary, ...]:
    return (
        AgentSummary(
            "claude",
            marks[0].state,
            marks[0].since,
            None,
            len(marks),
            session_ids=tuple(m.session_id for m in marks if m.session_id),
            sessions=marks,
        ),
    )


# ---- sessions: identity, title, route ----


def test_session_identity_is_missing_unique_or_ambiguous_across_visible_containers():
    view = page(
        repo_group(
            "alpha",
            container(
                "alpha-one",
                agent_status=claude(
                    SessionMark("busy", session_id="shared"),
                    SessionMark("idle", session_id="own"),
                    SessionMark("idle"),
                ),
            ),
            container("alpha-two", agent_status=claude(SessionMark("busy", session_id="shared"))),
            container("alpha-three", agent_status=(AgentSummary("codex", "busy", None, None, 1),)),
        )
    )
    assert [s.identity for s in card(view).sessions] == ["ambiguous", "unique", "missing"]
    assert [s.identity for s in card(view, "alpha-two").sessions] == ["ambiguous"]
    assert [s.identity for s in card(view, "alpha-three").sessions] == ["missing"]


def test_a_hidden_repository_neither_makes_a_session_ambiguous_nor_is_disclosed():
    def groups() -> tuple[RepoGroup, RepoGroup]:
        mark = SessionMark("busy", session_id="shared")
        return (
            repo_group("alpha", container("alpha-one", agent_status=claude(mark))),
            repo_group("secret", container("secret-one", "secret", agent_status=claude(mark))),
        )

    assert card(page(*groups())).sessions[0].identity == "ambiguous"
    assert card(page(*groups(), excluded=("secret",))).sessions[0].identity == "unique"


def test_one_session_seen_twice_in_one_container_is_not_ambiguous():
    marks = claude(SessionMark("busy", session_id="s"), SessionMark("idle", session_id="s"))
    view = page(repo_group("alpha", container("alpha-one", agent_status=marks)))
    assert [s.identity for s in card(view).sessions] == ["unique", "unique"]


def test_unreadable_agents_are_told_from_none():
    alpha = repo_group(
        "alpha",
        container("alpha-one"),
        container("alpha-two", agent_status=claude(SessionMark("busy", session_id="s"))),
        container("alpha-off", state="Stopped"),
    )
    beta = repo_group("beta", container("beta-one", "beta"))
    alpha.agent_state_complete = False
    view = page(alpha, beta)
    assert card(view).sessions == []
    assert {name: row.card.sessions_known for name, row in rows(view).items()} == {
        "alpha-one": False,
        "alpha-two": False,  # one was read, another may have been missed
        "alpha-off": True,
        "beta-one": True,
    }


def test_sessions_carry_their_profile_and_say_where_the_title_came_from():
    marks = claude(
        SessionMark("busy", session_id="a", profile="codex", title="Fix the login bug"),
        SessionMark(
            "idle",
            session_id="p",
            profile="codex",
            title="why does it fail?",
            title_is_fallback=True,
        ),
        SessionMark(
            "idle", session_id="b", profile="codex", title="Codex session", title_is_fallback=True
        ),
        SessionMark("idle", session_id="c"),
    )
    view = page(repo_group("alpha", container("alpha-one", agent_status=marks)))
    assert [
        (s.profile, s.title, s.title_is_fallback, s.title_is_generic) for s in card(view).sessions
    ] == [
        ("codex", "Fix the login bug", False, False),
        ("codex", "why does it fail?", True, False),
        ("codex", "Codex session", True, True),
        (None, "Claude session", True, True),
    ]


HOST = LiteLLMConfig.model_validate(
    {
        "routes": {
            "kimi": {
                "model": "openrouter/moonshotai/kimi-k3",
                "context_window": 200000,
                "api_key": "OPENROUTER_KEY",
            }
        }
    }
)


def gathered(model: str | None, view: LiteLLMRepoView, profile: str | None = None) -> CardSession:
    """A session's card facts after a real gather tick and the state wire."""
    mark = SessionMark("idle", START, session_id="s", model=model, profile=profile)
    group = repo_group("alpha", container("alpha-one", agent_status=claude(mark)))
    group.alias_routes = alias_routes(HOST, view)

    class Activity:
        def __call__(self, groups: list[RepoGroup], *_: object) -> None:
            groups[0].containers[0].agent_status = claude(mark)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("jailbee.state_service.gatherer.sample_activity", Activity())
        result = Gatherer(
            None,  # type: ignore[arg-type]  # the gather below never calls Incus
            Cadence(1.0, 1.0, False),
            gather=lambda *a, **k: [group],
            sleep=lambda _: None,
            wall_clock=lambda: START,
            update=lambda: None,
            quota_read=lambda _: [],
        ).tick(active=True, refresh=True, roots=[])
    assert isinstance(result, Snapshot)
    wire = encode(result)
    assert b"alias_routes" not in wire
    received = decode(wire)
    assert isinstance(received, Snapshot)
    return front_page_view(received, ALL, START).repos[0].containers[0].card.sessions[0]


def remapped(**tiers: str) -> LiteLLMConfig:
    return LiteLLMConfig.model_validate({"profiles": {"codex": tiers}})


@pytest.mark.parametrize(
    ("model", "view", "expected"),
    [
        # A native id names itself.
        ("claude-opus-5-5", LiteLLMRepoView(), ("native", None, None, False)),
        ("gpt-6.2-sol", LiteLLMRepoView(), ("native", None, None, False)),
        # A route alias names its route whatever the profiles map today.
        ("jb-default-sol-high", LiteLLMRepoView(), ("route", "sol-high", None, True)),
        ("jb-alpha.sol-high", LiteLLMRepoView(HOST, "alpha"), ("route", "sol-high", None, True)),
        ("jb-default-kimi", LiteLLMRepoView(), ("route", "kimi", None, False)),
        # A tier alias has only today's mapping to go by.
        ("jb.codex.capable", LiteLLMRepoView(), ("current_mapping", "sol-high", "codex", True)),
        (
            "jb-alpha.codex.capable",
            LiteLLMRepoView(remapped(opus="terra-low"), "alpha"),
            ("current_mapping", "terra-low", "codex", True),
        ),
        # The host's alias keeps the host's mapping beside a repo override.
        (
            "jb.codex.capable",
            LiteLLMRepoView(remapped(opus="terra-low"), "alpha"),
            ("current_mapping", "sol-high", "codex", True),
        ),
        # Another repository's alias, a removed route and a removed profile.
        ("jb-beta.sol-high", LiteLLMRepoView(HOST, "alpha"), ("unresolved", None, None, False)),
        ("jb-default-gone", LiteLLMRepoView(), ("unresolved", None, None, False)),
        ("jb.gone.capable", LiteLLMRepoView(), ("unresolved", None, None, False)),
    ],
)
def test_the_observed_model_resolves_to_a_route_with_its_provenance(model, view, expected):
    session = gathered(model, view, "codex")
    assert session.model == model
    assert session.route is not None
    assert (
        session.route.source,
        session.route.route,
        session.route.profile,
        session.route.builtin,
    ) == expected


def test_a_session_without_model_evidence_has_no_route():
    session = gathered(None, LiteLLMRepoView(), "codex")
    assert (session.model, session.route, session.profile) == (None, None, "codex")


# ---- git ----


def git_card(**fields: Any) -> CardGit:
    return card(page(repo_group("alpha", container("alpha-one", **fields)))).git


def status(**fields: Any) -> GitStatus:
    values = {"wt": "?", "ahead_diff": "?", "ahead_count": "?", "conflict": "?", **fields}
    return GitStatus(**values)


def test_git_keeps_unknown_not_applicable_and_zero_apart():
    unknown = git_card(git_status=status())
    assert (unknown.applicable, unknown.wt, unknown.ahead, unknown.behind) == (
        True,
        None,
        None,
        None,
    )
    zero = git_card(
        git_status=status(wt="clean", ahead_count="0", behind_count="0", target_diff="clean")
    )
    assert (zero.applicable, zero.wt, zero.ahead, zero.behind, zero.diff) == (
        True,
        "clean",
        0,
        0,
        "clean",
    )
    unread = git_card(git_status=None)
    assert (unread.applicable, unread.wt) == (True, None)
    mount = git_card(mode="mount", git_status=status(wt="clean", ahead_count="0"))
    assert (mount.applicable, mount.wt, mount.ahead) == (False, None, None)


def test_git_shows_the_worktree_and_a_target_the_container_lacks():
    dirty = git_card(git_status=status(wt="+12 -3", behind_count="4"))
    assert (dirty.wt, dirty.behind, dirty.target_missing) == ("+12 -3", 4, False)
    lacking = git_card(git_status=status(behind_count="•"))
    assert (lacking.behind, lacking.target_missing) == (None, True)


def test_open_conflicts_and_a_predicted_one_are_separate_facts_and_warnings():
    def warnings(**fields: Any) -> list[tuple[str, str]]:
        info = container("alpha-one", git_status=status(**fields))
        return [(w.kind, w.label) for w in card(page(repo_group("alpha", info))).warnings]

    unresolved = ("unresolved", "Unresolved conflicts in 2 files")
    predicted = ("conflict", "Predicted merge conflict")
    assert warnings(conflict="ok", unmerged=0) == []
    assert warnings(conflict="conflict", unmerged=0) == [predicted]
    assert warnings(conflict="ok", unmerged=2) == [unresolved]
    assert warnings(conflict="conflict", unmerged=2) == [unresolved, predicted]
    assert warnings(unmerged=1) == [("unresolved", "Unresolved conflicts in 1 file")]


def test_unread_conflicts_are_told_from_none():
    def known(**fields: Any) -> bool:
        return card(page(repo_group("alpha", container("alpha-one", **fields)))).conflicts_known

    assert known(git_status=status(conflict="ok", unmerged=0)) is True
    assert known(git_status=status(conflict="conflict", unmerged=2)) is True
    assert known(git_status=status(conflict="ok")) is False, "open conflicts not listed"
    assert known(git_status=status(unmerged=0)) is False, "no prediction"
    assert known(git_status=status(conflict="—", unmerged=0)) is False
    assert known(git_status=None) is False
    # A mount-mode container has no Git state of its own: nothing is left unread.
    assert known(mode="mount", git_status=None) is True
    assert known(mode="mount", git_status=status()) is True


# ---- context, inbox, outbox, job ----


def judged(tokens: int, state: str, last: timedelta) -> SessionMark:
    return SessionMark(
        state,
        START,
        session_id=str(tokens),
        context_tokens=tokens,
        context_window=200_000,
        last_event_at=START - last,
        cache_ttl_seconds=3600.0,
    )


def test_the_cache_reading_beside_context_is_that_sessions_own():
    marks = claude(
        judged(10_000, "idle", timedelta(minutes=1)),
        judged(150_000, "idle", timedelta(hours=2)),
    )
    old = AgentSummary("codex", "idle", None, None, 2)
    found = card(page(repo_group("alpha", container("alpha-one", agent_status=(old, *marks)))))
    assert found.context is not None and found.context.context_tokens == 150_000
    assert found.context_session == 3
    session = found.sessions[found.context_session]
    assert session.session_id == "150000"
    assert (session.cache_state, session.cache_age_seconds) == ("cold", 7200.0)

    busy = claude(judged(150_000, "busy", timedelta(minutes=1)))
    found = card(page(repo_group("alpha", container("alpha-one", agent_status=busy))))
    assert found.context_session == 0 and found.sessions[0].cache_state is None
    bare = card(page(repo_group("alpha", container("alpha-one"))))
    assert (bare.context, bare.context_session) == (None, None)


@pytest.mark.parametrize(
    ("pr", "issue", "expected"), [(2, 1, 3), (0, 0, 0), (2, None, None), (None, None, None)]
)
def test_outbox_proposals_are_unavailable_when_either_store_is(pr, issue, expected):
    info = container("alpha-one", outbox_pr=pr, outbox_issue=issue)
    assert card(page(repo_group("alpha", info))).outbox_pending == expected


def job_of(*, readable: bool = True, **fields: Any) -> ContainerJob:
    info = container("alpha-one", job_pid=7, job_started_at=START, **fields)
    job = rows(page(repo_group("alpha", info), job_log_readable=readable))["alpha-one"].job
    assert job is not None
    return job


def test_a_failed_job_says_what_failed_without_host_directories():
    job = job_of(
        job_kind="create",
        job_phase="failed",
        job_live=False,
        job_error="Cannot read /home/someone/work/repo/.jailbee/config.yaml:\n"
        " '/srv/my files/base image' missing, see https://example.test/docs/errors/12",
    )
    assert (job.kind, job.phase, job.failed) == ("create", "failed", True)
    assert job.error == (
        "Cannot read …/config.yaml: '…/base image' missing, see https://example.test/docs/errors/12"
    )


def failure(error: str, **options: Any) -> str | None:
    return job_of(
        job_kind="create", job_phase="failed", job_live=False, job_error=error, **options
    ).error


IN_THE_LOG = "The job failed; its log has the details"


@pytest.mark.parametrize(
    ("error", "shown"),
    [
        (
            "clone of https://user:ghp_tok@github.com/x failed",
            "clone of https://…@github.com/x failed",
        ),
        ("cannot open file:///home/u/secret/repo", "cannot open …/repo"),
        ("cannot open file://nas/home/u/secret/repo", "cannot open …/repo"),
        ("step failed: token=abc123", IN_THE_LOG),
        ('GITHUB_TOKEN="abc 123 def" was refused', IN_THE_LOG),
        ("Authorization: Bearer abc.def.ghi", IN_THE_LOG),
        ("curl --password hunter2 failed", IN_THE_LOG),
        ("bad key sk-ant-api03-abcdef", IN_THE_LOG),
        ("login as user:hunter2@db.example.test failed", IN_THE_LOG),
        ("key aB3dE5fG7hI9jK1lM3nO5pQ7 refused", IN_THE_LOG),
        ('"/home/u/My Docs/secret plan/x" missing', '"…/x" missing'),
        ("/home/u/My Docs/secret plan/x missing", IN_THE_LOG),
        ("file:///home/u/My Docs/secret plan/x missing", IN_THE_LOG),
        ("GET https://x.example.test/a?key=AIzaSyA1 failed", "GET https://x.example.test/a failed"),
        ("GET 'https://x.example.test/a?q=1&k=v': 404", "GET 'https://x.example.test/a': 404"),
        ("GET https://x.example.test/a?q='a'&k=v x", "GET https://x.example.test/a x"),
        ("see https://x.example.test/a#k=AIzaSyA1.", "see https://x.example.test/a."),
        ("see https://x.example.test?k=AIzaSyA1", "see https://x.example.test"),
        # A value in quotes may go on after the URL.
        ('GET https://x.example.test/a?token="abc def"', IN_THE_LOG),
        ("curl -u bob:hunter2 x.example.test", IN_THE_LOG),
        ("curl -ubob:hunter2 x.example.test", IN_THE_LOG),
        ("curl -u 'bob:hunter2' x.example.test", IN_THE_LOG),
        ("curl -fsSu bob:hunter2 x.example.test", IN_THE_LOG),
        ("curl --user bob:hunter2 x.example.test", IN_THE_LOG),
        ("curl --user=bob:hunter2 x.example.test", IN_THE_LOG),
        ("curl --proxy-user bob:hunter2 x.example.test", IN_THE_LOG),
        ("Command '['curl', '-u', 'bob:hunter2']' returned 22", IN_THE_LOG),
        ("mysql -phunter2 failed", IN_THE_LOG),
        ("mysqldump -h db -u root -phunter2 app: denied", IN_THE_LOG),
        ("mariadb -uroot -p'hunter2' app", IN_THE_LOG),
        ("Command '['mysql', '-phunter2']' returned 1", IN_THE_LOG),
        ("password hunter2 rejected", IN_THE_LOG),
        ("the password is hunter2", IN_THE_LOG),
        ("passphrase 'correct horse' rejected", IN_THE_LOG),
        ("DB_PASSWORD p@ssword refused", IN_THE_LOG),
        # Ordinary failures stay readable.
        ("password required", "password required"),
        ("password required!", "password required!"),
        ("password authentication failed", "password authentication failed"),
        ("wrong password for user1", "wrong password for user1"),
        ("the password is incorrect", "the password is incorrect"),
        ("mkdir -p dir failed", "mkdir -p dir failed"),
        ("mysql -p asks for a password", "mysql -p asks for a password"),
        ("mysql -P3306 refused", "mysql -P3306 refused"),
        ("docker run -p8080:80 failed", "docker run -p8080:80 failed"),
        ("curl -u bob asks for a password", "curl -u bob asks for a password"),
        ("systemctl --user start web failed", "systemctl --user start web failed"),
        ("push -u https://x.example.test failed", "push -u https://x.example.test failed"),
        ("unexpected token '}' in JSON", "unexpected token '}' in JSON"),
        ("no match for issue #12? try again", "no match for issue #12? try again"),
        ("couldn't find remote ref origin/topic", "couldn't find remote ref origin/topic"),
        ("fatal: Authentication failed for origin", "fatal: Authentication failed for origin"),
        (f"no such commit {'0a' * 20}", f"no such commit {'0a' * 20}"),
        ("git@github.com:org/repo.git: denied", "git@github.com:org/repo.git: denied"),
    ],
)
def test_a_job_error_never_carries_credentials_or_directories(error: str, shown: str):
    assert failure(error) == shown


class Recording:
    """A pattern that notes how much text it was given."""

    def __init__(self, pattern: re.Pattern[str], given: list[int]) -> None:
        self._pattern, self._given = pattern, given

    def search(self, text: str) -> Any:
        self._given.append(len(text))
        return self._pattern.search(text)

    def sub(self, replacement: str, text: str) -> str:
        self._given.append(len(text))
        return self._pattern.sub(replacement, text)

    def subn(self, replacement: str, text: str) -> tuple[str, int]:
        self._given.append(len(text))
        return self._pattern.subn(replacement, text)


@pytest.fixture
def examined(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """The length of every text a pattern of the filter is given."""
    given: list[int] = []
    for name, value in list(vars(error_text).items()):
        if isinstance(value, re.Pattern):
            monkeypatch.setattr(error_text, name, Recording(value, given))
    error_text._line.cache_clear()
    return given


def test_only_the_start_of_a_long_job_error_is_examined(examined: list[int]):
    shown = failure("autostart step 3 stopped early, " + "out of disk space " * 50_000)
    assert shown is not None and len(shown) == 240
    assert shown.startswith("autostart step 3 stopped early, out of disk space out of")
    assert examined and max(examined) <= 2048


def test_an_unchanged_job_error_is_examined_once(examined: list[int]):
    """Every page build asks again, for every browser."""
    text = "autostart step 4 stopped early"
    assert failure(text) == text
    once = len(examined)
    assert once > 0
    assert failure(text) == text
    assert len(examined) == once


HOSTILE = {
    "colons": "a:a:",
    "dashes": "-",
    "keyword": "token",
    "keyword and dash": "token-",
    "minified json": '{"id":1,"path":"a/b","at":"x@y"},',
    "path": "/a",
    "quoted path": '"/a',
    "quotes": '"/"',
    "scheme": "a.",
    "url": "a://",
    "query": "://?)",
    "at": ":@",
    "word": "a",
    "word and digit": "aB",
    "user option": "-u ",
    "client": "mysql ",
    "password": "password ",
    "password value": "password a",
    "spaces": " ",
}


@pytest.mark.parametrize("unit", HOSTILE.values(), ids=HOSTILE)
def test_no_job_error_takes_long_to_examine(unit: str):
    for length in (2_047, 100_000):
        text = (unit * length)[:length]
        started = time.perf_counter()
        failure(text)
        assert time.perf_counter() - started < scaled(0.25)


FILLER = "a step failed " * 300


@pytest.mark.parametrize(
    "credential",
    [
        "https://bob:hunter2hunter2hunter2@db.example.test/x",
        "bob:hunter2hunter2hunter2@db.example.test",
        "'/home/hunter2/My Docs/hunter2 plan/x'",
        "/home/u/My hunter2 plan/x",
        "curl -u bob:hunter2 failed",
        "--password hunter2",
        "sk-hunter2hunter2hunter2",
    ],
)
def test_a_credential_split_by_the_cut_is_not_shown(credential: str):
    """Whitespace collapses, so text beside the cut can belong to the shown line."""
    for gap in range(1_980, 2_050):
        shown = failure("cannot do " + " " * gap + credential + " " + FILLER)
        assert shown is not None and "hunter2" not in shown, gap


@pytest.mark.parametrize(
    "text",
    [
        # What ends the credential is beyond the cut.
        "bob:hunter2" + "x" * 5_000 + "@db.example.test failed",
        "login bob:hunter2" + "x" * 5_000 + "@db.example.test failed",
        "https://bob:hunter2" + "x" * 5_000 + "@db.example.test failed",
        "x" * 200 + " hunter2" + "x" * 5_000 + "=:bob@db.example.test",
        "'/home/hunter2" + " " * 5_000 + "plan/x' missing",
        " " * 5_000 + "token=hunter2",
        "hunter2" + "x" * 5_000,
    ],
)
def test_a_job_error_whose_start_cannot_be_judged_is_left_to_the_log(text: str):
    assert failure(text) == IN_THE_LOG


def test_text_before_a_cut_off_token_is_still_shown():
    shown = failure("a step failed " * 40 + "bob:hunter2" + "x" * 5_000 + "@db.example.test")
    assert shown is not None and shown.startswith("a step failed a step") and len(shown) == 240


def test_a_viewer_who_may_not_read_the_job_log_is_told_only_that_it_failed():
    withheld = "The job failed; reading its log is not permitted here"
    assert failure("base image missing", readable=False) == withheld
    assert job_of(readable=False, job_kind="create", job_phase="failed").error is None


def test_a_job_error_is_bounded_and_absent_without_one():
    running = job_of(job_kind="boot", job_phase="starting", job_live=True)
    assert (running.kind, running.phase, running.error) == ("boot", "starting", None)
    long = job_of(job_kind="create", job_phase="failed", job_live=False, job_error="x" * 999)
    assert long.error is not None and len(long.error) == 240


# ---- children ----


def child_of(parent: str, name: str, repo: str = "alpha", **fields: Any) -> ContainerInfo:
    return container(name, repo, child=ChildView(parent, "working", (), False, ()), **fields)


def needs(view: FrontPageView, name: str = "alpha-orch") -> tuple[int, int, int, int]:
    row = rows(view)[name]
    return (
        row.child_count,
        row.waiting_child_count,
        row.error_child_count,
        row.unknown_child_count,
    )


def test_children_needing_help_count_once_each_whatever_their_sessions():
    group = repo_group(
        "alpha",
        container("alpha-orch"),
        child_of(
            "alpha-orch",
            "alpha-a",
            agent_status=claude(SessionMark("waiting"), SessionMark("waiting")),
        ),
        child_of(
            "alpha-orch",
            "alpha-b",
            agent_status=claude(
                SessionMark("error:quota"), SessionMark("error:auth"), SessionMark("waiting")
            ),
        ),
        child_of("alpha-orch", "alpha-c", agent_status=claude(SessionMark("busy"))),
        child_of("alpha-orch", "alpha-d", state="Stopped"),
        child_of("alpha-other", "alpha-e", agent_status=claude(SessionMark("waiting"))),
    )
    assert needs(page(group)) == (4, 2, 1, 0)


def test_children_that_could_not_be_read_are_unknown_not_quiet():
    group = repo_group(
        "alpha",
        container("alpha-orch"),
        child_of("alpha-orch", "alpha-a"),
        child_of("alpha-orch", "alpha-b", state="Stopped"),
    )
    group.agent_state_complete = False
    assert needs(page(group)) == (2, 0, 0, 1)


def test_an_orchestrator_known_only_from_the_git_status_is_hidden_while_any_repository_is():
    """Without a child record nothing says which repository it belongs to."""
    sync = SyncTarget("parent", "secret-lead", "a" * 40, "")
    group = repo_group("alpha", container("alpha-one", git_status=status(sync_target=sync)))
    assert card(page(group)).git.ref_label == "vs orchestrator secret-lead"
    scoped = page(group, excluded=("secret",))
    assert card(scoped).git.ref_label == "vs hidden orchestrator"
    assert "secret-lead" not in scoped.model_dump_json()


def test_a_hidden_child_is_not_counted():
    waiting = claude(SessionMark("waiting"))
    groups = (
        repo_group("alpha", container("alpha-orch")),
        repo_group("secret", child_of("alpha-orch", "secret-a", "secret", agent_status=waiting)),
    )
    groups[1].agent_state_complete = False
    assert needs(page(*groups)) == (1, 1, 0, 1)
    assert needs(page(*groups, excluded=("secret",))) == (0, 0, 0, 0)
