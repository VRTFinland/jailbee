"""Author-facing interaction fixture parsing."""

import re
from pathlib import Path

import pytest

from jailbee.web.assets import build_id
from website.webshots.runner import _prepare_index

from website.shots.fixture import FixtureError
from website.webshots.fixture import parse_web


def test_seeded_index_build_id_matches_served_content(tmp_path: Path) -> None:
    index = tmp_path / "index.html"
    index.write_text('<head><meta name="jailbee-build" content="' + '0' * 64 + '"></head>')
    _prepare_index(index)
    embedded = re.search(r'content="([0-9a-f]{64})"', index.read_text())
    assert embedded is not None
    assert embedded.group(1) == build_id(tmp_path)
    assert '/webshots-clock.js' in index.read_text()


def test_interaction_steps_parse() -> None:
    steps = [
        {"click": {"role": "button", "name": "Open"}},
        {"type": {"target": {"css": "input"}, "text": "hello", "seed": 7}},
        {"scroll": {"target": {"text": "End"}, "duration": 1}},
        {"set": {"container": "demo", "patch": {"state": "Running"}}},
        {"mark": "done"},
    ]
    assert [kind for kind, _ in parse_web({"steps": steps}).steps] == [
        "click",
        "type",
        "scroll",
        "set",
        "mark",
    ]


@pytest.mark.parametrize(
    "raw,path",
    [
        ({"steps": [], "ambient": {"sead": 1}}, r"web.ambient.sead"),
        ({"steps": [], "history": {"demo": {"width": 3, "bad": 2}}}, r"web.history.demo.bad"),
        (
            {"steps": [{"set": {"container": "x", "patch": {"state": {"bad": 1}}}}]},
            r"web.steps\[0\].set.patch.state",
        ),
    ],
)
def test_nested_invalid_input_names_path(raw: object, path: str) -> None:
    with pytest.raises(FixtureError, match=path):
        parse_web(raw)


def test_target_typo_names_path() -> None:
    with pytest.raises(FixtureError, match=r"web.steps\[0\].click.nam"):
        parse_web({"steps": [{"click": {"role": "button", "nam": "Open"}}]})
