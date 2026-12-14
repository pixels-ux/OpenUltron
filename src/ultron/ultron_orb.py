"""The floating orb on macOS, drawn with AppKit.

Tk 9 on this Mac cannot make a see-through window: three variants (transparent
colour, transparent attribute, bare window) all showed an opaque box. AppKit
can, so the orb is an NSPanel with a clear background, drawn from the same
frames as Windows (``orb_frames``), with the same colours, sizes and clicks.

It runs inside the tray process, which already owns the application loop.
"""

from __future__ import annotations

import io
import json
import time

import objc
from AppKit import (
    NSBackingStoreBuffered,
    NSColor,
    NSEvent,
    NSFloatingWindowLevel,
    NSImage,
    NSImageScaleProportionallyUpOrDown,
    NSImageView,
    NSMakePoint,
    NSMakeRect,
    NSMenu,
    NSMenuItem,
    NSPanel,
    NSScreen,
    NSWindowStyleMaskBorderless,
    NSWindowStyleMaskNonactivatingPanel,
)
from Foundation import NSData, NSMakeSize, NSObject, NSTimer
from PIL import Image, ImageDraw, ImageFont

from ultron.core.paths import get_config_dir

CMD = get_config_dir() / "tray_cmd.json"
STATE = get_config_dir() / "tray_state.json"

SIZE = 96
FRAME_MS = 0.07


def _send(cmd: str, **data) -> None:
    data.update({"cmd": cmd, "ts": time.time()})
    try:
        CMD.write_text(json.dumps(data))
    except OSError:
        pass


def _state() -> dict:
    try:
        return json.loads(STATE.read_text())
    except (OSError, ValueError):
        return {}


def _font(size: int):
    for path in (
        "/System/Library/Fonts/Helvetica.ttc",
        "/System/Library/Fonts/SFNS.ttf",
    ):
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _labelled(frame: Image.Image) -> Image.Image:
    """Paint "ULTRON" under the orb, the same label as on Windows."""
    label_h = round(SIZE * 0.3)
    out = Image.new("RGBA", (SIZE, SIZE + label_h), (0, 0, 0, 0))
    out.paste(frame, (0, 0), frame)
    draw = ImageDraw.Draw(out)
    font = _font(max(10, round(SIZE * 0.16)))
    box = draw.textbbox((0, 0), "ULTRON", font=font)
    x = (SIZE - (box[2] - box[0])) // 2
    y = SIZE + (label_h - (box[3] - box[1])) // 2 - 1
    draw.text((x + 1, y + 1), "ULTRON", font=font, fill=(26, 2, 2, 255))
    draw.text((x, y), "ULTRON", font=font, fill=(255, 59, 46, 255))
    return out


def _nsimage(frame: Image.Image) -> NSImage:
    buf = io.BytesIO()
    frame.save(buf, "PNG")
    data = buf.getvalue()
    nsdata = NSData.dataWithBytes_length_(data, len(data))
    image = NSImage.alloc().initWithData_(nsdata)
    image.setSize_(NSMakeSize(frame.width, frame.height))
    return image


class _MenuTarget(NSObject):
    def initWithHandler_(self, handler):
        self = objc.super(_MenuTarget, self).init()
        self._handler = handler
        return self

    def fire_(self, sender):
        self._handler(sender.title())


class _OrbView(NSImageView):
    """Handles drag, click and right-click on the orb."""

    def mouseDown_(self, event):
        self._start = NSEvent.mouseLocation()
        self._origin = self.window().frame().origin
        self._moved = False

    def mouseDragged_(self, event):
        now = NSEvent.mouseLocation()
        dx = now.x - self._start.x
        dy = now.y - self._start.y
        if abs(dx) + abs(dy) > 3:
            self._moved = True
            self.window().setFrameOrigin_(
                NSMakePoint(self._origin.x + dx, self._origin.y + dy)
            )

    def mouseUp_(self, event):
        if not getattr(self, "_moved", False):
            _send("open")
            return
        origin = self.window().frame().origin
        screen = NSScreen.mainScreen().frame().size.height
        _send("move", pos=[round(origin.x), round(screen - origin.y - self._height)])

    def rightMouseDown_(self, event):
        menu = _menu()
        NSMenu.popUpContextMenu_withEvent_forView_(menu, event, self)


def _menu() -> NSMenu:
    menu = NSMenu.alloc().init()
    target = _MenuTarget.alloc().initWithHandler_(lambda title: _send(*_pick(title)))
    for title, _command, _payload in _items():
        if title == "-":
            menu.addItem_(NSMenuItem.separatorItem())
            continue
        item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
            title, "fire:", ""
        )
        item.setTarget_(target)
        menu.addItem_(item)
    return menu


def _items():
    from ultron.ultron_tray import _menu_items

    return _menu_items()


def _pick(title: str):
    for name, command, payload in _items():
        if name == title:
            return command, payload
    return "open", {}


class Orb:
    def __init__(self) -> None:
        state = _state()
        name = state.get("state") or "starting"
        self.frames: dict[str, list[NSImage]] = {}
        self._render(name)
        self._render("idle")
        w = SIZE
        h = SIZE + round(SIZE * 0.3)
        screen = NSScreen.mainScreen().frame()
        x, y = state.get("pos") or (screen.size.width - w - 24, 90)
        self._height = h
        rect = NSMakeRect(x, screen.size.height - y - h, w, h)
        self.panel = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            rect,
            NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel,
            NSBackingStoreBuffered,
            False,
        )
        self.panel.setOpaque_(False)
        self.panel.setBackgroundColor_(NSColor.clearColor())
        self.panel.setHasShadow_(False)
        self.panel.setLevel_(NSFloatingWindowLevel)
        self.panel.setCollectionBehavior_(1 | 16)  # all spaces, stationary
        view = _OrbView.alloc().initWithFrame_(NSMakeRect(0, 0, w, h))
        view.setImageScaling_(NSImageScaleProportionallyUpOrDown)
        view._height = h
        view.setImage_((self.frames.get(name) or self.frames["idle"])[0])
        self.panel.setContentView_(view)
        self.view = view
        self.panel.orderFrontRegardless()
        self.state = name
        self._state: dict = state
        self.tick = 0
        NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
            FRAME_MS, self, "tick:", None, True
        )

    def _render(self, name: str) -> None:
        if name in self.frames:
            return
        from ultron.ultron_desktop import UltronApp, Widget, orb_frames

        frames = []
        for frame in orb_frames(
            UltronApp.COLORS.get(name, UltronApp.COLORS["idle"]),
            SIZE,
            active=name in Widget.ACTIVE,
        ):
            frames.append(_nsimage(_labelled(frame)))
        self.frames[name] = frames

    def tick_(self, _timer) -> None:
        self.tick += 1
        # Read the state file about twice a second, not on every frame.
        if self.tick % 7 == 0:
            self._state = _state()
        state = self._state
        name = state.get("state") or "starting"
        visible = state.get("widget", True)
        if not visible:
            self.panel.orderOut_(None)
            return
        self.panel.orderFrontRegardless()
        if name != self.state:
            self.state = name
            try:
                self._render(name)
            except Exception:
                return
        frames = self.frames.get(name) or self.frames.get("idle")
        if frames:
            self.view.setImage_(frames[self.tick % len(frames)])


_orb: Orb | None = None


def start() -> Orb:
    global _orb
    _orb = Orb()
    return _orb
