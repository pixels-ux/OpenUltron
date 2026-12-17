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
import logging
import threading
import time

import objc
from AppKit import (
    NSAppearance,
    NSAppearanceNameVibrantDark,
    NSBackingStoreBuffered,
    NSButton,
    NSColor,
    NSEvent,
    NSFloatingWindowLevel,
    NSFont,
    NSImage,
    NSImageScaleProportionallyUpOrDown,
    NSImageView,
    NSMakePoint,
    NSMakeRect,
    NSMenu,
    NSMenuItem,
    NSMomentaryChangeButton,
    NSPanel,
    NSScreen,
    NSTextAlignmentLeft,
    NSTextField,
    NSView,
    NSWindowStyleMaskBorderless,
    NSWindowStyleMaskNonactivatingPanel,
)
from Foundation import NSData, NSMakeSize, NSObject, NSTimer
from PIL import Image

from ultron.core.paths import get_config_dir
from ultron.orb_render import (
    EDGE_SIZE,
    EDGE_SLIVER,
    ORB_ACTIVE,
    ORB_COLORS,
    edge_frames,
    orb_frames,
)

CMD = get_config_dir() / "tray_cmd.json"
STATE = get_config_dir() / "tray_state.json"

SIZE = 96
FRAME_MS = 0.07

log = logging.getLogger(__name__)
_STATES = (
    "idle",
    "starting",
    "paused",
    "hearing",
    "speaking",
    "thinking",
    "follow",
    "error",
)
_RENDER_LOCK = threading.Lock()
_PIL_ORB: dict[str, list[Image.Image]] = {}
_PIL_EDGE: dict[str, list[Image.Image]] = {}
_RENDER_STARTED = False


def _start_render() -> None:
    """Render all looks off the AppKit thread so state changes never freeze the orb."""
    global _RENDER_STARTED
    if _RENDER_STARTED:
        return
    _RENDER_STARTED = True

    def work() -> None:
        for state in _STATES:
            rgb = ORB_COLORS.get(state, ORB_COLORS["idle"])
            orb_state_frames = None
            edge_state_frames = None
            try:
                orb_state_frames = orb_frames(rgb, SIZE, active=state in ORB_ACTIVE)
            except Exception:
                log.warning("Orb frames failed for %s", state, exc_info=True)
            try:
                edge_state_frames = edge_frames(
                    rgb, EDGE_SIZE, active=state in ORB_ACTIVE
                )
            except Exception:
                log.warning("Edge frames failed for %s", state, exc_info=True)
            with _RENDER_LOCK:
                if orb_state_frames is not None:
                    _PIL_ORB[state] = orb_state_frames
                if edge_state_frames is not None:
                    _PIL_EDGE[state] = edge_state_frames

    threading.Thread(target=work, daemon=True, name="ultron-orb-render").start()


def _cached(cache: dict[str, list[Image.Image]], state: str):
    key = state if state in _STATES else "idle"
    with _RENDER_LOCK:
        return cache.get(key)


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


# Hover actions: label shown in the panel, then the prompt sent to Ultron.
QUICK_ACTIONS = (
    ("Where am I?", "What am I looking at right now?"),
    ("What time is it?", "What time is it?"),
    ("Play / pause music", "Pause the music"),
    ("Mute sound", "Mute the sound"),
    ("Volume up", "Turn the volume up"),
    ("Volume down", "Turn the volume down"),
    ("Lock screen", "Lock my screen"),
    ("Hide orb", ""),
)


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


class _EdgeView(NSImageView):
    """Handles click and right-click on the edge handle."""

    def mouseDown_(self, event):
        _send("open")

    def rightMouseDown_(self, event):
        NSMenu.popUpContextMenu_withEvent_forView_(_menu(), event, self)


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


class HoverPanel:
    """Small quick-action card shown while the pointer rests on the orb."""

    def __init__(self) -> None:
        self.width = 214
        self.row_h = 30
        self.title_h = 24
        self.pad = 8
        self._size = (
            self.width,
            self.pad * 2 + self.title_h + len(QUICK_ACTIONS) * self.row_h,
        )
        width, height = self._size
        self.panel = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, width, height),
            NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel,
            NSBackingStoreBuffered,
            False,
        )
        self.panel.setAppearance_(
            NSAppearance.appearanceNamed_(NSAppearanceNameVibrantDark)
        )
        self.panel.setOpaque_(False)
        self.panel.setBackgroundColor_(NSColor.clearColor())
        self.panel.setHasShadow_(True)
        self.panel.setLevel_(NSFloatingWindowLevel)
        self.panel.setCollectionBehavior_(1 | 16)  # all spaces, stationary
        view = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, width, height))
        view.setWantsLayer_(True)
        layer = view.layer()
        layer.setBackgroundColor_(
            NSColor.colorWithCalibratedRed_green_blue_alpha_(
                0.08, 0.08, 0.10, 0.93
            ).CGColor()
        )
        layer.setCornerRadius_(12.0)
        layer.setBorderWidth_(1.0)
        layer.setBorderColor_(
            NSColor.colorWithCalibratedWhite_alpha_(1.0, 0.12).CGColor()
        )
        self.panel.setContentView_(view)

        title = NSTextField.alloc().initWithFrame_(
            NSMakeRect(12, height - self.pad - 18, width - 24, 18)
        )
        title.setStringValue_("Quick actions")
        title.setBezeled_(False)
        title.setDrawsBackground_(False)
        title.setEditable_(False)
        title.setSelectable_(False)
        title.setFont_(NSFont.boldSystemFontOfSize_(11))
        title.setTextColor_(NSColor.colorWithCalibratedWhite_alpha_(1.0, 0.55))
        view.addSubview_(title)

        self.target = _MenuTarget.alloc().initWithHandler_(self._activate)
        y = height - self.pad - self.title_h
        for label, _prompt in QUICK_ACTIONS:
            y -= self.row_h
            btn = NSButton.alloc().initWithFrame_(
                NSMakeRect(6, y, width - 12, self.row_h)
            )
            btn.setTitle_(label)
            btn.setBordered_(False)
            btn.setAlignment_(NSTextAlignmentLeft)
            btn.setFont_(NSFont.systemFontOfSize_(13))
            btn.setButtonType_(NSMomentaryChangeButton)
            btn.setTarget_(self.target)
            btn.setAction_("fire:")
            view.addSubview_(btn)
        self.visible = False

    def _activate(self, title: str) -> None:
        for label, prompt in QUICK_ACTIONS:
            if label == title:
                if prompt:
                    _send("ask", text=prompt)
                else:
                    _send("toggle_widget")
                break
        self.hide()

    def show_at(self, orb_frame) -> None:
        screen = NSScreen.mainScreen().visibleFrame()
        width, height = self._size
        x = orb_frame.origin.x - width - 10
        if x < screen.origin.x + 4:
            x = orb_frame.origin.x + orb_frame.size.width + 10
        y = orb_frame.origin.y + (orb_frame.size.height - height) / 2
        y = max(
            screen.origin.y + 4,
            min(y, screen.origin.y + screen.size.height - height - 4),
        )
        self.panel.setFrameOrigin_(NSMakePoint(x, y))
        if not self.visible:
            self.visible = True
            self.panel.orderFrontRegardless()

    def contains(self, point) -> bool:
        if not self.visible:
            return False
        frame = self.panel.frame()
        return (
            frame.origin.x <= point.x <= frame.origin.x + frame.size.width
            and frame.origin.y <= point.y <= frame.origin.y + frame.size.height
        )

    def hide(self) -> None:
        if self.visible:
            self.visible = False
            self.panel.orderOut_(None)


class Orb:
    def __init__(self) -> None:
        state = _state()
        name = state.get("state") or "starting"
        self.frames: dict[str, list[NSImage]] = {}
        _start_render()
        w = h = SIZE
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
        self.panel.setContentView_(view)
        self.view = view
        self.state = name
        self._state: dict = state
        self.tick = 0
        self.visible = False
        self.edge = EdgeTab()
        self.hover = HoverPanel()
        self._hover_since = 0.0
        self._leave_since = 0.0
        NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
            FRAME_MS, self, "tick:", None, True
        )

    def _frames(self, name: str) -> list[NSImage] | None:
        key = name if name in _STATES else "idle"
        frames = self.frames.get(key)
        if frames is not None:
            return frames
        pil = _cached(_PIL_ORB, key)
        if pil is None:
            return self.frames.get("idle")
        frames = [_nsimage(frame) for frame in pil]
        self.frames[key] = frames
        return frames

    def tick_(self, _timer) -> None:
        self.tick += 1
        # Read the state file about twice a second, not on every frame.
        if self.tick % 7 == 0:
            self._state = _state()
        state = self._state
        name = state.get("state") or "starting"
        visible = state.get("widget", True)
        if not visible:
            if self.visible:
                self.visible = False
                self.panel.orderOut_(None)
            self.hover.hide()
            self.edge.show(name)
            return
        self.edge.hide()
        frames = self._frames(name)
        if not frames:
            return
        if not self.visible:
            self.visible = True
            self.panel.orderFrontRegardless()
        self.state = name
        i = self.tick if name in ORB_ACTIVE else self.tick // 2
        self.view.setImage_(frames[i % len(frames)])
        self._update_hover()

    def _update_hover(self) -> None:
        mouse = NSEvent.mouseLocation()
        frame = self.panel.frame()
        over_orb = (
            frame.origin.x <= mouse.x <= frame.origin.x + frame.size.width
            and frame.origin.y <= mouse.y <= frame.origin.y + frame.size.height
        )
        over_panel = self.hover.contains(mouse)
        now = time.monotonic()
        if over_orb or over_panel:
            self._leave_since = 0.0
            if self.hover.visible:
                if over_orb:
                    self.hover.show_at(frame)
                return
            if not self._hover_since:
                self._hover_since = now
                return
            if now - self._hover_since >= 0.35:
                self.hover.show_at(frame)
            return
        self._hover_since = 0.0
        if self.hover.visible:
            if not self._leave_since:
                self._leave_since = now
            elif now - self._leave_since >= 0.35:
                self.hover.hide()
                self._leave_since = 0.0


class EdgeTab:
    """Small glowing handle at the right edge while the orb is hidden."""

    def __init__(self) -> None:
        screen = NSScreen.mainScreen().frame()
        self.right = screen.origin.x + screen.size.width
        self.y = screen.origin.y + screen.size.height * 0.45
        rect = NSMakeRect(self.right - EDGE_SIZE, self.y, EDGE_SIZE, EDGE_SIZE)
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
        self.view = _EdgeView.alloc().initWithFrame_(
            NSMakeRect(0, 0, EDGE_SIZE, EDGE_SIZE)
        )
        self.view.setImageScaling_(NSImageScaleProportionallyUpOrDown)
        self.panel.setContentView_(self.view)
        self.frames: dict[str, list[NSImage]] = {}
        self.tick = 0
        self.open = 0.0
        self.visible = False

    def _frames(self, name: str) -> list[NSImage] | None:
        key = name if name in _STATES else "idle"
        frames = self.frames.get(key)
        if frames is not None:
            return frames
        pil = _cached(_PIL_EDGE, key)
        if pil is None:
            return self.frames.get("idle")
        frames = [_nsimage(frame) for frame in pil]
        self.frames[key] = frames
        return frames

    def show(self, name: str) -> None:
        self.tick += 1
        frames = self._frames(name)
        if not frames:
            return
        active = name in ORB_ACTIVE
        i = self.tick if active else self.tick // 2
        self.view.setImage_(frames[i % len(frames)])
        if not self.visible:
            self.visible = True
            self.panel.orderFrontRegardless()
        # Slide out when the pointer comes near the handle, ease back when it leaves.
        mouse = NSEvent.mouseLocation()
        base = self.y + EDGE_SIZE / 2
        hot = mouse.x > self.right - EDGE_SIZE - 28 and abs(mouse.y - base) < EDGE_SIZE
        self.open += ((1.0 if hot else 0.0) - self.open) * 0.25
        x = (self.right - EDGE_SLIVER) + (
            (self.right - EDGE_SIZE - 6) - (self.right - EDGE_SLIVER)
        ) * self.open
        self.panel.setFrameOrigin_(NSMakePoint(x, self.y))

    def hide(self) -> None:
        if self.visible:
            self.visible = False
            self.open = 0.0
            self.panel.orderOut_(None)


_orb: Orb | None = None


def start() -> Orb:
    global _orb
    _orb = Orb()
    return _orb
