"""The browser app's recorded server output (`tests/web_samples.py`) is current."""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("markdown")

from jailbee.db import get_engine
from jailbee.db.view_prefs import ViewState, save_view_state
from tests import web_samples


@pytest.mark.parametrize("name", sorted(web_samples.FILES))
def test_recorded_server_output_matches_the_current_server(tmp_path: Path, name: str) -> None:
    rendered = web_samples.render(name, tmp_path)
    committed = (web_samples.OUT / name).read_text()
    assert rendered == committed, (
        f"frontend/src/test-data/{name} is stale: run `uv run python -m tests.web_samples`"
    )


def test_protocol_samples_ignore_saved_dashboard_columns(tmp_path: Path) -> None:
    save_view_state(get_engine(), "web", ViewState(columns=("name", "mode", "job", "group")))

    name = "protocol-samples.json"
    assert web_samples.render(name, tmp_path) == (web_samples.OUT / name).read_text()
