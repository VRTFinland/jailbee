"""The browser app's recorded server output (`tests/web_samples.py`) is current."""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("markdown")

from tests import web_samples


@pytest.mark.parametrize("name", sorted(web_samples.FILES))
def test_recorded_server_output_matches_the_current_server(tmp_path: Path, name: str) -> None:
    rendered = web_samples.render(name, tmp_path)
    committed = (web_samples.OUT / name).read_text()
    assert rendered == committed, (
        f"frontend/src/test-data/{name} is stale: run `uv run python -m tests.web_samples`"
    )
