"""Placement through the browser's production action-menu path."""

from tests.test_web_menu_layout import menus_for
from tests.web_fakes import container, repo_group


def test_browser_container_views_and_ancestors_are_placed() -> None:
    group = repo_group(
        "alpha",
        container("alpha-one", repo_dir="/repo"),
        container("alpha-two", state="Stopped", repo_dir="/repo"),
    )
    menus = menus_for(group)["containers"]
    running = menus["alpha-one"]
    stopped = menus["alpha-two"]
    assert [(item["label"], item.get("hotkey")) for item in running[:2]] == [
        ("Files", "F"),
        ("Sessions", None),
    ]
    assert [item["label"] for item in running[-2:]] == ["Repository", "Global"]
    files = next(item for item in stopped if item["label"] == "Files")
    assert files["disabled"] and files["reason"]
    assert files["view"] == "files"
