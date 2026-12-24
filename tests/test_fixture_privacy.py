"""Catch UUIDs that look like they were copied from live captures."""

import re
import stat
from pathlib import Path
from uuid import UUID

import pytest

FIXTURES = Path(__file__).parent / "fixtures"
_UUID = re.compile(
    r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}|\bcall_([0-9a-f]{32})\b",
    re.I,
)
# The corpus generator writes the same counter at both ends. Older hand-built
# fixtures use a zero tail or repeat one digit, leaving version/variant intact.
_PLACEHOLDER = re.compile(
    r"([0-9a-f]{8})-0000-4000-8000-(?:0000\1|0{12})|"
    r"([0-9a-f])\2{7}-\2{4}-4\2{3}-8\2{3}-\2{12}",
    re.I,
)


def _has_unredacted_uuid(text: str) -> bool:
    for match in _UUID.finditer(text):
        value = str(UUID(match[1])) if match[1] else match[0]
        if not _PLACEHOLDER.fullmatch(value):
            return True
    return False


def _fixture_issues(root: Path) -> list[str]:
    issues: list[str] = []

    def scan(path: Path) -> None:
        relative = (
            "/".join(
                "<uuid>" if _UUID.search(part) else part for part in path.relative_to(root).parts
            )
            or "."
        )
        if path != root and _has_unredacted_uuid(path.name):
            issues.append(f"{relative} (name)")
        try:
            mode = path.lstat().st_mode  # Inspect the directory entry, not a symlink target.
            if stat.S_ISDIR(mode):
                for child in sorted(path.iterdir()):
                    scan(child)
            elif stat.S_ISREG(mode):
                is_json = path.suffix.lower() in {".json", ".jsonl"}
                with path.open(
                    encoding="utf-8", errors="strict" if is_json else "replace"
                ) as fixture:
                    for number, line in enumerate(fixture, start=1):
                        # BOM-less UTF-16 can decode as UTF-8 but leaves NULs.
                        if is_json and "\0" in line:
                            issues.append(f"{relative} (expected UTF-8 JSON text)")
                            break
                        if _has_unredacted_uuid(line):
                            issues.append(f"{relative}:{number}")
        except UnicodeDecodeError:
            issues.append(f"{relative} (expected UTF-8 JSON text)")
        except OSError:
            # OS errors can include the original, unredacted path.
            issues.append(f"{relative} (cannot read)")

    scan(root)
    return issues


def test_fixtures_use_placeholder_uuids() -> None:
    issues = _fixture_issues(FIXTURES)
    assert not issues, (
        "Fixture privacy check failed. Replace captured UUIDs with deterministic placeholders "
        "(e.g. 00000001-0000-4000-8000-000000000001) and check any read errors:\n"
        + "\n".join(issues)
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

    assert _fixture_issues(tmp_path) == ["<uuid> (name)", "<uuid>/session.jsonl:2"]


def test_uuid_scan_flags_compact_call_ids_but_not_hashes(tmp_path: Path) -> None:
    raw = "e7836a2bf90d4c51ab472f5b91d0863c"
    (tmp_path / f"call_{raw}.jsonl").write_text(
        f'{{"hash": "{raw}", "unrelated_id": "object_{raw}"}}\n'
        f'{{"type": "tool_result", "tool_use_id": "call_{raw}"}}\n'
        '{"type": "tool_result", "tool_use_id": "call_0000002a00004000800000000000002a"}\n'
        f'{{"hash": "call_{raw}a"}}\n'
        '{"type": "tool_result", "tool_use_id": "call_0000002a00000000800000000000002a"}\n'
        '{"type": "tool_result", "tool_use_id": "call_0000002a00004000000000000000002a"}\n',
        encoding="utf-8",
    )

    assert _fixture_issues(tmp_path) == ["<uuid> (name)", "<uuid>:2", "<uuid>:5", "<uuid>:6"]


def test_uuid_scan_does_not_read_through_symlinks(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    root = tmp_path / "fixtures"
    root.mkdir()
    capture = outside / "session.jsonl"
    capture.write_text('{"uuid": "e7836a2b-f90d-4c51-ab47-2f5b91d0863c"}\n', encoding="utf-8")
    (root / "file.jsonl").symlink_to(capture)
    (root / "directory").symlink_to(outside, target_is_directory=True)
    (root / "missing.jsonl").symlink_to(outside / "missing.jsonl")
    alias = tmp_path / "fixture-alias"
    alias.symlink_to(outside, target_is_directory=True)

    assert _fixture_issues(root) == []
    assert _fixture_issues(alias) == []


def test_uuid_scan_reports_unreadable_capture_without_leaking_its_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    raw = "call_e7836a2bf90d4c51ab472f5b91d0863c"
    capture = tmp_path / f"{raw}.jsonl"
    capture.touch()
    open_file = Path.open

    def deny_capture(path, *args, **kwargs):
        if path == capture:
            raise PermissionError(13, "Permission denied", str(path))
        return open_file(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", deny_capture)

    assert _fixture_issues(tmp_path) == ["<uuid> (name)", "<uuid> (cannot read)"]


@pytest.mark.parametrize("encoding", ["utf-16", "utf-16-le", "utf-16-be"])
def test_uuid_scan_requires_utf8_for_json_captures(tmp_path: Path, encoding: str) -> None:
    (tmp_path / "capture.jsonl").write_text(
        '{"uuid": "e7836a2b-f90d-4c51-ab47-2f5b91d0863c"}\n', encoding=encoding
    )
    (tmp_path / "status.json").write_bytes(b'{"text": "\xff"}\n')
    (tmp_path / "asset.bin").write_bytes(b"\xff\xfe\0\x80")

    assert _fixture_issues(tmp_path) == [
        "capture.jsonl (expected UTF-8 JSON text)",
        "status.json (expected UTF-8 JSON text)",
    ]
