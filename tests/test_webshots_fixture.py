"""The web shots fixture parser validates author-facing input."""

import pytest

from website.shots.fixture import FixtureError
from website.webshots.fixture import parse_web


def test_web_steps_and_defaults() -> None:
    web = parse_web({"steps": [{"goto": "/"}, {"wait": 0.5}, {"shot": "home"}]})
    assert web.viewport == (1920, 1080)
    assert web.scale == 2
    assert web.steps == [("goto", "/"), ("wait", 0.5), ("shot", "home")]


@pytest.mark.parametrize(
    "raw,path",
    [
        ({"typo": 1}, "web.typo"),
        ({"viewport": {"width": 1, "heigt": 2}}, "web.viewport.heigt"),
        ({"steps": [{"goto": "/", "shot": "x"}]}, r"web.steps\[0\]"),
        ({"steps": [{"wait": -1}]}, r"web.steps\[0\].wait"),
        ({"steps": [{"shot": "../escape"}]}, r"web.steps\[0\].shot"),
    ],
)
def test_invalid_web_input_names_path(raw: object, path: str) -> None:
    with pytest.raises(FixtureError, match=path):
        parse_web(raw)
