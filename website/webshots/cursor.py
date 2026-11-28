"""Recording-only synthetic cursor, installed before dashboard navigation."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from playwright.sync_api import Locator, Page


_SCRIPT = r"""
(() => {
  let cursor, ring;
  const style = (element, values) => Object.assign(element.style, values);
  function mount() {
    if (cursor && cursor.isConnected) return;
    cursor = document.createElement('div');
    cursor.dataset.webshotsCursor = '';
    style(cursor, {position: 'fixed', left: '0', top: '0', zIndex: '2147483647',
      pointerEvents: 'none', display: 'none', width: '24px', height: '30px'});
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('width', '24'); svg.setAttribute('height', '30');
    svg.setAttribute('viewBox', '0 0 24 30');
    const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
    path.setAttribute('d', 'M2 1 L2 23 L8 17 L13 28 L17 26 L12 15 L21 15 Z');
    path.setAttribute('fill', 'white'); path.setAttribute('stroke', '#17212b');
    path.setAttribute('stroke-width', '2');
    svg.appendChild(path); cursor.appendChild(svg);
    ring = document.createElement('div'); ring.dataset.webshotsRing = '';
    style(ring, {position: 'fixed', left: '0', top: '0', zIndex: '2147483646',
      pointerEvents: 'none', display: 'none', width: '32px', height: '32px',
      border: '3px solid #ef6a31', borderRadius: '50%', boxSizing: 'border-box'});
    document.documentElement.append(ring, cursor);
  }
  window.__webshotsCursor = {
    move(x, y, visible) {
      mount();
      cursor.style.display = visible ? 'block' : 'none';
      const zoom = parseFloat(getComputedStyle(document.documentElement).zoom) || 1;
      cursor.style.transform = `translate(${x / zoom}px, ${y / zoom}px)`;
      if (!visible) ring.style.display = 'none';
    },
    click(x, y) {
      mount();
      const zoom = parseFloat(getComputedStyle(document.documentElement).zoom) || 1;
      ring.style.transform = `translate(${x / zoom - 16}px, ${y / zoom - 16}px)`;
      ring.style.display = 'block';
      clearTimeout(window.__webshotsRingTimer);
      window.__webshotsRingTimer = setTimeout(() => { ring.style.display = 'none'; }, 400);
    }
  };
})();
"""


class Cursor:
    """Drive the visual cursor independently of Playwright's real pointer.

    ``wait`` takes milliseconds and can advance a recorder's logical clock.
    Call ``ready`` before the first navigation, only for a real recording.
    """

    def __init__(
        self,
        wait: Callable[[float], None] | None = None,
        capture_click: Callable[[], None] | None = None,
    ) -> None:
        self._page: Page | None = None
        self._wait = wait
        self._capture_click = capture_click
        self._position: tuple[float, float] | None = None

    def ready(self, page: Page) -> None:
        self._page = page
        page.add_init_script(_SCRIPT)
        page.evaluate(_SCRIPT)

    def hide(self) -> None:
        if self._page is None:
            raise RuntimeError("cursor is not ready")
        self._page.evaluate("() => window.__webshotsCursor.move(0, 0, false)")

    @contextmanager
    def hidden(self) -> Iterator[None]:
        """Exclude overlays from a still without changing their recording state."""
        if self._page is None:
            raise RuntimeError("cursor is not ready")
        elements = self._page.locator("[data-webshots-cursor], [data-webshots-ring]")
        visibility = elements.evaluate_all(
            "els => els.map(el => {const v = el.style.visibility; "
            "el.style.visibility = 'hidden'; return v;})"
        )
        try:
            yield
        finally:
            elements.evaluate_all(
                "(els, values) => els.forEach((el, i) => el.style.visibility = values[i])",
                visibility,
            )

    def before_target(self, target: Locator, kind: str, visible: bool = True) -> None:
        if self._page is None:
            raise RuntimeError("cursor is not ready")
        target.scroll_into_view_if_needed()
        box = target.bounding_box()
        if box is None:
            raise ValueError("cursor target is not visible")
        x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
        viewport = self._page.viewport_size
        start = self._position or (
            (viewport["width"] / 2, viewport["height"] / 2) if viewport else (0, 0)
        )
        wait = self._wait or self._page.wait_for_timeout
        if visible:
            for i in range(1, 19):
                t = i / 18
                t = t * t * (3 - 2 * t)
                point = [start[0] + (x - start[0]) * t, start[1] + (y - start[1]) * t, True]
                self._page.evaluate("p => window.__webshotsCursor.move(...p)", point)
                wait(20)
        else:
            self._page.evaluate("p => window.__webshotsCursor.move(...p)", [x, y, False])
        self._position = (x, y)
        if visible and kind == "click":
            self._page.evaluate("p => window.__webshotsCursor.click(...p)", [x, y])
            if self._capture_click is not None:
                self._capture_click()
