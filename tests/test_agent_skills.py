from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

from jailbee import agent_skills
from jailbee.config import CONTAINER_USERNAME
from tests.conftest import make_config


def _fake_skills_root(tmp_path: Path) -> Path:
    """Build a synthetic bundled-skills tree with two skills.

    Idempotent: `_copy_skills_into` re-resolves `_skills_root()` once per
    destination, so a multi-agent sync builds this tree several times.
    """
    root = tmp_path / "bundled-skills"
    usage = root / "jailbee-usage"
    usage.mkdir(parents=True, exist_ok=True)
    (usage / "SKILL.md").write_text("usage skill\n")
    (usage / "references").mkdir(exist_ok=True)
    (usage / "references" / "commands.md").write_text("commands\n")
    setup = root / "jailbee-repo-setup"
    setup.mkdir(parents=True, exist_ok=True)
    (setup / "SKILL.md").write_text("setup skill\n")
    return root


def test_skills_root_dev_fallback_is_docs_skills() -> None:
    # In the editable/dev checkout there is no packaged jailbee/skills,
    # so the helper must resolve to the repo's docs/skills (which exists here).
    root = agent_skills._skills_root()
    assert root.name == "skills"
    assert (root / "jailbee-usage" / "SKILL.md").is_file()


def test_sync_noop_when_claude_disabled(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(agent_skills, "_skills_root", lambda: _fake_skills_root(tmp_path))
    shared = tmp_path / "shared"
    cfg = make_config(tmp_path / "repo", shared_dir=shared, claude={"enabled": False})
    agent_skills.sync_agent_skills(cfg)
    assert not (shared / "claude" / "skills").exists()
    # No agent wanted skills, so no lock is created either.
    assert not (shared / ".jailbee-skills.lock").exists()


def test_sync_noop_when_install_flag_off(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(agent_skills, "_skills_root", lambda: _fake_skills_root(tmp_path))
    shared = tmp_path / "shared"
    cfg = make_config(
        tmp_path / "repo",
        shared_dir=shared,
        claude={"enabled": True, "install_jailbee_skills": False},
    )
    agent_skills.sync_agent_skills(cfg)
    assert not (shared / "claude" / "skills").exists()


def test_sync_copies_all_skills(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(agent_skills, "_skills_root", lambda: _fake_skills_root(tmp_path))
    shared = tmp_path / "shared"
    cfg = make_config(tmp_path / "repo", shared_dir=shared, claude={"enabled": True})
    agent_skills.sync_agent_skills(cfg)
    skills = shared / "claude" / "skills"
    assert (skills / "jailbee-usage" / "SKILL.md").read_text() == "usage skill\n"
    assert (skills / "jailbee-usage" / "references" / "commands.md").read_text() == "commands\n"
    assert (skills / "jailbee-repo-setup" / "SKILL.md").read_text() == "setup skill\n"


def test_sync_removes_stale_files_in_managed_skill(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(agent_skills, "_skills_root", lambda: _fake_skills_root(tmp_path))
    shared = tmp_path / "shared"
    cfg = make_config(tmp_path / "repo", shared_dir=shared, claude={"enabled": True})
    skills = shared / "claude" / "skills"
    stale = skills / "jailbee-usage"
    stale.mkdir(parents=True)
    (stale / "OLD.md").write_text("deleted upstream\n")
    agent_skills.sync_agent_skills(cfg)
    assert not (skills / "jailbee-usage" / "OLD.md").exists()
    assert (skills / "jailbee-usage" / "SKILL.md").is_file()


def test_orchestration_skill_reserves_code_changes_for_children() -> None:
    text = (agent_skills._skills_root() / "jailbee-orchestration" / "SKILL.md").read_text()
    for guidance in (
        "merges of child work and their conflict resolutions",
        "never code, tests or config, however small",
        "Small review findings and feature requests",
        "separate git worktree",
    ):
        assert guidance in text, guidance


def test_bundled_skills_include_container_reference() -> None:
    assert "jailbee-container" in agent_skills.bundled_skill_names()


def test_container_skill_explains_commit_links_and_diagrams() -> None:
    text = (agent_skills._skills_root() / "jailbee-container" / "SKILL.md").read_text()
    section = text.split("## Cite container files\n", 1)[1].split("\n## ", 1)[0]
    for guidance in ("commit:<sha>", "commit:<a>..<b>", "commit view", "Mermaid", "fenced"):
        assert guidance in section


def test_container_skill_covers_identity_commands_and_policy() -> None:
    import yaml

    text = (agent_skills._skills_root() / "jailbee-container" / "SKILL.md").read_text()
    _, frontmatter, body = text.split("---", 2)
    assert yaml.safe_load(frontmatter)["name"] == "jailbee-container"
    for needle in (
        "/etc/jailbee/container.json",
        "repo_dir",
        "git branch --show-current",
        "jailbee service restart api",
        "jailbee service logs api",
        "jailbee service refresh api",
        "jailbee net egress add api.vendor.example <container>",
        "jailbee net loose <container> --for 30m",
        "jailbee git pull <container>",
        "read-only policy",
        "jailbee-orchestration-child",
    ):
        assert needle in body, needle
    assert "must not merge into other branches or perform host integration" in body
    assert "own-branch updates" in body
    for instruction in (
        "Clone mode uses a per-branch clone",
        "Do not rely on `git push` from the container",
        "set only on orchestrator launches",
        "absence does not mean you are not a child",
        "maximum configured service limit for windows created afterwards",
        "Use the container's `short_name`",
    ):
        assert instruction in body, instruction
    network = body.split("## Blocked network access", 1)[1].split("## Commits", 1)[0]
    assert "child" in network and "orchestrator" in network


def _validate_guidance_commands(skill: str, preamble: str) -> None:
    import shlex

    from typer.main import get_command

    from jailbee.cli import app
    from jailbee.container_cli import container_app

    blocks = re.findall(r"```bash\n(.*?)```", skill, re.DOTALL)
    inline = re.findall(r"`(jailbee(?:\s+[^`]*)?)`", skill)
    examples = inline + [line for block in blocks for line in block.splitlines()]
    for line in preamble.splitlines():
        if line == (
            "Inside the container, jailbee offers service, config validate, inbox, version "
            "and --version;"
        ):
            continue  # This is a prose list, not a command invocation.
        examples.extend(re.findall(r"\bjailbee\s+.*?(?=\s+and\s+jailbee|\s+\(|[.;]|$)", line))
    host_roots = {"net", "git", "pr", "port", "display"}
    container_roots = {
        "agent",
        "service",
        "config",
        "hook",
        "host",
        "inbox",
        "notify",
        "version",
        "litellm",
        "quota",
    }
    for example in examples:
        if not example.startswith("jailbee "):
            continue
        tokens = shlex.split(example.replace("[", "").replace("]", ""))
        tokens = tokens[1:]
        if tokens[:1] == ["--repo"]:
            root_options = {opt for p in get_command(app).params for opt in p.opts}
            assert "--repo" in root_options, example
            assert len(tokens) >= 2, example
            tokens = tokens[2:]
        if not tokens or tokens[0] == "...":
            continue
        root = tokens[0]
        assert root.startswith("-") or root in host_roots | container_roots, example
        command = get_command(app if root in host_roots else container_app)
        index = 0
        while index < len(tokens):
            token = tokens[index]
            if token.startswith("-"):
                options = {opt: p for p in command.params for opt in p.opts}
                assert token in options, example
                index += 1 + (not options[token].is_flag)
            elif hasattr(command, "commands"):
                assert token in command.commands, example
                command = command.commands[token]
                index += 1
            else:
                index += 1


def test_container_guidance_rejects_unknown_documented_command() -> None:
    with pytest.raises(AssertionError, match="bogus"):
        _validate_guidance_commands("`jailbee service bogus`", "")


def test_preamble_rejects_unknown_documented_command() -> None:
    from jailbee.agent_instructions import PREAMBLE

    with pytest.raises(AssertionError, match="bogus"):
        _validate_guidance_commands("", PREAMBLE + "\njailbee bogus")


def test_container_guidance_commands_resolve() -> None:
    from typer.main import get_command

    from jailbee.agent_instructions import PREAMBLE
    from jailbee.cli import app
    from jailbee.container_cli import container_app

    skill = (agent_skills._skills_root() / "jailbee-container" / "SKILL.md").read_text()
    _validate_guidance_commands(skill, PREAMBLE)
    commands = {
        "agent models": False,
        "service ls": False,
        "service start": False,
        "service restart": False,
        "service logs": False,
        "service refresh": False,
        "service plan": False,
        "service stop": False,
        "config validate": False,
        "inbox": False,
        "notify": False,
        "version": False,
        "net egress add": True,
        "net loose": True,
        "git pull": True,
        "pr push": True,
        "port": True,
        "display": True,
    }
    for path, host in commands.items():
        assert path in skill or path in PREAMBLE
        command = get_command(app if host else container_app)
        for part in path.split():
            assert hasattr(command, "commands"), path
            command = command.commands[part]
    service = get_command(container_app).commands["service"]
    assert "repo" in {p.name for p in service.params}
    logs = service.commands["logs"]
    assert {"follow", "lines"} <= {p.name for p in logs.params}
    plan = service.commands["plan"]
    assert {"op", "json_output"} <= {p.name for p in plan.params}
    assert "repo" in {p.name for p in get_command(app).params}
    assert "--version" in {option for p in get_command(container_app).params for option in p.opts}
    config = get_command(container_app).commands["config"].commands["validate"]
    assert "--config" in {option for p in config.params for option in p.opts}
    assert "--json" in {option for p in service.commands["ls"].params for option in p.opts}
    assert "--for" in {
        option
        for p in get_command(app).commands["net"].commands["loose"].params
        for option in p.opts
    }


def test_sync_copies_real_container_skill(tmp_path: Path) -> None:
    source = agent_skills._skills_root() / "jailbee-container" / "SKILL.md"
    shared = tmp_path / "shared"
    cfg = make_config(tmp_path / "repo", shared_dir=shared, claude={"enabled": True})

    agent_skills.sync_agent_skills(cfg)

    copied = shared / "claude" / "skills" / "jailbee-container" / "SKILL.md"
    assert copied.read_bytes() == source.read_bytes()


def test_bundled_skills_include_pr_review() -> None:
    assert "jailbee-pr-review" in agent_skills.bundled_skill_names()


def test_pr_review_skill_forbids_writing_from_the_container() -> None:
    text = (Path(agent_skills._skills_root()) / "jailbee-pr-review" / "SKILL.md").read_text()
    # The whole point of the outbox: the container never mutates GitHub.
    assert "gh pr comment" in text
    assert "gh pr review" in text
    assert "jb review apply" in text
    assert "host's outbox store" in text


def test_bundled_skills_include_issue_management() -> None:
    assert "jailbee-issue-management" in agent_skills.bundled_skill_names()


def test_issue_management_skill_routes_writes_through_host() -> None:
    text = (Path(agent_skills._skills_root()) / "jailbee-issue-management" / "SKILL.md").read_text()
    assert "gh issue create" in text
    assert "Never" in text
    assert "jb issue apply" in text
    # Issue proposals live in the host store; the record of what landed is the sent log.
    assert "jailbee outbox sent" in text
    assert "issue-outbox" not in text
    assert "applied.log" not in text


def test_issue_skills_do_not_point_at_container_issue_files() -> None:
    root = Path(agent_skills._skills_root())
    for path in (root / "jailbee-issue-management", root / "jailbee-orchestration"):
        for md in path.rglob("*.md"):
            text = md.read_text()
            assert "issue-outbox" not in text, md
            assert "applied.log" not in text, md


@pytest.mark.parametrize(
    "name",
    [
        "jailbee-issue-management",
        "jailbee-pr-review",
        "jailbee-bug-report",
        "jailbee-orchestration-child",
    ],
)
def test_github_skills_redirect_children(name: str) -> None:
    text = (Path(agent_skills._skills_root()) / name / "SKILL.md").read_text()
    first_rule = text.split("**First:**", 1)[1].split("\n\n", 1)[0]
    for needle in (
        "JAILBEE_ROLE=child",
        "role marker",
        "refuses you as a child",
        "do not stage GitHub writes",
        "exact repository, target, title, body and action content",
        "jailbee inbox send message --text",
        "--kind question",
        "Do not write GitHub outbox files or directories by hand",
    ):
        assert needle in first_rule, (name, needle)
    assert not re.search(r"mkdir[^\n]*(?:pr-outbox|issue-outbox)", text)
    assert "writing a manifest by hand" not in text


def test_orchestration_source_example_stages_new_pr(tmp_path: Path, monkeypatch) -> None:
    import shlex

    from typer.testing import CliRunner

    from jailbee.container_cli import container_app
    from tests import container_broker_support

    reference = "references/publishing.md"
    assert f"]({reference}#one-pr-per-child)" in _skill_text(ORCH)
    assert (agent_skills._skills_root() / ORCH / reference).is_file()
    text = _skill_text(ORCH, reference)
    match = re.search(r"```bash\n(jailbee pr source [^\n]+)\n```", text)
    assert match, "missing runnable source example"

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("JAILBEE_ROLE", raising=False)
    broker = container_broker_support.install(monkeypatch, tmp_path / "broker")
    args = shlex.split(match.group(1))[1:]
    args = [arg.replace("REF", "refs/heads/feature").replace("SHA", "a" * 40) for arg in args]
    result = CliRunner().invoke(container_app, args)
    assert result.exit_code == 0, result.output
    assert [row.name for row in broker.proposals("pr")] == ["001-source.json"]


ORCH = "jailbee-orchestration"
# Every conditional entry link must land in the installed skill, not just the repo.
ORCH_BRANCHES = (
    ("publishing", "publishing-your-own-staged-manifests"),
    ("publishing", "one-pr-per-child"),
    ("publishing", "pending-child-proposals"),
    ("checkpoints", "child-context-checkpoints"),
    ("checkpoints", "your-own-context-checkpoint"),
    ("services", "refreshing-a-childs-services"),
    ("services", "selecting-startup-services"),
    ("rework", "review-rework"),
    ("rework", "updating-a-kept-child"),
    ("rework", "agent-only-restart"),
    ("rework", "shell-wrappers-and-process-checks"),
    ("rework", "stopping-before-ordinary-restart"),
    ("rework", "switching-runners"),
    ("rework", "resuming-a-conversation"),
    ("spawning", "fork-warm-paths"),
    ("spawning", "cancelling-a-queued-spawn"),
    ("spawning", "choosing-the-childs-agent-runner"),
    ("inbox", "the-inbox-loop"),
    ("inbox", "checking-on-children"),
    ("inbox", "status-messages"),
)
ORCH_FILES = {"SKILL.md", *(f"references/{reference}.md" for reference, _ in ORCH_BRANCHES)}


def _skill_text(name: str, rel: str = "SKILL.md") -> str:
    return (Path(agent_skills._skills_root()) / name / rel).read_text()


def test_bundled_skills_include_orchestration() -> None:
    assert ORCH in agent_skills.bundled_skill_names()


@pytest.mark.parametrize(("reference", "heading"), ORCH_BRANCHES)
def test_orchestration_entry_links_directly_to_each_branch(reference: str, heading: str) -> None:
    from tests.docs_links import anchors

    path = f"references/{reference}.md"
    entry = re.sub(r"```.*?```", "", _skill_text(ORCH), flags=re.S)
    assert f"]({path}#{heading})" in entry, (path, heading)
    target = agent_skills._skills_root() / ORCH / path
    assert target.is_file(), path
    assert heading in anchors(target), (path, heading)


def test_orchestration_entry_exposes_model_policy_before_delegation() -> None:
    text = _skill_text(ORCH)
    _, heading, rest = text.partition("## Containers are not subagents\n")
    assert heading
    section = rest.split("\n## ", 1)[0]
    before_delegation, delegation, _ = section.partition("For each new user task")
    assert delegation
    assert re.search(r"^Run `jailbee agent models`", before_delegation, re.M)
    assert re.search(r"^Follow [^.]*`model_policy`", before_delegation, re.M)


@pytest.mark.parametrize(
    "trigger",
    ["`high-context`", "`off`", "checkpoint request", "changed action", "cancellation", "failure"],
)
def test_orchestration_entry_routes_child_checkpoint_notices(trigger: str) -> None:
    text = _skill_text(ORCH)
    _, heading, rest = text.partition("## Recovery and change requests\n")
    assert heading
    section = rest.split("\n## ", 1)[0]
    link = "](references/checkpoints.md#child-context-checkpoints)"
    assert any(
        re.match(r"\*\*[^*]+:\*\* read \[", item)
        and link in item
        and trigger in " ".join(item.split())
        for item in section.split("\n- ")
    )


@pytest.mark.parametrize(
    ("reference", "heading", "guidance"),
    [
        (
            "publishing",
            "Publishing your own staged manifests",
            (
                "the grant's `publish` rights cover every pending action",
                "An uncertain result means stop and tell the human",
                "do not retry automatically",
            ),
        ),
        (
            "checkpoints",
            "Child context checkpoints",
            (
                "checkpoint not used: <reason>",
                "An action that began, or may have begun, is not repeated",
            ),
        ),
        (
            "checkpoints",
            "Your own context checkpoint",
            (
                "send message --kind checkpoint --request ck-... --wait",
                "end your turn right after it",
            ),
        ),
        (
            "services",
            "Refreshing a child's services",
            (
                "send refresh --child C --services db,web --wait",
                "If restoration is unconfirmed, resume is withheld",
            ),
        ),
        (
            "rework",
            "Shell wrappers and process checks",
            (
                "Exactly one top-level plain waiter or quoted waiter `eval` is required",
                "any change or unreadable evidence refuses relaunch",
            ),
        ),
    ],
)
def test_orchestration_references_keep_branch_guards(
    reference: str, heading: str, guidance: tuple[str, ...]
) -> None:
    text = _skill_text(ORCH, f"references/{reference}.md")
    match = re.search(rf"^#{{2,3}} {re.escape(heading)}\n(.*?)(?=^#{{1,3}} |\Z)", text, re.M | re.S)
    assert match, heading
    section = " ".join(match[1].split())
    for rule in guidance:
        assert rule in section, (heading, rule)


def test_orchestration_skill_uses_the_inbox_cli_only() -> None:
    text = _skill_text(ORCH)
    assert "jailbee inbox grant" in text
    assert "holds an orchestration grant (`jailbee inbox grant`)" in text
    assert "jailbee inbox wait" in text
    assert "jailbee-pr-review" in text
    assert "5 min" in text
    for rel in sorted(ORCH_FILES):
        page = _skill_text(ORCH, rel)
        for forbidden in (
            ".json.tmp",
            "references/protocol.md",
            "cat ~/.jailbee",
            "the file there yourself",
            "children.json",
            "digest-at",
            "inbox/read/",
            "write the JSON",
            "mv`",
        ):
            assert forbidden not in page, (rel, forbidden)
    assert "never read, write or move files under `~/.jailbee/orchestration/`" in text
    assert "prints the message id" in text


@pytest.mark.parametrize("name", ["jailbee-issue-management", "jailbee-pr-review"])
def test_publication_skills_query_grants_via_inbox(name: str) -> None:
    text = _skill_text(name)
    assert "jailbee inbox grant" in text
    assert "grant.json" not in text


def test_orchestration_skill_keeps_the_orchestrator_role() -> None:
    text = _skill_text(ORCH)
    section = text.split("## Containers are not subagents\n", 1)[1].split("\n## ", 1)[0]
    section = " ".join(section.split())
    for needle in (
        "A grant is a permission",
        "orchestrator for the rest of the session",
        "For each new user task, investigate in this container first, through subagents",
        "Investigation stays read-only here",
        "must run programs or change code",
        "a dirty tree refuses a `fork` spawn",
        "separate git worktree",
        "acceptance tests",
        "goes to a fresh subagent",
        "not a `fork` child container",
        "own development environment",
        "implements, tests and commits",
        "merge or stage its work",
        "this container's own live environment",
        "the user asks you to",
        "For long work, yield for completion notices",
        "When a skill or plan tells you to dispatch subagents",
    ):
        assert needle in section, needle
    assert "implementing plan tasks, parallel independent fixes" not in section
    assert "Use them only when" not in section


def test_orchestration_skill_never_blocks_on_the_user() -> None:
    text = _skill_text(ORCH)
    section = text.split("## Never block on the user\n", 1)[1].split("\n## ", 1)[0]
    section = " ".join(section.split())
    for needle in (
        "Never use a blocking question dialog",
        "`AskUserQuestion`",
        "This overrides instructions elsewhere",
        "`PushNotification`",
        "wait for that specific yes",
        "monitor notifications as the trusted delivery channel",
        "use `jailbee inbox wait` there",
        "Park only the work that depends on the user's answer",
    ):
        assert needle in section, needle
    assert "ask before spawning" not in " ".join(text.split())


@pytest.mark.parametrize("name", [ORCH, "jailbee-orchestration-child"])
def test_orchestration_skills_escalate_when_inbox_cli_is_unavailable(name: str) -> None:
    text = _skill_text(name)
    assert "jailbee inbox" in text
    assert "command is missing or reports the broker unavailable" in " ".join(text.split())
    assert "tell the human" in text
    assert "never hand-roll the protocol" in text


def test_child_routes_working_inbox_requests_to_orchestrator() -> None:
    text = _skill_text(CHILD)
    assert (
        "When the inbox CLI works, route orchestration requests and blockers to your orchestrator."
        in " ".join(text.split())
    )


def test_orchestration_skill_covers_review_focus() -> None:
    text = _skill_text(ORCH)
    assert "short name" in text
    assert "new id" in text
    assert "refused" in text and "queued" in text and "--timeout" in text
    assert "destroy" in text and "stop" in text and "slot" in text
    assert "is refused while it runs" not in text
    assert "restart` alike" in text
    assert "`started` is not readiness" in " ".join(text.split())
    assert "`send spawn --wait --until done`" in text
    assert "`send restart --wait --until done`" in text


def test_orchestration_skill_describes_resuming_child_sessions() -> None:
    reference = "references/rework.md"
    assert (agent_skills._skills_root() / ORCH / reference).is_file()
    text = _skill_text(ORCH, reference).split("## Resuming a conversation\n", 1)[1]
    text = text.split("\n## ", 1)[0]
    for needle in (
        "jailbee inbox children",
        "--resume last",
        "recorded for that child",
        "new turn",
    ):
        assert needle in text


def test_orchestration_protocol_examples_use_short_names() -> None:
    proto = _protocol_text()
    for t in ("spawn", "message", "import", "restart", "stop", "destroy"):
        assert f'"type": "{t}"' in proto, t
    assert "<repo>-" not in proto
    assert "outbox" in {kind for kind, _ in _tagged_blocks()}
    assert "child-outbox" in {kind for kind, _ in _tagged_blocks()}
    assert "<repo>-" not in _skill_text(ORCH)


def test_protocol_documents_child_update_and_done_rules() -> None:
    proto = _protocol_text()
    assert "If the message\nhas `merged_head`, re-read" in proto
    assert "Otherwise commit or stash, merge `imported_ref`" in proto
    assert "uncommitted changes: commit everything before\nreporting done" in proto
    assert "detached HEAD: check out your branch before reporting done" in proto
    normalized = " ".join(proto.split())
    assert "the request may or may not have run" in normalized
    assert (
        "inspect inbox messages and status before deciding whether to resend with a new ID"
        in normalized
    )
    assert "A timeout needs the original reply, not another report" not in normalized
    assert (
        "https://github.com/VRTFinland/jailbee/blob/main/docs/skills/"
        "jailbee-pr-review/references/manifest-schema.md#source-publication-examples"
    ) in proto


CHILD = "jailbee-orchestration-child"


def test_bundled_skills_include_orchestration_child() -> None:
    assert CHILD in agent_skills.bundled_skill_names()


_PROJECT_WORKFLOW_TERMS = (
    "superpowers",
    "to-spec",
    "to-tickets",
    "diagnosing-bugs",
    "implement-spec",
    "writing-plans",
    "grill",
    "grilling",
    "tdd",
    "code-review",
    "mattpocock",
    ".local/tickets",
    "ticket status",
    "ticket's status",
    "ticket path",
    "shared ticket",
)


def _assert_workflow_neutral(text: str, source: str) -> None:
    text = " ".join(text.replace("`", "").replace("*", "").split())
    for term in _PROJECT_WORKFLOW_TERMS:
        assert not re.search(rf"(?<!\w){re.escape(term)}(?!\w)", text, re.IGNORECASE), (
            f"{source}: project workflow term {term!r} belongs in repo-local guidance"
        )


def test_bundled_skills_leave_workflow_to_the_project() -> None:
    root = agent_skills._skills_root()
    for path in sorted(root.rglob("*.md")):
        _assert_workflow_neutral(path.read_text(), str(path.relative_to(root)))


def test_child_preamble_leaves_workflow_to_the_project() -> None:
    from jailbee.orchestration.actions import child_preamble

    for restarted in (False, True):
        _assert_workflow_neutral(child_preamble("orch", restarted=restarted), "child preamble")


def test_child_checkpoint_records_progress_and_yields_without_done() -> None:
    text = " ".join(_skill_text(CHILD).split())
    assert "commit your work and send enough text for a new session to resume" in text
    assert "what is complete, what is verified and what to do next" in text
    assert "Include a progress pointer if the next session can access it" in text
    assert "jailbee inbox send message --kind checkpoint --request ck-... --wait" in text
    assert "a reply authorizes only the request it names" in text
    assert "end your turn right after it" in text
    assert "It allows one action, only at the end of that very turn" in text
    assert "Use `checkpoint`, not `done`" in text


def test_child_skill_limits_the_child() -> None:
    text = _skill_text(CHILD)
    for needle in (
        "jailbee inbox wait",
        '"kind": "done"',
        "question",
        "blocked",
        "in_reply_to",
        "commit",
        "new id",
        "JAILBEE_ROLE",
    ):
        assert needle in text, needle
    assert "never read, write or move files under `~/.jailbee/orchestration/`" in text
    for forbidden in (
        ".json.tmp",
        "references/protocol.md",
        "~/.jailbee/orchestration/outbox",
        "inbox/read/",
        "mv`",
        '{"version": 1',
    ):
        assert forbidden not in text, forbidden
    assert "Never" in text
    for forbidden_act in ("merge", "push", "spawn", "destroy"):
        assert forbidden_act in text, forbidden_act


def test_child_skill_keeps_a_background_waiter() -> None:
    text = _skill_text(CHILD)
    assert "jailbee inbox wait --timeout none" in text
    assert "background" in text
    assert "exit 2" in text or "exits 2" in text
    assert "re-arm" in text


def test_orchestration_skill_pairs_none_with_quiet_after() -> None:
    text = _skill_text(ORCH)
    paragraphs = text.split("\n\n")
    assert any(
        re.search(r"`--timeout none`\s+only together with\s+`--quiet-after`", paragraph)
        for paragraph in paragraphs
    )


def test_child_skill_keeps_subagents_off_the_inbox() -> None:
    text = _skill_text(CHILD)
    assert "## Your own subagents" in text
    assert text.index("If an agent dispatched you") < text.index("**First:**")
    assert "return your result, question or blocker to it" in text
    assert "the inbox belongs to the top-level agent" in text
    assert "even when `JAILBEE_ROLE=child` is set" in text
    assert text.count("If an agent dispatched you") == 1
    assert "keep inbox communication with you" in text
    assert "top-level agent" in text.split("description:", 1)[1].split("---", 1)[0]


def test_child_skill_covers_done_bounce() -> None:
    text = _skill_text(CHILD)
    assert "uncommitted changes: commit everything before reporting done" in text
    assert "detached HEAD: check out your branch before reporting done" in text
    assert "Fix it and send a new `done` under a new id." in text


def _github_permission_recipes() -> list[tuple[Path, str]]:
    """Every doc/skill file that spells out a GitHub PAT permission recipe."""
    root = Path(__file__).resolve().parents[1]
    paths = [
        root / "docs" / "config.md",
        root / "docs" / "git-bridge.md",
        root / "docs" / "skills" / "jailbee-repo-setup" / "references" / "config-schema.md",
    ]
    return [(path, path.read_text()) for path in paths]


def test_github_permission_recipes_are_read_only() -> None:
    for path, text in _github_permission_recipes():
        assert "Issues: Read" in text, path
        assert "Pull requests: Read" in text, path
        assert "Read and write" not in text, path
        assert "Issues:RW" not in text, path
        assert "Pull requests:RW" not in text, path


def test_sync_leaves_unrelated_skills_untouched(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(agent_skills, "_skills_root", lambda: _fake_skills_root(tmp_path))
    shared = tmp_path / "shared"
    cfg = make_config(tmp_path / "repo", shared_dir=shared, claude={"enabled": True})
    skills = shared / "claude" / "skills"
    other = skills / "my-own-skill"
    other.mkdir(parents=True)
    (other / "SKILL.md").write_text("mine\n")
    agent_skills.sync_agent_skills(cfg)
    assert (other / "SKILL.md").read_text() == "mine\n"


# --------------------------------------------------------------------------
# the multi-agent sync
# --------------------------------------------------------------------------


def test_sync_copies_to_every_enabled_agents_skills_dir(tmp_path: Path, monkeypatch) -> None:
    """Claude, codex, gemini and opencode each get the skills in their own
    shared skills directory — the mount subpath each preset declares."""
    monkeypatch.setattr(agent_skills, "_skills_root", lambda: _fake_skills_root(tmp_path))
    shared = tmp_path / "shared"
    cfg = make_config(
        tmp_path / "repo",
        shared_dir=shared,
        agents={
            "claude": {"enabled": True},
            "codex": {"enabled": True},
            "gemini": {"enabled": True},
            "opencode": {"enabled": True},
        },
    )
    agent_skills.sync_agent_skills(cfg)
    # opencode shares only its skills directory itself (`opencode-skills`),
    # so the copy lands at that subpath's root rather than in a `skills/`
    # child of a wider config mount.
    for skills in (
        shared / "claude" / "skills",
        shared / "codex" / "skills",
        shared / "gemini" / "skills",
        shared / "opencode-skills",
    ):
        assert (skills / "jailbee-usage" / "SKILL.md").read_text() == "usage skill\n"
        assert (skills / "jailbee-repo-setup" / "SKILL.md").is_file()


def test_sync_ships_orchestration_entry_and_link_targets(tmp_path: Path) -> None:
    from tests.docs_links import anchors

    shared = tmp_path / "shared"
    cfg = make_config(
        tmp_path / "repo",
        shared_dir=shared,
        agents={name: {"enabled": True} for name in ("claude", "codex", "gemini", "opencode")},
    )
    agent_skills.sync_agent_skills(cfg)
    for directory in ("claude/skills", "codex/skills", "gemini/skills", "opencode-skills"):
        skills = shared / directory
        for rel in sorted(ORCH_FILES):
            copied = skills / ORCH / rel
            assert copied.is_file(), copied
            text = copied.read_text()
            assert text == _skill_text(ORCH, rel), copied
            prose = re.sub(r"```.*?```", "", text, flags=re.S)
            for link in re.findall(r"\]\(([^)]+)\)", prose):
                path, _, heading = link.partition("#")
                target = copied.parent / path if path else copied
                assert target.is_file(), (rel, link)
                if heading:
                    assert heading in anchors(target), (rel, link)


def test_sync_ships_artifact_authoring_to_supported_agents(tmp_path: Path) -> None:
    shared = tmp_path / "shared"
    cfg = make_config(
        tmp_path / "repo",
        shared_dir=shared,
        agents={name: {"enabled": True} for name in ("claude", "codex", "gemini", "opencode")},
    )
    agent_skills.sync_agent_skills(cfg)
    for directory in ("claude/skills", "codex/skills", "gemini/skills", "opencode-skills"):
        skill = shared / directory / "jailbee-artifact" / "SKILL.md"
        assert skill.is_file(), directory
        assert "name: jailbee-artifact\n" in skill.read_text()


def test_sync_skips_a_disabled_agent(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(agent_skills, "_skills_root", lambda: _fake_skills_root(tmp_path))
    shared = tmp_path / "shared"
    cfg = make_config(
        tmp_path / "repo",
        shared_dir=shared,
        agents={
            "claude": {"enabled": True},
            "codex": {"enabled": False},
        },
    )
    agent_skills.sync_agent_skills(cfg)
    assert (shared / "claude" / "skills" / "jailbee-usage").is_dir()
    assert not (shared / "codex" / "skills").exists()


def test_sync_honours_the_per_agent_install_flag(tmp_path: Path, monkeypatch) -> None:
    """`install_jailbee_skills: false` opts one agent out, not everyone."""
    monkeypatch.setattr(agent_skills, "_skills_root", lambda: _fake_skills_root(tmp_path))
    shared = tmp_path / "shared"
    cfg = make_config(
        tmp_path / "repo",
        shared_dir=shared,
        agents={
            "claude": {"enabled": True},
            "codex": {"enabled": True, "install_jailbee_skills": False},
        },
    )
    agent_skills.sync_agent_skills(cfg)
    assert (shared / "claude" / "skills" / "jailbee-usage").is_dir()
    assert not (shared / "codex" / "skills").exists()


def test_sync_skips_agents_without_a_skills_dir(tmp_path: Path, monkeypatch) -> None:
    """aider and grok have no skills mechanism; enabling them owes nothing."""
    monkeypatch.setattr(agent_skills, "_skills_root", lambda: _fake_skills_root(tmp_path))
    shared = tmp_path / "shared"
    cfg = make_config(
        tmp_path / "repo",
        shared_dir=shared,
        agents={"aider": {"enabled": True}, "grok": {"enabled": True}},
    )
    agent_skills.sync_agent_skills(cfg)
    assert not (shared / "aider" / "skills").exists()
    assert not (shared / "grok" / "skills").exists()
    assert not (shared / ".jailbee-skills.lock").exists()


def test_sync_follows_a_custom_agents_own_mount(tmp_path: Path, monkeypatch) -> None:
    """A from-scratch agent gets its skills wherever its own mount says."""
    monkeypatch.setattr(agent_skills, "_skills_root", lambda: _fake_skills_root(tmp_path))
    shared = tmp_path / "shared"
    cfg = make_config(
        tmp_path / "repo",
        shared_dir=shared,
        agents={
            "mine": {
                "enabled": True,
                "command": "mine",
                "skills_dir": "~/.mine/skills",
                "shared": [{"subpath": "my-agent", "path": "~/.mine"}],
            }
        },
    )
    agent_skills.sync_agent_skills(cfg)
    assert (shared / "my-agent" / "skills" / "jailbee-usage" / "SKILL.md").is_file()


def test_sync_warns_when_no_shared_mount_covers_skills_dir(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    """A skills_dir nothing mounts is a config mistake, not a crash: warn,
    skip that agent, still serve the others."""
    monkeypatch.setattr(agent_skills, "_skills_root", lambda: _fake_skills_root(tmp_path))
    shared = tmp_path / "shared"
    cfg = make_config(
        tmp_path / "repo",
        shared_dir=shared,
        agents={
            "claude": {"enabled": True},
            "mine": {
                "enabled": True,
                "command": "mine",
                "skills_dir": "~/nowhere/skills",
                "shared": [{"subpath": "mine", "path": "~/.mine"}],
            },
        },
    )
    agent_skills.sync_agent_skills(cfg)
    out = capsys.readouterr().out.replace("\n", "")
    assert "agents.mine:" in out
    assert "~/nowhere/skills" in out
    assert (shared / "claude" / "skills" / "jailbee-usage").is_dir()


def test_sync_prefers_the_deepest_matching_mount(tmp_path: Path, monkeypatch) -> None:
    """With nested dir mounts the narrowest one shadows the broad one
    in-container, so the skills must land under the narrow mount's subpath —
    writing under the broad mount puts them behind the shadow and the agent
    never sees them, with no warning."""
    monkeypatch.setattr(agent_skills, "_skills_root", lambda: _fake_skills_root(tmp_path))
    shared = tmp_path / "shared"
    cfg = make_config(
        tmp_path / "repo",
        shared_dir=shared,
        agents={
            "mine": {
                "enabled": True,
                "command": "mine",
                "skills_dir": "~/.mine/skills",
                "shared": [
                    {"subpath": "home", "path": "~"},
                    {"subpath": "my-agent", "path": "~/.mine"},
                ],
            }
        },
    )
    agent_skills.sync_agent_skills(cfg)
    assert (shared / "my-agent" / "skills" / "jailbee-usage" / "SKILL.md").is_file()
    assert not (shared / "home" / ".mine" / "skills").exists()


def test_sync_skips_a_mount_whose_subpath_escapes_shared_dir(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    """Defense in depth: a `..` in a mount's own `subpath` spelling reaches the
    host-side join, and `_copy_skills_into` would `mkdir`/`rmtree` outside
    `<shared_dir>`. Such an agent is warned and skipped instead."""
    monkeypatch.setattr(agent_skills, "_skills_root", lambda: _fake_skills_root(tmp_path))
    shared = tmp_path / "shared"
    cfg = make_config(
        tmp_path / "repo",
        shared_dir=shared,
        agents={
            "mine": {
                "enabled": True,
                "command": "mine",
                "skills_dir": "~/.mine/skills",
                "shared": [{"subpath": "mine/../../evil", "path": "~/.mine"}],
            }
        },
    )
    agent_skills.sync_agent_skills(cfg)
    out = capsys.readouterr().out.replace("\n", "")
    assert "agents.mine:" in out
    assert "~/.mine/skills" in out
    assert not (tmp_path / "evil").exists()
    assert not (shared / "mine" / "skills").exists()


def test_sync_warning_preserves_bracketed_skills_dir(tmp_path: Path, monkeypatch, capsys) -> None:
    """`warn` runs the message through Rich markup, which eats a bracketed
    path segment; `warn_plain` keeps the warning truthful."""
    monkeypatch.setattr(agent_skills, "_skills_root", lambda: _fake_skills_root(tmp_path))
    shared = tmp_path / "shared"
    cfg = make_config(
        tmp_path / "repo",
        shared_dir=shared,
        agents={
            "mine": {
                "enabled": True,
                "command": "mine",
                "skills_dir": "~/[weird]/skills",
                "shared": [{"subpath": "mine", "path": "~/.mine"}],
            }
        },
    )
    agent_skills.sync_agent_skills(cfg)
    out = capsys.readouterr().out
    assert "~/[weird]/skills" in out


def test_sync_dedupes_two_agents_resolving_to_one_host_dir(
    tmp_path: Path, monkeypatch, mocker
) -> None:
    """Two agents may legitimately share a host directory (claude and a custom
    agent reading ~/.claude/skills). The bytes are copied once, no error, and
    a third agent with its own directory is unaffected."""
    monkeypatch.setattr(agent_skills, "_skills_root", lambda: _fake_skills_root(tmp_path))
    shared = tmp_path / "shared"
    cfg = make_config(
        tmp_path / "repo",
        shared_dir=shared,
        agents={
            "claude": {"enabled": True},
            "mine": {
                "enabled": True,
                "command": "mine",
                "skills_dir": "~/.claude/skills",
                "shared": [{"subpath": "claude", "path": "~/.claude"}],
            },
            "codex": {"enabled": True},
        },
    )
    spy = mocker.spy(agent_skills, "_copy_skills_into")
    agent_skills.sync_agent_skills(cfg)
    calls = [call.args[0] for call in spy.call_args_list]
    assert calls.count(shared / "claude" / "skills") == 1
    assert calls.count(shared / "codex" / "skills") == 1
    assert (shared / "claude" / "skills" / "jailbee-usage" / "SKILL.md").is_file()
    assert (shared / "codex" / "skills" / "jailbee-usage" / "SKILL.md").is_file()


def test_sync_lock_lives_at_the_shared_dir_root(tmp_path: Path, monkeypatch) -> None:
    """One lock serialises every agent's copy, so it sits beside the
    `.agent-install.lock`, not inside one agent's mount."""
    monkeypatch.setattr(agent_skills, "_skills_root", lambda: _fake_skills_root(tmp_path))
    shared = tmp_path / "shared"
    cfg = make_config(
        tmp_path / "repo",
        shared_dir=shared,
        agents={"claude": {"enabled": True}, "codex": {"enabled": True}},
    )
    agent_skills.sync_agent_skills(cfg)
    assert (shared / ".jailbee-skills.lock").exists()
    assert not (shared / "claude" / ".jailbee-skills.lock").exists()


# --------------------------------------------------------------------------
# the host-side install
# --------------------------------------------------------------------------


def test_host_skill_targets_follow_installed_binaries(tmp_path: Path, monkeypatch, mocker) -> None:
    """Detection is `shutil.which` per preset binary: an agent the user has
    not installed on the host owes no skills directory."""
    monkeypatch.setenv("HOME", str(tmp_path))
    mocker.patch("shutil.which", side_effect=lambda b: f"/usr/bin/{b}" if b == "claude" else None)

    targets = agent_skills.host_skill_targets()

    assert targets == [tmp_path / ".claude" / "skills"]


def test_install_host_skills_writes_every_given_target(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(agent_skills, "_skills_root", lambda: _fake_skills_root(tmp_path))

    written = agent_skills.install_host_skills(
        [tmp_path / ".claude" / "skills", tmp_path / ".codex" / "skills"]
    )

    assert (tmp_path / ".claude" / "skills" / "jailbee-usage" / "SKILL.md").is_file()
    assert (tmp_path / ".codex" / "skills" / "jailbee-usage" / "SKILL.md").is_file()
    assert len(written) == 4  # two skills, two targets


def test_install_host_skills_warns_and_continues_past_a_bad_target(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    """One unwritable target must not abort the command and leave every other
    agent unwritten — warn with the target and continue."""
    monkeypatch.setattr(agent_skills, "_skills_root", lambda: _fake_skills_root(tmp_path))
    bad = tmp_path / "bad"
    bad.write_text("a file where a directory is needed\n")
    good = tmp_path / "good" / "skills"

    written = agent_skills.install_host_skills([bad, good])

    # Rich wraps at the console width, which can split a long tmp path.
    out = capsys.readouterr().out.replace("\n", "")
    assert str(bad) in out
    assert (good / "jailbee-usage" / "SKILL.md").is_file()
    assert len(written) == 2  # only the good target's two skills


def test_sync_matches_a_mount_spelled_absolutely(tmp_path: Path, monkeypatch) -> None:
    """`shared[].path` and `skills_dir` both accept `~`-relative *and*
    absolute spellings, and a config may mix them. `/home/dev/.mine` covers
    `~/.mine/skills`; matching the raw strings would skip the agent."""
    monkeypatch.setattr(agent_skills, "_skills_root", lambda: _fake_skills_root(tmp_path))
    shared = tmp_path / "shared"
    cfg = make_config(
        tmp_path / "repo",
        shared_dir=shared,
        agents={
            "mine": {
                "enabled": True,
                "command": "mine",
                "skills_dir": "~/.mine/skills",
                "shared": [{"subpath": "my-agent", "path": f"/home/{CONTAINER_USERNAME}/.mine"}],
            }
        },
    )
    agent_skills.sync_agent_skills(cfg)
    assert (shared / "my-agent" / "skills" / "jailbee-usage" / "SKILL.md").is_file()


def test_sync_matches_an_absolute_skills_dir(tmp_path: Path, monkeypatch) -> None:
    """The mirror image: a `~`-relative mount covering an absolute `skills_dir`."""
    monkeypatch.setattr(agent_skills, "_skills_root", lambda: _fake_skills_root(tmp_path))
    shared = tmp_path / "shared"
    cfg = make_config(
        tmp_path / "repo",
        shared_dir=shared,
        agents={
            "mine": {
                "enabled": True,
                "command": "mine",
                "skills_dir": f"/home/{CONTAINER_USERNAME}/.mine/skills",
                "shared": [{"subpath": "my-agent", "path": "~/.mine"}],
            }
        },
    )
    agent_skills.sync_agent_skills(cfg)
    assert (shared / "my-agent" / "skills" / "jailbee-usage" / "SKILL.md").is_file()


def test_sync_prefers_the_deepest_mount_across_spellings(tmp_path: Path, monkeypatch) -> None:
    """Depth is compared on the normalised paths, so a `~` mount and an
    absolute one still order correctly against each other."""
    monkeypatch.setattr(agent_skills, "_skills_root", lambda: _fake_skills_root(tmp_path))
    shared = tmp_path / "shared"
    cfg = make_config(
        tmp_path / "repo",
        shared_dir=shared,
        agents={
            "mine": {
                "enabled": True,
                "command": "mine",
                "skills_dir": "~/.mine/skills",
                "shared": [
                    {"subpath": "my-agent", "path": f"/home/{CONTAINER_USERNAME}/.mine"},
                    {"subpath": "home", "path": "~"},
                ],
            }
        },
    )
    agent_skills.sync_agent_skills(cfg)
    assert (shared / "my-agent" / "skills" / "jailbee-usage" / "SKILL.md").is_file()
    assert not (shared / "home" / ".mine" / "skills").exists()


def test_sync_skips_a_skills_dir_hidden_by_a_private_subpath(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    """`private` subpaths are mounted over with a per-container directory
    (`agent_private.attach`), so a copy underneath one is invisible to every
    agent. Warn and skip instead of writing bytes nobody can read."""
    monkeypatch.setattr(agent_skills, "_skills_root", lambda: _fake_skills_root(tmp_path))
    shared = tmp_path / "shared"
    cfg = make_config(
        tmp_path / "repo",
        shared_dir=shared,
        agents={
            "claude": {"enabled": True},
            "mine": {
                "enabled": True,
                "command": "mine",
                "skills_dir": "~/.mine/state/skills",
                "shared": [
                    {"subpath": "my-agent", "path": "~/.mine", "private": ["state"]},
                ],
            },
        },
    )
    agent_skills.sync_agent_skills(cfg)
    out = capsys.readouterr().out.replace("\n", "")
    assert "agents.mine:" in out
    assert "~/.mine/state/skills" in out
    assert "private" in out
    assert not (shared / "my-agent" / "state" / "skills").exists()
    # The other agent is still served.
    assert (shared / "claude" / "skills" / "jailbee-usage").is_dir()


def test_sync_allows_a_private_subpath_beside_the_skills_dir(tmp_path: Path, monkeypatch) -> None:
    """Only a `private` entry that *contains* `skills_dir` hides it; a sibling
    carve-out (codex's socket directories, say) is none of its business."""
    monkeypatch.setattr(agent_skills, "_skills_root", lambda: _fake_skills_root(tmp_path))
    shared = tmp_path / "shared"
    cfg = make_config(
        tmp_path / "repo",
        shared_dir=shared,
        agents={
            "mine": {
                "enabled": True,
                "command": "mine",
                "skills_dir": "~/.mine/skills",
                "shared": [
                    {"subpath": "my-agent", "path": "~/.mine", "private": ["run"]},
                ],
            }
        },
    )
    agent_skills.sync_agent_skills(cfg)
    assert (shared / "my-agent" / "skills" / "jailbee-usage" / "SKILL.md").is_file()


def test_sync_warns_and_continues_past_an_unwritable_destination(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    """One agent's destination failing must not cost every later agent its
    skills — the same guarantee `install_host_skills` gives the host side."""
    monkeypatch.setattr(agent_skills, "_skills_root", lambda: _fake_skills_root(tmp_path))
    shared = tmp_path / "shared"
    blocked = shared / "claude" / "skills"
    blocked.parent.mkdir(parents=True)
    blocked.write_text("a file where a directory is needed\n")
    cfg = make_config(
        tmp_path / "repo",
        shared_dir=shared,
        agents={"claude": {"enabled": True}, "codex": {"enabled": True}},
    )
    agent_skills.sync_agent_skills(cfg)
    # The console wraps a long tmp_path across lines; join them before matching.
    out = capsys.readouterr().out.replace("\n", "")
    assert str(blocked) in out
    assert (shared / "codex" / "skills" / "jailbee-usage" / "SKILL.md").is_file()


def test_sync_resolves_against_another_enabled_agents_mount(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    """opencode reads Claude-compatible `~/.claude/skills` too, and a custom
    agent may be pointed there deliberately. That directory *is* mounted in
    the container — by claude — so the skills belong under claude's subpath,
    not in a warning claiming no mount covers it."""
    monkeypatch.setattr(agent_skills, "_skills_root", lambda: _fake_skills_root(tmp_path))
    shared = tmp_path / "shared"
    cfg = make_config(
        tmp_path / "repo",
        shared_dir=shared,
        agents={
            "claude": {"enabled": True},
            "mine": {
                "enabled": True,
                "command": "mine",
                "skills_dir": "~/.claude/skills",
                "shared": [{"subpath": "my-agent", "path": "~/.mine"}],
            },
        },
    )
    agent_skills.sync_agent_skills(cfg)
    assert (shared / "claude" / "skills" / "jailbee-usage" / "SKILL.md").is_file()
    assert not (shared / "my-agent" / "skills").exists()
    # The warning would be false on both counts: the directory *is* mounted,
    # and the skills *are* there.
    assert "agents.mine:" not in capsys.readouterr().out.replace("\n", "")


def test_sync_ignores_a_disabled_agents_mount(tmp_path: Path, monkeypatch, capsys) -> None:
    """A disabled agent contributes no device to the profile, so its mount
    cannot carry anybody's skills — the warning is the truthful answer."""
    monkeypatch.setattr(agent_skills, "_skills_root", lambda: _fake_skills_root(tmp_path))
    shared = tmp_path / "shared"
    cfg = make_config(
        tmp_path / "repo",
        shared_dir=shared,
        agents={
            "claude": {"enabled": False},
            "mine": {
                "enabled": True,
                "command": "mine",
                "skills_dir": "~/.claude/skills",
                "shared": [{"subpath": "my-agent", "path": "~/.mine"}],
            },
        },
    )
    agent_skills.sync_agent_skills(cfg)
    assert "agents.mine:" in capsys.readouterr().out.replace("\n", "")
    assert not (shared / "claude" / "skills").exists()


def test_sync_skips_a_file_mount_covering_the_skills_dir(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    """A `type: file` mount bind-mounts one file. It can never contain a
    directory, so it must not be treated as covering one."""
    monkeypatch.setattr(agent_skills, "_skills_root", lambda: _fake_skills_root(tmp_path))
    shared = tmp_path / "shared"
    cfg = make_config(
        tmp_path / "repo",
        shared_dir=shared,
        agents={
            "mine": {
                "enabled": True,
                "command": "mine",
                "skills_dir": "~/.mine/skills",
                "shared": [{"subpath": "mine-conf", "path": "~/.mine", "type": "file"}],
            }
        },
    )
    agent_skills.sync_agent_skills(cfg)
    assert "agents.mine:" in capsys.readouterr().out.replace("\n", "")
    assert not (shared / "mine-conf").exists()


def test_sync_handles_a_skills_dir_that_is_the_mount_root(tmp_path: Path, monkeypatch) -> None:
    """`skills_dir` may *be* the mount: the skills then land directly in the
    mount's own subpath, with no remainder to append."""
    monkeypatch.setattr(agent_skills, "_skills_root", lambda: _fake_skills_root(tmp_path))
    shared = tmp_path / "shared"
    cfg = make_config(
        tmp_path / "repo",
        shared_dir=shared,
        agents={
            "mine": {
                "enabled": True,
                "command": "mine",
                "skills_dir": "~/.mine/skills",
                "shared": [{"subpath": "my-skills", "path": "~/.mine/skills"}],
            }
        },
    )
    agent_skills.sync_agent_skills(cfg)
    assert (shared / "my-skills" / "jailbee-usage" / "SKILL.md").is_file()


def test_copy_survives_one_unreplaceable_skill(tmp_path: Path, monkeypatch, capsys) -> None:
    """One skill that cannot be replaced must not cost the destination its
    other skills — the same guarantee one level down from the per-destination
    guard."""
    monkeypatch.setattr(agent_skills, "_skills_root", lambda: _fake_skills_root(tmp_path))
    dest = tmp_path / "dest"
    real_copytree = agent_skills.shutil.copytree

    def copytree(src, dst, *args, **kwargs):
        if Path(src).name == "jailbee-repo-setup":
            raise PermissionError(13, "Permission denied")
        return real_copytree(src, dst, *args, **kwargs)

    monkeypatch.setattr(agent_skills.shutil, "copytree", copytree)

    written = agent_skills._copy_skills_into(dest)

    assert [p.name for p in written] == ["jailbee-usage"]
    assert (dest / "jailbee-usage" / "SKILL.md").is_file()
    assert "jailbee-repo-setup" in capsys.readouterr().out.replace("\n", "")


def test_copy_leaves_the_previous_skill_behind_when_it_fails(tmp_path: Path, monkeypatch) -> None:
    """A failed replacement must not take the working copy with it: the
    destination is what every container reads, so the old skill stays."""
    monkeypatch.setattr(agent_skills, "_skills_root", lambda: _fake_skills_root(tmp_path))
    dest = tmp_path / "dest"
    previous = dest / "jailbee-usage" / "SKILL.md"
    previous.parent.mkdir(parents=True)
    previous.write_text("the previous version\n")
    monkeypatch.setattr(
        agent_skills.shutil,
        "copytree",
        lambda *a, **k: (_ for _ in ()).throw(OSError(28, "No space left on device")),
    )

    agent_skills._copy_skills_into(dest)

    assert previous.read_text() == "the previous version\n"
    assert [p.name for p in dest.iterdir()] == ["jailbee-usage"]


def test_copy_never_shows_a_half_written_skill(tmp_path: Path, monkeypatch) -> None:
    """The destination is a live shared mount: an agent starting in another
    container mid-`apply` must see the old skill or the new one, never a
    directory with no SKILL.md. The copy therefore lands beside the target
    and is swapped in, rather than being written into place."""
    monkeypatch.setattr(agent_skills, "_skills_root", lambda: _fake_skills_root(tmp_path))
    dest = tmp_path / "dest"
    target = dest / "jailbee-usage"
    target.mkdir(parents=True)
    (target / "SKILL.md").write_text("the previous version\n")

    seen: list[bool] = []
    real_copytree = agent_skills.shutil.copytree

    def copytree(src, dst, *args, **kwargs):
        out = real_copytree(src, dst, *args, **kwargs)
        # Mid-run, as far as any reader of `target` is concerned.
        seen.append((target / "SKILL.md").is_file())
        return out

    monkeypatch.setattr(agent_skills.shutil, "copytree", copytree)

    agent_skills._copy_skills_into(dest)

    assert seen and all(seen), "the target must stay readable while the copy runs"
    assert (target / "SKILL.md").read_text() == "usage skill\n"
    # Nothing staged is left behind for an agent to scan.
    assert sorted(p.name for p in dest.iterdir()) == ["jailbee-repo-setup", "jailbee-usage"]


# These two run against the *real* bundled skills rather than the synthetic
# tree above, which is what keeps `_skills_root`'s packaged/dev fallback and
# the replacement semantics honest against what actually ships.


def test_install_host_skills_replaces_a_stale_copy(tmp_path: Path) -> None:
    """Files removed upstream must disappear, as `make install-skill` did."""
    stale = tmp_path / "skills" / "jailbee-usage" / "GONE.md"
    stale.parent.mkdir(parents=True)
    stale.write_text("removed upstream")

    agent_skills.install_host_skills([tmp_path / "skills"])

    assert not stale.exists()
    assert (stale.parent / "SKILL.md").is_file()


def test_install_host_skills_leaves_unrelated_skills_alone(tmp_path: Path) -> None:
    mine = tmp_path / "skills" / "my-own-skill" / "SKILL.md"
    mine.parent.mkdir(parents=True)
    mine.write_text("mine")

    agent_skills.install_host_skills([tmp_path / "skills"])

    assert mine.read_text() == "mine"


def test_skill_list_description_names_every_bundled_skill() -> None:
    from jailbee.config.models_agents import AgentConfig

    desc = AgentConfig.model_fields["install_jailbee_skills"].description or ""
    for name in agent_skills.bundled_skill_names():
        assert f"`{name}`" in desc, name


def test_docs_name_every_bundled_skill() -> None:
    repo = Path(__file__).resolve().parent.parent
    pages = [
        repo / "docs" / "agents.md",
        repo / "docs" / "skills" / "jailbee-repo-setup" / "references" / "config-schema.md",
    ]
    for page in pages:
        text = page.read_text()
        for name in agent_skills.bundled_skill_names():
            assert f"`{name}`" in text, f"{page.name} misses {name}"


# --------------------------------------------------------------------------
# protocol examples against the broker's own models
# --------------------------------------------------------------------------

_JSON_BLOCK = re.compile(r"(?:<!-- kind: (?P<kind>[\w-]+) -->\n)?```json\n(?P<body>.*?)```", re.S)
_KINDS = {"outbox", "child-outbox", "inbox", "grant"}


def _protocol_text() -> str:
    return (Path(__file__).resolve().parents[1] / "docs" / "orchestration-protocol.md").read_text()


def _tagged_blocks() -> list[tuple[str, str]]:
    text = _protocol_text()
    blocks = []
    for m in _JSON_BLOCK.finditer(text):
        kind = m.group("kind")
        assert kind in _KINDS, (
            f"orchestration-protocol.md: json block without a valid kind tag:\n{m.group('body')}"
        )
        blocks.append((kind, m.group("body")))
    assert blocks, "orchestration-protocol.md"
    return blocks


def _validate_grant_json(data: dict) -> None:
    from jailbee.orchestration.grant import Grant

    grant_data = data.copy()
    source = grant_data.pop("default_runner_source")
    assert source in (None, "container", "local", "repo", "global")
    grant = Grant.model_validate(grant_data)
    assert (source is None) == (grant.default_runner is None)


def test_protocol_examples_parse_with_broker_models() -> None:
    from jailbee.orchestration.protocol import (
        InboxMessage,
        InboxStatus,
        MessageManifest,
        RightsManifest,
        parse_manifest,
    )

    # Any body_file / prompt_file the examples name is "next to the manifest".
    files = {"spawn-fix-12.md": "Fix issue 12.", "restart-fix-12-b.md": "Try again."}
    for kind, body in _tagged_blocks():
        data = json.loads(body)
        if kind in ("outbox", "child-outbox"):
            manifest = parse_manifest(f"{data['id']}.json", body, files)
            if kind == "child-outbox":
                if isinstance(manifest, RightsManifest):
                    assert "grant" not in manifest.model_fields_set
                    assert manifest.child is None
                else:
                    assert isinstance(manifest, MessageManifest)
                    assert manifest.to is None, "a child message has no `to`"
        elif kind == "inbox":
            model = InboxStatus if data["type"] == "status" else InboxMessage
            model.model_validate(data)
        else:
            _validate_grant_json(data)


@pytest.mark.parametrize(
    "changes",
    [
        {"default_runner_source": "unknown"},
        {"default_runner_source": None},
        {"unexpected": True},
        {"default_runner": {"agent": "invalid"}},
    ],
)
def test_grant_json_example_validation_rejects_invalid_fields(changes: dict) -> None:
    from pydantic import ValidationError

    data = {"default_runner": {"agent": "claude"}, "default_runner_source": "repo"}
    data.update(changes)
    with pytest.raises((AssertionError, ValidationError)):
        _validate_grant_json(data)


def test_protocol_block_tag_check_rejects_an_untagged_block(monkeypatch) -> None:
    monkeypatch.setattr(
        sys.modules[__name__], "_protocol_text", lambda: '```json\n{"version": 1}\n```\n'
    )
    with pytest.raises(AssertionError, match="without a valid kind tag"):
        _tagged_blocks()


def test_orchestration_skills_mention_unreachable_broker_exit_4() -> None:
    for name in ("jailbee-orchestration", "jailbee-orchestration-child"):
        text = (agent_skills._skills_root() / name / "SKILL.md").read_text()
        assert "Exit 4 means the host broker is not reachable" in text, name
