"""The harness must not silently leave a failed server alive."""

from pathlib import Path

import pytest

pytest_plugins = ["pytester"]
REPO_ROOT = Path(__file__).resolve().parent.parent


def test_page_closes_before_fixture_servers_stop(
    pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytester.makeconftest("""
        pytest_plugins = ["tests_e2e.conftest"]
        import pytest
        from tests_e2e.server import E2EServer

        @pytest.fixture(autouse=True)
        def shutdown_probe(page, monkeypatch):
            def stop(server):
                assert page.is_closed(), "live browser can reconnect during server teardown"
            monkeypatch.setattr(E2EServer, "start", lambda self, **_: None)
            monkeypatch.setattr(E2EServer, "stop", stop)
    """)
    pytester.makepyfile("""
        def test_server_first(make_server, page):
            make_server()
        def test_page_first(page, make_server):
            make_server()
    """)
    monkeypatch.setenv("PYTHONPATH", str(REPO_ROOT))

    result = pytester.runpytest_subprocess(
        "-p", "no:cacheprovider", "--tb=short", "--screenshot=on", "--output=artifacts"
    )

    result.assert_outcomes(passed=2)
    assert len(list((pytester.path / "artifacts").rglob("*.png"))) == 2


def test_front_page_restart_preserves_a_stop_failure(
    pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytester.makeconftest("""
        pytest_plugins = ["tests_e2e.conftest"]
        import pytest

        @pytest.fixture(autouse=True)
        def stop_failure(logged_in, server, monkeypatch):
            def fail_stop():
                raise RuntimeError("tracer stop broke")
            def fail_start():
                pytest.fail("tracer restarted after failed stop")
            monkeypatch.setattr(server, "stop", fail_stop)
            monkeypatch.setattr(server, "start", fail_start)
    """)
    pytester.makepyfile("""
        from tests_e2e.test_front_page_live import (
            test_connection_loss_shows_connecting_while_the_last_snapshot_stays_visible,
            test_server_restart_reconnects_to_current_state_without_reloading,
        )
    """)
    monkeypatch.setenv("PYTHONPATH", str(REPO_ROOT))

    result = pytester.runpytest_subprocess("-p", "no:cacheprovider", "--tb=short")

    # Both tests fail; each teardown also reports the connection refusal it
    # expected but never saw, because the server never stopped.
    result.assert_outcomes(failed=2, errors=2)
    result.stdout.fnmatch_lines(["*RuntimeError: tracer stop broke*"])
    assert "tracer restarted after failed stop" not in str(result.stdout)
