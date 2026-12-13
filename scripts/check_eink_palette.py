"""Detect the known grey-tint regression in e-ink references."""

from pathlib import Path

from PIL import Image


def check_image(path: Path) -> None:
    with Image.open(path) as image:
        rgb = image.convert("RGB")
        colors = rgb.getcolors(rgb.width * rgb.height)
        assert colors is not None
        tinted = sum(count for count, color in colors if color in ((15, 15, 15), (239, 239, 239)))
        share = tinted / (rgb.width * rgb.height)
    assert share < 0.02, f"{path}: tinted grey pixels {share:.1%}"
