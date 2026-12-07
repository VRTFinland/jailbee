"""The terminal dashboard's overlay union and the ``!`` command line state."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Literal

from jailbee.dashboard import accounts as da
from jailbee.dashboard.egress import (
    EgressState,
)
from jailbee.dashboard.outbox import OutboxState
from jailbee.dashboard.overlays import (
    Picker,
    TextPrompt,
)
from jailbee.dashboard.settings import (
    SettingsState,
)
from jailbee.dashboard.tui.menu_state import GlobalMenuState, MenuState, RepoMenuState


# What occupies the active overlay slot. Notifications can temporarily cover it.
@dataclass(frozen=True)
class CommandState:
    """The ``!`` command line is open; its text and completions live in `CommandBox`."""


@dataclass(frozen=True)
class MenuPicker(Picker):
    """The live rows of a container menu level, with the original level behind it."""

    parent: MenuState | None = None  # None when opened directly from the table
    path: str = ""

    @classmethod
    def from_picker(cls, picker: Picker, parent: MenuState | None, path: str) -> MenuPicker:
        return cls(
            picker.purpose,
            picker.title,
            picker.entries,
            picker.target,
            picker.carry,
            picker.back,
            picker.detail,
            picker.start_index,
            parent,
            path,
        )


Overlay = (
    MenuState
    | RepoMenuState
    | GlobalMenuState
    | EgressState
    | SettingsState
    | CommandState
    | TextPrompt
    | Picker
    | da.AccountsState
    | OutboxState
    | Literal["help"]
)


def _egress_panel(overlay: Overlay | None) -> EgressState | None:
    """The Egress panel on screen: itself, or the one behind its question."""
    if isinstance(overlay, EgressState):
        return overlay
    if isinstance(overlay, (TextPrompt, Picker)) and isinstance(overlay.back, EgressState):
        return overlay.back
    return None


def _with_egress_panel(overlay: Overlay | None, panel: EgressState) -> Overlay | None:
    """``overlay`` with the Egress panel it shows (or sits over) swapped for ``panel``."""
    if isinstance(overlay, EgressState):
        return panel
    if isinstance(overlay, (TextPrompt, Picker)):
        return replace(overlay, back=panel)
    return overlay


@dataclass(frozen=True)
class NativeState:
    """What an open native overlay shows now: its cursor, a menu's level, settings' tab.

    Read by the tests and the PTY rig; the session never sees it.
    """

    kind: str
    cursor: int | None
    level: str | None = None
    tab: str | None = None
    text: str | None = None
    error: str | None = None
    matches: tuple[str, ...] = ()


def overlay_key(overlay: Overlay | None) -> tuple[object, ...] | None:
    """Which overlay this is, ignoring its data and initial cursor.

    The frame keeps a mounted box while the key is unchanged (new data goes to
    `OverlayBox.show`), so a tick that rebuilds a panel's rows never resets the
    cursor; a box's message is acted on only while its key is still the open one.
    """
    if overlay is None:
        return None
    if isinstance(overlay, GlobalMenuState):
        return ("global-menu",)
    if overlay == "help":
        return ("help",)
    if isinstance(overlay, MenuState):
        return ("menu", overlay.container)
    if isinstance(overlay, RepoMenuState):
        return ("repo-menu", overlay.repo)
    if isinstance(overlay, Picker):
        # The queue list's rows change with every output chunk: the box is kept
        # and `PickerBox.show` follows the cursor's entry by value.
        if overlay.purpose == "queue":
            return ("picker", overlay.purpose, overlay.target, overlay.title, overlay.detail)
        return ("picker", overlay.purpose, overlay.target, overlay.title, overlay.entries)
    if isinstance(overlay, SettingsState):
        return ("settings",)
    if isinstance(overlay, EgressState):
        return ("egress", overlay.prefix, overlay.container)
    if isinstance(overlay, da.AccountsState):
        return ("accounts", overlay.prefix)
    if isinstance(overlay, OutboxState):
        return ("outbox", overlay.prefix, overlay.scope_name)
    if isinstance(overlay, TextPrompt):
        return ("prompt", overlay.purpose, overlay.target)
    return ("command",)
