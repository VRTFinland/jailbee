"""Detect the known grey-tint regression in e-ink references."""

from pathlib import Path

from PIL import Image


def check_image(path: Path) -> None:
    with Image.open(path) as image:
        rgb = image.convert("RGB")
        colors = rgb.getcolors(rgb.width * rgb.height)
        assert colors is not None
        total = rgb.width * rgb.height
        # Ignore antialiasing bins below 0.5%; existing references peak at 1.086%,
        # while the historical washed-out regression reaches 3.04%.
        tinted = sum(
            count
            for count, (r, g, b) in colors
            if r == g == b and 13 <= r <= 242 and count / total >= 0.005
        )
        share = tinted / total
    assert share <= 0.02, f"{path}: tinted grey pixels {share:.1%}"
