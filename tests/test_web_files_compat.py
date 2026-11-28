"""Existing web policy booleans survive the file-reader configuration upgrade."""

import pytest

from jailbee.config.models_remote import RemoteWebConfig


@pytest.mark.parametrize("enabled", [False, True])
def test_legacy_files_boolean_keeps_explicit_policy(enabled):
    original = {"files": enabled}
    with pytest.warns(FutureWarning, match=r"remote\.web\.files.*enabled"):
        config = RemoteWebConfig.model_validate(original)
    assert config.files.enabled is enabled
    assert config.files.max_view_mib == 2
    assert config.files.max_download_mib == 50
    assert config.files.max_dir_entries == 2000
    assert original == {"files": enabled}
