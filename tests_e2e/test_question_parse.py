"""Slight question-format deviations still offer answers in the real reader."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

from tests_e2e.server import E2EServer
from tests_e2e.test_answer_panel import open_questions, select_question


@pytest.mark.parametrize("dash", ["-", "–", "—"])  # noqa: RUF001 - Accepted header dashes.
def test_store_questions_offer_answers_without_title_colon(
    page: Page,
    make_server: Callable[..., E2EServer],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    dash: str,
) -> None:
    latest = (
        f"❓ **Q6** {dash} **Mikä build lähtee ensimmäisenä Storeen?** "
        "Paketti pitää joka tapauksessa rakentaa uudelleen...\n"
        "a) Nykyinen\nb) Uusi\n"
        f"❓ **Q7** {dash} **Entra ID Partner Centerissä**: Onko tili valmis?\n"
        "a) Kyllä\nb) Ei\n➡️ b"
    )
    open_questions(page, make_server, tmp_path, monkeypatch, latest=latest)
    panel = page.get_by_role("complementary", name="Answer questions")
    expect(panel.get_by_role("button", name="Show Q6 in conversation")).to_be_visible()
    panel.locator(".question-title").click()
    highlight = page.locator(".question-highlight")
    expect(highlight).to_contain_text("Paketti pitää joka tapauksessa rakentaa uudelleen")
    expect(highlight).not_to_contain_text("Entra ID")
    select_question(panel, 7)
    expect(panel.get_by_role("radio", name="b) Ei", exact=False)).to_be_checked()
    panel.locator(".question-title").click()
    expect(highlight).to_contain_text("Entra ID Partner Centerissä")
    expect(highlight).to_be_in_viewport()
