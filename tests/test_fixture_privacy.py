"""Catch UUIDs that look like they were copied from live captures."""

import re
from pathlib import Path

FIXTURES = Path(__file__).parent / "fixtures"
_UUID = re.compile(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}", re.I)
# The corpus generator writes the same counter at both ends. Older hand-built
# fixtures use a zero tail or repeat one digit, leaving version/variant intact.
_PLACEHOLDER = re.compile(
    r"([0-9a-f]{8})-0000-4000-8000-(?:0000\1|0{12})|"
    r"([0-9a-f])\2{7}-\2{4}-4\2{3}-8\2{3}-\2{12}",
    re.I,
)


def _has_unredacted_uuid(text: str) -> bool:
    return any(not _PLACEHOLDER.fullmatch(match[0]) for match in _UUID.finditer(text))


def _uuid_locations(root: Path) -> list[str]:
    locations = []
    for path in sorted(root.rglob("*")):
        relative = "/".join(
            "<uuid>" if _UUID.search(part) else part for part in path.relative_to(root).parts
        )
        if _has_unredacted_uuid(path.name):
            locations.append(f"{relative} (name)")
        if path.is_file():
            with path.open(encoding="utf-8", errors="replace") as fixture:
                for number, line in enumerate(fixture, start=1):
                    if _has_unredacted_uuid(line):
                        locations.append(f"{relative}:{number}")
    return locations


def test_fixtures_use_placeholder_uuids() -> None:
    locations = _uuid_locations(FIXTURES)
    assert not locations, (
        "Replace UUIDs at these locations with deterministic placeholders "
        "(e.g. 00000001-0000-4000-8000-000000000001):\n" + "\n".join(locations)
    )


def test_uuid_scan_reports_only_locations_for_a_new_capture(tmp_path: Path) -> None:
    # Fabricated v4 UUID, including a capture-style identifier prefix in the data.
    uuid = "E7836A2B-F90D-4C51-AB47-2F5B91D0863C"
    project = tmp_path / f"recording-host-{uuid}"
    project.mkdir()
    (project / "session.jsonl").write_text(
        '{"type": "assistant", "uuid": "0000002a-0000-4000-8000-00000000002a"}\n'
        f'{{"type": "assistant", "message": {{"id": "msg_{uuid}"}}}}\n',
        encoding="utf-8",
    )

    assert _uuid_locations(tmp_path) == ["<uuid> (name)", "<uuid>/session.jsonl:2"]
