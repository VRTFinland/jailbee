"""Tests for jailbee.egress_scope."""

from __future__ import annotations

import json

import pytest

from jailbee import egress_scope
from jailbee.egress import EgressEntry


def _add_legacy_extra(session, prefix, entry, *, now):
    from jailbee.db.models import EgressOverride

    if session.get(EgressOverride, (prefix, entry)) is not None:
        return
    session.add(EgressOverride(container_prefix=prefix, entry=entry, added_at=now))
    session.commit()


def test_legacy_repo_extras_starts_empty(db_session):
    assert egress_scope.legacy_repo_extras(db_session, "myrepo") == []


def test_local_entries_round_trip(monkeypatch):
    from jailbee.egress_scope import add_local_entry, local_entries, remove_local_entry

    data = {}
    monkeypatch.setattr("jailbee.config.local_layer.read_local_raw", lambda prefix: data)

    def patch(prefix, changes):
        from jailbee.config_writer import DELETE

        if changes[0].value is DELETE:
            data.pop("egress_allow", None)
        else:
            data["egress_allow"] = changes[0].value
        return True

    monkeypatch.setattr("jailbee.config_writer.patch_local_file", patch)
    assert add_local_entry("myrepo", "a.org")
    assert not add_local_entry("myrepo", "a.org")
    assert add_local_entry("myrepo", "b.org")
    assert local_entries("myrepo") == ["a.org", "b.org"]
    assert remove_local_entry("myrepo", "a.org")
    assert not remove_local_entry("myrepo", "a.org")
    assert local_entries("myrepo") == ["b.org"]


def test_removing_last_local_entry_deletes_key_and_preserves_inherited_egress(
    tmp_path, monkeypatch, mocker
):
    import yaml

    from jailbee.config.loader import load_config
    from jailbee.config.local_layer import local_config_path
    from jailbee.egress_scope import remove_local_entry

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    repo = tmp_path / "repo" / ".jailbee" / "config.yaml"
    repo.parent.mkdir(parents=True)
    repo.write_text("container_prefix: myrepo\negress_allow: [repo.org]\n")
    global_path = tmp_path / "config" / "jailbee" / "global.yaml"
    global_path.parent.mkdir(parents=True)
    global_path.write_text("egress_allow: [global.org]\n")
    local_path = local_config_path("myrepo")
    local_path.parent.mkdir(parents=True)
    local_path.write_text("egress_allow: [local.org]\n")
    mocker.patch("jailbee.config.loader.detect_default_branch", return_value="main")

    cfg = load_config(repo)
    assert cfg.egress_allow == ["global.org", "repo.org", "local.org"]
    assert remove_local_entry("myrepo", "local.org")
    assert yaml.safe_load(local_path.read_text()) == {}
    assert load_config(repo).egress_allow == ["global.org", "repo.org"]


def test_adding_entry_rejects_explicit_local_empty_reset(tmp_path, monkeypatch):
    from jailbee.config.local_layer import local_config_path

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    path = local_config_path("myrepo")
    path.parent.mkdir(parents=True)
    path.write_text("egress_allow: []\n")

    with pytest.raises(ValueError, match=r"remove `egress_allow: \[\]` explicitly"):
        egress_scope.add_local_entry("myrepo", "extra.org")
    assert path.read_text() == "egress_allow: []\n"
    assert not egress_scope.remove_local_entry("myrepo", "not-present.org")
    assert path.read_text() == "egress_allow: []\n"


def test_effective_entries_apply_legacy_rows_until_migrated(
    make_cfg, db_session, frozen_now, tmp_path
):
    from jailbee.db.models import EgressOverride

    cfg = make_cfg(tmp_path / "myrepo").model_copy(update={"egress_allow": ["c.org"]})
    db_session.add(
        EgressOverride(container_prefix=cfg.container_prefix, entry="old.org", added_at=frozen_now)
    )
    db_session.commit()
    entries = egress_scope.effective_repo_entries(cfg, db_session)
    assert entries == ["c.org", "old.org"]


def test_classify_labels_config_local_and_legacy(
    make_cfg, db_session, frozen_now, tmp_path, mocker
):
    from jailbee.db.models import EgressOverride

    local = ["l.org", "both.org"]
    mocker.patch("jailbee.egress_scope.local_entries", return_value=local)
    cfg = make_cfg(tmp_path / "myrepo").model_copy(
        update={"container_prefix": "myrepo", "egress_allow": ["both.org", "c.org", *local]}
    )
    db_session.add(EgressOverride(container_prefix="myrepo", entry="old.org", added_at=frozen_now))
    db_session.commit()

    rows = {
        (r.entry, r.source): r
        for r in egress_scope.classify_sources(cfg, db_session, mocker.Mock())
    }

    assert ("c.org", egress_scope.CONFIG_SOURCE) in rows
    assert ("both.org", egress_scope.CONFIG_SOURCE) in rows
    assert not rows[("l.org", egress_scope.LOCAL_SOURCE)].redundant
    assert rows[("both.org", egress_scope.LOCAL_SOURCE)].redundant
    assert ("old.org", egress_scope.LEGACY_SOURCE) in rows
    assert ("l.org", egress_scope.CONFIG_SOURCE) not in rows


def test_legacy_rows_are_unique(db_session, frozen_now):
    _add_legacy_extra(db_session, "myrepo", "nexus.corp:443", now=frozen_now)
    _add_legacy_extra(db_session, "myrepo", "nexus.corp:443", now=frozen_now)
    assert egress_scope.legacy_repo_extras(db_session, "myrepo") == ["nexus.corp:443"]


def test_legacy_rows_are_scoped_by_prefix(db_session, frozen_now):
    _add_legacy_extra(db_session, "myrepo", "nexus.corp:443", now=frozen_now)
    _add_legacy_extra(db_session, "other", "elsewhere.corp:443", now=frozen_now)
    assert egress_scope.legacy_repo_extras(db_session, "myrepo") == ["nexus.corp:443"]


def test_legacy_rows_are_sorted(db_session, frozen_now):
    for entry in ("zulu.corp:443", "alpha.corp:443"):
        _add_legacy_extra(db_session, "myrepo", entry, now=frozen_now)
    assert egress_scope.legacy_repo_extras(db_session, "myrepo") == [
        "alpha.corp:443",
        "zulu.corp:443",
    ]


def test_remove_legacy_row_reports_whether_it_removed(db_session, frozen_now):
    _add_legacy_extra(db_session, "myrepo", "nexus.corp:443", now=frozen_now)
    assert egress_scope.remove_legacy_repo_extra(db_session, "myrepo", "nexus.corp:443")
    assert not egress_scope.remove_legacy_repo_extra(db_session, "myrepo", "nexus.corp:443")
    assert egress_scope.legacy_repo_extras(db_session, "myrepo") == []


def test_container_extras_reads_the_label(mocker):
    incus = mocker.MagicMock()
    incus.config_get.return_value = json.dumps(["nexus.corp:443", "10.0.5.7"])
    assert egress_scope.container_extras(incus, "myrepo-feat") == [
        "10.0.5.7",
        "nexus.corp:443",
    ]
    incus.config_get.assert_called_once_with("myrepo-feat", egress_scope.EGRESS_EXTRA_KEY)


def test_container_extras_is_empty_when_unset(mocker):
    incus = mocker.MagicMock()
    incus.config_get.return_value = None
    assert egress_scope.container_extras(incus, "myrepo-feat") == []


@pytest.mark.parametrize("payload", ["not json", '{"a": 1}', '["ok", 7]'])
def test_container_extras_warns_and_yields_empty_on_garbage(mocker, payload):
    incus = mocker.MagicMock()
    incus.config_get.return_value = payload
    warn = mocker.patch("jailbee.tui.warn")

    assert egress_scope.container_extras(incus, "myrepo-feat") == []
    assert warn.called


def test_set_container_extras_sorts_dedupes_and_json_encodes(mocker):
    incus = mocker.MagicMock()
    egress_scope.set_container_extras(
        incus, "myrepo-feat", ["zulu.corp:443", "alpha.corp:443", "zulu.corp:443"]
    )
    incus.config_set.assert_called_once_with(
        "myrepo-feat",
        egress_scope.EGRESS_EXTRA_KEY,
        json.dumps(["alpha.corp:443", "zulu.corp:443"]),
    )


def test_set_container_extras_unsets_the_label_when_empty(mocker):
    incus = mocker.MagicMock()
    egress_scope.set_container_extras(incus, "myrepo-feat", [])
    incus.config_unset.assert_called_once_with("myrepo-feat", egress_scope.EGRESS_EXTRA_KEY)
    incus.config_set.assert_not_called()


def test_extra_acl_name_is_the_plain_suffix_when_short():
    assert egress_scope.extra_acl_name("myrepo-feat") == "myrepo-feat-extra"


def test_extra_acl_name_stays_within_the_limit_and_stays_unique():
    long_a = "r" + "a" * 61
    long_b = "r" + "a" * 60 + "b"
    name_a = egress_scope.extra_acl_name(long_a)
    name_b = egress_scope.extra_acl_name(long_b)

    assert len(name_a) <= egress_scope.ACL_NAME_MAX
    assert name_a.endswith("-extra")
    # Two long names sharing a 48-char head must not collide.
    assert name_a != name_b


def test_extra_acl_name_is_deterministic():
    long = "r" + "a" * 61
    assert egress_scope.extra_acl_name(long) == egress_scope.extra_acl_name(long)


def test_effective_repo_entries_append_unmigrated_rows_after_config(
    db_session, make_cfg, tmp_path, frozen_now
):
    cfg = make_cfg(tmp_path / "myrepo", egress_allow=["github.com"])
    _add_legacy_extra(db_session, cfg.container_prefix, "nexus.corp:443", now=frozen_now)

    entries = egress_scope.effective_repo_entries(cfg, db_session)

    assert entries == ["github.com", "nexus.corp:443"]


def test_effective_repo_entries_dedupe_a_row_already_in_config(
    db_session, make_cfg, tmp_path, frozen_now
):
    cfg = make_cfg(tmp_path / "myrepo", egress_allow=["github.com"])
    _add_legacy_extra(db_session, cfg.container_prefix, "github.com", now=frozen_now)

    assert egress_scope.effective_repo_entries(cfg, db_session) == ["github.com"]


def test_effective_repo_entries_drop_duplicate_config_entries(db_session, make_cfg, tmp_path):
    cfg = make_cfg(tmp_path / "myrepo", egress_allow=["github.com", "github.com"])

    assert egress_scope.effective_repo_entries(cfg, db_session).count("github.com") == 1


def test_repo_file_egress_allow_reads_only_that_file(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text("egress_allow:\n  - github.com\n  - 10.0.0.0/8\n")
    assert egress_scope.repo_file_egress_allow(path) == ["github.com", "10.0.0.0/8"]


def test_repo_file_egress_allow_handles_an_absent_key(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text("container_prefix: myrepo\n")
    assert egress_scope.repo_file_egress_allow(path) == []


def test_classify_sources_marks_a_config_duplicate_redundant(
    db_session, make_cfg, tmp_path, frozen_now, mocker
):
    cfg = make_cfg(tmp_path / "myrepo", egress_allow=["github.com"])
    _add_legacy_extra(db_session, cfg.container_prefix, "github.com", now=frozen_now)
    incus = mocker.MagicMock()

    rows = egress_scope.classify_sources(cfg, db_session, incus)

    override = next(r for r in rows if r.source == egress_scope.LEGACY_SOURCE)
    assert override.entry == "github.com"
    assert override.redundant


def test_classify_sources_includes_container_rows_only_when_asked(
    db_session, make_cfg, tmp_path, mocker
):
    cfg = make_cfg(tmp_path / "myrepo", egress_allow=["github.com"])
    incus = mocker.MagicMock()
    incus.config_get.return_value = '["nexus.corp:443"]'

    without = egress_scope.classify_sources(cfg, db_session, incus)
    assert all(r.source != "container" for r in without)

    with_ct = egress_scope.classify_sources(cfg, db_session, incus, container="myrepo-feat")
    assert [r.entry for r in with_ct if r.source == "container"] == ["nexus.corp:443"]


def test_render_config_block_emits_file_entries_then_overrides():
    block = egress_scope.render_config_block(
        ["github.com", "archive.ubuntu.com:443"],
        ["nexus.corp:443", "10.0.5.0/24"],
        prefix="myrepo",
    )
    assert (
        block.index("github.com")
        < block.index("archive.ubuntu.com:443")
        < block.index("nexus.corp:443")
        < block.index("10.0.5.0/24")
    )


def test_render_config_block_output_is_a_single_valid_egress_allow_key():
    import yaml

    block = egress_scope.render_config_block(["github.com"], ["nexus.corp:443"], prefix="myrepo")
    parsed = yaml.safe_load(block)
    assert parsed == {"egress_allow": ["github.com", "nexus.corp:443"]}


def test_render_config_block_dedupes_an_override_already_in_the_file():
    import yaml

    block = egress_scope.render_config_block(["github.com"], ["github.com"], prefix="myrepo")
    assert yaml.safe_load(block) == {"egress_allow": ["github.com"]}


def test_render_config_block_emits_no_key_when_there_is_nothing_to_promote():
    import yaml

    block = egress_scope.render_config_block(["github.com"], [], prefix="myrepo")
    assert yaml.safe_load(block) is None
    assert block.lstrip().startswith("#")


def _incus_with(mocker, *, extras, local_eth0=None):
    """A double whose ``eth0`` device actually disappears on `config_device_remove`.

    Needed since `apply_container_acl`'s teardown branch now re-reads the
    device afterwards (`_warn_if_local_eth0_survived`) — a double that kept
    reporting the old device forever would make every teardown test print a
    spurious "still has a local eth0" warning regardless of what actually
    happened.
    """
    incus = mocker.MagicMock()
    incus.config_get.return_value = json.dumps(extras) if extras else None
    devices: dict[str, dict[str, str]] = {"eth0": local_eth0} if local_eth0 else {}
    incus.list_containers.return_value = [
        {
            "name": "myrepo-feat",
            "status": "Running",
            "profiles": ["myrepo-base", "myrepo-net-strict"],
            "config": {},
            "devices": devices,
        }
    ]

    def _remove_eth0(name: str, device: str, **kwargs: object) -> None:
        del name, kwargs
        if device == "eth0":
            devices.pop("eth0", None)

    incus.config_device_remove.side_effect = _remove_eth0
    return incus


def test_apply_container_acl_writes_acl_and_overrides_the_nic(make_cfg, tmp_path, mocker):
    import yaml

    from jailbee.network import ALLOWLIST_DESC_PREFIX

    mocker.patch(
        "jailbee.egress_scope._resolve_entries_tolerant",
        return_value=[
            EgressEntry(destinations=["10.0.5.7"], port=443, description="nexus.corp:443")
        ],
    )
    cfg = make_cfg(tmp_path / "myrepo")
    incus = _incus_with(mocker, extras=["nexus.corp:443"])
    incus.network_acl_exists.return_value = True

    egress_scope.apply_container_acl(cfg, incus, "myrepo-feat", mode="strict")

    incus.network_acl_set_yaml.assert_called_once()
    acl_written, body_written = incus.network_acl_set_yaml.call_args[0]
    assert acl_written == "myrepo-feat-extra"
    # The YAML body is the enforcement payload: a wrong body silently allows
    # or blocks the wrong destinations, so parse it back and check the rule.
    parsed_body = yaml.safe_load(body_written)
    assert {
        "action": "allow",
        "destination": "10.0.5.7",
        "description": f"{ALLOWLIST_DESC_PREFIX}nexus.corp:443",
        "state": "enabled",
        "protocol": "tcp",
        "destination_port": "443",
    } in parsed_body["egress"]
    incus.config_device_override.assert_called_once_with(
        "myrepo-feat",
        "eth0",
        {
            "type": "nic",
            "network": "incusbr0",
            "security.acls": "myrepo-allowlist,myrepo-feat-extra,jailbee-services",
        },
    )


def test_apply_container_acl_creates_the_acl_when_it_does_not_exist(make_cfg, tmp_path, mocker):
    """`network_acl_set_yaml` is `incus network acl edit`, which requires the
    ACL to already exist — the first materialisation on a real host must
    create it first."""
    mocker.patch(
        "jailbee.egress_scope._resolve_entries_tolerant",
        return_value=[
            EgressEntry(destinations=["10.0.5.7"], port=443, description="nexus.corp:443")
        ],
    )
    cfg = make_cfg(tmp_path / "myrepo")
    incus = _incus_with(mocker, extras=["nexus.corp:443"])
    incus.network_acl_exists.return_value = False

    egress_scope.apply_container_acl(cfg, incus, "myrepo-feat", mode="strict")

    incus.network_acl_create.assert_any_call("myrepo-feat-extra")
    incus.network_acl_create.assert_any_call("jailbee-services")
    create_idx = next(
        i
        for i, call in enumerate(incus.mock_calls)
        if call[0] == "network_acl_create" and call.args == ("jailbee-services",)
    )
    device_idx = next(
        i for i, call in enumerate(incus.mock_calls) if call[0] == "config_device_override"
    )
    assert create_idx < device_idx


def test_apply_container_acl_does_not_recreate_an_existing_acl(make_cfg, tmp_path, mocker):
    mocker.patch(
        "jailbee.egress_scope._resolve_entries_tolerant",
        return_value=[
            EgressEntry(destinations=["10.0.5.7"], port=443, description="nexus.corp:443")
        ],
    )
    cfg = make_cfg(tmp_path / "myrepo")
    incus = _incus_with(mocker, extras=["nexus.corp:443"])
    incus.network_acl_exists.return_value = True

    egress_scope.apply_container_acl(cfg, incus, "myrepo-feat", mode="strict")

    incus.network_acl_create.assert_not_called()


def test_apply_container_acl_in_loose_mode_tears_the_override_down(make_cfg, tmp_path, mocker):
    cfg = make_cfg(tmp_path / "myrepo")
    incus = _incus_with(mocker, extras=["nexus.corp:443"], local_eth0={"type": "nic"})
    incus.network_acl_exists.return_value = True
    warn = mocker.patch("jailbee.tui.warn")

    egress_scope.apply_container_acl(cfg, incus, "myrepo-feat", mode="loose")

    incus.config_device_remove.assert_called_once_with("myrepo-feat", "eth0", missing_ok=True)
    incus.config_device_override.assert_not_called()
    # An orphan ACL left behind on every `jailbee net loose` is a real leak,
    # not just tidiness — assert the delete actually happens. The repo's
    # bridge-level union goes too: this was its only container.
    deleted = [call.args[0] for call in incus.network_acl_delete.call_args_list]
    assert deleted == ["myrepo-feat-extra", "myrepo-container-extras"]
    # And the ORDER matters: Incus refuses to delete an ACL still referenced
    # by an instance NIC, so the NIC device must come off first.
    methods = [call[0] for call in incus.mock_calls]
    assert methods.index("config_device_remove") < methods.index("network_acl_delete")
    # The double actually removes the device on `config_device_remove`, so
    # the post-teardown re-check must find it gone and stay quiet.
    assert not warn.called


def test_apply_container_acl_with_no_extras_removes_acl_and_override(make_cfg, tmp_path, mocker):
    cfg = make_cfg(tmp_path / "myrepo")
    incus = _incus_with(mocker, extras=[], local_eth0={"type": "nic"})
    incus.network_acl_exists.return_value = True
    warn = mocker.patch("jailbee.tui.warn")

    egress_scope.apply_container_acl(cfg, incus, "myrepo-feat", mode="strict")

    incus.config_device_remove.assert_called_once_with("myrepo-feat", "eth0", missing_ok=True)
    deleted = [call.args[0] for call in incus.network_acl_delete.call_args_list]
    assert deleted == ["myrepo-feat-extra", "myrepo-container-extras"]
    methods = [call[0] for call in incus.mock_calls]
    assert methods.index("config_device_remove") < methods.index("network_acl_delete")
    assert not warn.called


def test_apply_container_acl_with_only_wildcard_extras_tears_the_acl_down(
    make_cfg, tmp_path, mocker
):
    """add 1.2.3.4, add '*.x.com', rm 1.2.3.4: only a wildcard is left, so no ACL extras."""
    cfg = make_cfg(tmp_path / "myrepo")
    incus = _incus_with(mocker, extras=["*.x.com"], local_eth0={"type": "nic"})
    incus.network_acl_exists.return_value = True
    mocker.patch("jailbee.tui.warn")

    egress_scope.apply_container_acl(cfg, incus, "myrepo-feat", mode="strict")

    incus.config_device_remove.assert_called_once_with("myrepo-feat", "eth0", missing_ok=True)
    deleted = [call.args[0] for call in incus.network_acl_delete.call_args_list]
    assert "myrepo-feat-extra" in deleted
    incus.network_acl_set_yaml.assert_not_called()


def test_apply_container_acl_warns_when_teardown_leaves_a_local_eth0_behind(
    make_cfg, tmp_path, mocker
):
    """I2: `config_device_remove(missing_ok=True)` swallows every
    `IncusError` — exhausted ETag retries, an unreachable daemon, "instance
    is busy" — not just "no such local device". If the removal silently
    failed, the container is left pinned to `incusbr0` with the strict ACL
    still enforced, while `jailbee ls` may report it loose. Re-reading the
    device afterwards and warning is the only way to surface that without
    depending on Incus's error text, which cannot be verified without a
    live daemon here.
    """
    cfg = make_cfg(tmp_path / "myrepo")
    incus = _incus_with(mocker, extras=[], local_eth0={"type": "nic"})
    incus.network_acl_exists.return_value = True
    # Override the double's normal "removal actually works" side_effect to
    # simulate a swallowed failure: the call happens, but the device stays.
    incus.config_device_remove.side_effect = None
    warn = mocker.patch("jailbee.tui.warn")

    egress_scope.apply_container_acl(cfg, incus, "myrepo-feat", mode="strict")

    incus.config_device_remove.assert_called_once_with("myrepo-feat", "eth0", missing_ok=True)
    assert warn.called
    message = warn.call_args[0][0]
    assert "myrepo-feat" in message
    assert "eth0" in message


def test_apply_container_acl_tolerates_one_host_failing_to_resolve(make_cfg, tmp_path, mocker):
    """I1: one of two extra hosts is momentarily unresolvable. The ACL must
    still be written from the survivor, and the failed host must be named
    in a warning rather than silently dropped."""
    mocker.patch(
        "jailbee.egress.resolve_with_status",
        return_value=({"nexus.corp": ["10.0.5.7"]}, {"broken.corp": "getaddrinfo: -3"}),
    )
    warn = mocker.patch("jailbee.tui.warn")
    cfg = make_cfg(tmp_path / "myrepo")
    incus = _incus_with(mocker, extras=["nexus.corp:443", "broken.corp:443"])
    incus.network_acl_exists.return_value = True

    egress_scope.apply_container_acl(cfg, incus, "myrepo-feat", mode="strict")

    incus.network_acl_set_yaml.assert_called_once()
    _, body_written = incus.network_acl_set_yaml.call_args[0]
    assert "nexus.corp" in body_written
    assert "broken.corp" not in body_written
    assert warn.called
    assert "broken.corp" in warn.call_args[0][0]


def test_apply_container_acl_leaves_the_existing_acl_untouched_when_everything_fails(
    make_cfg, tmp_path, mocker
):
    """I1: every extra host fails to resolve this cycle. Pushing an empty
    ACL would cut off access the container already has, so the existing
    ACL is left completely untouched — mirroring
    `egress_pool._refresh_container_extras`'s phase-B guard."""
    mocker.patch(
        "jailbee.egress.resolve_with_status",
        return_value=({}, {"broken.corp": "getaddrinfo: -3"}),
    )
    mocker.patch("jailbee.tui.warn")
    cfg = make_cfg(tmp_path / "myrepo")
    incus = _incus_with(mocker, extras=["broken.corp:443"])
    incus.network_acl_exists.return_value = True

    egress_scope.apply_container_acl(cfg, incus, "myrepo-feat", mode="strict")

    incus.network_acl_set_yaml.assert_not_called()
    incus.network_acl_create.assert_not_called()


def test_apply_container_acl_skips_nic_work_when_nothing_has_ever_resolved(
    make_cfg, tmp_path, mocker
):
    """I1: no extra ACL has ever been created for this container, and
    nothing resolves this cycle either. There is nothing to reference on
    the NIC yet, so neither the ACL nor the NIC device is touched — the
    next refresh that resolves something creates both in one pass."""
    mocker.patch(
        "jailbee.egress.resolve_with_status",
        return_value=({}, {"broken.corp": "getaddrinfo: -3"}),
    )
    mocker.patch("jailbee.tui.warn")
    cfg = make_cfg(tmp_path / "myrepo")
    incus = _incus_with(mocker, extras=["broken.corp:443"])
    incus.network_acl_exists.return_value = False

    egress_scope.apply_container_acl(cfg, incus, "myrepo-feat", mode="strict")

    incus.network_acl_set_yaml.assert_called_once()
    assert incus.network_acl_set_yaml.call_args.args[0] == "jailbee-services"
    incus.network_acl_create.assert_called_once_with("jailbee-services")
    incus.config_device_override.assert_not_called()
    incus.config_device_set.assert_not_called()


def test_apply_container_acl_updates_an_existing_override_in_place(make_cfg, tmp_path, mocker):
    """Re-materialising must not detach the NIC of a running container."""
    mocker.patch(
        "jailbee.egress_scope._resolve_entries_tolerant",
        return_value=[
            EgressEntry(destinations=["10.0.5.7"], port=443, description="nexus.corp:443")
        ],
    )
    cfg = make_cfg(tmp_path / "myrepo")
    incus = _incus_with(
        mocker,
        extras=["nexus.corp:443"],
        local_eth0={"type": "nic", "network": "incusbr0", "security.acls": "stale"},
    )

    egress_scope.apply_container_acl(cfg, incus, "myrepo-feat", mode="strict")

    incus.config_device_override.assert_not_called()
    incus.config_device_set.assert_called_once_with(
        "myrepo-feat",
        "eth0",
        {
            "type": "nic",
            "network": "incusbr0",
            "security.acls": "myrepo-allowlist,myrepo-feat-extra,jailbee-services",
        },
    )


def test_existing_strict_override_creates_services_acl_before_device_set(
    make_cfg, tmp_path, mocker
):
    mocker.patch(
        "jailbee.egress_scope._resolve_entries_tolerant",
        return_value=[
            EgressEntry(destinations=["10.0.5.7"], port=443, description="nexus.corp:443")
        ],
    )
    cfg = make_cfg(tmp_path / "myrepo")
    incus = _incus_with(
        mocker,
        extras=["nexus.corp:443"],
        local_eth0={"type": "nic", "network": "incusbr0", "security.acls": "stale"},
    )
    incus.network_acl_exists.side_effect = lambda acl: acl != "jailbee-services"

    egress_scope.apply_container_acl(cfg, incus, "myrepo-feat", mode="strict")

    assert incus.config_device_set.call_args.args[2]["security.acls"] == (
        "myrepo-allowlist,myrepo-feat-extra,jailbee-services"
    )
    create_idx = next(
        i
        for i, call in enumerate(incus.mock_calls)
        if call[0] == "network_acl_create" and call.args == ("jailbee-services",)
    )
    set_idx = next(i for i, call in enumerate(incus.mock_calls) if call[0] == "config_device_set")
    assert create_idx < set_idx


def test_drop_container_acl_deletes_only_an_existing_acl(mocker):
    incus = mocker.MagicMock()
    incus.network_acl_exists.return_value = False

    egress_scope.drop_container_acl(incus, "myrepo-feat")

    incus.network_acl_delete.assert_not_called()


# ---- the bridge-level union ACL ------------------------------------------
#
# Incus filters a strict container's egress in two independent places, and
# BOTH have to pass: the per-NIC chain (`table bridge incus`, from the
# device's `security.acls`) and the per-network chain (`acl.incusbr0` in
# `table inet incus`, from `incus network set incusbr0 security.acls`). The
# network chain ends in a reject, and `bridge-nf-call-iptables=1` routes
# bridge-forwarded packets through it, so a destination allowed only on the
# NIC is still rejected. These tests pin the union ACL that puts every
# container-scope grant into the network chain.


def _extra_acl(name: str, *entries: EgressEntry) -> str:
    from jailbee.network import extra_acl_yaml

    return extra_acl_yaml(name, list(entries))


def _bridge_incus(
    mocker,
    *,
    containers: list[str],
    acl_yamls: dict[str, str],
    attached: str = "myrepo-allowlist",
):
    """A double for `sync_bridge_extras`: containers, ACL bodies, bridge list."""
    incus = mocker.MagicMock()
    incus.list_containers.return_value = [
        {"name": n, "status": "Running", "profiles": [], "config": {}, "devices": {}}
        for n in containers
    ]
    incus.network_acl_exists.side_effect = lambda name: name in acl_yamls
    incus.network_acl_show.side_effect = lambda name: acl_yamls[name]
    incus.network_get.return_value = attached
    return incus


def _union_written(incus) -> tuple[str, dict]:
    import yaml

    name, body = incus.network_acl_set_yaml.call_args[0]
    return name, yaml.safe_load(body)


def test_bridge_extras_acl_name_is_derived_from_the_repo_prefix():
    assert egress_scope.bridge_extras_acl_name("myrepo") == "myrepo-container-extras"


def test_bridge_extras_acl_name_stays_within_the_incus_limit():
    name = egress_scope.bridge_extras_acl_name("x" * 80)
    assert len(name) <= egress_scope.ACL_NAME_MAX
    assert name.endswith("-container-extras")


def test_sync_bridge_extras_unions_every_container_extra_acl(make_cfg, tmp_path, mocker):
    cfg = make_cfg(tmp_path / "myrepo")
    incus = _bridge_incus(
        mocker,
        containers=["myrepo-bug", "myrepo-feat"],
        acl_yamls={
            "myrepo-feat-extra": _extra_acl(
                "myrepo-feat-extra",
                EgressEntry(destinations=["10.0.5.7"], port=443, description="nexus.corp:443"),
            ),
            "myrepo-bug-extra": _extra_acl(
                "myrepo-bug-extra",
                EgressEntry(destinations=["10.0.9.1"], port=8080, description="ci.corp:8080"),
            ),
        },
    )

    egress_scope.sync_bridge_extras(cfg, incus)

    name, body = _union_written(incus)
    assert name == "myrepo-container-extras"
    assert {(r["destination"], r["destination_port"]) for r in body["egress"]} == {
        ("10.0.5.7", "443"),
        ("10.0.9.1", "8080"),
    }
    incus.network_acl_create.assert_called_once_with("myrepo-container-extras")
    incus.network_set.assert_called_once_with(
        "incusbr0", "security.acls", "myrepo-allowlist,myrepo-container-extras"
    )


def test_sync_bridge_extras_keeps_work_generation_extras_off_legacy_bridge(
    make_cfg, tmp_path, mocker
):
    cfg = make_cfg(tmp_path / "myrepo")
    incus = _bridge_incus(
        mocker,
        containers=["myrepo-old", "myrepo-work"],
        acl_yamls={
            "myrepo-old-extra": _extra_acl(
                "myrepo-old-extra",
                EgressEntry(destinations=["10.0.5.7"], port=443, description="old.corp:443"),
            ),
            "myrepo-work-extra": _extra_acl(
                "myrepo-work-extra",
                EgressEntry(destinations=["10.0.9.1"], port=8443, description="work.corp:8443"),
            ),
        },
    )
    incus.list_containers.return_value[1]["profiles"] = [f"{cfg.container_prefix}-net-work-strict"]

    egress_scope.sync_bridge_extras(cfg, incus)

    _name, body = _union_written(incus)
    assert {rule["destination"] for rule in body["egress"]} == {"10.0.5.7"}
    incus.network_acl_show.assert_called_once_with("myrepo-old-extra")


def test_sync_bridge_extras_never_puts_the_union_on_a_nic(make_cfg, tmp_path, mocker):
    """The whole point of the union ACL: it widens the shared network chain
    only. Applied to a NIC it would hand every container of the repo every
    other container's container-scope grants — exactly the isolation that
    per-container ACLs exist to keep."""
    cfg = make_cfg(tmp_path / "myrepo")
    incus = _bridge_incus(
        mocker,
        containers=["myrepo-feat"],
        acl_yamls={
            "myrepo-feat-extra": _extra_acl(
                "myrepo-feat-extra",
                EgressEntry(destinations=["10.0.5.7"], port=443, description="nexus.corp:443"),
            )
        },
    )

    egress_scope.sync_bridge_extras(cfg, incus)

    incus.config_device_override.assert_not_called()
    incus.config_device_set.assert_not_called()


def test_sync_bridge_extras_merges_a_destination_two_containers_share(make_cfg, tmp_path, mocker):
    cfg = make_cfg(tmp_path / "myrepo")
    shared = EgressEntry(destinations=["10.0.5.7"], port=443, description="nexus.corp:443")
    incus = _bridge_incus(
        mocker,
        containers=["myrepo-bug", "myrepo-feat"],
        acl_yamls={
            "myrepo-feat-extra": _extra_acl("myrepo-feat-extra", shared),
            "myrepo-bug-extra": _extra_acl("myrepo-bug-extra", shared),
        },
    )

    egress_scope.sync_bridge_extras(cfg, incus)

    _, body = _union_written(incus)
    assert len(body["egress"]) == 1


def test_sync_bridge_extras_ignores_another_repos_containers(make_cfg, tmp_path, mocker):
    cfg = make_cfg(tmp_path / "myrepo")
    incus = _bridge_incus(
        mocker,
        containers=["myrepo-feat", "other-feat"],
        acl_yamls={
            "myrepo-feat-extra": _extra_acl(
                "myrepo-feat-extra",
                EgressEntry(destinations=["10.0.5.7"], port=443, description="nexus.corp:443"),
            ),
            "other-feat-extra": _extra_acl(
                "other-feat-extra",
                EgressEntry(destinations=["10.9.9.9"], port=443, description="secret.corp:443"),
            ),
        },
    )

    egress_scope.sync_bridge_extras(cfg, incus)

    _, body = _union_written(incus)
    assert {r["destination"] for r in body["egress"]} == {"10.0.5.7"}


def test_sync_bridge_extras_is_idempotent_on_the_bridge_list(make_cfg, tmp_path, mocker):
    cfg = make_cfg(tmp_path / "myrepo")
    incus = _bridge_incus(
        mocker,
        containers=["myrepo-feat"],
        acl_yamls={
            "myrepo-feat-extra": _extra_acl(
                "myrepo-feat-extra",
                EgressEntry(destinations=["10.0.5.7"], port=443, description="nexus.corp:443"),
            ),
            "myrepo-container-extras": _extra_acl("myrepo-container-extras"),
        },
        attached="myrepo-allowlist,myrepo-container-extras",
    )

    egress_scope.sync_bridge_extras(cfg, incus)

    incus.network_set.assert_not_called()
    incus.network_acl_create.assert_not_called()


def test_sync_bridge_extras_detaches_and_deletes_when_nothing_is_container_scoped(
    make_cfg, tmp_path, mocker
):
    cfg = make_cfg(tmp_path / "myrepo")
    incus = _bridge_incus(
        mocker,
        containers=["myrepo-feat"],
        acl_yamls={"myrepo-container-extras": _extra_acl("myrepo-container-extras")},
        attached="myrepo-allowlist,myrepo-container-extras",
    )

    egress_scope.sync_bridge_extras(cfg, incus)

    incus.network_set.assert_called_once_with("incusbr0", "security.acls", "myrepo-allowlist")
    incus.network_acl_delete.assert_called_once_with("myrepo-container-extras")
    # Incus refuses to delete an ACL a network still references, so the
    # detach has to land first or the delete fails on a real daemon.
    methods = [call[0] for call in incus.mock_calls]
    assert methods.index("network_set") < methods.index("network_acl_delete")


def test_sync_bridge_extras_does_nothing_when_there_is_no_union_to_remove(
    make_cfg, tmp_path, mocker
):
    cfg = make_cfg(tmp_path / "myrepo")
    incus = _bridge_incus(mocker, containers=["myrepo-feat"], acl_yamls={})

    egress_scope.sync_bridge_extras(cfg, incus)

    incus.network_set.assert_not_called()
    incus.network_acl_delete.assert_not_called()
    incus.network_acl_set_yaml.assert_not_called()


def test_apply_container_acl_syncs_the_bridge_union(make_cfg, tmp_path, mocker):
    """Without this the container's grant lands on its NIC and nowhere else —
    the silent failure this union exists to fix."""
    sync = mocker.patch("jailbee.egress_scope.sync_bridge_extras")
    mocker.patch(
        "jailbee.egress_scope._resolve_entries_tolerant",
        return_value=[
            EgressEntry(destinations=["10.0.5.7"], port=443, description="nexus.corp:443")
        ],
    )
    cfg = make_cfg(tmp_path / "myrepo")
    incus = _incus_with(mocker, extras=["nexus.corp:443"])
    incus.network_acl_exists.return_value = True

    egress_scope.apply_container_acl(cfg, incus, "myrepo-feat", mode="strict")

    sync.assert_called_once_with(cfg, incus)


def test_apply_container_acl_syncs_the_bridge_union_on_teardown_too(make_cfg, tmp_path, mocker):
    """A container going loose (or losing its last override) must come OUT of
    the union — otherwise the network chain keeps allowing what no NIC does."""
    sync = mocker.patch("jailbee.egress_scope.sync_bridge_extras")
    cfg = make_cfg(tmp_path / "myrepo")
    incus = _incus_with(mocker, extras=["nexus.corp:443"], local_eth0={"type": "nic"})
    incus.network_acl_exists.return_value = True

    egress_scope.apply_container_acl(cfg, incus, "myrepo-feat", mode="loose")

    sync.assert_called_once_with(cfg, incus)


def test_apply_container_acl_can_skip_the_bridge_sync(make_cfg, tmp_path, mocker):
    """`jailbee apply` calls this once per container and then syncs once at
    the end — a per-container sync would re-read every container's ACL N
    times for no gain."""
    sync = mocker.patch("jailbee.egress_scope.sync_bridge_extras")
    mocker.patch(
        "jailbee.egress_scope._resolve_entries_tolerant",
        return_value=[
            EgressEntry(destinations=["10.0.5.7"], port=443, description="nexus.corp:443")
        ],
    )
    cfg = make_cfg(tmp_path / "myrepo")
    incus = _incus_with(mocker, extras=["nexus.corp:443"])
    incus.network_acl_exists.return_value = True

    egress_scope.apply_container_acl(cfg, incus, "myrepo-feat", mode="strict", sync_bridge=False)

    sync.assert_not_called()


def test_resolve_entries_tolerant_skips_wildcards(mocker):
    rws = mocker.patch(
        "jailbee.egress.resolve_with_status", return_value=({"a.com": ["1.1.1.1"]}, {})
    )
    out = egress_scope._resolve_entries_tolerant("ct", ["*.vendor.com", "a.com"])
    rws.assert_called_once_with(["a.com"])
    assert [e.description for e in out] == ["a.com"]


@pytest.mark.parametrize("work", [False, True])
def test_container_entry_full_path(tmp_path, mocker, work):
    from tests.conftest import make_cfg

    cfg = make_cfg(tmp_path)
    incus = mocker.Mock()
    incus.list_containers.return_value = [{"name": "c"}]
    incus.config_get.return_value = None
    mocker.patch(
        "jailbee.network_generation.generation_of", return_value="work" if work else "legacy"
    )
    mocker.patch("jailbee.lifecycle.current_network_mode", return_value="strict")
    mocker.patch("jailbee.egress_scope.resolve_entries", return_value=[])
    legacy = mocker.patch("jailbee.egress_scope.apply_container_acl")
    acl = mocker.patch("jailbee.work_acl.apply_work_container_acl")
    reconcile = mocker.patch("jailbee.work_acl.reconcile_work_acl")
    repin = mocker.patch("jailbee.egress_scope._repin_hosts_quietly", create=True)
    proxy = mocker.patch("jailbee.egress_proxy.sync_container", return_value=False)
    assert not egress_scope.add_container_entry(cfg, incus, "c", "pypi.org")
    incus.config_set.assert_any_call("c", egress_scope.EGRESS_EXTRA_KEY, '["pypi.org"]')
    assert acl.called == work
    assert reconcile.called == work
    assert legacy.called != work
    repin.assert_called_once_with(cfg, incus, "c")
    proxy.assert_called_once_with(cfg, incus, "c", "strict")


def test_container_wildcard_requires_work_network(tmp_path, mocker):
    from tests.conftest import make_cfg

    cfg = make_cfg(tmp_path)
    incus = mocker.Mock()
    incus.config_get.return_value = None
    incus.list_containers.return_value = []
    with pytest.raises(ValueError, match="container-scope wildcards need the work network"):
        egress_scope.add_container_entry(cfg, incus, "c", "*.example.com")
    incus.config_set.assert_not_called()


def test_readding_stored_entry_materialises_acl_for_rollback(tmp_path, mocker):
    from tests.conftest import make_cfg

    cfg = make_cfg(tmp_path)
    incus = mocker.Mock()
    store = {egress_scope.EGRESS_EXTRA_KEY: '["pypi.org"]'}
    incus.config_get.side_effect = lambda n, k: store.get(k)
    incus.config_set.side_effect = lambda n, k, v: store.__setitem__(k, v)
    incus.config_unset.side_effect = lambda n, k: store.pop(k, None)
    live = {"allowed": True}

    def sync(*args):
        live["allowed"] = "pypi.org" in json.loads(store.get(egress_scope.EGRESS_EXTRA_KEY, "[]"))
        if not live["allowed"]:
            raise ValueError("bridge write")
        return False

    mocker.patch("jailbee.egress_scope._sync_container_entry", side_effect=sync)
    with pytest.raises(ValueError, match="bridge write"):
        egress_scope.remove_container_entry(cfg, incus, "c", "pypi.org")
    egress_scope.add_container_entry(cfg, incus, "c", "pypi.org")
    assert live["allowed"]


@pytest.mark.parametrize("work", [False, True])
def test_remove_prunes_revoked_acl_even_when_remaining_dns_fails(tmp_path, mocker, work):
    from jailbee.network import entries_from_acl_yaml, extra_acl_yaml
    from tests.conftest import make_cfg

    cfg = make_cfg(tmp_path)
    incus = mocker.MagicMock()
    name = f"{cfg.container_prefix}-c"
    store = {egress_scope.EGRESS_EXTRA_KEY: '["expired.org", "keep.org"]'}
    incus.config_get.side_effect = lambda n, k: store.get(k)
    incus.config_set.side_effect = lambda n, k, v: store.__setitem__(k, v)
    acl_name = egress_scope.extra_acl_name(name)
    live = {
        acl_name: extra_acl_yaml(
            acl_name,
            [
                EgressEntry(destinations=["1.2.3.4"], port=None, description="expired.org"),
                EgressEntry(destinations=["5.6.7.8"], port=None, description="keep.org"),
            ],
        )
    }
    incus.network_acl_exists.side_effect = lambda n: n in live
    incus.network_acl_show.side_effect = lambda n: live[n]
    incus.network_acl_set_yaml.side_effect = lambda n, body: live.__setitem__(n, body)
    mocker.patch(
        "jailbee.network_generation.generation_of", return_value="work" if work else "legacy"
    )
    mocker.patch("jailbee.lifecycle.current_network_mode", return_value="strict")
    incus.list_containers.return_value = [{"name": name}]

    # Reproduce the real materialiser's all-DNS-failed preservation path.
    def preserve(*args, **kwargs):
        return None

    mocker.patch("jailbee.egress_scope.apply_container_acl", side_effect=preserve)
    mocker.patch("jailbee.work_acl.apply_work_container_acl", side_effect=preserve)
    mocker.patch("jailbee.work_acl.reconcile_work_acl")
    mocker.patch("jailbee.egress_scope._repin_hosts_quietly")
    mocker.patch("jailbee.egress_proxy.sync_container", return_value=False)
    egress_scope.remove_container_entry(cfg, incus, name, "expired.org")
    assert [e.description for e in entries_from_acl_yaml(live[acl_name])] == ["keep.org"]


@pytest.mark.parametrize("work", [False, True])
def test_real_acl_removal_with_dns_outage_prunes_nic_and_bridge(tmp_path, mocker, work):
    from jailbee.network import entries_from_acl_yaml, extra_acl_yaml
    from tests.conftest import make_cfg

    cfg = make_cfg(tmp_path)
    name = f"{cfg.container_prefix}-c"
    incus = mocker.MagicMock()
    store = {egress_scope.EGRESS_EXTRA_KEY: '["expired.org", "keep.org"]'}
    incus.config_get.side_effect = lambda n, k: store.get(k)
    incus.config_set.side_effect = lambda n, k, v: store.__setitem__(k, v)
    incus.config_unset.side_effect = lambda n, k: store.pop(k, None)
    nic = {
        "type": "nic",
        "network": "jailbee-work" if work else "incusbr0",
        "security.ipv4_filtering": "true",
        "ipv4.address": "10.42.0.2",
    }
    profiles = (
        [f"{cfg.container_prefix}-base", f"{cfg.container_prefix}-net-work-strict"]
        if work
        else [f"{cfg.container_prefix}-base"]
    )
    incus.list_containers.return_value = [
        {
            "name": name,
            "profiles": profiles,
            "devices": {"eth0": nic},
            "expanded_devices": {"eth0": nic},
        }
    ]
    acl = egress_scope.extra_acl_name(name)
    live = {
        acl: extra_acl_yaml(
            acl,
            [
                EgressEntry(destinations=["1.2.3.4"], port=None, description="expired.org"),
                EgressEntry(destinations=["5.6.7.8"], port=None, description="keep.org"),
            ],
        )
    }
    incus.network_acl_exists.return_value = True
    incus.network_acl_show.side_effect = lambda n: live.get(n, "")
    incus.network_acl_set_yaml.side_effect = lambda n, body: live.__setitem__(n, body)
    mocker.patch("jailbee.egress.resolve_with_status", return_value=({}, {"keep.org": "DNS down"}))
    mocker.patch("jailbee.lifecycle.current_network_mode", return_value="strict")
    mocker.patch(
        "jailbee.network_generation.generation_of", return_value="work" if work else "legacy"
    )
    mocker.patch("jailbee.egress_scope._repin_hosts_quietly")
    mocker.patch("jailbee.egress_proxy.sync_container", return_value=False)
    mocker.patch("jailbee.services_acl.ensure_services_acl")
    if work:
        from jailbee.work_acl import _work_extras_acl_name

        bridge = _work_extras_acl_name(cfg)
        mocker.patch("jailbee.work_acl.ensure_services_acl")
        mocker.patch(
            "jailbee.work_acl._work_occupants",
            return_value=[{"name": name, "ip": "10.42.0.2", "profiles": profiles, "device": nic}],
        )
        mocker.patch("jailbee.work_acl._attached", return_value=[])
        mocker.patch("jailbee.work_acl._write_attached")
    else:
        bridge = egress_scope.bridge_extras_acl_name(cfg.container_prefix)
        mocker.patch(
            "jailbee.egress_pool._apply_acl_with_nft_quirk",
            side_effect=lambda i, n, body: live.__setitem__(n, body),
        )
        mocker.patch("jailbee.init_command.attach_acl_to_bridge")
    egress_scope.remove_container_entry(cfg, incus, name, "expired.org")
    for key in (acl, bridge):
        assert [entry.description for entry in entries_from_acl_yaml(live[key])] == ["keep.org"]
