"""The host's per-instance spool mount and teardown boundaries."""

from unittest.mock import MagicMock

import pytest

from jailbee.host_teardown import TeardownSnapshot, cleanup
from jailbee.notification_spool import DEVICE, ensure_mount, host_spool_root, queue_host_notice


def test_spool_mount_replaces_a_copied_containers_source_and_is_idempotent(tmp_path):
    incus = MagicMock()
    incus.config_get.return_value = "new-uuid"
    device = {"source": str(tmp_path / "old-uuid"), "path": "/opt/jailbee/notifications"}
    incus.config_device_get.side_effect = lambda _name, _device, key: device.get(key)
    incus.config_device_add.side_effect = lambda _name, _device, _kind, props: device.update(props)
    path = ensure_mount(incus, "alpha-copy", root=tmp_path)
    assert path == tmp_path / "new-uuid"
    assert path.stat().st_mode & 0o777 == 0o700
    incus.config_device_remove.assert_called_once_with("alpha-copy", DEVICE, missing_ok=True)
    ensure_mount(incus, "alpha-copy", root=tmp_path)
    assert incus.config_device_add.call_count == 1


@pytest.mark.parametrize("identity", ["../outside", "/absolute", "x/y", ".", ".."])
def test_invalid_spool_identity_cannot_mount_a_host_path(tmp_path, identity):
    incus = MagicMock()
    incus.config_get.return_value = identity
    with pytest.raises(ValueError):
        ensure_mount(incus, "alpha-work", root=tmp_path)
    incus.config_device_add.assert_not_called()


def test_teardown_removes_only_this_incarnations_spool_without_following_links(tmp_path, mocker):
    mocker.patch("jailbee.notification_spool.spool_root", return_value=tmp_path)
    owned = tmp_path / "owned-uuid"
    owned.mkdir()
    (owned / "entry.json").write_text("{}")
    queue_host_notice("owned-uuid", "Failed", "Why.")
    queue_host_notice("other-uuid", "Failed", "Why.")
    hosts = host_spool_root(tmp_path)
    assert len(list((hosts / "owned-uuid").iterdir())) == 1
    other = tmp_path / "other-uuid"
    other.mkdir()
    (other / "private").write_text("keep")
    (owned / "link").symlink_to(other, target_is_directory=True)
    cleanup(TeardownSnapshot("alpha-work", None, (), "owned-uuid"))
    assert not owned.exists()
    assert (other / "private").read_text() == "keep"
    assert [directory.name for directory in hosts.iterdir()] == ["other-uuid"]
