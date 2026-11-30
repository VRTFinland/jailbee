"""How the e2e error collector matches declarations to reported errors.

The matching is pure: no browser is needed, so these cases feed the collector
the texts a page would have reported. The browser-facing cases stay in
`tests_e2e/test_browser_errors.py`.
"""

from __future__ import annotations

import pytest

from tests_e2e.browser_errors import BrowserErrors


def test_overlapping_expectations_each_consume_a_distinct_hit() -> None:
    errors = BrowserErrors()
    errors.expect("console", "error")
    errors.expect("console", "specific error")
    errors.console.extend(["specific error", "other error"])
    errors.assert_clean()


def test_an_overlapping_declaration_does_not_absorb_a_third_hit() -> None:
    errors = BrowserErrors()
    errors.expect("console", "error")
    errors.expect("console", "specific error")
    errors.console.extend(["specific error", "other error", "third error"])
    assert errors.unexpected() == ["console error: third error"]


def test_unbounded_and_exact_overlapping_expectations_share_hits_optimally() -> None:
    errors = BrowserErrors()
    errors.expect("console", "a", at_least=1)
    errors.expect("console", "b")
    errors.console.extend(["ab", "a", "b"])
    errors.assert_clean()


@pytest.mark.parametrize("count", ["times=2", "at_least=1"])
def test_declared_counts_allow_repeated_errors(count: str) -> None:
    errors = BrowserErrors()
    if count == "times=2":
        errors.expect("console", "repeat", times=2)
    else:
        errors.expect("console", "repeat", at_least=1)
    errors.console.extend(["repeat", "repeat"])
    errors.assert_clean()
    errors.assert_clean()  # Checks must not consume the declarations themselves.


def test_an_exact_count_rejects_a_further_repeat() -> None:
    errors = BrowserErrors()
    errors.expect("console", "repeat", times=2)
    errors.console.extend(["repeat"] * 3)
    assert errors.unexpected() == ["console error: repeat"]
