"""Detect the characteristic washed-out e-ink reference regression."""

from pathlib import Path

import pytest
from PIL import Image

from scripts.check_eink_palette import check_image

SNAPSHOTS = Path(__file__).resolve().parents[1] / "tests_e2e/snapshots"


def test_tinted_image_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "tinted.png"
    Image.new("RGB", (40, 40), (239, 239, 239)).save(path)
    with pytest.raises(AssertionError, match=r"tinted\.png.*100\.0%"):
        check_image(path)


def test_reference_palettes() -> None:
    images = sorted(SNAPSHOTS.glob("*-e-ink-*.png"))
    assert images
    for path in images:
        check_image(path)
