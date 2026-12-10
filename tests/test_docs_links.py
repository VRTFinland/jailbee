"""Focused assertions for user-facing documentation contracts."""

from pathlib import Path

DOCS = Path(__file__).resolve().parents[1] / "docs"


def test_command_reference_names_the_ssh_enable_command() -> None:
    commands = (DOCS / "commands.md").read_text()

    assert "jb remote ssh enable" in commands


def test_dashboard_command_cell_links_to_the_dashboard_page() -> None:
    commands = (DOCS / "commands.md").read_text().splitlines()
    dashboard = next(line for line in commands if line.startswith("| `jailbee dashboard`"))

    assert "(dashboard.md)" in dashboard
    assert dashboard.endswith("|")
    assert any(line.startswith("| `jailbee console") for line in commands)
    assert "Dashboard keys:" in (DOCS / "dashboard.md").read_text()


def test_security_reference_marks_full_remote_commands_as_high_trust() -> None:
    security = (DOCS / "security.md").read_text()

    assert "`commands.mode: full` is a high-trust setting" in security


def test_remote_repo_exclusions_are_documented_as_host_controlled() -> None:
    config = (DOCS / "config.md").read_text()
    security = (DOCS / "security.md").read_text()

    assert "excluded_repos: [private-app]" in config
    normalized_security = " ".join(security.split())
    assert "host-controlled repository exclusion boundary" in normalized_security


def test_config_reference_names_every_host_level_deep_merge_bypass() -> None:
    config = (DOCS / "config.md").read_text()
    section = config.split("### Keys that bypass the deep-merge pipeline", 1)[1].split(
        "### Inspecting the layers", 1
    )[0]

    assert "Fourteen top-level keys" in section
    for key in (
        "docker_registry_mirror",
        "ls",
        "dashboard",
        "context_levels",
        "credentials",
        "scratch",
        "config_edit",
        "update_check",
        "default_command",
        "install_host_skills",
        "agent_instructions",
        "remote",
        "litellm",
        "orchestration",
    ):
        assert f"`{key}`" in section


def test_notification_docs_describe_safe_area_and_ordinary_ssh_without_unreleased_churn() -> None:
    usage = (DOCS / "skills/jailbee-usage/references/commands.md").read_text()
    commands = " ".join((DOCS / "commands.md").read_text().split())
    changelog = " ".join((DOCS.parent / "CHANGELOG.md").read_text().split())

    assert "the bottom guard remains" not in usage
    assert "safe-area guard" not in changelog
    assert "omit session UUIDs" not in changelog
    assert "removes its bottom guard strip" not in changelog
    assert "Agent notice titles name the container" in changelog
    assert "Ordinary SSH logins keep `enabled` and full notification-settings editing." in commands


def test_ssh_smoke_test_distinguishes_forwarding_from_inherited_environment() -> None:
    manual = (DOCS / "manual-testing.md").read_text()
    section = manual.split("### Rejected SSH features", 1)[1].split(
        "## `jailbee git fetch / checkout` smoke test", 1
    )[0]
    normalized = " ".join(section.split())

    assert "inherited service environment" in normalized
    assert "SSH-forwarded environment" in normalized
    assert "must receive neither `SSH_AUTH_SOCK` nor an X11 display" not in normalized
