"""`remote.web.files` is a block; the never-released boolean form is rejected."""

import pytest
from pydantic import ValidationError

from jailbee.config.models_remote import RemoteWebConfig


@pytest.mark.parametrize("enabled", [False, True])
def test_boolean_files_is_rejected(enabled):
    with pytest.raises(ValidationError, match=r"files"):
        RemoteWebConfig.model_validate({"files": enabled})
