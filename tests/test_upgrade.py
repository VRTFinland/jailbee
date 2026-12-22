"""Upgrade-advice logic: version parsing, the manifest, and the comparison."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlmodel import Session


def test_parse_version_accepts_release_triples() -> None:
    from jailbee.upgrade import parse_version

    assert parse_version("1.2.3") == (1, 2, 3)
    assert parse_version("  10.0.11  ") == (10, 0, 11)


@pytest.mark.parametrize(
    "raw",
    [
        "0.0.0+unknown",  # the __init__.py fallback
        # A PEP 440 dev version. Nothing in this project produces one — the
        # static `pyproject.toml` version means even an editable install
        # reports a plain X.Y.Z — but rejecting it is still correct.
        "1.2.3.dev4+gdeadbee",
        "1.2",
        "1.2.3rc1",
        "v1.2.3",
        "",
    ],
)
def test_parse_version_rejects_non_releases(raw: str) -> None:
    """A version that is not release-shaped must not be compared against
    release-numbered notes: returning None is how the mechanism stays silent
    for it."""
    from jailbee.upgrade import parse_version

    assert parse_version(raw) is None


def _manifest_shape_errors(notes: tuple) -> list[str]:
    """Every way a manifest can be malformed, as messages. Returns [] when clean.

    A helper rather than inline assertions so the same predicates guard the
    real manifest and are themselves exercised by the synthetic cases below.

    Several entries may share a version, deliberately: one release can change
    `base build` and `apply` for unrelated reasons, and `reason` is shown to
    the user per action. Forcing one entry per version would make a
    multi-action release attribute every reason to every action.
    """
    from jailbee.upgrade import ACTIONS

    errors: list[str] = []
    versions = [n.version for n in notes]

    if versions != sorted(versions):
        errors.append("versions not in ascending order")

    for note in notes:
        if not note.actions:
            errors.append(f"{note.version}: an entry with no actions says nothing")
        if note.actions and not note.actions <= set(ACTIONS):
            errors.append(f"{note.version}: unknown action")
        if not note.reason.strip():
            errors.append(f"{note.version}: reason is what the user reads")

    return errors


def test_manifest_is_ascending_and_well_formed() -> None:
    """Guards the hand-maintained manifest's shape. Passes trivially while it
    is empty; the moment an entry is added it must be ordered and complete.

    The shape-checking predicates themselves are exercised by synthetic cases
    below, since the real manifest is empty."""
    from jailbee.upgrade import UPGRADE_NOTES

    assert _manifest_shape_errors(UPGRADE_NOTES) == []


def test_container_file_guidance_is_advised_on_upgrade() -> None:
    from jailbee.upgrade import Watermark, pending

    owed = pending("1.8.10", {"apply": Watermark((1, 8, 9), observed=True)})
    assert any("container file" in reason for item in owed.actions for reason in item.reasons)


def test_codex_route_upgrade_advice_is_scoped_to_litellm_users() -> None:
    from jailbee.upgrade import Watermark, pending

    owed = pending("1.8.10", {"apply": Watermark((1, 8, 9), observed=True)})
    reason = next(reason for item in owed.actions for reason in item.reasons if "GPT-6.2" in reason)
    assert "unless you use `jailbee litellm`" in reason


def test_remote_settings_upgrade_notes_separate_shell_and_skill_updates():
    from jailbee.upgrade import UPGRADE_NOTES

    notes = [
        note
        for note in UPGRADE_NOTES
        if note.version == (1, 8, 10) and "remote managed settings" in note.reason
    ]
    assert len(notes) == 2
    assert [note.actions for note in notes] == [
        frozenset({"base_build"}),
        frozenset({"apply"}),
    ]
    assert "skills" in notes[1].reason
    assert "--settings" in notes[1].reason


def test_unattended_upgrade_note_advises_apply():
    from jailbee.upgrade import UPGRADE_NOTES

    notes = [n for n in UPGRADE_NOTES if "unattended" in n.reason]
    assert len(notes) == 1
    assert notes[0].version == (1, 8, 10)
    assert notes[0].actions == frozenset({"apply"})
    assert "agents.claude.unattended: false" in notes[0].reason


def test_upcoming_network_generation_upgrade_note_advises_apply():
    from jailbee.upgrade import UPGRADE_NOTES

    notes = [
        note
        for note in UPGRADE_NOTES
        if note.version == (1, 6, 0) and "work-network" in note.reason
    ]
    assert len(notes) == 1
    assert notes[0].actions == frozenset({"apply"})
    assert "profiles" in notes[0].reason and "ACL" in notes[0].reason
    assert "remain on legacy networking" in notes[0].reason


def test_upcoming_services_acl_upgrade_note_advises_apply():
    from jailbee.upgrade import UPGRADE_NOTES

    notes = [note for note in UPGRADE_NOTES if "jailbee-services" in note.reason]
    assert len(notes) == 1
    assert notes[0].version == (1, 6, 0)
    assert notes[0].actions == frozenset({"apply"})
    assert "strict network profiles" in notes[0].reason


def test_claude_jb_upgrade_note_advises_base_build_only() -> None:
    from jailbee.upgrade import UPGRADE_NOTES, Watermark, pending

    owed = pending("1.6.0", {"base_build": Watermark((1, 5, 0), observed=True)})
    assert any("claude-jb" in reason for item in owed.actions for reason in item.reasons)
    notes = [n for n in UPGRADE_NOTES if n.version == (1, 6, 0) and "claude-jb" in n.reason]
    assert len(notes) == 1
    assert notes[0].actions == frozenset({"base_build"})


def test_in_container_jailbee_upgrade_notes_are_separate() -> None:
    from jailbee.upgrade import UPGRADE_NOTES

    notes = [n for n in UPGRADE_NOTES if n.version == (1, 8, 1)]
    matched = []
    for phrase, action in (
        ("dependency venv, launcher, context marker", "base_build"),
        ("mounts the host's jailbee code read-only", "apply"),
        ("syncs skills describing `jailbee config validate` inside containers", "apply"),
    ):
        found = [n for n in notes if phrase in n.reason]
        assert len(found) == 1
        assert found[0].actions == frozenset({action})
        matched.append(found[0])
    assert len({id(n) for n in matched}) == 3


def test_upcoming_context_flag_has_one_note_per_action() -> None:
    """The wrapper is in the image (`base build`); the ceiling is in `litellm.json` (`apply`)."""
    from jailbee.upgrade import UPGRADE_NOTES

    upcoming = [n for n in UPGRADE_NOTES if n.version == (1, 7, 0)]
    wrapper = [n for n in upcoming if "`-C`" in n.reason]
    ceiling = [n for n in upcoming if "max_context_window" in n.reason]
    assert [n.actions for n in wrapper] == [frozenset({"base_build"})]
    assert [n.actions for n in ceiling] == [frozenset({"apply"})]


def test_upcoming_claude_runtime_isolation_upgrade_note_advises_apply():
    from jailbee.upgrade import UPGRADE_NOTES

    notes = [
        note for note in UPGRADE_NOTES if note.version == (1, 6, 0) and "agent_view" in note.reason
    ]
    assert len(notes) == 1
    assert notes[0].actions == frozenset({"apply"})
    assert "per-container" in notes[0].reason
    assert "restart" in notes[0].reason


def test_manifest_shape_rejects_descending_versions() -> None:
    """Versions must be in ascending order."""
    notes = (
        _note(2, 0, 0, "base_build", reason="later"),
        _note(1, 0, 0, "base_build", reason="earlier"),
    )
    errors = _manifest_shape_errors(notes)
    assert errors, "should reject descending versions"


def test_manifest_shape_accepts_several_entries_per_version() -> None:
    """One release may carry several entries, so each action's reasons stay
    about that action. Ascending order still holds with equal versions."""
    notes = (
        _note(1, 0, 0, "base_build", reason="image changed"),
        _note(1, 0, 0, "base_build", "apply", reason="config location moved"),
    )
    errors = _manifest_shape_errors(notes)
    assert errors == [], f"several entries per version are allowed: {errors}"


def test_pending_splits_reasons_per_action_within_one_version() -> None:
    """The point of allowing several entries per version: an action must not
    be handed a reason that belongs to the other action."""
    from jailbee.upgrade import Watermark, pending

    notes = (
        _note(1, 2, 0, "base_build", reason="image changed"),
        _note(1, 2, 0, "base_build", "apply", reason="config location moved"),
    )
    got = pending(
        "1.2.0",
        {
            "base_build": Watermark((1, 1, 0), observed=True),
            "apply": Watermark((1, 1, 0), observed=True),
        },
        notes=notes,
    )
    by_action = {a.action: a.reasons for a in got.actions}
    assert by_action["base_build"] == ("image changed", "config location moved")
    assert by_action["apply"] == ("config location moved",)


def test_manifest_shape_rejects_empty_actions() -> None:
    """Every note must declare at least one action."""
    from jailbee.upgrade import UpgradeNote

    notes = (UpgradeNote((1, 0, 0), frozenset(), "no actions"),)
    errors = _manifest_shape_errors(notes)
    assert errors, "should reject empty actions"


def test_manifest_shape_rejects_unknown_action() -> None:
    """All declared actions must be in ACTIONS."""
    from jailbee.upgrade import UpgradeNote

    notes = (UpgradeNote((1, 0, 0), frozenset({"unknown"}), "bad"),)  # type: ignore[arg-type]
    errors = _manifest_shape_errors(notes)
    assert errors, "should reject unknown action"


def test_manifest_shape_rejects_blank_reason() -> None:
    """Reason must be non-empty when stripped."""
    from jailbee.upgrade import UpgradeNote

    notes = (UpgradeNote((1, 0, 0), frozenset({"base_build"}), "   "),)
    errors = _manifest_shape_errors(notes)
    assert errors, "should reject blank reason"


def test_manifest_shape_accepts_well_formed() -> None:
    """A multi-entry manifest with all predicates satisfied."""
    notes = (
        _note(1, 0, 0, "base_build", reason="first release"),
        _note(1, 1, 0, "apply", reason="second release"),
        _note(2, 0, 0, "base_build", "apply", reason="third release"),
    )
    errors = _manifest_shape_errors(notes)
    assert errors == [], f"well-formed manifest should be clean: {errors}"


def _note(major: int, minor: int, patch: int, *actions: str, reason: str = "r"):
    from jailbee.upgrade import UpgradeNote

    return UpgradeNote(version=(major, minor, patch), actions=frozenset(actions), reason=reason)


def test_pending_is_empty_when_current_version_is_unparseable() -> None:
    from jailbee.upgrade import Watermark, pending

    notes = (_note(1, 0, 0, "base_build"),)
    got = pending(
        "0.0.0+unknown",
        {"base_build": Watermark((0, 9, 0), observed=True)},
        notes=notes,
    )
    assert not got
    assert got.actions == ()


def test_observed_watermark_excludes_its_own_version() -> None:
    """A run observed at 1.0.0 satisfied 1.0.0's notes: exclusive lower bound."""
    from jailbee.upgrade import Watermark, pending

    notes = (_note(1, 0, 0, "base_build", reason="old"),)
    got = pending("1.0.0", {"base_build": Watermark((1, 0, 0), observed=True)}, notes=notes)
    assert got.actions == ()


def test_assumed_watermark_includes_its_own_version() -> None:
    """The backfill's assumption: at first sight the upgrade has just happened,
    so an image built by the current version cannot exist — the current
    version's own notes must still fire. This boundary is the whole design."""
    from jailbee.upgrade import Watermark, pending

    notes = (_note(1, 0, 0, "base_build", reason="install.sh installs fd"),)
    got = pending("1.0.0", {"base_build": Watermark((1, 0, 0), observed=False)}, notes=notes)
    assert [a.action for a in got.actions] == ["base_build"]
    assert got.actions[0].reasons == ("install.sh installs fd",)
    assert got.actions[0].watermark.observed is False


def test_pending_collects_every_note_in_the_interval_per_action() -> None:
    from jailbee.upgrade import Watermark, pending

    notes = (
        _note(1, 0, 0, "base_build", reason="too old"),
        _note(1, 1, 0, "base_build", reason="rg and fd"),
        _note(1, 2, 0, "apply", reason="new ACL rule"),
        _note(1, 3, 0, "base_build", "apply", reason="node 24"),
        _note(2, 0, 0, "base_build", reason="not released yet"),
    )
    got = pending(
        "1.3.0",
        {
            "base_build": Watermark((1, 0, 0), observed=True),
            "apply": Watermark((1, 2, 0), observed=True),
        },
        notes=notes,
    )
    by_action = {a.action: a.reasons for a in got.actions}
    assert by_action["base_build"] == ("rg and fd", "node 24")
    assert by_action["apply"] == ("node 24",)


def test_notes_above_the_current_version_are_invisible() -> None:
    """An entry added during development for an unreleased version must not
    fire until that version ships."""
    from jailbee.upgrade import Watermark, pending

    notes = (_note(9, 9, 9, "base_build"),)
    got = pending("1.0.0", {"base_build": Watermark((1, 0, 0), observed=True)}, notes=notes)
    assert got.actions == ()


def test_watermark_newer_than_current_yields_nothing() -> None:
    """A downgrade: the recorded run is from the future, nothing is owed."""
    from jailbee.upgrade import Watermark, pending

    notes = (_note(1, 0, 0, "base_build"),)
    got = pending("1.0.0", {"base_build": Watermark((2, 0, 0), observed=True)}, notes=notes)
    assert got.actions == ()


def test_pending_orders_actions_predictably() -> None:
    from jailbee.upgrade import ACTIONS, Watermark, pending

    notes = (_note(1, 0, 0, "base_build", "apply", reason="both"),)
    got = pending(
        "1.0.0",
        {
            "apply": Watermark((1, 0, 0), observed=False),
            "base_build": Watermark((1, 0, 0), observed=False),
        },
        notes=notes,
    )
    assert [a.action for a in got.actions] == list(ACTIONS)


def test_missing_watermark_for_an_action_is_skipped() -> None:
    from jailbee.upgrade import Watermark, pending

    notes = (_note(1, 0, 0, "base_build", "apply", reason="both"),)
    got = pending("1.0.0", {"apply": Watermark((1, 0, 0), observed=False)}, notes=notes)
    assert [a.action for a in got.actions] == ["apply"]


def test_format_advice_is_empty_for_nothing_owed() -> None:
    from jailbee.upgrade import Pending, format_advice

    assert format_advice(Pending()) == []


def test_format_advice_names_the_observed_watermark() -> None:
    """With a real run on record the message can say so honestly."""
    from jailbee.upgrade import Pending, PendingAction, Watermark, format_advice

    owed = Pending(
        (
            PendingAction(
                action="base_build",
                watermark=Watermark((1, 0, 3), observed=True),
                reasons=("install.sh installs fd",),
                releases=((1, 0, 4),),
            ),
        )
    )
    lines = format_advice(owed)
    assert lines[0] == "Since this repo last ran `jb base build` (jailbee 1.0.3):"
    assert lines[1] == "    - install.sh installs fd"
    assert (
        lines[2]
        == "    Run `jb base build` in this repo (or `jb upgrade` for every repo) to pick these up."
    )


def test_format_advice_does_not_claim_a_run_it_never_saw() -> None:
    """An assumed watermark means jailbee never observed a run — the message
    must not say "since this repo last ran"."""
    from jailbee.upgrade import Pending, PendingAction, Watermark, format_advice

    owed = Pending(
        (
            PendingAction(
                action="apply",
                watermark=Watermark((1, 1, 0), observed=False),
                reasons=("the ACL gained a rule",),
                releases=((1, 1, 0),),
            ),
        )
    )
    lines = format_advice(owed)
    assert lines[0] == "jailbee 1.1.0 changed what `jb apply` writes:"
    assert "last ran" not in lines[0]


def test_format_advice_truncates_a_long_reason_list() -> None:
    from jailbee.upgrade import Pending, PendingAction, Watermark, format_advice

    owed = Pending(
        (
            PendingAction(
                action="base_build",
                watermark=Watermark((1, 0, 0), observed=True),
                reasons=("a", "b", "c", "d", "e"),
                releases=((1, 1, 0),),
            ),
        )
    )
    lines = format_advice(owed, max_reasons=3)
    assert lines[1:5] == [
        "    - a",
        "    - b",
        "    - c",
        "    - ... and 2 more (see the CHANGELOG)",
    ]


def test_format_advice_renders_both_actions() -> None:
    from jailbee.upgrade import Pending, PendingAction, Watermark, format_advice

    owed = Pending(
        (
            PendingAction("base_build", Watermark((1, 0, 0), observed=True), ("x",), ((1, 1, 0),)),
            PendingAction("apply", Watermark((1, 0, 0), observed=True), ("y",), ((1, 1, 0),)),
        )
    )
    lines = format_advice(owed)
    assert sum(1 for line in lines if line.startswith("Since this repo")) == 2
    assert any("`jb base build`" in line for line in lines)
    assert any("`jb apply`" in line for line in lines)


def test_format_advice_without_footer_drops_run_and_dismiss_lines() -> None:
    from jailbee.upgrade import Pending, PendingAction, Watermark, format_advice

    owed = Pending(
        (
            PendingAction(
                "apply",
                Watermark((1, 0, 0), observed=True),
                ("first reason", "second reason"),
                ((1, 1, 0),),
            ),
        )
    )
    full = format_advice(owed)
    bare = format_advice(owed, footer=False)
    assert bare == full[:-2]
    assert not any("Run `" in line or "jb dismiss" in line for line in bare)


def test_fingerprint_is_highest_release_dotted() -> None:
    from jailbee.upgrade import PendingAction, Watermark, fingerprint

    item = PendingAction(
        "apply",
        Watermark((1, 0, 0), observed=True),
        ("a", "b"),
        ((1, 7, 3), (1, 7, 5)),
    )
    assert fingerprint(item) == "1.7.5"


_NOW = datetime(2026, 8, 25, 12, 0, tzinfo=UTC)


def test_load_or_backfill_creates_an_assumed_row_on_first_sight(db_engine) -> None:
    """The bootstrap: at first sight the upgrade has just happened, so the row
    records the current version as *assumed*, never observed."""
    from jailbee.db.models import RepoUpgradeState
    from jailbee.upgrade import load_or_backfill

    with Session(db_engine) as session:
        marks = load_or_backfill(session, "sampleapp", "1.4.0", now=_NOW)
        row = session.get(RepoUpgradeState, "sampleapp")

    assert row is not None
    assert row.base_build_version == "1.4.0"
    assert row.base_build_observed is False
    assert row.apply_version == "1.4.0"
    assert row.apply_observed is False
    assert marks["base_build"].version == (1, 4, 0)
    assert marks["base_build"].observed is False


def test_load_or_backfill_does_not_rewrite_an_existing_row(db_engine) -> None:
    """The stored watermark is the record of history: after the first insert
    every later call only reads it."""
    from jailbee.upgrade import load_or_backfill

    with Session(db_engine) as session:
        load_or_backfill(session, "sampleapp", "1.4.0", now=_NOW)
    with Session(db_engine) as session:
        marks = load_or_backfill(session, "sampleapp", "1.9.0", now=_NOW)

    assert marks["apply"].version == (1, 4, 0), "the stored watermark wins"


def _poisoned_row(session, **overrides) -> None:
    """Store a row whose `base_build` watermark no comparison can use.

    That is what a run under an install with no package metadata writes:
    `__version__` is `0.0.0+unknown` and nothing validates it on the way in.
    """
    from jailbee.db.models import RepoUpgradeState

    fields = {
        "container_prefix": "sampleapp",
        "base_build_version": "0.0.0+unknown",
        "base_build_observed": True,
        "apply_version": "1.4.0",
        "apply_observed": True,
        "updated_at": _NOW,
        **overrides,
    }
    session.add(RepoUpgradeState(**fields))
    session.commit()


def test_load_or_backfill_repairs_an_unparseable_stored_version(db_engine) -> None:
    """Dropping the action instead would silence it for the life of the repo:
    the row is never rewritten, so nothing would ever restore the watermark.
    It is repaired to the assumed state a first sight would have produced."""
    from jailbee.upgrade import load_or_backfill

    with Session(db_engine) as session:
        _poisoned_row(session)
        marks = load_or_backfill(session, "sampleapp", "1.9.0", now=_NOW)

    assert marks["base_build"].version == (1, 9, 0)
    assert marks["base_build"].observed is False, "a repair is an assumption, not an observation"
    assert marks["apply"].version == (1, 4, 0), "the parseable action is untouched"


def test_load_or_backfill_persists_the_repair(db_engine) -> None:
    """The repair is written back, so the poisoned value is gone for good
    rather than being papered over on every read."""
    from jailbee.db.models import RepoUpgradeState
    from jailbee.upgrade import load_or_backfill

    with Session(db_engine) as session:
        _poisoned_row(session)
        load_or_backfill(session, "sampleapp", "1.9.0", now=_NOW)
    with Session(db_engine) as session:
        row = session.get(RepoUpgradeState, "sampleapp")

    assert row is not None
    assert row.base_build_version == "1.9.0"
    assert row.base_build_observed is False
    assert row.apply_version == "1.4.0"
    assert row.apply_observed is True


def test_a_poisoned_row_does_not_silence_advice_forever(db_engine) -> None:
    """The whole point of the repair, end to end: the action's advice comes
    back the first time a real release runs against the poisoned row."""
    from jailbee.upgrade import advice_lines

    notes = (_note(1, 9, 0, "base_build", reason="install.sh installs fd"),)
    with Session(db_engine) as session:
        _poisoned_row(session)
        lines = advice_lines(session, "sampleapp", "1.9.0", now=_NOW, notes=notes)

    assert lines, "the unparseable watermark must not silence base_build"
    assert "install.sh installs fd" in "\n".join(lines)


def test_load_or_backfill_leaves_a_poisoned_row_alone_under_a_dev_version(db_engine) -> None:
    """`current` unparseable means there is nothing to repair *to*. The action
    is dropped, which costs nothing: `pending` is empty for such a version."""
    from jailbee.upgrade import load_or_backfill

    with Session(db_engine) as session:
        _poisoned_row(session)
        marks = load_or_backfill(session, "sampleapp", "0.0.0+unknown", now=_NOW)

    assert "base_build" not in marks
    assert marks["apply"].version == (1, 4, 0)


def test_record_marks_one_action_observed(db_engine) -> None:
    from jailbee.db.models import RepoUpgradeState
    from jailbee.upgrade import load_or_backfill, record

    with Session(db_engine) as session:
        load_or_backfill(session, "sampleapp", "1.4.0", now=_NOW)
        record(session, "sampleapp", "base_build", "1.9.0", now=_NOW)
        row = session.get(RepoUpgradeState, "sampleapp")

    assert row is not None
    assert row.base_build_version == "1.9.0"
    assert row.base_build_observed is True
    assert row.apply_version == "1.4.0", "the other action is untouched"
    assert row.apply_observed is False


def test_record_creates_the_row_when_there_is_none(db_engine) -> None:
    """A first-ever `jb base build` may run before anything backfilled. The
    action that ran is observed; the other one gets the same assumed
    semantics the backfill would have given it."""
    from jailbee.db.models import RepoUpgradeState
    from jailbee.upgrade import record

    with Session(db_engine) as session:
        record(session, "sampleapp", "base_build", "1.9.0", now=_NOW)
        row = session.get(RepoUpgradeState, "sampleapp")

    assert row is not None
    assert row.base_build_observed is True
    assert row.apply_version == "1.9.0"
    assert row.apply_observed is False


def test_advice_lines_is_silent_after_the_action_ran(db_engine) -> None:
    from jailbee.upgrade import advice_lines, record

    notes = (_note(1, 4, 0, "base_build", reason="install.sh installs fd"),)
    with Session(db_engine) as session:
        assert advice_lines(session, "sampleapp", "1.4.0", now=_NOW, notes=notes)
        record(session, "sampleapp", "base_build", "1.4.0", now=_NOW)
        assert advice_lines(session, "sampleapp", "1.4.0", now=_NOW, notes=notes) == []


def test_advice_lines_reports_the_current_release_on_a_fresh_repo(db_engine) -> None:
    """End to end over the boundary this design turns on."""
    from jailbee.upgrade import advice_lines

    notes = (_note(1, 4, 0, "base_build", reason="install.sh installs fd"),)
    with Session(db_engine) as session:
        lines = advice_lines(session, "sampleapp", "1.4.0", now=_NOW, notes=notes)

    assert lines[0] == "jailbee 1.4.0 changed what `jb base build` produces:"
    assert "install.sh installs fd" in lines[1]


def test_pool_note_advises_apply_only() -> None:
    """Pins the real manifest's cache-pool entry: version, and that it names
    only `apply` — a single entry declaring both actions would print the
    pool reason against `base_build` too, which nothing in the pooling
    change actually touches."""
    from jailbee.upgrade import UPGRADE_NOTES

    matches = [n for n in UPGRADE_NOTES if n.version == (1, 2, 0) and "pool" in n.reason]
    assert len(matches) == 1
    note = matches[0]
    assert note.version == (1, 2, 0)
    assert note.actions == frozenset({"apply"})


def test_format_advice_names_the_release_that_changed_things_not_the_watermark() -> None:
    """An assumed watermark survives upgrades: a repo first seen under 1.1.0
    still carries `Watermark((1, 1, 0), observed=False)` when 1.2.0 runs. The
    line must name the release whose notes are being shown, not that
    watermark — otherwise 1.2.0's changes are advertised as 1.1.0's."""
    from jailbee.upgrade import Pending, PendingAction, Watermark, format_advice

    owed = Pending(
        (
            PendingAction(
                action="base_build",
                watermark=Watermark((1, 1, 0), observed=False),
                reasons=("install.sh masks the apt-daily timers",),
                releases=((1, 2, 0),),
            ),
        )
    )
    lines = format_advice(owed)
    assert lines[0] == "jailbee 1.2.0 changed what `jb base build` produces:"


def test_format_advice_spans_several_releases_when_the_notes_do() -> None:
    from jailbee.upgrade import Pending, PendingAction, Watermark, format_advice

    owed = Pending(
        (
            PendingAction(
                action="apply",
                watermark=Watermark((1, 1, 0), observed=False),
                reasons=("the ACL gained a rule", "the profile grew a mount"),
                releases=((1, 1, 0), (1, 3, 0)),
            ),
        )
    )
    lines = format_advice(owed)
    assert lines[0] == "jailbee 1.1.0-1.3.0 changed what `jb apply` writes:"


def test_pending_reports_the_releases_behind_the_reasons() -> None:
    from jailbee.upgrade import Watermark, pending

    notes = (
        _note(1, 1, 0, "base_build", reason="a"),
        _note(1, 2, 0, "base_build", reason="b"),
        _note(1, 2, 0, "base_build", reason="c"),
    )
    got = pending("1.2.0", {"base_build": Watermark((1, 1, 0), observed=False)}, notes=notes)
    assert got.actions[0].releases == ((1, 1, 0), (1, 2, 0))


def test_the_130_notes_are_split_by_action() -> None:
    from jailbee.upgrade import UPGRADE_NOTES

    notes = [n for n in UPGRADE_NOTES if n.version == (1, 3, 0)]
    assert len(notes) == 2
    base_build_reasons = [n.reason for n in notes if n.actions == frozenset({"base_build"})]
    apply_reasons = [n.reason for n in notes if n.actions == frozenset({"apply"})]
    assert len(base_build_reasons) == 1
    assert len(apply_reasons) == 1
    # The base-build reason must not mention profile or mount work, and
    # neither apply reason mentions the image: a combined entry would print
    # each action the other's reasons.
    assert "image" in base_build_reasons[0]
    assert all("image" not in reason for reason in apply_reasons)


def test_upgrade_note_for_the_pr_review_skill_advises_apply() -> None:
    from jailbee.upgrade import UPGRADE_NOTES

    notes = [n for n in UPGRADE_NOTES if n.version == (1, 3, 2) and "pr-review" in n.reason]
    assert len(notes) == 1
    assert notes[0].actions == frozenset({"apply"})


def test_upgrade_note_for_multi_agent_skill_sync_advises_apply() -> None:
    """`jailbee apply`/`jailbee new` now sync the bundled skills into every
    enabled skill-capable agent's shared directory, not only claude's."""
    from jailbee.upgrade import UPGRADE_NOTES

    notes = [n for n in UPGRADE_NOTES if n.version == (1, 6, 0) and "skill-capable" in n.reason]
    assert len(notes) == 1
    note = notes[0]
    assert note.actions == frozenset({"apply"})
    assert "not just `claude`" in note.reason
    assert all(agent in note.reason for agent in ("codex", "gemini", "opencode"))


def test_the_skill_sync_note_survives_the_reason_cap() -> None:
    """Existence in the tuple is not a user surface. `format_advice` shows
    `MAX_REASONS` reasons per action and collapses the rest into "... and N
    more", so a note added behind four others at the same version would
    never be read. Render the real manifest for the upgrade this note is
    written for — 1.5.0 to 1.6.0 — and require the reason itself."""
    from jailbee.upgrade import Watermark, format_advice, pending

    owed = pending(
        "1.6.0",
        {
            "base_build": Watermark((1, 5, 0), observed=True),
            "apply": Watermark((1, 5, 0), observed=True),
        },
    )
    lines = format_advice(owed)

    assert any("skill-capable" in line for line in lines)
    assert not any("and 1 more" in line for line in lines)


def test_the_restart_advice_survives_the_reason_cap_from_a_150_upgrade() -> None:
    """From a 1.5.0 watermark the Claude runtime-isolation note is the only
    `apply` reason that needs a container restart, so it must render at the
    default cap rather than fall into "... and N more"."""
    from jailbee.upgrade import Watermark, format_advice, pending

    owed = pending(
        "1.6.0",
        {
            "base_build": Watermark((1, 5, 0), observed=True),
            "apply": Watermark((1, 5, 0), observed=True),
        },
    )
    lines = format_advice(owed)

    assert any("restart" in line for line in lines)


def test_the_rendered_hint_names_only_the_apply_action() -> None:
    """One entry, one reason: a note declaring two actions prints each
    action against the other's reasons. Render the real manifest through
    `pending`/`format_advice` (the pipeline `advice_lines` uses) and confirm
    the pr-review reason shows up only in the `jb apply` block, never in
    `jb base build`'s."""
    from jailbee.upgrade import Watermark, format_advice, pending

    owed = pending(
        "1.3.2",
        {
            "base_build": Watermark((1, 2, 0), observed=True),
            "apply": Watermark((1, 2, 0), observed=True),
        },
    )
    # max_reasons wide enough that the truncation feature (tested elsewhere)
    # cannot hide the one reason this test cares about.
    lines = format_advice(owed, max_reasons=10)
    apply_start = next(i for i, line in enumerate(lines) if "jb apply" in line)
    base_build_block = lines[:apply_start]
    apply_block = lines[apply_start:]

    reason = (
        "the `jailbee-pr-review` skill is new and `jailbee apply` syncs it "
        "into the shared skills mount"
    )
    assert any(reason in line for line in apply_block)
    assert not any(reason in line for line in base_build_block)


def test_upgrade_note_for_the_issue_management_skill_advises_apply() -> None:
    from jailbee.upgrade import UPGRADE_NOTES

    notes = [n for n in UPGRADE_NOTES if n.version == (1, 6, 0) and "issue-management" in n.reason]
    assert len(notes) == 1
    assert notes[0].actions == frozenset({"apply"})


def test_the_160_apply_notes_all_render_at_the_default_reason_cap() -> None:
    """1.6.0 carries four `apply` reasons against a `MAX_REASONS` of four.
    Render through `pending`/`format_advice` at the *default* cap (no
    `max_reasons` override) and require every reason: a note that exists but
    collapses into "... and N more" is invisible to users."""
    from jailbee.upgrade import MAX_REASONS, UPGRADE_NOTES, Watermark, format_advice, pending

    notes_160_apply = [
        n for n in UPGRADE_NOTES if n.version == (1, 6, 0) and n.actions == frozenset({"apply"})
    ]
    assert len(notes_160_apply) <= MAX_REASONS

    owed = pending(
        "1.6.0",
        {
            "base_build": Watermark((1, 5, 0), observed=True),
            "apply": Watermark((1, 5, 0), observed=True),
        },
    )
    lines = format_advice(owed)
    assert not any("more (see the CHANGELOG)" in line for line in lines)
    for note in notes_160_apply:
        assert any(note.reason in line for line in lines), note.reason


def test_the_apparmor_note_advises_base_build_only() -> None:
    """Chrome dies in every container built before the golden image gained
    the apparmor package, and only a rebuilt image fixes it — the profiles
    are untouched, so `apply` must not be advised for this reason."""
    from jailbee.upgrade import UPGRADE_NOTES

    matches = [n for n in UPGRADE_NOTES if "AppArmor" in n.reason]
    assert len(matches) == 1
    note = matches[0]
    assert note.version == (1, 3, 2)
    assert note.actions == frozenset({"base_build"})


def _dismiss_notes():
    """A two-release manifest for the dismissal tests: one reason the user can
    mark read, one that a later release adds above it."""
    from jailbee.upgrade import UpgradeNote

    return (
        UpgradeNote(version=(1, 2, 0), actions=frozenset({"apply"}), reason="older reason"),
        UpgradeNote(version=(1, 3, 2), actions=frozenset({"apply"}), reason="newer reason"),
    )


def test_pending_drops_reasons_at_or_below_the_dismissed_version() -> None:
    from jailbee.upgrade import Watermark, pending

    marks = {"apply": Watermark(version=(1, 1, 0), observed=True)}
    owed = pending("1.3.2", marks, notes=_dismiss_notes(), dismissals={"apply": (1, 3, 2)})
    assert not owed


def test_pending_re_arms_when_a_release_adds_a_reason_above_the_dismissal() -> None:
    """The whole re-arm rule: a dismissal acknowledges reasons up to a version,
    and a later release that adds one above it brings the advice back — with
    only the new reason, not the ones already read."""
    from jailbee.upgrade import Watermark, pending

    marks = {"apply": Watermark(version=(1, 1, 0), observed=True)}
    owed = pending("1.3.2", marks, notes=_dismiss_notes(), dismissals={"apply": (1, 2, 0)})
    assert [item.reasons for item in owed.actions] == [("newer reason",)]


def test_pending_without_dismissals_is_unchanged() -> None:
    from jailbee.upgrade import Watermark, pending

    marks = {"apply": Watermark(version=(1, 1, 0), observed=True)}
    owed = pending("1.3.2", marks, notes=_dismiss_notes())
    assert [item.reasons for item in owed.actions] == [("older reason", "newer reason")]


def test_format_advice_offers_the_dismiss_key() -> None:
    """Without this line the feature is undiscoverable. The key is the CLI
    spelling (`base-build`), not the `Action` (`base_build`)."""
    from jailbee.upgrade import UpgradeNote, Watermark, format_advice, pending

    marks = {"base_build": Watermark(version=(1, 1, 0), observed=True)}
    notes = (UpgradeNote(version=(1, 2, 0), actions=frozenset({"base_build"}), reason="a reason"),)
    lines = format_advice(pending("1.2.0", marks, notes=notes))
    assert any("jb dismiss base-build" in line for line in lines)


def test_format_advice_names_a_dismissal_instead_of_offering_one() -> None:
    from jailbee.upgrade import Watermark, format_advice, pending

    marks = {"apply": Watermark(version=(1, 1, 0), observed=True)}
    lines = format_advice(
        pending("1.3.2", marks, notes=_dismiss_notes()), dismissed={"apply": "1.3.2"}
    )
    assert any("Dismissed at 1.3.2 — still owed." in line for line in lines)
    assert not any("jb dismiss" in line for line in lines)


def test_advice_lines_is_silent_for_a_dismissed_action(db_engine) -> None:
    from jailbee import notices
    from jailbee.upgrade import advice_lines

    now = datetime(2026, 9, 17, tzinfo=UTC)
    with Session(db_engine) as session:
        advice_lines(session, "myrepo", "1.1.0", now=now)
        notices.save(session, "apply", "myrepo", fingerprint="1.3.2", version="1.3.2", now=now)
    with Session(db_engine) as session:
        lines = advice_lines(session, "myrepo", "1.3.2", now=now, notes=_dismiss_notes())
    assert lines == []


def test_doctor_lines_reports_a_dismissed_action_anyway(db_engine) -> None:
    """`jailbee doctor` is what makes a dismissal that never expires safe: it is
    the place a user can always come back to."""
    from jailbee import notices
    from jailbee.upgrade import doctor_lines

    now = datetime(2026, 9, 17, tzinfo=UTC)
    with Session(db_engine) as session:
        doctor_lines(session, "myrepo", "1.1.0", now=now)
        notices.save(session, "apply", "myrepo", fingerprint="1.3.2", version="1.3.2", now=now)
    with Session(db_engine) as session:
        lines = doctor_lines(session, "myrepo", "1.3.2", now=now, notes=_dismiss_notes())
    assert any("newer reason" in line for line in lines)
    assert any("Dismissed at 1.3.2 — still owed." in line for line in lines)


def test_load_dismissals_ignores_other_repos_and_other_keys(db_engine) -> None:
    """The table is shared with the deprecation family and with every other repo
    on the host; `apply` in another repo must not silence this one."""
    from jailbee import notices
    from jailbee.upgrade import load_dismissals

    now = datetime(2026, 9, 17, tzinfo=UTC)
    with Session(db_engine) as session:
        notices.save(session, "apply", "otherrepo", fingerprint="1.3.2", version="1.3.2", now=now)
        notices.save(
            session, "legacy-chrome-block", "myrepo", fingerprint="", version="1.3.2", now=now
        )
        notices.save(session, "apply", "myrepo", fingerprint="1.2.0", version="1.3.2", now=now)
    with Session(db_engine) as session:
        rows = load_dismissals(session, "myrepo")
    assert set(rows) == {"apply"}
    assert rows["apply"].fingerprint == "1.2.0"


def test_dismissal_bounds_skips_an_unparseable_fingerprint() -> None:
    """A deprecation fingerprint is `""`, and a hand-edited row could hold
    anything. An unparseable bound is dropped rather than treated as "dismiss
    everything": the failure mode of a bad row must be one advisory too many,
    never an action silenced for the life of the repo."""
    from jailbee.notices import Dismissal
    from jailbee.upgrade import Watermark, dismissal_bounds, pending

    rows = {
        "apply": Dismissal(
            key="apply",
            scope="myrepo",
            fingerprint="",
            version="1.3.2",
            dismissed_at=datetime(2026, 9, 17, tzinfo=UTC),
        )
    }
    assert dismissal_bounds(rows) == {}
    marks = {"apply": Watermark(version=(1, 1, 0), observed=True)}
    assert pending("1.3.2", marks, notes=_dismiss_notes(), dismissals=dismissal_bounds(rows))


def test_host_wide_instructions_render_in_the_existing_claude_apply_reason() -> None:
    from jailbee.upgrade import Watermark, format_advice, pending

    lines = format_advice(pending("1.6.0", {"apply": Watermark((1, 5, 0), observed=True)}))
    reason = next(line for line in lines if "agent view" in line)
    assert "~/.config/jailbee/AGENTS.md" in reason
    assert "/etc/claude-code" in reason
    assert "restart each running container" in reason
    assert not any("more (see the CHANGELOG)" in line for line in lines)


def test_memory_profile_upgrade_note() -> None:
    from jailbee.upgrade import Watermark, pending

    owed = pending("1.8.0", {"apply": Watermark((1, 7, 8), observed=True)})

    assert any(
        "defaults.memory" in reason
        for item in owed.actions
        if item.action == "apply"
        for reason in item.reasons
    )


def test_jailbee_inbox_upgrade_note_advises_base_build_only() -> None:
    from jailbee.upgrade import UPGRADE_NOTES, Watermark, pending

    owed = pending("1.8.0", {"base_build": Watermark((1, 7, 8), observed=True)})
    notes = [n for n in UPGRADE_NOTES if n.version == (1, 8, 0) and "jailbee-inbox" in n.reason]
    assert notes and all(n.actions == frozenset({"base_build"}) for n in notes)
    assert any(
        n.version == (1, 8, 1)
        and n.actions == frozenset({"base_build"})
        and "jailbee-inbox" in n.reason
        and "no longer ships" in n.reason
        for n in UPGRADE_NOTES
    )
    assert any("jailbee-inbox" in reason for item in owed.actions for reason in item.reasons)
    apply_owed = pending("1.8.0", {"apply": Watermark((1, 7, 8), observed=True)})
    assert not any(
        "jailbee-inbox" in reason for item in apply_owed.actions for reason in item.reasons
    )


def test_record_action_writes_the_watermark_through_the_state_db(mocker, tmp_path) -> None:
    from jailbee.db.models import RepoUpgradeState
    from jailbee.upgrade import record_action
    from tests.conftest import make_cfg, memory_engine

    cfg = make_cfg(tmp_path)
    engine = memory_engine()
    mocker.patch("jailbee.db.get_engine", return_value=engine)

    record_action(cfg, "base_build", "1.7.3", now=datetime(2026, 1, 1, tzinfo=UTC))

    with Session(engine) as session:
        row = session.get(RepoUpgradeState, cfg.container_prefix)
    assert row is not None
    assert (row.base_build_version, row.base_build_observed) == ("1.7.3", True)


def test_record_action_swallows_a_state_db_failure(mocker, tmp_path) -> None:
    from jailbee.upgrade import record_action
    from tests.conftest import make_cfg

    mocker.patch("jailbee.db.get_engine", side_effect=RuntimeError("db locked"))

    record_action(make_cfg(tmp_path), "apply", "1.7.3", now=datetime(2026, 1, 1, tzinfo=UTC))


def test_upgrade_note_announces_orchestration_skills() -> None:
    from jailbee.upgrade import UPGRADE_NOTES

    notes = [n for n in UPGRADE_NOTES if "jailbee-orchestration" in n.reason]
    assert len(notes) == 1
    assert notes[0].actions == frozenset({"apply"})


def test_orchestrator_role_upgrade_note_is_apply_only() -> None:
    from jailbee.upgrade import UPGRADE_NOTES

    notes = [n for n in UPGRADE_NOTES if "orchestrator role" in n.reason]
    assert len(notes) == 1
    assert notes[0].version == (1, 8, 4)
    assert notes[0].actions == frozenset({"apply"})


def test_inbox_wait_none_has_build_and_apply_notes() -> None:
    from jailbee.upgrade import UPGRADE_NOTES

    notes = [n for n in UPGRADE_NOTES if n.version == (1, 8, 1)]
    assert any(
        n.actions == frozenset({"base_build"}) and "no longer ships" in n.reason for n in notes
    )
    assert any(
        n.actions == frozenset({"apply"}) and "background" in n.reason and "wait" in n.reason
        for n in notes
    )


def test_runtime_rights_upgrade_notes_one_per_reason():
    from jailbee.upgrade import UPGRADE_NOTES

    rights = [
        n
        for n in UPGRADE_NOTES
        if n.version == (1, 8, 1)
        and n.actions == frozenset({"base_build"})
        and "jailbee-inbox" in n.reason
    ]
    assert len(rights) == 1
    assert "no longer ships" in rights[0].reason
    skills = [n for n in UPGRADE_NOTES if n.version == (1, 8, 1) and "runtime rights" in n.reason]
    assert len(skills) == 1
    assert skills[0].actions == frozenset({"apply"})
    supervision = [
        n for n in UPGRADE_NOTES if n.version == (1, 8, 1) and "prompted-agent exit" in n.reason
    ]
    assert len(supervision) == 1
    assert supervision[0].actions == frozenset({"apply"})


@pytest.mark.parametrize(
    ("reason", "action"),
    [
        pytest.param(
            "the in-container jailbee venv adds questionary and prompt-toolkit "
            "for `jailbee service` pickers",
            "base_build",
            id="service-picker",
        ),
        pytest.param(
            "`jailbee apply` syncs skills describing `services:` and `jailbee service`",
            "apply",
            id="service-skills",
        ),
        pytest.param(
            "the golden image no longer ships the `jailbee-inbox` helper; agents use "
            "`jailbee inbox` from the in-container jailbee",
            "base_build",
            id="inbox-helper",
        ),
        pytest.param(
            "`jailbee apply` syncs skills describing autostart services and light spawn "
            "(`--services`)",
            "apply",
            id="autostart-skills",
        ),
    ],
)
def test_service_upgrade_notes_have_separate_reasons(reason, action) -> None:
    from jailbee.upgrade import UPGRADE_NOTES

    notes = [n for n in UPGRADE_NOTES if n.reason == reason]
    assert len(notes) == 1
    assert notes[0].version == (1, 8, 1)
    assert notes[0].actions == frozenset({action})


def test_artifact_skill_upgrade_note_is_apply_only():
    from jailbee.upgrade import UPGRADE_NOTES

    notes = [note for note in UPGRADE_NOTES if "jailbee-artifact" in note.reason]
    assert len(notes) == 1
    assert notes[0].version == (1, 8, 10)
    assert notes[0].actions == frozenset({"apply"})


def test_adoption_upgrade_note_is_apply_only():
    from jailbee.upgrade import UPGRADE_NOTES

    notes = [n for n in UPGRADE_NOTES if "adopted with `jb orchestrate adopt`" in n.reason]
    assert len(notes) == 1
    assert notes[0].version == (1, 8, 1)
    assert notes[0].actions == frozenset({"apply"})
    assert notes[0].reason == (
        "`jailbee apply` syncs orchestration skills describing children "
        "adopted with `jb orchestrate adopt`"
    )
