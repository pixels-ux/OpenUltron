"""The Ultron menu-bar icon, as its own process on macOS.

Tk and pystray cannot share one process on a Mac: both want the application
event loop and Tk crashes when pystray's NSApplication is created first. The
desktop app therefore starts this file as a child process, and the two talk
through two small files:

- ``tray_state.json`` (desktop -> tray): state, tooltip, menu ticks, microphones
- ``tray_cmd.json`` (tray -> desktop): the menu item the user clicked

Windows keeps its normal in-process tray; nothing here runs there.
"""

from __future__ import annotations

import json
import threading
import time

import pystray
from PIL import Image, ImageDraw
from pystray import MenuItem as Item

from ultron.core.paths import get_config_dir
from ultron.power_mode import (
    CHOICES,
    DEFAULT_MODE,
    LABELS,
    normalize_choice,
    profile,
)

HOME = get_config_dir()
STATE = HOME / "tray_state.json"
CMD = HOME / "tray_cmd.json"

COLORS = {
    "idle": (255, 40, 30),
    "follow": (255, 90, 40),
    "hearing": (255, 70, 50),
    "thinking": (255, 150, 30),
    "speaking": (255, 30, 20),
    "paused": (110, 110, 110),
    "error": (180, 0, 200),
    "starting": (110, 110, 110),
}
TIPS = {
    "idle": 'Ultron: say "Ultron"',
    "follow": "Ultron: listening for your follow-up",
    "hearing": "Ultron: hearing you",
    "thinking": "Ultron: thinking",
    "speaking": "Ultron: speaking",
    "paused": "Ultron: microphone off",
    "error": "Ultron: microphone problem (see desktop.log)",
    "starting": "Ultron: starting up",
}


def _state() -> dict:
    try:
        return json.loads(STATE.read_text())
    except (OSError, ValueError):
        return {}


def _send(cmd: str, **data) -> None:
    data.update({"cmd": cmd, "ts": time.time()})
    try:
        CMD.write_text(json.dumps(data))
    except OSError:
        pass


def _image(rgb) -> Image.Image:
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((4, 4, 60, 60), outline=rgb + (255,), width=6)
    d.ellipse((22, 22, 42, 42), fill=rgb + (255,))
    return img


def _flag(key: str):
    return lambda _item: bool(_state().get(key))


def _is_mic(name: str):
    return lambda _item: _state().get("mic", "") == name


def _menu_items():
    """The menu as (title, command, payload). Shared with the AppKit orb menu."""
    state = _state()
    items = [
        ("Open Ultron", "open", {}),
        ("Floating widget", "toggle_widget", {}),
        ('Listening ("Ultron")', "toggle", {"key": "listening"}),
        ("Private voice (offline, robotic)", "toggle", {"key": "private_voice"}),
        ("Text input", "text_input", {}),
        ("Transparent orb", "toggle", {"key": "transparent_orb"}),
        ("Meeting mode (text only)", "toggle", {"key": "meeting_mode"}),
    ]
    for name in state.get("mics", []):
        items.append((f"Microphone: {name}", "mic", {"name": name}))
    items += [
        (state.get("start_label", "Start at login"), "autostart", {}),
        ("-", "", {}),
        ("Quit Ultron", "quit", {}),
    ]
    return items


def _menu():
    mics = [
        Item(
            name,
            lambda *_a, n=name: _send("mic", name=n),
            checked=_is_mic(name),
            radio=True,
        )
        for name in _state().get("mics", [])
    ]
    return pystray.Menu(
        Item("Open Ultron", lambda *_: _send("open"), default=True),
        Item(
            "Floating widget",
            lambda *_: _send("toggle_widget"),
            checked=_flag("widget"),
        ),
        Item(
            'Listening ("Ultron")',
            lambda *_: _send("toggle", key="listening"),
            checked=_flag("listening"),
        ),
        Item(
            "Private voice (offline, robotic)",
            lambda *_: _send("toggle", key="private_voice"),
            checked=_flag("private_voice"),
        ),
        Item("Text input", lambda *_: _open_text_input()),
        Item(
            "Transparent orb",
            lambda *_: _send("toggle", key="transparent_orb"),
            checked=_flag("transparent_orb"),
        ),
        Item(
            "Meeting mode (text only)",
            lambda *_: _send("toggle", key="meeting_mode"),
            checked=_flag("meeting_mode"),
        ),
        Item("Microphone", pystray.Menu(*mics) if mics else pystray.Menu()),
        Item(
            "Power mode",
            pystray.Menu(
                *[
                    Item(
                        LABELS[choice],
                        lambda *_, c=choice: _send("power_mode", mode=c),
                        checked=lambda _i, c=choice: (
                            normalize_choice(_state().get("power_choice")) == c
                        ),
                        radio=True,
                    )
                    for choice in CHOICES
                ]
            ),
        ),
        Item(
            _state().get("start_label", "Start at login"),
            lambda *_: _send("autostart"),
            checked=_flag("autostart"),
        ),
        pystray.Menu.SEPARATOR,
        Item("Quit Ultron", lambda *_: _send("quit")),
    )


_HOTKEY_MONITORS: list = []


def _open_text_input() -> None:
    try:
        from ultron.ultron_orb import show_text_input

        show_text_input()
    except Exception:
        import traceback

        traceback.print_exc()


def _start_hotkey() -> None:
    """Cmd+Shift+Space: voice mode. Cmd+Shift+U: text input box."""
    global _HOTKEY_MONITORS
    try:
        from AppKit import NSEvent

        try:
            from AppKit import NSEventMaskKeyDown as key_mask
            from AppKit import NSEventModifierFlagCommand as cmd_mask
            from AppKit import NSEventModifierFlagShift as shift_mask
        except ImportError:
            from AppKit import NSCommandKeyMask as cmd_mask
            from AppKit import NSKeyDownMask as key_mask
            from AppKit import NSShiftKeyMask as shift_mask
    except Exception:
        return

    def on_key(event) -> None:
        mods = event.modifierFlags() & (cmd_mask | shift_mask)
        if mods != (cmd_mask | shift_mask):
            return
        code = event.keyCode()
        if code == 49:
            _send("speaking_mode")
        elif code == 32:  # U
            _open_text_input()

    def on_local_key(event):
        on_key(event)
        return event

    try:
        global_mon = NSEvent.addGlobalMonitorForEventsMatchingMask_handler_(
            key_mask, on_key
        )
        local_mon = NSEvent.addLocalMonitorForEventsMatchingMask_handler_(
            key_mask, on_local_key
        )
        _HOTKEY_MONITORS = [m for m in (global_mon, local_mon) if m is not None]
    except Exception:
        pass


def _follow(icon: pystray.Icon) -> None:
    """Keep the icon and tooltip in step with the desktop app."""
    previous = None
    while True:
        state = _state()
        name = state.get("state") or "starting"
        tip = state.get("tip") or TIPS.get(name, "Ultron")
        if (name, tip) != previous:
            previous = (name, tip)
            try:
                icon.icon = _image(COLORS.get(name, COLORS["starting"]))
                icon.title = tip
            except Exception:  # the icon may be going away; keep trying
                pass
        time.sleep(
            float(profile(state.get("power_mode", DEFAULT_MODE))["tray_follow_s"])
        )


def main() -> None:
    state = _state()
    try:
        # The orb needs the shared NSApplication, so create it before the
        # window and before pystray starts the loop.
        from AppKit import NSApplication

        NSApplication.sharedApplication()
        _start_hotkey()
        from ultron.ultron_orb import start as start_orb

        start_orb()
    except Exception:  # the tray still works without the orb
        import traceback

        traceback.print_exc()
    name = state.get("state") or "starting"
    icon = pystray.Icon(
        "ultron",
        _image(COLORS.get(name, COLORS["starting"])),
        state.get("tip") or TIPS.get(name, "Ultron"),
        _menu(),
    )
    threading.Thread(target=_follow, args=(icon,), daemon=True).start()
    icon.run()


if __name__ == "__main__":
    main()
