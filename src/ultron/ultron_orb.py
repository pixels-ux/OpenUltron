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
import os
import threading
import time
from urllib.parse import urlencode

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
    NSPopUpButton,
    NSScreen,
    NSSwitchButton,
    NSTextAlignmentLeft,
    NSTextField,
    NSTrackingArea,
    NSView,
    NSWindowStyleMaskBorderless,
    NSWindowStyleMaskNonactivatingPanel,
)
from Foundation import (
    NSURL,
    NSData,
    NSMakeSize,
    NSNumber,
    NSObject,
    NSTimer,
    NSURLRequest,
)
from PIL import Image

from ultron.core.paths import get_config_dir
from ultron.orb_render import (
    ACCENT_LABELS,
    ACCENTS,
    EDGE_SIZE,
    EDGE_SLIVER,
    ORB_ACTIVE,
    ORB_FADE_S,
    ORB_MODE_LABELS,
    ORB_POSITION_LABELS,
    ORB_SIZE_CHOICES,
    classic_frames,
    colors_for_mode,
    demo_state,
    edge_frames,
    normalize_orb_settings,
    orb_accent_rgb,
    orb_frames,
    orb_pixel_size,
    orb_position,
    orb_scene_key,
    size_label,
    size_value,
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
# Hover highlight colour: follows the accent shared by main Ultron and the orb.
_HOVER_RGB = ACCENTS["ultron"][1]


def _hover_rgb_for(orb: dict, state: dict) -> tuple[int, int, int]:
    return orb_accent_rgb(
        orb.get("accent"),
        white=bool(state.get("transparent_orb")),
        mode=str(state.get("power_mode") or DEFAULT_MODE),
    )


def _set_hover_accent(rgb) -> None:
    global _HOVER_RGB
    _HOVER_RGB = tuple(int(v) for v in rgb)


def _start_render(
    mode: str,
    white: bool = False,
    accent: str = "power",
    orb_mode: str = "neural",
    size: int = SIZE,
) -> str:
    """Render one orb look off the AppKit thread, only when first needed."""
    key = orb_scene_key(mode, white, accent, orb_mode, size)
    with _RENDER_LOCK:
        if key in _RENDERED_MODES:
            return key
        _RENDERED_MODES.add(key)

    def work() -> None:
        colors = colors_for_mode(mode, white=white, accent=accent)
        make_frames = classic_frames if orb_mode == "classic" else orb_frames
        for state in _STATES:
            rgb = colors.get(state, colors["idle"])
            orb_state_frames = None
            edge_state_frames = None
            try:
                orb_state_frames = make_frames(
                    rgb, size, active=state in ORB_ACTIVE
                )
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
    return key


def _cached(cache: dict[tuple[str, str], list[Image.Image]], key: tuple[str, str]):
    with _RENDER_LOCK:
        return cache.get(key)


def _send(cmd: str, **data) -> None:
    data.update({"cmd": cmd, "ts": time.time()})
    try:
        CMD.write_text(json.dumps(data))
    except OSError:
        pass


def _api_base() -> str:
    return str(
        _state().get("api")
        or os.environ.get("ULTRON_API_URL")
        or "http://127.0.0.1:8000"
    ).rstrip("/")


def _quick_set(key: str, value) -> None:
    """Write one Quick settings switch to the real Ultron backend."""
    api = _api_base()

    def work() -> None:
        try:
            import httpx

            httpx.post(
                f"{api}/v1/ultron/quick_controls",
                json={"key": key, "value": value},
                timeout=4,
            )
        except Exception:
            log.warning("Quick setting %s failed", key, exc_info=True)

    threading.Thread(
        target=work, daemon=True, name=f"ultron-quick-{key}"
    ).start()


def _toggle_mute() -> None:
    """Toggle Ultron's real backend mute state, starting with unmute."""
    next_muted = not bool(_state().get("meeting_mode"))
    api = _api_base()

    def work() -> None:
        try:
            import httpx

            with httpx.Client(timeout=4) as client:
                client.post(
                    f"{api}/v1/ultron/quick_controls",
                    json={"key": "meeting_mode", "value": next_muted},
                )
                client.post(
                    f"{api}/v1/ultron/quick_controls",
                    json={"key": "listening", "value": not next_muted},
                )
        except Exception:
            log.warning("Mute toggle failed", exc_info=True)

    threading.Thread(target=work, daemon=True, name="ultron-mute").start()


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


class _ControlTarget(NSObject):
    """Target for popup buttons and checkboxes: gets the sender itself."""

    def initWithHandler_(self, handler):
        self = objc.super(_ControlTarget, self).init()
        self._handler = handler
        return self

    def fire_(self, sender):
        self._handler(sender)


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
        self._dragging = True

    def mouseDragged_(self, event):
        self._dragging = True
        now = NSEvent.mouseLocation()
        dx = now.x - self._start.x
        dy = now.y - self._start.y
        if abs(dx) + abs(dy) > 3:
            self._moved = True
            self.window().setFrameOrigin_(
                NSMakePoint(self._origin.x + dx, self._origin.y + dy)
            )

    def mouseUp_(self, event):
        self._dragging = False
        self._last_drop = time.monotonic()
        if not getattr(self, "_moved", False):
            _send("open")
            return
        origin = self.window().frame().origin
        screen = NSScreen.mainScreen().frame().size.height
        _send("move", pos=[round(origin.x), round(screen - origin.y - self._height)])

    def rightMouseDown_(self, event):
        self._press()
        _toggle_mute()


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


class _OrbitPanel(NSPanel):
    """Borderless panel that can take keyboard focus for the writing box."""

    def canBecomeKeyWindow(self):
        return True


class _OrbitWriteField(NSTextField):
    """Writing box: a click focuses the panel so the user can type at once."""

    def mouseDown_(self, event):
        try:
            NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
            self.window().makeKeyAndOrderFront_(None)
        except Exception:
            pass
        objc.super(_OrbitWriteField, self).mouseDown_(event)


class _HoverButton(NSButton):
    """Panel button that lights up with the orb accent while hovered."""

    def initWithFrame_(self, frame):
        self = objc.super(_HoverButton, self).initWithFrame_(frame)
        if self is None:
            return None
        self._hover_area = None
        self._hovered = False
        try:
            self.setWantsLayer_(True)
            layer = self.layer()
            layer.setCornerRadius_(7.0)
        except Exception:
            pass
        self._set_hover(False)
        return self

    def updateTrackingAreas(self):
        try:
            objc.super(_HoverButton, self).updateTrackingAreas()
        except Exception:
            pass
        try:
            area = getattr(self, "_hover_area", None)
            if area is not None:
                self.removeTrackingArea_(area)
            area = NSTrackingArea.alloc().initWithRect_options_owner_userInfo_(
                self.bounds(), 0x281, self, None
            )
            self.addTrackingArea_(area)
            self._hover_area = area
        except Exception:
            pass

    def _set_hover(self, on: bool) -> None:
        self._hovered = on
        try:
            layer = self.layer()
            if layer is None:
                return
            if on:
                r, g, b = (
                    _HOVER_RGB[0] / 255.0,
                    _HOVER_RGB[1] / 255.0,
                    _HOVER_RGB[2] / 255.0,
                )
                layer.setBackgroundColor_(
                    NSColor.colorWithCalibratedRed_green_blue_alpha_(
                        r, g, b, 0.26
                    ).CGColor()
                )
                layer.setBorderColor_(
                    NSColor.colorWithCalibratedRed_green_blue_alpha_(
                        r, g, b, 0.72
                    ).CGColor()
                )
                layer.setBorderWidth_(1.0)
            else:
                layer.setBackgroundColor_(NSColor.clearColor().CGColor())
                layer.setBorderColor_(NSColor.clearColor().CGColor())
                layer.setBorderWidth_(0.0)
        except Exception:
            pass

    def clear_hover(self) -> None:
        self._set_hover(False)

    def mouseEntered_(self, event):
        self._set_hover(True)
        try:
            objc.super(_HoverButton, self).mouseEntered_(event)
        except Exception:
            pass

    def mouseExited_(self, event):
        self._set_hover(False)
        try:
            objc.super(_HoverButton, self).mouseExited_(event)
        except Exception:
            pass


class _CallbackTarget(NSObject):
    """Target for buttons and text fields whose handler takes the sender."""

    def initWithHandler_(self, handler):
        self = objc.super(_CallbackTarget, self).init()
        if self is None:
            return None
        self._handler = handler
        return self

    def fire_(self, sender):
        try:
            self._handler(sender)
        except Exception:
            log.warning("Orb control failed", exc_info=True)


_WEBKIT_LOADED = False


def _web_accent(accent: str, mode: str, white: bool) -> str:
    if white:
        return "#e7ecf3"
    if accent in ACCENTS:
        r, g, b = ACCENTS[accent][1]
        return f"#{r:02x}{g:02x}{b:02x}"
    return {
        "performance": "#ff2a1f",
        "balanced": "#2f9bff",
        "saver": "#3dffa8",
    }.get(str(mode), "#ff2a1f")


def _web_phase(name: str) -> str:
    if name in ("hearing", "listening"):
        return "listening"
    if name == "thinking":
        return "thinking"
    if name == "speaking":
        return "speaking"
    return "idle"


def _web_orb_url(
    accent_color: str,
    orb_mode: str,
    white: bool,
    demo: bool,
    phase: str,
) -> str:
    base = str(os.environ.get("ULTRON_HUD_URL") or _api_base()).rstrip("/")
    query = urlencode(
        {
            "accent": accent_color,
            "mode": orb_mode,
            "white": "1" if white else "0",
            "demo": "1" if demo else "0",
            "phase": phase,
        }
    )
    return f"{base}/orbit-orb?{query}"


def _make_web_orb(url: str, frame):
    """Transparent WKWebView that renders the main web OrbVisual graphic."""
    global _WEBKIT_LOADED
    try:
        if not _WEBKIT_LOADED:
            objc.loadBundle(
                "WebKit",
                globals(),
                bundle_path="/System/Library/Frameworks/WebKit.framework",
            )
            _WEBKIT_LOADED = True
        web_cls = objc.lookUpClass("WKWebView")
        cfg_cls = objc.lookUpClass("WKWebViewConfiguration")
        cfg = cfg_cls.alloc().init()
        wv = web_cls.alloc().initWithFrame_configuration_(frame, cfg)
        try:
            wv.setValue_forKey_(NSNumber.numberWithBool_(False), "drawsBackground")
        except Exception:
            pass
        try:
            wv.setOpaque_(False)
        except Exception:
            pass
        req = NSURLRequest.requestWithURL_(NSURL.URLWithString_(url))
        wv.loadRequest_(req)
        return wv
    except Exception:
        log.warning("WKWebView orb unavailable, using frames", exc_info=True)
        return None


class HoverPanel:
    """Orbit quick actions + Quick settings card on the desktop orb."""

    WIDTH = 300
    ROW_H = 26
    TITLE_H = 16
    HEADER_H = 24
    WRITE_H = 30
    REPLY_H = 36
    PAD = 10

    def __init__(self) -> None:
        self.visible = False
        self.on_dismiss = None
        self._actions: list[tuple[str, str]] = []
        self._targets: list[object] = []
        self._controls: dict[str, object] = {}
        self._write_field = None
        self._reply_label = None
        self._reply_target = None
        self._size = (self.WIDTH, 200)
        state = _state()
        self._build(
            hover_actions(),
            normalize_orb_settings(state.get("orb")),
            bool(state.get("widget", True)),
        )

    def _label(self, x, y, width, height, text, bold=False, muted=False):
        label = NSTextField.alloc().initWithFrame_(
            NSMakeRect(x, y, width, height)
        )
        label.setStringValue_(text)
        label.setBezeled_(False)
        label.setDrawsBackground_(False)
        label.setEditable_(False)
        label.setSelectable_(False)
        label.setFont_(
            NSFont.boldSystemFontOfSize_(11)
            if bold
            else NSFont.systemFontOfSize_(12)
        )
        label.setTextColor_(
            NSColor.colorWithCalibratedWhite_alpha_(1.0, 0.55 if muted else 0.85)
        )
        return label

    def _popup(self, x, y, width, height, items, current, handler):
        pop = NSPopUpButton.alloc().initWithFrame_pullsDown_(
            NSMakeRect(x, y, width, height), False
        )
        pop.addItemsWithTitles_(items)
        if current in items:
            pop.selectItemWithTitle_(current)
        target = _ControlTarget.alloc().initWithHandler_(handler)
        pop.setTarget_(target)
        pop.setAction_("fire:")
        self._targets.append(target)
        return pop

    def _button(self, x, y, width, height, title, handler):
        btn = _HoverButton.alloc().initWithFrame_(NSMakeRect(x, y, width, height))
        btn.setTitle_(title)
        btn.setBordered_(False)
        btn.setFont_(NSFont.systemFontOfSize_(11.5))
        btn.setButtonType_(NSMomentaryChangeButton)
        target = _ControlTarget.alloc().initWithHandler_(lambda _sender: handler())
        btn.setTarget_(target)
        btn.setAction_("fire:")
        self._targets.append(target)
        self._hover_buttons.append(btn)
        return btn

    def _checkbox(self, x, y, width, height, title, checked, handler):
        box = _HoverButton.alloc().initWithFrame_(NSMakeRect(x, y, width, height))
        box.setButtonType_(NSSwitchButton)
        box.setTitle_(title)
        box.setFont_(NSFont.systemFontOfSize_(11))
        box.setState_(1 if checked else 0)
        target = _ControlTarget.alloc().initWithHandler_(handler)
        box.setTarget_(target)
        box.setAction_("fire:")
        self._targets.append(target)
        self._hover_buttons.append(box)
        return box

    def _build(self, actions, orb, visible: bool = True) -> None:
        self._actions = list(actions)
        self._targets = []
        self._controls = {}
        self._hover_buttons = []
        width = self.WIDTH
        action_rows = max(1, (len(self._actions) + 1) // 2)
        height = (
            self.PAD * 2
            + self.HEADER_H
            + 6
            + self.WRITE_H
            + 4
            + self.REPLY_H
            + 8
            + self.TITLE_H
            + 4
            + action_rows * self.ROW_H
            + 8
            + self.TITLE_H
            + 4
            + 6 * self.ROW_H
            + 8
            + self.TITLE_H
            + 4
            + 6 * self.ROW_H
        )
        self._size = (width, height)
        self.panel = _OrbitPanel.alloc().initWithContentRect_styleMask_backing_defer_(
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
        self.panel.setHidesOnDeactivate_(False)
        view = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, width, height))
        view.setWantsLayer_(True)
        layer = view.layer()
        layer.setBackgroundColor_(
            NSColor.colorWithCalibratedRed_green_blue_alpha_(
                0.08, 0.08, 0.10, 0.93
            ).CGColor()
        )
        layer.setCornerRadius_(14.0)
        layer.setBorderWidth_(1.0)
        layer.setBorderColor_(
            NSColor.colorWithCalibratedWhite_alpha_(1.0, 0.12).CGColor()
        )
        self.panel.setContentView_(view)

        state = _state()
        meeting = bool(state.get("meeting_mode"))
        white = bool(state.get("transparent_orb"))
        listening = bool(state.get("listening", True))
        choice = normalize_choice(state.get("power_choice") or state.get("power_mode"))
        accent_labels = list(ACCENT_LABELS.values())
        accent_by_label = {v: k for k, v in ACCENT_LABELS.items()}
        mode_labels = list(ORB_MODE_LABELS.values())
        mode_by_label = {v: k for k, v in ORB_MODE_LABELS.items()}
        pos_labels = list(ORB_POSITION_LABELS.values())
        pos_by_label = {v: k for k, v in ORB_POSITION_LABELS.items()}
        size_labels = [name for _value, name in ORB_SIZE_CHOICES]

        y = height - self.PAD
        # Header
        y -= self.HEADER_H
        view.addSubview_(
            self._label(
                12, y + 4, width - 170, 16, "Quick settings", bold=True, muted=True
            )
        )
        view.addSubview_(
            self._button(width - 144, y + 1, 78, 22, "Hide orb", self._hide_orb)
        )
        view.addSubview_(self._button(width - 58, y + 1, 50, 22, "Done", self._done))
        y -= 6

        # Writing box
        y -= self.WRITE_H
        send_w = 56
        field_w = width - 12 - 12 - send_w - 6
        self._write_field = _OrbitWriteField.alloc().initWithFrame_(
            NSMakeRect(12, y + 2, field_w, 26)
        )
        self._write_field.setPlaceholderString_("Write to Ultron…")
        self._write_field.setFont_(NSFont.systemFontOfSize_(12))
        self._write_field.setBezeled_(True)
        self._write_field.setEditable_(True)
        self._write_field.setSelectable_(True)
        write_target = _CallbackTarget.alloc().initWithHandler_(self._submit_writing)
        self._write_field.setTarget_(write_target)
        self._write_field.setAction_("fire:")
        self._targets.append(write_target)
        view.addSubview_(self._write_field)
        send = _HoverButton.alloc().initWithFrame_(
            NSMakeRect(width - 12 - send_w, y + 2, send_w, 26)
        )
        send.setTitle_("Send")
        send.setBordered_(False)
        send.setFont_(NSFont.boldSystemFontOfSize_(11.5))
        send.setButtonType_(NSMomentaryChangeButton)
        send.setTarget_(write_target)
        send.setAction_("fire:")
        self._hover_buttons.append(send)
        view.addSubview_(send)
        self._controls["write"] = self._write_field
        y -= 4

        y -= self.REPLY_H
        self._reply_label = self._label(
            12,
            y,
            width - 24,
            self.REPLY_H,
            "Type a message and press Enter",
            muted=True,
        )
        self._reply_label.cell().setWraps_(True)
        self._reply_label.setUsesSingleLineMode_(False)
        self._reply_label.setFont_(NSFont.systemFontOfSize_(11))
        view.addSubview_(self._reply_label)
        self._reply_target = _CallbackTarget.alloc().initWithHandler_(self._apply_reply)
        self._targets.append(self._reply_target)
        y -= 8

        # Quick actions
        y -= self.TITLE_H
        view.addSubview_(
            self._label(
                12, y + 3, width - 24, 14, "Quick actions", bold=True, muted=True
            )
        )
        y -= 4
        self.target = _MenuTarget.alloc().initWithHandler_(self._activate)
        self._targets.append(self.target)
        btn_w = (width - 24 - 6) // 2
        for i, (label, _prompt) in enumerate(self._actions):
            col = i % 2
            row_i = i // 2
            btn = _HoverButton.alloc().initWithFrame_(
                NSMakeRect(
                    12 + col * (btn_w + 6),
                    y - (row_i + 1) * self.ROW_H + 2,
                    btn_w,
                    self.ROW_H - 4,
                )
            )
            btn.setTitle_(label)
            btn.setBordered_(False)
            btn.setAlignment_(NSTextAlignmentLeft)
            btn.setFont_(NSFont.systemFontOfSize_(11))
            btn.setButtonType_(NSMomentaryChangeButton)
            btn.setTarget_(self.target)
            btn.setAction_("fire:")
            self._hover_buttons.append(btn)
            view.addSubview_(btn)
        y -= action_rows * self.ROW_H + 8

        # Controls
        y -= self.TITLE_H
        view.addSubview_(
            self._label(12, y + 3, width - 24, 14, "Controls", bold=True, muted=True)
        )
        y -= 4

        def add_check(key, label_text, title, checked, handler):
            nonlocal y
            y -= self.ROW_H
            view.addSubview_(self._label(12, y + 5, 78, 16, label_text))
            box = self._checkbox(96, y + 1, width - 108, 24, title, checked, handler)
            view.addSubview_(box)
            self._controls[key] = box

        add_check(
            "meeting",
            "Meeting",
            "Meeting mode (text only)",
            meeting,
            lambda sender: _quick_set("meeting_mode", bool(sender.state())),
        )
        add_check(
            "white",
            "White orb",
            "White orb",
            white,
            lambda sender: _quick_set("transparent_orb", bool(sender.state())),
        )
        add_check(
            "listening",
            "Listening",
            'Listen for "Ultron"',
            listening,
            lambda sender: _quick_set("listening", bool(sender.state())),
        )

        y -= self.ROW_H
        view.addSubview_(self._label(12, y + 5, 78, 16, "Power"))
        pop = self._popup(
            96,
            y + 1,
            width - 108,
            24,
            [LABELS[c] for c in CHOICES],
            LABELS[choice],
            self._power_changed,
        )
        view.addSubview_(pop)
        self._controls["power"] = pop

        y -= self.ROW_H
        view.addSubview_(self._label(12, y + 5, 78, 16, "Input"))
        view.addSubview_(
            self._button(
                96, y + 1, width - 108, 24, "Type a message", self._type_message
            )
        )

        y -= self.ROW_H
        two_w = (width - 96 - 12 - 6) // 2
        mute = self._button(
            96,
            y + 1,
            two_w,
            24,
            "Unmute Ultron" if meeting else "Mute Ultron",
            _toggle_mute,
        )
        view.addSubview_(mute)
        self._controls["mute"] = mute
        view.addSubview_(
            self._button(
                96 + two_w + 6, y + 1, two_w, 24, "Open Ultron", self._open_ultron
            )
        )
        y -= 8

        # Orb look
        y -= self.TITLE_H
        view.addSubview_(
            self._label(12, y + 3, width - 24, 14, "Orb look", bold=True, muted=True)
        )
        y -= 4

        def add_look_popup(key, title, items, current, handler):
            nonlocal y
            y -= self.ROW_H
            view.addSubview_(self._label(12, y + 5, 78, 16, title))
            pop = self._popup(96, y + 1, width - 108, 24, items, current, handler)
            view.addSubview_(pop)
            self._controls[key] = pop

        add_look_popup(
            "accent",
            "Accent",
            accent_labels,
            ACCENT_LABELS[orb["accent"]],
            lambda sender: self._send_choice("accent", sender, accent_by_label),
        )
        add_look_popup(
            "mode",
            "Orb",
            mode_labels,
            ORB_MODE_LABELS[orb["mode"]],
            lambda sender: self._send_choice("mode", sender, mode_by_label),
        )
        add_check(
            "demo",
            "Demo",
            "Tour every state",
            orb["demo"],
            lambda sender: _send("orb_settings", orb={"demo": bool(sender.state())}),
        )
        add_check(
            "show",
            "Visible",
            "Show orb",
            visible,
            lambda sender: _send("show_orb", show=bool(sender.state())),
        )
        add_look_popup(
            "position",
            "Position",
            pos_labels,
            ORB_POSITION_LABELS[orb["position"]],
            lambda sender: self._send_choice("position", sender, pos_by_label),
        )
        add_look_popup(
            "size",
            "Size",
            size_labels,
            size_label(orb["size"]),
            self._send_size,
        )

    def _send_choice(self, key: str, sender, by_label) -> None:
        label = str(sender.titleOfSelectedItem())
        if label in by_label:
            _send("orb_settings", orb={key: by_label[label]})

    def _send_size(self, sender) -> None:
        label = str(sender.titleOfSelectedItem())
        _send("orb_settings", orb={"size": size_value(label)})

    def _sync(self, orb: dict, visible: bool = True) -> None:
        state = _state()
        _set_hover_accent(_hover_rgb_for(orb, state))
        for btn in getattr(self, "_hover_buttons", []):
            try:
                if getattr(btn, "_hovered", False):
                    btn._set_hover(True)
            except Exception:
                pass
        white = bool(state.get("transparent_orb"))
        meeting = bool(state.get("meeting_mode"))
        pop = self._controls.get("accent")
        if pop is not None:
            label = ACCENT_LABELS[orb["accent"]]
            if str(pop.titleOfSelectedItem()) != label:
                pop.selectItemWithTitle_(label)
            try:
                pop.setEnabled_(not white)
            except Exception:
                pass
        pop = self._controls.get("mode")
        if pop is not None:
            label = ORB_MODE_LABELS[orb["mode"]]
            if str(pop.titleOfSelectedItem()) != label:
                pop.selectItemWithTitle_(label)
        pop = self._controls.get("position")
        if pop is not None:
            label = ORB_POSITION_LABELS[orb["position"]]
            if str(pop.titleOfSelectedItem()) != label:
                pop.selectItemWithTitle_(label)
        pop = self._controls.get("size")
        if pop is not None:
            label = size_label(orb["size"])
            if str(pop.titleOfSelectedItem()) != label:
                pop.selectItemWithTitle_(label)
        pop = self._controls.get("power")
        if pop is not None:
            choice = normalize_choice(
                state.get("power_choice") or state.get("power_mode")
            )
            label = LABELS[choice]
            if str(pop.titleOfSelectedItem()) != label:
                pop.selectItemWithTitle_(label)
        for key, want in (
            ("meeting", meeting),
            ("white", white),
            ("listening", bool(state.get("listening", True))),
            ("demo", bool(orb["demo"])),
            ("show", bool(visible)),
        ):
            box = self._controls.get(key)
            if box is not None:
                state_want = 1 if want else 0
                if int(box.state()) != state_want:
                    box.setState_(state_want)
        mute = self._controls.get("mute")
        if mute is not None:
            label = "Unmute Ultron" if meeting else "Mute Ultron"
            if str(mute.title()) != label:
                mute.setTitle_(label)

    def _hide_orb(self) -> None:
        self.hide()
        _send("show_orb", show=False)

    def _done(self) -> None:
        self.hide()
        callback = getattr(self, "on_dismiss", None)
        if callback is not None:
            callback()

    def _open_ultron(self) -> None:
        self.hide()
        _send("open")

    def _type_message(self) -> None:
        self.hide()
        toggle_text_input()

    def _power_changed(self, sender) -> None:
        label = str(sender.titleOfSelectedItem())
        for item in CHOICES:
            if LABELS[item] == label:
                _quick_set("power_mode", item)
                return

    def _submit_writing(self, _sender) -> None:
        field = self._write_field
        if field is None:
            return
        text = str(field.stringValue()).strip()
        if not text:
            return
        field.setStringValue_("")
        if self._reply_label is not None:
            self._reply_label.setTextColor_(
                NSColor.colorWithCalibratedWhite_alpha_(1.0, 0.85)
            )
            self._reply_label.setStringValue_("Thinking…")
        threading.Thread(
            target=self._write_worker,
            args=(text,),
            daemon=True,
            name="ultron-orb-reply",
        ).start()

    def _write_worker(self, text: str) -> None:
        answer = _ask_text_api(text)
        target = self._reply_target
        if target is None:
            return
        try:
            target.performSelectorOnMainThread_withObject_waitUntilDone_(
                "fire:", answer, False
            )
        except Exception:
            log.warning("Could not show orb reply", exc_info=True)

    def _apply_reply(self, value) -> None:
        if self._reply_label is not None:
            self._reply_label.setStringValue_(str(value or "No reply."))

    def is_typing(self) -> bool:
        """True while the writing box has keyboard focus, to keep the card open."""
        field = self._write_field
        if field is None:
            return False
        try:
            return field.currentEditor() is not None
        except Exception:
            return False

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

    def show_at(self, orb_frame, orb=None) -> None:
        state = _state()
        orb = orb or normalize_orb_settings(state.get("orb"))
        visible = bool(state.get("widget", True))
        actions = hover_actions()
        if actions != self._actions:
            self.hide()
            self._build(actions, orb, visible)
        self._sync(orb, visible)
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
        for btn in getattr(self, "_hover_buttons", []):
            try:
                btn.clear_hover()
            except Exception:
                pass
        if self.visible:
            self.visible = False
            self.panel.orderOut_(None)
            try:
                self.panel.makeFirstResponder_(None)
            except Exception:
                pass


class Orb:
    def __init__(self) -> None:
        state = _state()
        name = state.get("state") or "starting"
        mode = normalize_mode(state.get("power_mode", DEFAULT_MODE))
        white = bool(state.get("transparent_orb"))
        orb = normalize_orb_settings(state.get("orb"))
        self.frames: dict[tuple[str, str], list[NSImage]] = {}
        screen = NSScreen.mainScreen().frame()
        sw, sh = screen.size.width, screen.size.height
        size_px = orb_pixel_size(orb["size"], sw, sh)
        x, y = self._initial_pos(orb, state, sw, sh, size_px)
        self._size = size_px
        self._pos_top = (x, y)
        self._scene_key = orb_scene_key(
            mode, white, orb["accent"], orb["mode"], size_px
        )
        _start_render(mode, white, orb["accent"], orb["mode"], size_px)
        self._height = size_px
        rect = NSMakeRect(x, sh - y - size_px, size_px, size_px)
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
        container = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, size_px, size_px))
        view = _OrbView.alloc().initWithFrame_(NSMakeRect(0, 0, size_px, size_px))
        view._height = size_px
        web = None
        if os.environ.get("ULTRON_ORB_NATIVE_FRAMES") != "1":
            web = _make_web_orb(
                _web_orb_url(
                    _web_accent(orb["accent"], mode, white),
                    orb["mode"],
                    white,
                    bool(orb["demo"]),
                    _web_phase(name),
                ),
                NSMakeRect(0, 0, size_px, size_px),
            )
        if web is not None:
            container.addSubview_(web)
            container.addSubview_(view)
            self.panel.setContentView_(container)
            self.fade_view = None
        else:
            view.setImageScaling_(NSImageScaleProportionallyUpOrDown)
            self.panel.setContentView_(view)
            fade = _FadeView.alloc().initWithFrame_(NSMakeRect(0, 0, size_px, size_px))
            fade.setImageScaling_(NSImageScaleProportionallyUpOrDown)
            fade.setHidden_(True)
            fade.setAlphaValue_(0.0)
            view.addSubview_(fade)
            self.fade_view = fade
        self._container = container if web is not None else None
        self.web = web
        self._web_sent = None
        self._web_last_eval = 0.0
        self.view = view
        self._mode = mode
        self._white = white
        self._orb = orb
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

    def _screen_metrics(self) -> tuple[float, float]:
        frame = NSScreen.mainScreen().frame()
        return frame.size.width, frame.size.height

    def _initial_pos(self, orb, state, sw, sh, size_px):
        if orb["position"] != "free":
            return orb_position(
                orb["position"], sw, sh, size_px, bottom_margin=90
            )
        pos = state.get("pos")
        if isinstance(pos, (list, tuple)) and len(pos) == 2:
            return float(pos[0]), float(pos[1])
        return orb_position("top-right", sw, sh, size_px, bottom_margin=90)

    def _place(self, x: float, y: float, size_px: int) -> None:
        sw, sh = self._screen_metrics()
        x = min(max(0.0, float(x)), max(0.0, sw - size_px))
        y = min(max(0.0, float(y)), max(0.0, sh - size_px))
        if (
            size_px == self._size
            and abs(x - self._pos_top[0]) < 1
            and abs(y - self._pos_top[1]) < 1
        ):
            return
        self._size = size_px
        self._pos_top = (x, y)
        self._height = size_px
        self.panel.setFrame_display_(
            NSMakeRect(x, sh - y - size_px, size_px, size_px), True
        )
        frame = NSMakeRect(0, 0, size_px, size_px)
        if getattr(self, "_container", None) is not None:
            self._container.setFrame_(frame)
        if getattr(self, "web", None) is not None:
            self.web.setFrame_(frame)
        self.view.setFrame_(frame)
        if getattr(self, "fade_view", None) is not None:
            self.fade_view.setFrame_(frame)

    def _sync_web(self, orb, mode: str, white: bool, shown_name: str) -> None:
        payload = {
            "accentColor": _web_accent(orb["accent"], mode, white),
            "mode": orb["mode"],
            "white": bool(white),
            "demo": bool(orb["demo"]),
            "phase": _web_phase(shown_name),
            "level": 0,
        }
        now = time.monotonic()
        if (
            payload != self._web_sent
            or now - self._web_last_eval >= 1.0
        ):
            self._web_sent = payload
            self._web_last_eval = now
            js = (
                "window.__ORBIT_DESKTOP__ && window.__ORBIT_DESKTOP__.update("
                + json.dumps(payload)
                + ")"
            )
            try:
                self.web.evaluateJavaScript_completionHandler_(js, None)
            except Exception:
                pass

    def _schedule(self, seconds: float) -> None:
        if self._timer is not None:
            self._timer.invalidate()
        self._frame_s = seconds
        self._timer = (
            NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
                seconds, self, "tick:", None, True
            )
        )

    def _frames(self, name: str, scene_key: str) -> list[NSImage] | None:
        key = (scene_key, name if name in _STATES else "idle")
        frames = self.frames.get(key)
        if frames is not None:
            return frames
        pil = _cached(_PIL_ORB, key)
        if pil is None:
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
        orb = normalize_orb_settings(state.get("orb"))
        frame_s = float(profile(mode)["orb_frame_s"])
        if abs(frame_s - self._frame_s) > 1e-6:
            self._schedule(frame_s)
        sw, sh = self._screen_metrics()
        size_px = orb_pixel_size(orb["size"], sw, sh)
        visible = state.get("widget", True)
        if not visible:
            if self.visible:
                self.visible = False
                self.panel.orderOut_(None)
            self.hover.hide()
            shown = demo_state(time.monotonic()) if orb["demo"] else name
            self.edge.show(
                shown, mode, white, orb["accent"], orb["mode"], size_px
            )
            return
        self.edge.hide()
        dragging = bool(getattr(self.view, "_dragging", False))
        dropped = time.monotonic() - getattr(self.view, "_last_drop", 0.0) < 1.0
        if not dragging:
            if orb["position"] != "free" and not dropped:
                px, py = orb_position(
                    orb["position"], sw, sh, size_px, bottom_margin=90
                )
            elif dropped:
                panel_frame = self.panel.frame()
                px = float(panel_frame.origin.x)
                py = float(sh - panel_frame.origin.y - panel_frame.size.height)
            else:
                pos = state.get("pos")
                if isinstance(pos, (list, tuple)) and len(pos) == 2:
                    px, py = float(pos[0]), float(pos[1])
                else:
                    px, py = self._pos_top
            self._place(px, py, size_px)
        elif size_px != self._size:
            self._place(self._pos_top[0], self._pos_top[1], size_px)
        shown_name = demo_state(time.monotonic()) if orb["demo"] else name
        if self.web is not None:
            if not self.visible:
                self.visible = True
                self.panel.orderFrontRegardless()
            self.state = name
            self._sync_web(orb, mode, white, shown_name)
            self._update_hover(orb)
            return
        key = orb_scene_key(
            mode, white, orb["accent"], orb["mode"], self._size
        )
        _start_render(mode, white, orb["accent"], orb["mode"], self._size)
        frames = self._frames(shown_name, key)
        if not frames:
            return
        if key != self._scene_key:
            old_frames = self._frames(shown_name, self._scene_key)
            if old_frames:
                old_i = (
                    self.tick if shown_name in ORB_ACTIVE else self.tick // 2
                )
                self.fade_view.setImage_(old_frames[old_i % len(old_frames)])
                self.fade_view.setAlphaValue_(1.0)
                self.fade_view.setHidden_(False)
                self._fade_started = time.monotonic()
            self._scene_key = key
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
        i = self.tick if shown_name in ORB_ACTIVE else self.tick // 2
        self.view.setImage_(frames[i % len(frames)])
        self._update_hover(orb)

    def _on_orb_press(self) -> None:
        """Hide the card and wait for the pointer to leave before showing it again."""
        self._hover_since = 0.0
        self._leave_since = 0.0
        self._hover_blocked = True
        self.hover.hide()

    def _update_hover(self, orb) -> None:
        mouse = NSEvent.mouseLocation()
        frame = self.panel.frame()
        over_orb = _in_rect(mouse, frame)
        over_panel = self.hover.contains(mouse) or self.hover.is_typing()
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
            self.hover.show_at(frame, orb)
            return
        if over_orb and self._hover_blocked:
            return
        if not self._hover_since:
            self._hover_since = now
        elif now - self._hover_since >= HOVER_DELAY:
            self.hover.show_at(frame, orb)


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

    def _frames(self, name: str, scene_key: str) -> list[NSImage] | None:
        key = (scene_key, name if name in _STATES else "idle")
        frames = self.frames.get(key)
        if frames is not None:
            return frames
        pil = _cached(_PIL_EDGE, key)
        if pil is None:
            return None
        frames = [_nsimage(frame) for frame in pil]
        self.frames[key] = frames
        return frames

    def show(
        self,
        name: str,
        mode: str,
        white: bool = False,
        accent: str = "power",
        orb_mode: str = "neural",
        size_px: int = SIZE,
    ) -> None:
        self.tick += 1
        key = orb_scene_key(mode, white, accent, orb_mode, size_px)
        _start_render(mode, white, accent, orb_mode, size_px)
        frames = self._frames(name, key)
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
