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
    NSApplication,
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
    ORB_FADE_S,
    colors_for_mode,
    edge_frames,
    orb_frames,
)
from ultron.power_mode import (
    CHOICES,
    DEFAULT_MODE,
    LABELS,
    normalize_choice,
    normalize_mode,
    profile,
)
from ultron.quick_actions import SETTINGS_PROMPT, hover_actions

CMD = get_config_dir() / "tray_cmd.json"
STATE = get_config_dir() / "tray_state.json"

SIZE = 96
HOVER_DELAY = 0.35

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
_MENU_TARGETS: list[object] = []
_PIL_ORB: dict[tuple[str, str], list[Image.Image]] = {}
_PIL_EDGE: dict[tuple[str, str], list[Image.Image]] = {}
_RENDERED_MODES: set[str] = set()


def _render_key(mode: str, white: bool = False) -> str:
    return "white" if white else mode


def _start_render(mode: str, white: bool = False) -> None:
    """Render one colour set off the AppKit thread, only when first needed."""
    key = _render_key(mode, white)
    with _RENDER_LOCK:
        if key in _RENDERED_MODES:
            return
        _RENDERED_MODES.add(key)

    def work() -> None:
        colors = colors_for_mode(mode, white=white)
        for state in _STATES:
            rgb = colors.get(state, colors["idle"])
            orb_state_frames = None
            edge_state_frames = None
            try:
                orb_state_frames = orb_frames(rgb, SIZE, active=state in ORB_ACTIVE)
            except Exception:
                log.warning("Orb frames failed for %s/%s", key, state, exc_info=True)
            try:
                edge_state_frames = edge_frames(
                    rgb, EDGE_SIZE, active=state in ORB_ACTIVE
                )
            except Exception:
                log.warning("Edge frames failed for %s/%s", key, state, exc_info=True)
            with _RENDER_LOCK:
                if orb_state_frames is not None:
                    _PIL_ORB[(key, state)] = orb_state_frames
                if edge_state_frames is not None:
                    _PIL_EDGE[(key, state)] = edge_state_frames

    threading.Thread(target=work, daemon=True, name=f"ultron-orb-render-{key}").start()


def _cached(cache: dict[tuple[str, str], list[Image.Image]], key: tuple[str, str]):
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


def _in_rect(point, rect) -> bool:
    return (
        rect.origin.x <= point.x <= rect.origin.x + rect.size.width
        and rect.origin.y <= point.y <= rect.origin.y + rect.size.height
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


class _FadeView(NSImageView):
    """Old-colour orb frame shown on top while the colour fades away."""

    def hitTest_(self, point):
        return None


class _OrbView(NSImageView):
    """Handles drag, click and right-click on the orb."""

    def _press(self):
        callback = getattr(self, "_on_press", None)
        if callback is not None:
            callback()

    def mouseDown_(self, event):
        self._press()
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
        self._press()
        menu = _menu()
        NSMenu.popUpContextMenu_withEvent_forView_(menu, event, self)


def _menu() -> NSMenu:
    menu = NSMenu.alloc().init()

    def run_item(title: str) -> None:
        command, payload = _pick(title)
        if command == "text_input":
            toggle_text_input()
            return
        _send(command, **payload)

    state = _state()
    target = _MenuTarget.alloc().initWithHandler_(run_item)
    for title, command, payload in _items():
        if title == "-":
            menu.addItem_(NSMenuItem.separatorItem())
            continue
        item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
            title, "fire:", ""
        )
        if command == "toggle" and payload.get("key"):
            item.setState_(1 if state.get(payload["key"]) else 0)
        item.setTarget_(target)
        menu.addItem_(item)
    current = normalize_choice(_state().get("power_choice"))
    choice_by_label = {LABELS[choice]: choice for choice in CHOICES}
    power_target = _MenuTarget.alloc().initWithHandler_(
        lambda label: _send("power_mode", mode=choice_by_label[label])
    )
    power_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
        "Power mode", "", ""
    )
    submenu = NSMenu.alloc().init()
    for choice in CHOICES:
        entry = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
            LABELS[choice], "fire:", ""
        )
        entry.setTarget_(power_target)
        entry.setState_(1 if current == choice else 0)
        submenu.addItem_(entry)
    power_item.setSubmenu_(submenu)
    menu.addItem_(power_item)
    # AppKit does not keep menu targets alive while the menu is open.
    _MENU_TARGETS[:] = [target, power_target]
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
        self.visible = False
        self._actions: list[tuple[str, str]] = []
        self._build(hover_actions())

    def _build(self, actions) -> None:
        self._actions = list(actions)
        self.width = 214
        self.row_h = 30
        self.title_h = 24
        self.pad = 8
        self._size = (
            self.width,
            self.pad * 2 + self.title_h + len(self._actions) * self.row_h,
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
        for label, _prompt in self._actions:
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

    def _activate(self, title: str) -> None:
        self.hide()
        prompt = dict(self._actions).get(title)
        if prompt is None:
            return
        if prompt == SETTINGS_PROMPT:
            _send("open_settings")
        elif prompt:
            _send("ask", text=prompt)
        else:
            _send("toggle_widget")

    def show_at(self, orb_frame) -> None:
        actions = hover_actions()
        if actions != self._actions:
            self.hide()
            self._build(actions)
        screen = NSScreen.mainScreen().visibleFrame()
        width, height = self._size
        x = orb_frame.origin.x - width - 10
        if x < screen.origin.x + 4:
            x = orb_frame.origin.x + orb_frame.size.width + 10
        x = max(
            screen.origin.x + 4,
            min(x, screen.origin.x + screen.size.width - width - 4),
        )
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
        return self.visible and _in_rect(point, self.panel.frame())

    def hide(self) -> None:
        if self.visible:
            self.visible = False
            self.panel.orderOut_(None)


class Orb:
    def __init__(self) -> None:
        state = _state()
        name = state.get("state") or "starting"
        mode = normalize_mode(state.get("power_mode", DEFAULT_MODE))
        white = bool(state.get("transparent_orb"))
        self.frames: dict[tuple[str, str], list[NSImage]] = {}
        _start_render(mode, white)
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
        self.panel.setAlphaValue_(1.0)
        view = _OrbView.alloc().initWithFrame_(NSMakeRect(0, 0, w, h))
        view.setImageScaling_(NSImageScaleProportionallyUpOrDown)
        view._height = h
        self.panel.setContentView_(view)
        self.view = view
        fade = _FadeView.alloc().initWithFrame_(NSMakeRect(0, 0, w, h))
        fade.setImageScaling_(NSImageScaleProportionallyUpOrDown)
        fade.setHidden_(True)
        fade.setAlphaValue_(0.0)
        view.addSubview_(fade)
        self.fade_view = fade
        self._mode = mode
        self._white = white
        self._fade_started = 0.0
        self.state = name
        self._state: dict = state
        self.tick = 0
        self.visible = False
        self.edge = EdgeTab()
        self.hover = HoverPanel()
        view._on_press = self._on_orb_press
        self._hover_since = 0.0
        self._leave_since = 0.0
        self._hover_blocked = False
        self._timer = None
        self._frame_s = 0.0
        self._schedule(float(profile(mode)["orb_frame_s"]))

    def _schedule(self, seconds: float) -> None:
        if self._timer is not None:
            self._timer.invalidate()
        self._frame_s = seconds
        self._timer = (
            NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
                seconds, self, "tick:", None, True
            )
        )

    def _frames(
        self, name: str, mode: str, white: bool = False
    ) -> list[NSImage] | None:
        key = (_render_key(mode, white), name if name in _STATES else "idle")
        frames = self.frames.get(key)
        if frames is not None:
            return frames
        pil = _cached(_PIL_ORB, key)
        if pil is None:
            _start_render(mode, white)
            return None
        frames = [_nsimage(frame) for frame in pil]
        self.frames[key] = frames
        return frames

    def tick_(self, _timer) -> None:
        self.tick += 1
        # Read the state file about twice a second, not on every frame.
        if self.tick % 7 == 0:
            self._state = _state()
        state = self._state
        self.panel.setAlphaValue_(1.0)
        white = bool(state.get("transparent_orb"))
        name = state.get("state") or "starting"
        mode = normalize_mode(state.get("power_mode", DEFAULT_MODE))
        frame_s = float(profile(mode)["orb_frame_s"])
        if abs(frame_s - self._frame_s) > 1e-6:
            self._schedule(frame_s)
        visible = state.get("widget", True)
        if not visible:
            if self.visible:
                self.visible = False
                self.panel.orderOut_(None)
            self.hover.hide()
            self.edge.show(name, mode, white)
            return
        self.edge.hide()
        frames = self._frames(name, mode, white)
        if not frames:
            return
        if mode != self._mode or white != self._white:
            old_frames = self._frames(name, self._mode, self._white)
            if old_frames:
                old_i = self.tick if name in ORB_ACTIVE else self.tick // 2
                self.fade_view.setImage_(old_frames[old_i % len(old_frames)])
                self.fade_view.setAlphaValue_(1.0)
                self.fade_view.setHidden_(False)
                self._fade_started = time.monotonic()
            self._mode = mode
            self._white = white
        if self._fade_started:
            alpha = 1.0 - (time.monotonic() - self._fade_started) / ORB_FADE_S
            if alpha <= 0.0:
                self._fade_started = 0.0
                self.fade_view.setHidden_(True)
                self.fade_view.setAlphaValue_(0.0)
            else:
                self.fade_view.setAlphaValue_(alpha)
        if not self.visible:
            self.visible = True
            self.panel.orderFrontRegardless()
        self.state = name
        i = self.tick if name in ORB_ACTIVE else self.tick // 2
        self.view.setImage_(frames[i % len(frames)])
        self._update_hover()

    def _on_orb_press(self) -> None:
        """Hide the card and wait for the pointer to leave before showing it again."""
        self._hover_since = 0.0
        self._leave_since = 0.0
        self._hover_blocked = True
        self.hover.hide()

    def _update_hover(self) -> None:
        mouse = NSEvent.mouseLocation()
        frame = self.panel.frame()
        over_orb = _in_rect(mouse, frame)
        over_panel = self.hover.contains(mouse)
        now = time.monotonic()
        if not (over_orb or over_panel):
            self._hover_blocked = False
            self._hover_since = 0.0
            if self.hover.visible:
                if not self._leave_since:
                    self._leave_since = now
                elif now - self._leave_since >= HOVER_DELAY:
                    self.hover.hide()
                    self._leave_since = 0.0
            return
        self._leave_since = 0.0
        if self.hover.visible:
            if over_orb:
                self.hover.show_at(frame)
            return
        if over_orb and self._hover_blocked:
            return
        if not self._hover_since:
            self._hover_since = now
        elif now - self._hover_since >= HOVER_DELAY:
            self.hover.show_at(frame)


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
        self.frames: dict[tuple[str, str], list[NSImage]] = {}
        self.tick = 0
        self.open = 0.0
        self.visible = False

    def _frames(
        self, name: str, mode: str, white: bool = False
    ) -> list[NSImage] | None:
        key = (_render_key(mode, white), name if name in _STATES else "idle")
        frames = self.frames.get(key)
        if frames is not None:
            return frames
        pil = _cached(_PIL_EDGE, key)
        if pil is None:
            _start_render(mode, white)
            return None
        frames = [_nsimage(frame) for frame in pil]
        self.frames[key] = frames
        return frames

    def show(self, name: str, mode: str, white: bool = False) -> None:
        self.tick += 1
        frames = self._frames(name, mode, white)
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


def _ask_text_api(text: str) -> str:
    """Ask the local Ultron server for a text-only reply."""
    api = str(_state().get("api") or "http://127.0.0.1:8000").rstrip("/")
    try:
        import httpx

        r = httpx.post(
            f"{api}/v1/ultron/reply",
            timeout=180,
            json={
                "conversation_id": "textbox",
                "messages": [{"role": "user", "content": text}],
            },
        )
        r.raise_for_status()
        return str(r.json().get("text") or "").strip() or "No reply."
    except Exception as exc:
        return f"Could not reach Ultron: {exc}"


class _TextPanel(NSPanel):
    """Borderless panel that can still take keyboard focus."""

    def canBecomeKeyWindow(self):
        return True

    def canBecomeMainWindow(self):
        return True


class TextInputBar(NSObject):
    """Bottom-of-screen text box: type a message, read the reply as text."""

    def init(self):
        self = objc.super(TextInputBar, self).init()
        if self is None:
            return None
        self.width = 640
        self.height = 132
        screen = NSScreen.mainScreen().visibleFrame()
        x = screen.origin.x + (screen.size.width - self.width) / 2
        y = screen.origin.y + 24
        self.panel = _TextPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(x, y, self.width, self.height),
            NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel,
            NSBackingStoreBuffered,
            False,
        )
        self.panel.setOpaque_(False)
        self.panel.setBackgroundColor_(NSColor.clearColor())
        self.panel.setHasShadow_(True)
        self.panel.setLevel_(NSFloatingWindowLevel)
        self.panel.setCollectionBehavior_(1 | 16)
        self.panel.setHidesOnDeactivate_(False)
        view = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, self.width, self.height))
        view.setWantsLayer_(True)
        layer = view.layer()
        layer.setBackgroundColor_(
            NSColor.colorWithCalibratedRed_green_blue_alpha_(
                0.06, 0.07, 0.09, 0.96
            ).CGColor()
        )
        layer.setCornerRadius_(14.0)
        layer.setBorderWidth_(1.0)
        layer.setBorderColor_(
            NSColor.colorWithCalibratedWhite_alpha_(1.0, 0.14).CGColor()
        )
        self.panel.setContentView_(view)

        self.reply = NSTextField.alloc().initWithFrame_(
            NSMakeRect(16, 66, self.width - 32, 52)
        )
        self.reply.setStringValue_("Type a message and press Enter.")
        self.reply.setBezeled_(False)
        self.reply.setDrawsBackground_(False)
        self.reply.setEditable_(False)
        self.reply.setSelectable_(False)
        self.reply.cell().setWraps_(True)
        self.reply.setUsesSingleLineMode_(False)
        self.reply.setFont_(NSFont.systemFontOfSize_(13))
        self.reply.setTextColor_(NSColor.colorWithCalibratedWhite_alpha_(1.0, 0.85))
        view.addSubview_(self.reply)

        self.field = NSTextField.alloc().initWithFrame_(
            NSMakeRect(16, 22, self.width - 32, 34)
        )
        self.field.setPlaceholderString_("Type a command…")
        self.field.setFont_(NSFont.systemFontOfSize_(16))
        self.field.setBezeled_(True)
        self.field.setDrawsBackground_(True)
        self.field.setDelegate_(self)
        self.field.setTarget_(self)
        self.field.setAction_("submit:")
        view.addSubview_(self.field)
        self.visible = False
        return self

    def control_textView_doCommandBySelector_(self, control, text_view, selector):
        if selector == "cancelOperation:":
            self.hide()
            return True
        return False

    def submit_(self, sender):
        text = str(self.field.stringValue()).strip()
        if not text:
            return
        self.field.setStringValue_("")
        self.reply.setStringValue_("Thinking…")
        threading.Thread(
            target=self.work_, args=(text,), daemon=True, name="ultron-textbox"
        ).start()

    def work_(self, text: str) -> None:
        answer = _ask_text_api(text)
        try:
            self.performSelectorOnMainThread_withObject_waitUntilDone_(
                "showReply:", answer, False
            )
        except Exception:
            pass

    def showReply_(self, value) -> None:
        if self.reply is not None:
            self.reply.setStringValue_(str(value))

    def show(self) -> None:
        screen = NSScreen.mainScreen().visibleFrame()
        x = screen.origin.x + (screen.size.width - self.width) / 2
        y = screen.origin.y + 24
        self.panel.setFrameOrigin_(NSMakePoint(x, y))
        self.panel.orderFrontRegardless()
        try:
            NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
        except Exception:
            pass
        try:
            self.panel.makeKeyAndOrderFront_(None)
        except Exception:
            pass
        try:
            self.field.selectText_(None)
        except Exception:
            pass
        self.visible = True

    def hide(self) -> None:
        if self.visible:
            self.panel.orderOut_(None)
        self.visible = False


_orb: Orb | None = None
_text_input: TextInputBar | None = None


def show_text_input() -> None:
    global _text_input
    if _text_input is None:
        _text_input = TextInputBar.alloc().init()
    if _text_input is not None:
        _text_input.show()


def hide_text_input() -> None:
    if _text_input is not None:
        _text_input.hide()


def toggle_text_input() -> None:
    if _text_input is not None and _text_input.visible:
        _text_input.hide()
    else:
        show_text_input()


def start() -> Orb:
    global _orb
    _orb = Orb()
    return _orb
