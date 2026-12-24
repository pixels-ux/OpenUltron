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
import math
import os
import threading
import time
from urllib.parse import urlencode

import objc
from AppKit import (
    NSAnimationContext,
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
    NSTextAlignmentCenter,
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
from Quartz import (
    CABasicAnimation,
    CAMediaTimingFunction,
    CATransaction,
    kCAMediaTimingFunctionEaseOut,
)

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


def _animate_layer_color(layer, key: str, old, new, duration: float = 0.14) -> None:
    """Animate one CALayer colour property smoothly, ignoring tiny setup errors."""
    if layer is None or old is None or new is None:
        return
    try:
        anim = CABasicAnimation.animationWithKeyPath_(key)
        anim.setFromValue_(old)
        anim.setToValue_(new)
        anim.setDuration_(duration)
        anim.setTimingFunction_(
            CAMediaTimingFunction.functionWithName_(
                kCAMediaTimingFunctionEaseOut
            )
        )
        layer.addAnimation_forKey_(anim, key)
    except Exception:
        pass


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
    """Writing box: only an explicit click lets it take keyboard focus."""

    def acceptsFirstResponder(self):
        return bool(getattr(self, "_allow_focus", False))

    def mouseDown_(self, event):
        self._allow_focus = True
        try:
            NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
            self.window().makeKeyAndOrderFront_(None)
        except Exception:
            pass
        objc.super(_OrbitWriteField, self).mouseDown_(event)


class _HoverButton(NSButton):
    """Panel button with an animated accent hover and optional selected look."""

    def initWithFrame_(self, frame):
        self = objc.super(_HoverButton, self).initWithFrame_(frame)
        if self is None:
            return None
        self._hover_area = None
        self._hovered = False
        self._selected = False
        self._last_style = None
        try:
            self.setWantsLayer_(True)
            layer = self.layer()
            layer.setCornerRadius_(8.0)
        except Exception:
            pass
        self._set_hover(False, animate=False)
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

    def set_selected_(self, on: bool, animate: bool = True) -> None:
        self._selected = bool(on)
        self._apply_style(animate)

    def _set_hover(self, on: bool, animate: bool = True) -> None:
        self._hovered = bool(on)
        self._apply_style(animate)

    def _apply_style(self, animate: bool) -> None:
        r, g, b = (
            _HOVER_RGB[0] / 255.0,
            _HOVER_RGB[1] / 255.0,
            _HOVER_RGB[2] / 255.0,
        )
        if self._selected:
            bg_a = 0.30 if self._hovered else 0.20
            border_a = 0.80 if self._hovered else 0.55
            border_w = 1.0
        elif self._hovered:
            bg_a, border_a, border_w = 0.24, 0.72, 1.0
        else:
            bg_a, border_a, border_w = 0.045, 0.09, 1.0
        style = (r, g, b, bg_a, border_a, border_w)
        if style == self._last_style:
            return
        self._last_style = style
        try:
            layer = self.layer()
            if layer is None:
                return
            bg = NSColor.colorWithCalibratedRed_green_blue_alpha_(
                r, g, b, bg_a
            ).CGColor()
            border = NSColor.colorWithCalibratedRed_green_blue_alpha_(
                r, g, b, border_a
            ).CGColor()
            old_bg = layer.backgroundColor()
            old_border = layer.borderColor()
            CATransaction.begin()
            CATransaction.setDisableActions_(True)
            layer.setBackgroundColor_(bg)
            layer.setBorderColor_(border)
            layer.setBorderWidth_(border_w)
            CATransaction.commit()
            if animate:
                _animate_layer_color(layer, "backgroundColor", old_bg, bg)
                _animate_layer_color(layer, "borderColor", old_border, border)
        except Exception:
            pass

    def clear_hover(self, animate: bool = True) -> None:
        self._set_hover(False, animate)

    def refresh_accent(self) -> None:
        if self._hovered or self._selected:
            self._apply_style(True)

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


def _web_orb_base() -> str:
    """Base URL for the orb page: the live HUD when running, else the API."""
    explicit = os.environ.get("ULTRON_HUD_URL", "").strip()
    if explicit:
        return explicit.rstrip("/")
    ports: list[int] = []
    env_port = os.environ.get("ULTRON_HUD_PORT", "").strip()
    if env_port.isdigit():
        ports.append(int(env_port))
    ports.extend(range(5173, 5183))
    try:
        import httpx
    except Exception:
        return _api_base()
    for port in ports:
        try:
            r = httpx.get(f"http://127.0.0.1:{port}/", timeout=0.25)
            if "<title>Ultron</title>" in r.text:
                return f"http://127.0.0.1:{port}"
        except Exception:
            continue
    return _api_base()


def _web_orb_url(
    accent_color: str,
    orb_mode: str,
    white: bool,
    demo: bool,
    phase: str,
    music: bool = False,
) -> str:
    base = _web_orb_base()
    query = urlencode(
        {
            "accent": accent_color,
            "mode": orb_mode,
            "white": "1" if white else "0",
            "demo": "1" if demo else "0",
            "phase": phase,
            "music": "1" if music else "0",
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
    """Organised Orbit panel: writing, tabs, and animated accent feedback."""

    WIDTH = 360
    HEIGHT = 356
    PAD = 14
    HEADER_H = 30
    WRITE_H = 30
    REPLY_H = 32
    TAB_H = 28
    CONTENT_H = 180
    GAP = 8

    def __init__(self) -> None:
        self.visible = False
        self.on_dismiss = None
        self._actions: list[tuple[str, str]] = []
        self._targets: list[object] = []
        self._controls: dict[str, object] = {}
        self._hover_buttons: list[object] = []
        self._tab_buttons: dict[str, object] = {}
        self._section_views: dict[str, object] = {}
        self._tab_order = (
            ("controls", "Controls"),
            ("actions", "Quick actions"),
            ("look", "Orb look"),
        )
        self._active_tab = "controls"
        self._write_field = None
        self._reply_label = None
        self._reply_target = None
        self._dot_layer = None
        self._dot_style = None
        self._hide_timer = None
        self._size = (self.WIDTH, self.HEIGHT)
        self._build(
            hover_actions(),
            normalize_orb_settings(_state().get("orb")),
            bool(_state().get("widget", True)),
        )

    def _label(
        self,
        x,
        y,
        width,
        height,
        text,
        bold=False,
        muted=False,
        size=12,
    ):
        label = NSTextField.alloc().initWithFrame_(
            NSMakeRect(x, y, width, height)
        )
        label.setStringValue_(text)
        label.setBezeled_(False)
        label.setDrawsBackground_(False)
        label.setEditable_(False)
        label.setSelectable_(False)
        label.setFont_(
            NSFont.boldSystemFontOfSize_(size)
            if bold
            else NSFont.systemFontOfSize_(size)
        )
        label.setTextColor_(
            NSColor.colorWithCalibratedWhite_alpha_(1.0, 0.55 if muted else 0.88)
        )
        return label

    def _popup(self, x, y, width, height, items, current, handler):
        pop = NSPopUpButton.alloc().initWithFrame_pullsDown_(
            NSMakeRect(x, y, width, height), False
        )
        try:
            pop.setFont_(NSFont.systemFontOfSize_(11.5))
        except Exception:
            pass
        pop.addItemsWithTitles_(items)
        if current in items:
            pop.selectItemWithTitle_(current)

        def run(sender):
            self._blur_write()
            handler(sender)

        target = _ControlTarget.alloc().initWithHandler_(run)
        pop.setTarget_(target)
        pop.setAction_("fire:")
        self._targets.append(target)
        return pop

    def _button(self, x, y, width, height, title, handler, bold=False):
        btn = _HoverButton.alloc().initWithFrame_(NSMakeRect(x, y, width, height))
        btn.setTitle_(title)
        btn.setBordered_(False)
        btn.setFont_(
            NSFont.boldSystemFontOfSize_(11.5)
            if bold
            else NSFont.systemFontOfSize_(11.5)
        )
        btn.setButtonType_(NSMomentaryChangeButton)
        def run(_sender):
            self._blur_write()
            handler()

        target = _ControlTarget.alloc().initWithHandler_(run)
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

        def run(sender):
            self._blur_write()
            handler(sender)

        target = _ControlTarget.alloc().initWithHandler_(run)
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
        self._tab_buttons = {}
        self._section_views = {}
        self._dot_layer = None
        self._dot_style = None
        if self._hide_timer is not None:
            try:
                self._hide_timer.invalidate()
            except Exception:
                pass
            self._hide_timer = None
        if self._active_tab not in ("controls", "actions", "look"):
            self._active_tab = "controls"
        width, height = self.WIDTH, self.HEIGHT
        pad = self.PAD
        inner_w = width - pad * 2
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
                0.07, 0.075, 0.10, 0.96
            ).CGColor()
        )
        layer.setCornerRadius_(16.0)
        layer.setBorderWidth_(1.0)
        layer.setBorderColor_(
            NSColor.colorWithCalibratedWhite_alpha_(1.0, 0.14).CGColor()
        )
        self.panel.setContentView_(view)

        state = _state()
        meeting = bool(state.get("meeting_mode"))
        white = bool(state.get("transparent_orb"))
        listening = bool(state.get("listening", True))
        choice = normalize_choice(
            state.get("power_choice") or state.get("power_mode")
        )
        accent_labels = list(ACCENT_LABELS.values())
        accent_by_label = {v: k for k, v in ACCENT_LABELS.items()}
        mode_labels = list(ORB_MODE_LABELS.values())
        mode_by_label = {v: k for k, v in ORB_MODE_LABELS.items()}
        pos_labels = list(ORB_POSITION_LABELS.values())
        pos_by_label = {v: k for k, v in ORB_POSITION_LABELS.items()}
        size_labels = [name for _value, name in ORB_SIZE_CHOICES]

        y = height - pad
        # Header
        y -= self.HEADER_H
        dot = NSView.alloc().initWithFrame_(NSMakeRect(pad, y + 11, 8, 8))
        dot.setWantsLayer_(True)
        dot_layer = dot.layer()
        if dot_layer is not None:
            dot_layer.setCornerRadius_(4.0)
            dot_layer.setBackgroundColor_(
                NSColor.colorWithCalibratedRed_green_blue_alpha_(
                    _HOVER_RGB[0] / 255.0,
                    _HOVER_RGB[1] / 255.0,
                    _HOVER_RGB[2] / 255.0,
                    1.0,
                ).CGColor()
            )
            self._dot_layer = dot_layer
        view.addSubview_(dot)
        view.addSubview_(
            self._label(pad + 15, y + 7, 44, 16, "Orbit", bold=True, size=13)
        )
        view.addSubview_(
            self._label(
                pad + 58, y + 8, 130, 15, "quick settings", muted=True, size=10.5
            )
        )
        view.addSubview_(
            self._button(
                width - pad - 48 - 6 - 66,
                y + 4,
                66,
                22,
                "Hide orb",
                self._hide_orb,
            )
        )
        view.addSubview_(
            self._button(
                width - pad - 48, y + 4, 48, 22, "Done", self._done, bold=True
            )
        )

        # Writing box and one-line reply area
        y -= self.GAP + self.WRITE_H
        send_w = 58
        field_w = inner_w - send_w - 6
        self._write_field = _OrbitWriteField.alloc().initWithFrame_(
            NSMakeRect(pad, y + 2, field_w, 26)
        )
        self._write_field.setPlaceholderString_("Write to Ultron\u2026")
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
            NSMakeRect(width - pad - send_w, y + 2, send_w, 26)
        )
        send.setTitle_("Send")
        send.setBordered_(False)
        send.setFont_(NSFont.boldSystemFontOfSize_(11.5))
        send.setButtonType_(NSMomentaryChangeButton)
        send.setTarget_(write_target)
        send.setAction_("fire:")
        self._hover_buttons.append(send)
        view.addSubview_(send)
        self._write_field._allow_focus = False
        self._controls["write"] = self._write_field
        y -= 4 + self.REPLY_H
        self._reply_label = self._label(
            pad,
            y,
            inner_w,
            self.REPLY_H,
            "Type a message and press Enter",
            muted=True,
            size=11,
        )
        self._reply_label.cell().setWraps_(True)
        self._reply_label.setUsesSingleLineMode_(False)
        view.addSubview_(self._reply_label)
        self._reply_target = _CallbackTarget.alloc().initWithHandler_(
            self._apply_reply
        )
        self._targets.append(self._reply_target)

        # Tab strip
        y -= self.GAP + self.TAB_H
        tab_gap = 6
        tab_w = (inner_w - tab_gap * 2) // 3
        for i, (key, label) in enumerate(self._tab_order):
            btn = _HoverButton.alloc().initWithFrame_(
                NSMakeRect(pad + i * (tab_w + tab_gap), y + 1, tab_w, 26)
            )
            btn.setTitle_(label)
            btn.setBordered_(False)
            btn.setAlignment_(NSTextAlignmentCenter)
            btn.setFont_(NSFont.boldSystemFontOfSize_(11))
            btn.setButtonType_(NSMomentaryChangeButton)
            target = _ControlTarget.alloc().initWithHandler_(
                lambda _sender, name=key: self._select_tab(name)
            )
            btn.setTarget_(target)
            btn.setAction_("fire:")
            self._targets.append(target)
            self._hover_buttons.append(btn)
            self._tab_buttons[key] = btn
            view.addSubview_(btn)

        # Page holder and three section views
        holder = NSView.alloc().initWithFrame_(
            NSMakeRect(pad, pad, inner_w, self.CONTENT_H)
        )
        holder.setWantsLayer_(True)
        view.addSubview_(holder)
        for key, _label_text in self._tab_order:
            sec = NSView.alloc().initWithFrame_(
                NSMakeRect(0, 0, inner_w, self.CONTENT_H)
            )
            sec.setWantsLayer_(True)
            sec.setHidden_(True)
            holder.addSubview_(sec)
            self._section_views[key] = sec

        # Controls section
        sec = self._section_views["controls"]
        row_h = 28
        row_gap = 10
        top = self.CONTENT_H - 8
        r1 = top - row_h
        r2 = r1 - row_gap - row_h
        r3 = r2 - row_gap - row_h
        r4 = r3 - row_gap - row_h
        half = (inner_w - 8) // 2
        meeting_box = self._checkbox(
            0,
            r1 + 1,
            half,
            26,
            "Meeting mode",
            meeting,
            lambda sender: _quick_set("meeting_mode", bool(sender.state())),
        )
        sec.addSubview_(meeting_box)
        self._controls["meeting"] = meeting_box
        white_box = self._checkbox(
            half + 8,
            r1 + 1,
            half,
            26,
            "White orb",
            white,
            lambda sender: _quick_set("transparent_orb", bool(sender.state())),
        )
        sec.addSubview_(white_box)
        self._controls["white"] = white_box
        listen_box = self._checkbox(
            0,
            r2 + 1,
            inner_w,
            26,
            'Listen for "Ultron"',
            listening,
            lambda sender: _quick_set("listening", bool(sender.state())),
        )
        sec.addSubview_(listen_box)
        self._controls["listening"] = listen_box
        sec.addSubview_(
            self._label(2, r3 + 7, 54, 16, "Power", muted=True, size=11)
        )
        pop = self._popup(
            62,
            r3 + 1,
            inner_w - 62,
            26,
            [LABELS[c] for c in CHOICES],
            LABELS[choice],
            self._power_changed,
        )
        sec.addSubview_(pop)
        self._controls["power"] = pop
        sec.addSubview_(
            self._button(
                0, r4 + 1, 124, 26, "Type a message", self._type_message
            )
        )
        mute = self._button(
            130,
            r4 + 1,
            94,
            26,
            "Unmute Ultron" if meeting else "Mute Ultron",
            _toggle_mute,
        )
        sec.addSubview_(mute)
        self._controls["mute"] = mute
        open_btn = self._button(
            230, r4 + 1, inner_w - 230, 26, "Open Ultron", self._open_ultron, bold=True
        )
        sec.addSubview_(open_btn)

        # Quick actions section
        sec = self._section_views["actions"]
        btn_w = (inner_w - 8) // 2
        for i, (label, _prompt) in enumerate(self._actions):
            col = i % 2
            row_i = i // 2
            by = top - 26 - row_i * 34
            btn = self._button(
                col * (btn_w + 8),
                by,
                btn_w,
                26,
                label,
                lambda title=label: self._activate(title),
            )
            btn.setAlignment_(NSTextAlignmentLeft)
            btn.setFont_(NSFont.systemFontOfSize_(10.5 if len(label) > 15 else 11))
            sec.addSubview_(btn)

        # Orb look section: a tidy two-column grid
        sec = self._section_views["look"]
        cell_w = (inner_w - 12) // 2
        look_rows = (130, 78, 26)

        def look_label(col, row_y, text):
            sec.addSubview_(
                self._label(
                    col * (cell_w + 12),
                    row_y + 30,
                    cell_w,
                    14,
                    text,
                    bold=True,
                    muted=True,
                    size=10.5,
                )
            )

        look_label(0, look_rows[0], "Accent")
        pop = self._popup(
            0,
            look_rows[0],
            cell_w,
            26,
            accent_labels,
            ACCENT_LABELS[orb["accent"]],
            lambda sender: self._send_choice("accent", sender, accent_by_label),
        )
        sec.addSubview_(pop)
        self._controls["accent"] = pop
        look_label(1, look_rows[0], "Orb style")
        pop = self._popup(
            cell_w + 12,
            look_rows[0],
            cell_w,
            26,
            mode_labels,
            ORB_MODE_LABELS[orb["mode"]],
            lambda sender: self._send_choice("mode", sender, mode_by_label),
        )
        sec.addSubview_(pop)
        self._controls["mode"] = pop
        look_label(0, look_rows[1], "Position")
        pop = self._popup(
            0,
            look_rows[1],
            cell_w,
            26,
            pos_labels,
            ORB_POSITION_LABELS[orb["position"]],
            lambda sender: self._send_choice("position", sender, pos_by_label),
        )
        sec.addSubview_(pop)
        self._controls["position"] = pop
        look_label(1, look_rows[1], "Size")
        pop = self._popup(
            cell_w + 12,
            look_rows[1],
            cell_w,
            26,
            size_labels,
            size_label(orb["size"]),
            self._send_size,
        )
        sec.addSubview_(pop)
        self._controls["size"] = pop
        look_label(0, look_rows[2], "Demo")
        demo_box = self._checkbox(
            0,
            look_rows[2] + 1,
            cell_w,
            24,
            "Tour every state",
            orb["demo"],
            lambda sender: _send("orb_settings", orb={"demo": bool(sender.state())}),
        )
        sec.addSubview_(demo_box)
        self._controls["demo"] = demo_box
        look_label(1, look_rows[2], "Visible")
        show_box = self._checkbox(
            cell_w + 12,
            look_rows[2] + 1,
            cell_w,
            24,
            "Show orb",
            visible,
            lambda sender: _send("show_orb", show=bool(sender.state())),
        )
        sec.addSubview_(show_box)
        self._controls["show"] = show_box
        self._select_tab(self._active_tab, animate=False)

    def _blur_write(self) -> None:
        try:
            self.panel.makeFirstResponder_(None)
        except Exception:
            pass

    def _select_tab(self, name: str, animate: bool = True) -> None:
        if name not in self._section_views:
            return
        self._blur_write()
        old = self._active_tab
        self._active_tab = name
        for key, btn in self._tab_buttons.items():
            try:
                btn.set_selected_(key == name, animate=animate)
            except Exception:
                pass
        for key, sec in self._section_views.items():
            try:
                if key == name:
                    sec.setHidden_(False)
                    if animate and key != old:
                        f = sec.frame()
                        sec.setAlphaValue_(0.0)
                        sec.setFrameOrigin_(NSMakePoint(8.0, f.origin.y))
                        try:
                            NSAnimationContext.beginGrouping()
                            ctx = NSAnimationContext.currentContext()
                            ctx.setDuration_(0.16)
                            try:
                                ctx.setTimingFunction_(
                                    CAMediaTimingFunction.functionWithName_(
                                        kCAMediaTimingFunctionEaseOut
                                    )
                                )
                            except Exception:
                                pass
                            sec.animator().setAlphaValue_(1.0)
                            sec.animator().setFrameOrigin_(
                                NSMakePoint(0.0, f.origin.y)
                            )
                            NSAnimationContext.endGrouping()
                        except Exception:
                            sec.setAlphaValue_(1.0)
                            sec.setFrameOrigin_(NSMakePoint(0.0, f.origin.y))
                    else:
                        sec.setAlphaValue_(1.0)
                        sec.setFrameOrigin_(NSMakePoint(0.0, sec.frame().origin.y))
                else:
                    sec.setHidden_(True)
                    sec.setAlphaValue_(1.0)
                    sec.setFrameOrigin_(NSMakePoint(0.0, sec.frame().origin.y))
            except Exception:
                pass

    def _send_choice(self, key: str, sender, by_label) -> None:
        label = str(sender.titleOfSelectedItem())
        if label in by_label:
            _send("orb_settings", orb={key: by_label[label]})

    def _send_size(self, sender) -> None:
        label = str(sender.titleOfSelectedItem())
        _send("orb_settings", orb={"size": size_value(label)})

    def _set_dot_color(self) -> None:
        layer = self._dot_layer
        if layer is None:
            return
        r, g, b = _HOVER_RGB
        style = (r, g, b)
        if style == self._dot_style:
            return
        self._dot_style = style
        try:
            new = NSColor.colorWithCalibratedRed_green_blue_alpha_(
                r / 255.0, g / 255.0, b / 255.0, 1.0
            ).CGColor()
            old = layer.backgroundColor()
            CATransaction.begin()
            CATransaction.setDisableActions_(True)
            layer.setBackgroundColor_(new)
            CATransaction.commit()
            _animate_layer_color(layer, "backgroundColor", old, new)
        except Exception:
            pass

    def _sync(self, orb: dict, visible: bool = True) -> None:
        state = _state()
        _set_hover_accent(_hover_rgb_for(orb, state))
        self._set_dot_color()
        for btn in getattr(self, "_hover_buttons", []):
            try:
                btn.refresh_accent()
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
        self.hide(animate=False)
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
            self._reply_label.setStringValue_("Thinking\u2026")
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
        if self._hide_timer is not None:
            try:
                self._hide_timer.invalidate()
            except Exception:
                pass
            self._hide_timer = None
        state = _state()
        orb = orb or normalize_orb_settings(state.get("orb"))
        visible = bool(state.get("widget", True))
        actions = hover_actions()
        if actions != self._actions:
            self.hide(animate=False)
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
        target = NSMakePoint(x, y)
        if not self.visible:
            self.visible = True
            self.panel.setAlphaValue_(0.0)
            self.panel.setFrameOrigin_(NSMakePoint(x, y - 8))
            self.panel.orderFrontRegardless()
            try:
                NSAnimationContext.beginGrouping()
                ctx = NSAnimationContext.currentContext()
                ctx.setDuration_(0.18)
                try:
                    ctx.setTimingFunction_(
                        CAMediaTimingFunction.functionWithName_(
                            kCAMediaTimingFunctionEaseOut
                        )
                    )
                except Exception:
                    pass
                self.panel.animator().setAlphaValue_(1.0)
                self.panel.animator().setFrameOrigin_(target)
                NSAnimationContext.endGrouping()
            except Exception:
                self.panel.setAlphaValue_(1.0)
                self.panel.setFrameOrigin_(target)
        else:
            current = self.panel.frame().origin
            if abs(current.x - x) > 0.5 or abs(current.y - y) > 0.5:
                self.panel.setFrameOrigin_(target)
        self.update_hover_at(NSEvent.mouseLocation())

    def update_hover_at(self, point) -> None:
        """Track which panel control sits under the pointer, even on a panel."""
        if not self.visible:
            return
        try:
            frame = self.panel.frame()
            local = NSMakePoint(
                point.x - frame.origin.x, point.y - frame.origin.y
            )
            node = self.panel.contentView().hitTest_(local)
            hovered = None
            while node is not None:
                if isinstance(node, _HoverButton):
                    hovered = node
                    break
                node = node.superview()
            for btn in self._hover_buttons:
                want = btn is hovered
                if btn._hovered != want:
                    btn._set_hover(want)
        except Exception:
            pass

    def contains(self, point) -> bool:
        return self.visible and _in_rect(point, self.panel.frame())

    def finishHide_(self, _timer=None) -> None:
        self._hide_timer = None
        if self.visible:
            return
        self.panel.orderOut_(None)
        self.panel.setAlphaValue_(1.0)
        try:
            self.panel.makeFirstResponder_(None)
        except Exception:
            pass

    def hide(self, animate: bool = True) -> None:
        if not self.visible:
            return
        self.visible = False
        # Leave the writing box at once, so hidden typing focus cannot reopen it.
        self._blur_write()
        field = self._write_field
        if field is not None:
            try:
                field._allow_focus = False
            except Exception:
                pass
        if self._hide_timer is not None:
            try:
                self._hide_timer.invalidate()
            except Exception:
                pass
            self._hide_timer = None
        for btn in getattr(self, "_hover_buttons", []):
            try:
                btn.clear_hover(False)
            except Exception:
                pass
        if not animate:
            self.finishHide_()
            return
        try:
            NSAnimationContext.beginGrouping()
            ctx = NSAnimationContext.currentContext()
            ctx.setDuration_(0.12)
            try:
                ctx.setTimingFunction_(
                    CAMediaTimingFunction.functionWithName_(
                        kCAMediaTimingFunctionEaseOut
                    )
                )
            except Exception:
                pass
            self.panel.animator().setAlphaValue_(0.0)
            NSAnimationContext.endGrouping()
            self._hide_timer = (
                NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
                    0.13, self, "finishHide:", None, False
                )
            )
        except Exception:
            self.finishHide_()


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
                    bool(state.get("music_playing")),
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
        # Music glow overlay: brighter on the beat and energy peaks. Orb stays in place.
        # The orb stays at one fixed place; only this overlay changes.
        if orb["mode"] == "classic":
            glow = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, size_px, size_px))
            glow.setWantsLayer_(True)
            glow_layer = glow.layer()
            glow_layer.setCornerRadius_(size_px / 2.0)
            glow_layer.setMasksToBounds_(True)
            glow.layer().setBackgroundColor_(
                NSColor.colorWithCalibratedRed_green_blue_alpha_(
                    1.0, 1.0, 1.0, 0.0
                ).CGColor()
            )
            view.addSubview_(glow)
            self._glow = glow
            self._glow_layer = glow_layer
            self._glow_blur = None
        else:
            self._glow = None
            self._glow_layer = None
            self._glow_blur = None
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

    def _sync_web(
        self,
        orb,
        mode: str,
        white: bool,
        shown_name: str,
        music: bool = False,
    ) -> None:
        payload = {
            "accentColor": _web_accent(orb["accent"], mode, white),
            "mode": orb["mode"],
            "white": bool(white),
            "demo": bool(orb["demo"]),
            "phase": _web_phase(shown_name),
            "level": 0,
            "musicPlaying": bool(music),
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
        base_x, base_y = self._pos_top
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
            base_x, base_y = px, py
        elif size_px != self._size:
            self._place(self._pos_top[0], self._pos_top[1], size_px)
            base_x, base_y = self._pos_top
        shown_name = demo_state(time.monotonic()) if orb["demo"] else name
        music = bool(state.get("music_playing")) and not orb["demo"]
        if self.web is not None:
            if not self.visible:
                self.visible = True
                self.panel.orderFrontRegardless()
            self.state = name
            self._sync_web(orb, mode, white, shown_name, music)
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
        i = (
            self.tick
            if (shown_name in ORB_ACTIVE or music)
            else self.tick // 2
        )
        self.view.setImage_(frames[i % len(frames)])
        if music and getattr(self, "_glow", None) is not None:
            phase = time.monotonic()
            # Beat pulse + slow energy swells = drops and heavy parts feel.
            beat = math.pow(0.5 + 0.5 * math.sin(phase * 2 * math.pi * 1.9), 2)
            energy = 0.55 * beat + 0.18 * math.sin(phase * 2 * math.pi * 0.95 + 0.6)
            energy = max(0.0, energy)
            glow_alpha = 0.06 + 0.55 * energy
            glow_alpha = max(0.0, min(1.0, glow_alpha))
            try:
                r, g, b = orb_accent_rgb(
                    orb["accent"],
                    white=bool(white),
                    mode=str(state.get("power_mode") or DEFAULT_MODE),
                )
                color = NSColor.colorWithCalibratedRed_green_blue_alpha_(
                    r / 255.0, g / 255.0, b / 255.0, glow_alpha
                )
                self._glow_layer.setBackgroundColor_(color.CGColor())
                self._glow.setAlphaValue_(max(0.0, min(1.0, energy * 0.9)))
                self._glow.setHidden_(False)
            except Exception:
                pass
        elif getattr(self, "_glow", None) is not None:
            try:
                self._glow.setAlphaValue_(0.0)
                self._glow.setHidden_(True)
            except Exception:
                pass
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
        # A press outside the panel and orb closes it at once, like Done.
        pressed = int(NSEvent.pressedMouseButtons()) != 0
        was_pressed = getattr(self, "_mouse_was_down", False)
        self._mouse_was_down = pressed
        if (
            self.hover.visible
            and pressed
            and not was_pressed
            and not over_orb
            and not self.hover.contains(mouse)
        ):
            self.hover.hide()
            self._hover_since = 0.0
            self._leave_since = 0.0
            return
        over_panel = self.hover.contains(mouse) or (
            self.hover.visible and self.hover.is_typing()
        )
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
