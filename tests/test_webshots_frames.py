import io
import json
from contextlib import contextmanager
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from website.webshots.recording import FrameRecorder
from website.webshots.runner import _Steps, run


class Page:
    url = ""

    def locator(self, selector):
        return Mock()

    def evaluate(self, expression):
        return [100, 100, 1]

    def screenshot(self, **kwargs):
        return b"frame"


@pytest.fixture
def recorder(tmp_path):
    recorder = FrameRecorder(tmp_path / "video.mp4", fps=10)
    recorder.ready(Page())
    recorder.start()
    yield recorder
    recorder.close()


def test_stop_reports_spool_bytes(recorder, monkeypatch, tmp_path):
    process = Mock(stdin=io.BytesIO())
    process.wait.return_value = 0
    monkeypatch.setattr("website.webshots.recording.subprocess.Popen", lambda *a, **kw: process)
    recorder.capture()
    recorder.stop(0.1)
    metrics = json.loads((tmp_path / "recording.json").read_text())
    assert metrics["spool_bytes"] == 5


def test_run_settles_endpoint_after_last_mark(tmp_path, monkeypatch):
    page = Page()
    life = SimpleNamespace(source=SimpleNamespace(initial=SimpleNamespace(seq=1)), wait=Mock())
    env = SimpleNamespace(
        page=page,
        life=life,
        clock=SimpleNamespace(now=datetime.now(UTC)),
        server=SimpleNamespace(url="http://localhost"),
    )

    @contextmanager
    def fake_environment(*args, **kwargs):
        yield env

    clock = Mock()
    monkeypatch.setattr("website.webshots.runner.environment", fake_environment)
    monkeypatch.setattr("website.webshots.runner.FrameClock", lambda *args: clock)
    monkeypatch.setattr("website.webshots.runner.Cursor", lambda **kwargs: Mock())
    process = Mock(stdin=io.BytesIO())
    process.wait.return_value = 0
    monkeypatch.setattr("website.webshots.recording.subprocess.Popen", lambda *a, **kw: process)
    options = SimpleNamespace(
        output=tmp_path,
        serve=False,
        web=SimpleNamespace(
            steps=[("record_start", None), ("wait", 0.05), ("mark", "end"), ("record_stop", None)],
            cursor=None,
        ),
    )
    result = run(None, options, FrameRecorder(tmp_path / "video.mp4", fps=10))
    assert result.marks == {"end": 0.1}
    assert clock.advance.call_args_list[-1].args[0] == pytest.approx(0.05)
    assert json.loads((tmp_path / "recording.json").read_text())["capture_count"] == 2


def test_wait_captures_half_open_interval(recorder):
    state = _Steps(SimpleNamespace(), None, [], {}, recorder=recorder)
    state.advance = lambda seconds: setattr(state, "elapsed", state.elapsed + seconds)
    state.wait(0.2)  # timing-policy: fake clock checks frame capture cadence
    assert len(recorder._frames) == 2
    assert recorder.next_frame == pytest.approx(0.2)
    state.wait(0.1)  # timing-policy: fake clock checks frame capture cadence
    assert len(recorder._frames) == 3


def test_mark_quantizes_to_next_frame_relative_to_recording_start(tmp_path):
    recorder = FrameRecorder(tmp_path / "video.mp4", fps=10)
    recorder.ready(Page())
    recorder.start(4.0)
    try:
        recorder.capture()
        assert recorder.mark("between", 4.05) == pytest.approx(0.1)
        recorder.capture()
        assert recorder.mark("boundary", 4.1) == pytest.approx(0.2)
    finally:
        recorder.close()


def test_marks_require_an_endpoint_frame(recorder):
    assert recorder.needs_endpoint
    recorder.capture()
    assert not recorder.needs_endpoint
    assert recorder.mark("event", 0.05) == pytest.approx(0.1)
    assert recorder.needs_endpoint
    recorder.capture()
    assert not recorder.needs_endpoint


def test_wait_tolerates_small_floating_point_drift(recorder):
    state = _Steps(SimpleNamespace(), None, [], {}, recorder=recorder)
    state.advance = lambda seconds: setattr(state, "elapsed", state.elapsed + seconds)
    for _ in range(10):  # timing-policy: fake clock checks frame capture cadence
        state.wait(0.01 + 1e-11)
    assert len(recorder._frames) == 1
    assert recorder.next_frame == pytest.approx(0.1)
