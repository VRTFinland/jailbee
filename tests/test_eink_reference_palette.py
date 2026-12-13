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


def test_mid_gray_and_small_flat_tint(tmp_path: Path) -> None:
    path = tmp_path / "gray.png"
    image = Image.new("RGB", (100, 100), "white")
    for x in range(3):
        for y in range(100):
            image.putpixel((x, y), (127, 127, 127))
    image.save(path)
    with pytest.raises(AssertionError):
        check_image(path)
    image = Image.new("RGB", (100, 100), (240, 230, 210))
    image.save(path)
    check_image(path)


def test_committed_reference_blobs(tmp_path: Path) -> None:
    import subprocess

    root = SNAPSHOTS.parents[1]
    paths = subprocess.check_output(
        ["git", "ls-files", "tests_e2e/snapshots/*-e-ink-*.png"], cwd=root, text=True
    ).splitlines()
    assert paths
    image = tmp_path / "blob.png"
    for path in paths:
        image.write_bytes(subprocess.check_output(["git", "show", f"HEAD:{path}"], cwd=root))
        check_image(image)
