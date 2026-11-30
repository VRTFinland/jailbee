"""Canonical column-name normalization for `ls:` / `dashboard:` blocks.

The credential-group column was renamed from the Claude-specific
``claude_group`` to the agent-agnostic ``group``. Configured blocks (global
and repo) and an explicit ``--fields`` string still spelling either alias must
resolve to the canonical column, not be dropped as an unknown name.
"""

from __future__ import annotations

from jailbee.config import ColumnConfig, models_columns


def test_sanitize_column_blocks_keeps_fields_explicitly_set_when_rewriting() -> None:
    """The repo-vs-global merge keys on `model_fields_set`; a rewrite must not
    make a field the repo never mentioned look explicitly set (or vice versa)."""
    fixed, _ = models_columns.sanitize_column_blocks([("ls", ColumnConfig(fields=["claude"]))])
    assert "fields" in fixed["ls"].model_fields_set


def test_the_documented_field_vocabularies_match_the_real_one() -> None:
    """Both places that spell out the `--fields` vocabulary must list every
    real column.

    These lists have drifted twice already — `group` was added to
    `docs/config.md` and not to the in-container skill reference, and `cpu` /
    `doing` reached neither. The skill reference is what the agent inside a
    container answers `jailbee ls --fields` questions from, so a stale list
    there is a wrong answer to a user, not just a docs nit.
    """
    import re
    from datetime import UTC, datetime
    from pathlib import Path

    from jailbee.lifecycle import ls_field_specs

    real = {f.name for f in ls_field_specs(now=datetime.now(UTC))}
    root = Path(__file__).resolve().parent.parent
    sources = {
        "docs/config.md": r"Allowed names \(also the `jailbee ls --fields` vocabulary\):(.+?)\n\n",
        "docs/skills/jailbee-usage/references/commands.md": r"Allowed: `([^`]+)`",
    }

    for rel, pattern in sources.items():
        text = (root / rel).read_text(encoding="utf-8")
        match = re.search(pattern, text, re.DOTALL)
        assert match is not None, f"{rel}: could not find the allowed-names list"
        documented = set(re.findall(r"[a-z_]+", match.group(1).replace("`", " ")))
        assert real - documented == set(), f"{rel} omits: {sorted(real - documented)}"


def test_legacy_diff_column_has_targeted_migration_diagnostics():
    from jailbee.config.models_columns import (
        ColumnConfig,
        sanitize_column_blocks,
        validate_column_blocks,
    )

    issues = validate_column_blocks([("ls", ColumnConfig(fields=["ahead_diff"]))])
    assert any(
        "ahead_diff" in issue and "target_diff" in issue and "--incoming" in issue
        for issue in issues
    )
    fixed, warnings = sanitize_column_blocks(
        [("dashboard", ColumnConfig(fields=["name", "ahead_diff"]))]
    )
    assert fixed["dashboard"].fields == ["name"]
    assert any("ahead_diff" in warning and "target_diff" in warning for warning in warnings)
