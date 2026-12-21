from __future__ import annotations

import json
from pathlib import Path
from subprocess import CompletedProcess, TimeoutExpired

import pytest

from jailbee.dashboard.dispatch import action_cli_argv
from jailbee.dashboard.menus import actions_for_container
from jailbee.dashboard.model import RepoGroup, RepoTarget
from jailbee.git_status import GitStatus
from jailbee.host_target import SyncTarget
from jailbee.lifecycle import ContainerInfo
from jailbee.pr_autofetch import AutofetchPolicy, PrHeadAutofetcher
from tests.load_env import scaled

ROOT = Path("/repos/alpha")


class _Time:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


def _container(name: str = "alpha-1", pr: int | None = 7, *, with_target: bool = True):
    gs = GitStatus(
        wt="clean",
        ahead_diff="clean",
        ahead_count="0",
        conflict="ok",
        sync_target=SyncTarget("pr", f"PR #{pr}", "a" * 40, f"refs/jailbee/pr/{pr}/head")
        if with_target and pr is not None
        else None,
    )
    c = ContainerInfo(name, "Running", "strict", None, None, repo="alpha", git_status=gs)
    c.pr_number = pr
    return c


def _group(*containers: ContainerInfo, root: str | None = str(ROOT)) -> RepoGroup:
    return RepoGroup("alpha", root, None, list(containers))


class _Rig:
    """An autofetcher with a recording fetch, a movable clock and an editable policy."""

    def __init__(self, *, enabled: bool = True, interval: float = 300.0) -> None:
        self.mono = _Time()
        self.wall = _Time()
        self.wall.t = 1_700_000_000.0
        self.fetches: list[tuple[Path, int, str]] = []
        self.failure: Exception | None = None
        self.jobs: list = []
        self.policy = AutofetchPolicy(ROOT, "origin", enabled, interval)
        self.fetcher = PrHeadAutofetcher(
            policy=lambda root: self.policy,
            fetch=self._fetch,
            clock=self.mono,
            wall=self.wall,
            submit=lambda job: job(),
        )

    def _fetch(self, root: Path, number: int, remote: str) -> None:
        self.fetches.append((root, number, remote))
        if self.failure is not None:
            raise self.failure

    def annotate(self, *containers: ContainerInfo) -> None:
        self.fetcher.annotate([_group(*containers)])


def _target(c: ContainerInfo) -> SyncTarget:
    assert c.git_status is not None and c.git_status.sync_target is not None
    return c.git_status.sync_target


def _push_label(group: RepoGroup, name: str) -> str:
    label, verb = next(
        item for item in actions_for_container([group], name) if item[1] == "pr push"
    )
    target = RepoTarget.of(group)
    assert target is not None
    assert action_cli_argv(target, verb, name) == ["pr", "push", name]
    return label


def _branch_pr(number: int, *, branch: str = "feature/one", fork: bool = False) -> dict:
    return {"number": number, "headRefName": branch, "state": "OPEN", "isCrossRepository": fork}


def test_shared_menu_uses_cached_match_for_unbound_publish_head(mocker, make_cfg, tmp_path):
    cfg = make_cfg(tmp_path)
    mocker.patch("jailbee.config.loader.load_repo_config", return_value=cfg)
    jobs = []
    queries = []

    def run(argv, **kwargs):
        if argv[:3] == ["git", "remote", "get-url"]:
            assert argv[-1] == cfg.upstream_remote
            return CompletedProcess(argv, 0, "git@github.com:publish/alpha.git\n", "")
        queries.append(argv)
        if argv == ["gh", "repo", "view", "--json", "url"]:
            return CompletedProcess(argv, 0, '{"url":"https://github.com/Publish/alpha"}', "")
        assert argv[:3] == ["gh", "pr", "list"]
        assert argv[argv.index("--repo") + 1] == "github.com/publish/alpha"
        assert argv[argv.index("--head") + 1] == "feature/one"
        assert argv[argv.index("--state") + 1] == "open"
        return CompletedProcess(argv, 0, json.dumps([_branch_pr(42)]), "")

    proc = mocker.patch("jailbee.pr.subprocess.run", side_effect=run)
    fetcher = PrHeadAutofetcher(submit=jobs.append)
    c = _container(pr=None)
    c.branch = "feature/one"
    c.pr_push_candidate = (c.branch, None)
    c.outbox_pr = 0
    c.pr_slug = "Publish/alpha"
    group = _group(c, root=str(tmp_path))

    fetcher.annotate([group])
    assert _push_label(group, c.name) == "Push PR…"
    assert not proc.called  # Neither git nor gh runs on the gather thread.
    assert len(jobs) == 1
    jobs.pop()()
    fetcher.annotate([group])
    assert len(jobs) == 1
    jobs.pop()()
    fetcher.annotate([group])
    assert _push_label(group, c.name) == "Update PR #42"
    assert not jobs
    assert [query[1:3] for query in queries] == [["repo", "view"], ["pr", "list"]]


def test_shared_menu_checks_gh_default_when_unbinding_on_the_same_head(mocker):
    policy = AutofetchPolicy(ROOT, "origin", True, 30, publish_repo="publish/alpha")
    fetcher = PrHeadAutofetcher(
        policy=lambda _: policy, fetch=lambda *_: None, submit=lambda job: job()
    )

    def run(argv, **kwargs):
        if argv[:3] == ["gh", "repo", "view"]:
            return CompletedProcess(argv, 0, '{"url":"https://github.com/fork/alpha"}', "")
        assert argv[:3] == ["gh", "pr", "list"]
        return CompletedProcess(argv, 0, json.dumps([_branch_pr(9)]), "")

    mocker.patch("jailbee.pr.subprocess.run", side_effect=run)
    c = _container(pr=9)
    c.pr_slug = "publish/alpha"
    c.pr_push_candidate = ("feature/one", 9)
    c.outbox_pr = 0
    group = _group(c)
    fetcher.annotate([group])
    fetcher.annotate([group])
    assert _push_label(group, c.name) == "Update PR #9"

    c.pr_number = None
    c.pr_push_candidate = ("feature/one", None)
    fetcher.annotate([group])
    fetcher.annotate([group])
    assert _push_label(group, c.name) == "Push PR…"


@pytest.mark.parametrize(
    ("field", "value"),
    [("state", "Stopped"), ("mode", "mount"), ("outbox_pr", 1)],
    ids=["stopped", "mount", "outbox"],
)
def test_ineligible_container_does_not_query_publish_head(mocker, field, value):
    policy = AutofetchPolicy(ROOT, "origin", True, 30, publish_repo="publish/alpha")
    fetcher = PrHeadAutofetcher(policy=lambda _: policy, submit=lambda job: job())
    query = mocker.patch("jailbee.pr.subprocess.run")
    c = _container(pr=None)
    c.pr_push_candidate = ("feature/one", None)
    c.outbox_pr = 0
    setattr(c, field, value)
    fetcher.annotate([_group(c)])
    query.assert_not_called()


def test_gh_default_repo_is_shared_by_distinct_heads_in_one_repo(mocker):
    policy = AutofetchPolicy(ROOT, "origin", True, 30, publish_repo="publish/alpha")
    fetcher = PrHeadAutofetcher(policy=lambda _: policy, submit=lambda job: job())

    def run(argv, **kwargs):
        if argv[:3] == ["gh", "repo", "view"]:
            return CompletedProcess(argv, 0, '{"url":"https://github.com/publish/alpha"}', "")
        assert argv[:3] == ["gh", "pr", "list"]
        return CompletedProcess(argv, 0, "[]", "")

    query = mocker.patch("jailbee.pr.subprocess.run", side_effect=run)
    containers = [_container(f"alpha-{n}", pr=None) for n in range(6)]
    for c in containers:
        c.pr_push_candidate = (c.name, None)
        c.outbox_pr = 0
    group = _group(*containers)
    fetcher.annotate([group])
    fetcher.annotate([group])
    assert all(_push_label(group, c.name) == "Create PR" for c in containers)
    assert [call.args[0][1:3] for call in query.call_args_list] == [["repo", "view"]] + [
        ["pr", "list"]
    ] * len(containers)


@pytest.mark.parametrize(
    ("rows", "returncode", "bound", "expected"),
    [
        ([], 0, None, "Create PR"),
        ([], 0, 7, "Push PR…"),  # A closed bound PR does not take the create path.
        ([_branch_pr(9, fork=True)], 0, None, "Create PR"),
        ([_branch_pr(9, fork=True)], 0, 9, "Push PR…"),
        ([_branch_pr(9, fork=True), _branch_pr(7)], 0, 7, "Update PR #7"),
        ([_branch_pr(9)], 0, 7, "Push PR…"),
        ([_branch_pr(7), _branch_pr(9)], 0, None, "Push PR…"),
        ([_branch_pr(9, branch="feature/two")], 0, None, "Push PR…"),
        ([{"number": 9, "headRefName": "feature/one", "state": "OPEN"}], 0, None, "Push PR…"),
        ([_branch_pr(n, fork=True) for n in range(1, 101)], 0, None, "Push PR…"),
        ([], 1, None, "Push PR…"),
    ],
    ids=[
        "absent",
        "closed-binding",
        "fork-only",
        "bound-fork",
        "matching-binding",
        "wrong-binding",
        "ambiguous",
        "wrong-head",
        "no-head-repo",
        "truncated",
        "query-failed",
    ],
)
def test_shared_menu_classifies_publish_head_evidence(mocker, rows, returncode, bound, expected):
    rig = _Rig()
    policy = AutofetchPolicy(ROOT, "origin", True, 30, publish_repo="publish/alpha")
    fetcher = PrHeadAutofetcher(policy=lambda _: policy, fetch=rig._fetch, submit=lambda job: job())

    def run(argv, **kwargs):
        if argv[:3] == ["gh", "repo", "view"]:
            return CompletedProcess(argv, 0, '{"url":"https://github.com/publish/alpha"}', "")
        assert argv[:3] == ["gh", "pr", "list"]
        return CompletedProcess(argv, returncode, json.dumps(rows), "")

    query = mocker.patch("jailbee.pr.subprocess.run", side_effect=run)
    c = _container(pr=bound)
    c.pr_push_candidate = ("feature/one", bound)
    c.pr_slug = "publish/alpha"
    c.pr_state = "closed" if not rows and bound else "open" if bound else None
    c.outbox_pr = 0
    group = _group(c)

    fetcher.annotate([group])
    fetcher.annotate([group])
    assert _push_label(group, c.name) == expected
    assert query.call_count == (2 if bound is None else 1)
    assert all(call.kwargs["timeout"] == 10 for call in query.call_args_list)


@pytest.mark.parametrize(
    "ambiguity", ["push-url", "gh-default", "gh-host", "gh-repo", "outbox", "ai-branch", "disabled"]
)
def test_shared_menu_stays_neutral_when_the_publish_target_is_not_fixed(
    mocker, monkeypatch, make_cfg, tmp_path, ambiguity
):
    if ambiguity == "gh-repo":
        monkeypatch.setenv("GH_REPO", "other/alpha")
    if ambiguity == "gh-host":
        monkeypatch.setenv("GH_HOST", "github.example.test")
    cfg = make_cfg(tmp_path)
    cfg = cfg.model_copy(
        update={
            "pr": cfg.pr.model_copy(
                update={
                    "ai_branch": ambiguity == "ai-branch",
                    "autofetch": ambiguity != "disabled",
                }
            )
        }
    )
    mocker.patch("jailbee.config.loader.load_repo_config", return_value=cfg)

    def run(argv, **kwargs):
        if argv[:3] == ["git", "remote", "get-url"]:
            repo = "fork" if "--push" in argv and ambiguity == "push-url" else "publish"
            return CompletedProcess(argv, 0, f"git@github.com:{repo}/alpha.git\n", "")
        if argv == ["gh", "repo", "view", "--json", "url"]:
            repo = "other" if ambiguity == "gh-default" else "publish"
            return CompletedProcess(
                argv, 0, json.dumps({"url": f"https://github.com/{repo}/alpha"}), ""
            )
        assert argv[:3] == ["gh", "pr", "list"]
        return CompletedProcess(
            argv, 0, json.dumps([] if ambiguity == "ai-branch" else [_branch_pr(9)]), ""
        )

    proc = mocker.patch("jailbee.pr.subprocess.run", side_effect=run)
    fetcher = PrHeadAutofetcher(submit=lambda job: job())
    c = _container(pr=None)
    c.pr_slug = "publish/alpha"  # Git's heuristic agrees, even if gh does not.
    c.pr_push_candidate = ("feature/one", None)
    c.outbox_pr = 1 if ambiguity == "outbox" else 0
    group = _group(c, root=str(tmp_path))
    fetcher.annotate([group])
    fetcher.annotate([group])
    assert _push_label(group, c.name) == "Push PR…"
    assert [call.args[0][1:3] for call in proc.call_args_list if call.args[0][0] == "gh"] == {
        "ai-branch": [["repo", "view"], ["pr", "list"]],
        "gh-default": [["repo", "view"]],
    }.get(ambiguity, [])


def test_shared_menu_drops_expired_evidence_on_lookup_timeout(mocker):
    clock = _Time()
    jobs = []
    policy = AutofetchPolicy(ROOT, "origin", True, 30, publish_repo="publish/alpha")
    fetcher = PrHeadAutofetcher(policy=lambda _: policy, clock=clock, submit=jobs.append)
    head_queries = 0

    def run(argv, **kwargs):
        nonlocal head_queries
        if argv[:3] == ["gh", "repo", "view"]:
            return CompletedProcess(argv, 0, '{"url":"https://github.com/publish/alpha"}', "")
        assert argv[:3] == ["gh", "pr", "list"]
        head_queries += 1
        if head_queries > 1:
            raise TimeoutExpired("gh", 10)
        return CompletedProcess(argv, 0, json.dumps([_branch_pr(9)]), "")

    mocker.patch("jailbee.pr.subprocess.run", side_effect=run)
    c = _container(pr=None)
    c.pr_slug = "publish/alpha"
    c.pr_push_candidate = ("feature/one", None)
    c.outbox_pr = 0
    group = _group(c)
    fetcher.annotate([group])
    jobs.pop(0)()  # Policy lookup.
    fetcher.annotate([group])
    jobs.pop(0)()  # Publish head lookup.
    fetcher.annotate([group])
    assert _push_label(group, c.name) == "Update PR #9"

    clock.t += 30
    fetcher.annotate([group])
    for _ in range(len(jobs)):
        jobs.pop(0)()
    fetcher.annotate([group])
    assert _push_label(group, c.name) == "Update PR #9"
    assert head_queries == 2

    clock.t += 30
    fetcher.annotate([group])
    for _ in range(len(jobs)):
        jobs.pop(0)()
    fetcher.annotate([group])
    assert head_queries == 3
    assert _push_label(group, c.name) == "Push PR…"


def test_shared_menu_keeps_previous_label_until_refresh_finishes(mocker):
    clock = _Time()
    jobs = []
    policy = AutofetchPolicy(ROOT, "origin", True, 30, publish_repo="publish/alpha")
    fetcher = PrHeadAutofetcher(policy=lambda _: policy, clock=clock, submit=jobs.append)
    rows = [_branch_pr(9)]

    def run(argv, **kwargs):
        if argv[:3] == ["gh", "repo", "view"]:
            return CompletedProcess(argv, 0, '{"url":"https://github.com/publish/alpha"}', "")
        assert argv[:3] == ["gh", "pr", "list"]
        return CompletedProcess(argv, 0, json.dumps(rows), "")

    mocker.patch("jailbee.pr.subprocess.run", side_effect=run)
    c = _container(pr=None)
    c.pr_slug = "publish/alpha"
    c.pr_push_candidate = ("feature/one", None)
    c.outbox_pr = 0
    group = _group(c)
    fetcher.annotate([group])
    jobs.pop(0)()  # Policy lookup.
    fetcher.annotate([group])
    jobs.pop(0)()  # Publish head lookup.
    fetcher.annotate([group])
    assert _push_label(group, c.name) == "Update PR #9"

    clock.t += 30
    fetcher.annotate([group])
    assert len(jobs) == 2  # Policy and publish refreshes are both pending.
    assert _push_label(group, c.name) == "Update PR #9"
    fetcher.annotate([group])
    assert _push_label(group, c.name) == "Update PR #9"

    rows.clear()
    for _ in range(len(jobs)):
        jobs.pop(0)()
    fetcher.annotate([group])
    assert _push_label(group, c.name) == "Create PR"


def test_metadata_is_cached_and_annotates_bound_containers_without_sync_targets():
    rig = _Rig()
    rig.fetcher = PrHeadAutofetcher(
        policy=lambda root: rig.policy,
        fetch=rig._fetch,
        metadata=lambda root, number, remote: "draft",
        clock=rig.mono,
        wall=rig.wall,
        submit=lambda job: job(),
    )
    c = _container(with_target=False)
    rig.annotate(c)
    assert c.pr_state == "draft"


def test_a_bound_pr_is_fetched_and_the_fetch_age_lands_on_the_card_target():
    rig = _Rig()
    c = _container()

    rig.annotate(c)

    assert rig.fetches == [(ROOT, 7, "origin")]
    assert _target(c).fetched_at == 1_700_000_000.0
    assert _target(c).fetch_error is None
    assert _target(c).autofetch is True


def test_nothing_is_fetched_more_often_than_the_interval_per_pr():
    rig = _Rig(interval=300)
    rig.annotate(_container())
    rig.mono.t += 299
    rig.annotate(_container())
    assert len(rig.fetches) == 1

    rig.mono.t += 1
    rig.annotate(_container())
    assert len(rig.fetches) == 2


def test_two_containers_on_one_pr_share_one_fetch():
    rig = _Rig()
    rig.annotate(_container("alpha-1"), _container("alpha-2"))
    assert len(rig.fetches) == 1


def test_a_failure_is_recorded_and_not_retried_before_the_next_interval():
    rig = _Rig(interval=300)
    rig.annotate(_container())
    rig.failure = RuntimeError("Permission denied (publickey).")
    rig.mono.t += 300
    rig.wall.t += 300
    rig.annotate(_container())
    assert len(rig.fetches) == 2

    c = _container()
    rig.mono.t += 10
    rig.annotate(c)

    assert len(rig.fetches) == 2  # no early retry
    t = _target(c)
    assert t.fetch_error == "Permission denied (publickey)."
    assert t.fetch_error_at == 1_700_000_300.0
    assert t.fetched_at == 1_700_000_000.0  # the last good fetch is still known
    assert t.sha == "a" * 40  # the head is untouched


def test_a_later_success_clears_the_error():
    rig = _Rig(interval=300)
    rig.failure = RuntimeError("boom")
    rig.annotate(_container())
    rig.failure = None
    rig.mono.t += 300
    c = _container()
    rig.annotate(c)
    assert _target(c).fetch_error is None
    assert _target(c).fetch_error_at is None


def test_with_autofetch_off_nothing_is_fetched_and_the_target_says_so():
    rig = _Rig(enabled=False)
    c = _container()

    rig.annotate(c)

    assert rig.fetches == []
    assert _target(c).autofetch is False
    assert _target(c).fetched_at is None


def test_a_container_without_a_pr_is_left_alone():
    rig = _Rig()
    c = _container(pr=None)
    before = c.git_status

    rig.annotate(c)

    assert rig.fetches == []
    assert c.git_status is before


def test_a_pr_child_comparing_with_its_parent_keeps_its_target_untouched():
    """The PR head is still fetched, but the parent target carries no PR fetch facts."""
    from dataclasses import replace

    rig = _Rig()
    c = _container()
    assert c.git_status is not None
    parent = SyncTarget("parent", "orch", "c" * 40, "", parent="orch")
    c.git_status = replace(c.git_status, sync_target=parent)

    rig.annotate(c)

    assert rig.fetches == [(ROOT, 7, "origin")]
    assert _target(c) is parent


def test_a_pr_container_not_yet_probed_is_still_fetched():
    rig = _Rig()
    c = _container()
    c.git_status = None

    rig.annotate(c)

    assert len(rig.fetches) == 1


def test_a_repo_whose_config_cannot_be_read_is_skipped():
    rig = _Rig()
    rig.fetcher = PrHeadAutofetcher(
        policy=lambda root: None, fetch=rig._fetch, submit=lambda job: job()
    )
    c = _container()
    rig.annotate(c)
    assert rig.fetches == []


def test_an_orphan_group_is_skipped():
    rig = _Rig()
    rig.fetcher.annotate([_group(_container(), root=None)])
    assert rig.fetches == []


def test_a_fetch_still_running_is_not_started_twice():
    rig = _Rig(interval=30)
    pending: list = []
    rig.fetcher = PrHeadAutofetcher(
        policy=lambda root: rig.policy,
        fetch=rig._fetch,
        clock=rig.mono,
        wall=rig.wall,
        submit=pending.append,
    )
    rig.annotate(_container())
    pending.pop(0)()  # Policy lookup.
    rig.annotate(_container())
    assert len(pending) == 1

    rig.mono.t += 100
    rig.annotate(_container())
    assert len(pending) == 2  # Only the policy refresh was added.
    pending.pop(0)()
    pending.pop(0)()
    rig.annotate(_container())
    assert len(pending) == 1


def test_the_policy_is_reread_only_every_half_minute():
    rig = _Rig()
    reads: list[Path] = []

    def policy(root: Path):
        reads.append(root)
        return rig.policy

    rig.fetcher = PrHeadAutofetcher(
        policy=policy, fetch=rig._fetch, clock=rig.mono, wall=rig.wall, submit=lambda job: job()
    )
    rig.annotate(_container())
    rig.mono.t += 5
    rig.annotate(_container())
    assert len(reads) == 1
    rig.mono.t += 30
    rig.annotate(_container())
    assert len(reads) == 2


def test_a_stale_failure_is_dropped_once_the_ref_moves_on():
    rig = _Rig(interval=30)
    rig.failure = RuntimeError("boom")
    c = _container()
    rig.annotate(c)
    assert _target(c).fetch_error == "boom"

    # a manual `jb pr fetch` moved the ref
    moved = _container()
    assert moved.git_status is not None and moved.git_status.sync_target is not None
    moved.git_status = replace_sha(moved.git_status, "b" * 40)
    rig.wall.t += 60
    rig.annotate(moved)

    t = _target(moved)
    assert t.fetch_error is None and t.fetch_error_at is None
    assert t.fetched_at == rig.wall.t


def test_a_failure_stays_while_the_ref_is_unchanged():
    rig = _Rig(interval=1000)
    rig.failure = RuntimeError("boom")
    rig.annotate(_container())
    c = _container()
    rig.annotate(c)
    assert _target(c).fetch_error == "boom"


def replace_sha(gs: GitStatus, sha: str) -> GitStatus:
    from dataclasses import replace

    assert gs.sync_target is not None
    return replace(gs, sync_target=replace(gs.sync_target, sha=sha))


def test_read_policy_maps_the_pr_block_of_the_repo_config(tmp_path):
    from jailbee.pr_autofetch import read_policy

    (tmp_path / ".jailbee").mkdir()
    (tmp_path / ".jailbee" / "config.yaml").write_text(
        "container_prefix: rp\npr:\n  autofetch: false\n  autofetch_interval: 90\n"
    )
    p = read_policy(tmp_path)
    assert p is not None
    assert (p.enabled, p.interval) == (False, 90.0)
    assert p.repo_root == tmp_path.resolve() or p.repo_root == tmp_path


def test_read_policy_defaults_and_remote_come_from_the_config(tmp_path, mocker, make_cfg):
    from jailbee.pr_autofetch import read_policy

    cfg = make_cfg(tmp_path, upstream_remote="upstream")
    mocker.patch("jailbee.config.loader.load_repo_config", return_value=cfg)
    p = read_policy(tmp_path)
    assert p == AutofetchPolicy(cfg.repo_root, "upstream", True, 300.0)


def test_read_policy_is_none_when_the_config_cannot_load(tmp_path, mocker):
    from jailbee.pr_autofetch import read_policy

    mocker.patch("jailbee.config.loader.load_repo_config", side_effect=ValueError("bad"))
    assert read_policy(tmp_path) is None


def test_cold_gather_queues_all_repo_lookups_without_starting_a_thread_per_repo(mocker):
    workers = []
    reads = []

    def thread(*, target, name, daemon):
        assert daemon
        return mocker.Mock(start=lambda: workers.append(target))

    mocker.patch("jailbee.pr_autofetch.threading.Thread", side_effect=thread)
    fetcher = PrHeadAutofetcher(policy=lambda root: reads.append(root))
    repos = [ROOT / str(n) for n in range(12)]
    fetcher.annotate([_group(root=str(repo)) for repo in repos])
    assert not reads
    assert 0 < len(workers) <= 4
    for drain in workers:
        drain()
    assert reads == repos


def test_the_real_thread_path_records_a_raising_fetch_and_frees_the_slot():
    import threading
    import time

    done = threading.Event()

    def fetch(root, number, remote):
        try:
            raise RuntimeError("net down")
        finally:
            done.set()

    mono = _Time()
    fetcher = PrHeadAutofetcher(
        policy=lambda root: AutofetchPolicy(ROOT, "origin", True, 30.0),
        fetch=fetch,
        clock=mono,
        wall=lambda: 42.0,
    )
    c = _container()
    deadline = time.monotonic() + scaled(5)
    while not done.is_set() and time.monotonic() < deadline:
        fetcher.annotate([_group(c)])
        done.wait(scaled(0.01))
    assert done.is_set()
    state = fetcher._states[(ROOT, 7)]
    deadline = time.monotonic() + scaled(5)
    while time.monotonic() < deadline:
        if not state.in_flight:
            break
        time.sleep(0.01)
    assert state.in_flight is False
    assert state.error == "net down" and state.error_at == 42.0


def test_metadata_disabled_then_cached():
    calls = []
    rig = _Rig(enabled=False, interval=30)
    rig.fetcher = PrHeadAutofetcher(
        policy=lambda root: rig.policy,
        fetch=rig._fetch,
        metadata=lambda *args: calls.append(args) or "draft",
        clock=rig.mono,
        submit=lambda job: job(),
    )
    c = _container()
    rig.annotate(c)
    assert not calls
    rig.policy = AutofetchPolicy(ROOT, "origin", True, 30)
    rig.mono.t += 31
    rig.annotate(c)
    rig.annotate(c)
    assert calls == [(ROOT, 7, "origin")]
    assert c.pr_state == "draft"


def test_submit_failure_allows_retry():
    rig = _Rig(interval=30)
    calls = []

    def submit(job):
        if not calls:
            calls.append(1)
            raise RuntimeError("executor stopped")
        job()

    rig.fetcher = PrHeadAutofetcher(
        policy=lambda root: rig.policy,
        fetch=rig._fetch,
        metadata=lambda *args: "open",
        clock=rig.mono,
        submit=submit,
    )
    c = _container()
    rig.annotate(c)
    rig.mono.t += 30
    rig.annotate(c)
    assert c.pr_state == "open"
    assert len(rig.fetches) == 1


def test_metadata_timeout_retries_after_interval():
    import subprocess

    rig = _Rig(interval=30)
    calls = []

    def metadata(*args):
        calls.append(args)
        if len(calls) == 1:
            raise subprocess.TimeoutExpired("gh", 10)
        return "merged"

    rig.fetcher = PrHeadAutofetcher(
        policy=lambda root: rig.policy,
        fetch=rig._fetch,
        metadata=metadata,
        clock=rig.mono,
        submit=lambda job: job(),
    )
    c = _container()
    rig.annotate(c)
    rig.annotate(c)
    assert len(calls) == 1
    rig.mono.t += 30
    rig.annotate(c)
    assert c.pr_state == "merged"


def test_read_pr_state_bounds_commands_and_requests_draft(mocker):
    import json
    import subprocess

    from jailbee.pr_autofetch import read_pr_state

    responses = [
        subprocess.CompletedProcess([], 0, "https://github.com/a/b", ""),
        subprocess.CompletedProcess(
            [],
            0,
            json.dumps(
                {
                    "number": 7,
                    "headRefName": "a",
                    "headRefOid": "abc",
                    "baseRefName": "main",
                    "state": "OPEN",
                    "isDraft": True,
                }
            ),
            "",
        ),
    ]
    run = mocker.patch("jailbee.pr.subprocess.run", side_effect=responses)
    assert read_pr_state(ROOT, 7, "origin") == "draft"
    assert all(call.kwargs.get("timeout", 0) > 0 for call in run.call_args_list)
    assert "isDraft" in run.call_args_list[1].args[0][-1].split(",")


def test_read_pr_state_mapping(mocker):
    from jailbee.pr import PrInfo
    from jailbee.pr_autofetch import read_pr_state

    resolve = mocker.patch("jailbee.pr.resolve_pr")
    for state, draft, expected in [
        ("OPEN", False, "open"),
        ("OPEN", True, "draft"),
        ("MERGED", False, "merged"),
        ("CLOSED", False, "closed"),
    ]:
        resolve.return_value = PrInfo(7, "a", "abc", state, "main", is_draft=draft)
        assert read_pr_state(ROOT, 7, "origin") == expected


def test_metadata_submit_failure_retries():
    rig = _Rig(interval=30)
    count = []

    def submit(job):
        count.append(1)
        if len(count) == 3:  # After policy and fetch submissions.
            raise RuntimeError("executor stopped")
        job()

    rig.fetcher = PrHeadAutofetcher(
        policy=lambda root: rig.policy,
        fetch=rig._fetch,
        metadata=lambda *args: "open",
        clock=rig.mono,
        submit=submit,
    )
    c = _container()
    rig.annotate(c)
    assert c.pr_state is None
    rig.mono.t += 30
    rig.annotate(c)
    assert c.pr_state == "open"
