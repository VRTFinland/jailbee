"""Gallery portal capture must not move fixed layers to document-space clips."""

import base64
from io import BytesIO

import pytest

pytest.importorskip("playwright.sync_api")
Image = pytest.importorskip("PIL.Image")

from tests_e2e.test_gallery_snapshots import capture_overlay  # noqa: E402


def png(colour, size, *, ink=True):
    from PIL import ImageDraw

    buffer = BytesIO()
    image = Image.new("RGB", size, colour)
    if ink:
        ImageDraw.Draw(image).rectangle((30, size[1] - 230, 100, size[1] - 220), fill="white")
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def test_overlay_capture_crops_visible_viewport_at_large_document_scroll(mocker):
    page, overlay = mocker.MagicMock(), mocker.MagicMock()
    overlay.bounding_box.return_value = {"x": 20, "y": 600, "width": 350, "height": 200}
    page.evaluate.return_value = {"x": 0, "y": 40000}
    page.viewport_size = {"width": 390, "height": 844}
    page.screenshot.return_value = png("blue", (390, 844))
    # Beyond-viewport CDP capture can crop the underlying document rather than
    # the fixed portal even when the locator's box has not changed.
    page.context.new_cdp_session.return_value.send.return_value = {
        "data": base64.b64encode(png("red", (350, 200))).decode()
    }

    with Image.open(BytesIO(capture_overlay(page, overlay))) as image:
        assert image.size == (350, 200)
        assert image.getpixel((175, 100)) == (0, 0, 255)


def test_overlay_capture_retries_unpainted_frame_and_never_accepts_blank(mocker):
    page, overlay = mocker.MagicMock(), mocker.MagicMock()
    overlay.bounding_box.return_value = {"x": 20, "y": 600, "width": 350, "height": 200}
    page.viewport_size = {"width": 390, "height": 844}
    blank = png("white", (390, 844), ink=False)
    page.screenshot.side_effect = [blank, png("blue", (390, 844))]
    with Image.open(BytesIO(capture_overlay(page, overlay))) as image:
        assert image.getpixel((175, 100)) == (0, 0, 255)
    page.screenshot.side_effect = None
    page.screenshot.return_value = blank
    with pytest.raises(pytest.fail.Exception, match="paint"):
        capture_overlay(page, overlay)


def test_overlay_capture_retries_when_placement_changes_during_capture(mocker):
    page, overlay = mocker.MagicMock(), mocker.MagicMock()
    before = {"x": 20, "y": 600, "width": 350, "height": 200}
    after = {"x": 20, "y": 500, "width": 350, "height": 200}
    overlay.bounding_box.side_effect = [before, after, after, after]
    page.evaluate.return_value = {"x": 0, "y": 40000}
    page.viewport_size = {"width": 390, "height": 844}
    page.screenshot.side_effect = [png("red", (390, 844)), png("blue", (390, 844))]
    page.context.new_cdp_session.return_value.send.return_value = {
        "data": base64.b64encode(png("red", (350, 200))).decode()
    }

    with Image.open(BytesIO(capture_overlay(page, overlay))) as image:
        assert image.size == (350, 200)
        assert image.getpixel((175, 100)) == (0, 0, 255)
