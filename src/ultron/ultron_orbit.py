"""Always-on-top Orbit desktop orb (macOS AppKit).

Runs the floating orb as its own lightweight native process. It uses the same
``ultron_orb`` AppKit window (floating NSPanel on every Space), the same hover
Quick settings card, drag-to-move, click-to-open, and right-click mute toggle
as the web Orbit. When the full desktop app is not running, Orbit also runs the
local "Ultron" voice loop so its Listening switch works on its own.

All Quick settings switches (meeting mode, white orb, listening, power mode)
are read from and written to the real Ultron backend at
``/v1/ultron/quick_controls``. Run with ``ultron orbit`` or
``python -m ultron.ultron_orbit``.
"""

from __future__ import annotations

import json
import logging
import os
import signal
import sys
import threading
import time
import webbrowser
from pathlib import Path
from urllib.parse import quote

from ultron.core.paths import get_config_dir
from ultron.orb_render import ACCENTS, normalize_orb_settings
from ultron.power_mode import (
    migrate_settings,
    mode_for_choice,
    normalize_choice,
)

API_DEFAULT = "http://127.0.0.1:8000"
STATE_FILE = get_config_dir() / "orbit_state.json"
CMD_FILE = get_config_dir() / "orbit_cmd.json"
DESKTOP_FILE = get_config_dir() / "desktop.json"

log = logging.getLogger(__name__)


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_json(path: Path, data: dict) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        log.warning("Could not write %s", path, exc_info=True)


def _desktop_app_running() -> bool:
    """True when the full desktop tray app holds its single-instance lock."""
    if sys.platform == "win32":
        try:
            import ctypes

            k32 = ctypes.windll.kernel32
            k32.OpenMutexW.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_wchar_p]
            k32.OpenMutexW.restype = ctypes.c_void_p
            k32.CloseHandle.argtypes = [ctypes.c_void_p]
            handle = k32.OpenMutexW(0x00100000, False, "Local\\UltronDesktop")
            if handle:
                k32.CloseHandle(handle)
                return True
        except Exception:
            pass
        return False
    if sys.platform != "darwin":
        return False
    path = get_config_dir() / "desktop.lock"
    if not path.exists():
        return False
    try:
        import fcntl

        with open(path, "r+") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                return True
            fcntl.flock(lock, fcntl.LOCK_UN)
    except OSError:
        return False
    return False


def _hud_base(api: str) -> str:
    """Base URL of the HUD: the Vite dev server when running, else the backend."""
    explicit = os.environ.get("ULTRON_HUD_URL", "").strip()
    if explicit:
        return explicit.rstrip("/")
    env_port = os.environ.get("ULTRON_HUD_PORT", "").strip()
    ports = [int(env_port)] if env_port.isdigit() else range(5173, 5183)
    for port in ports:
        try:
            import httpx

            r = httpx.get(f"http://localhost:{port}/", timeout=0.4)
            if "<title>Ultron</title>" in r.text:
                return f"http://localhost:{port}"
        except Exception:
            continue
    return api


def open_hud(query: str = "", api: str = API_DEFAULT) -> None:
    """Open the main Ultron page (or a deep link) in the browser."""
    url = _hud_base(api) + "/ultron" + query

    def go() -> None:
        try:
            webbrowser.open(url)
        except Exception:
            log.warning("Could not open %s", url, exc_info=True)

    threading.Thread(target=go, daemon=True, name="ultron-orbit-open").start()


class _OrbitVoiceApp:
    """Small desktop-app shim so standalone Orbit can use the same Ears loop."""

    def __init__(self, controller: "OrbitController") -> None:
        from ultron import ultron_desktop as desktop

        desktop.API = controller.api
        self.controller = controller
        self.done = controller.done
        self.s = desktop.load_settings()
        with controller._lock:
            controls = dict(controller.controls)
        self.s["listening"] = bool(controls.get("listening", True))
        self.s["meeting_mode"] = bool(controls.get("meeting_mode"))
        self.hud_listening = False
        self.audio_playing = bool(
            controls.get("audio_playing", controls.get("music_playing"))
        )
        self.conversing = False
        self.state = "idle"
        self.mouth = desktop.Mouth(self.s)
        self.brain = desktop.Brain(self.mouth)
        self.ears = desktop.Ears(self)

    def set_state(self, state: str) -> None:
        if state != self.state:
            self.state = state
            self.controller.voice_state = state


class _OrbitUiApp:
    """App adapter so the Windows Tk orb can draw the standalone Orbit."""

    is_orbit_only = True

    def __init__(self, controller: "OrbitController") -> None:
        self.controller = controller
        self.s: dict = {}
        self._refresh()

    @property
    def done(self) -> bool:
        return self.controller.done.is_set()

    @property
    def state(self) -> str:
        self._refresh()
        try:
            return str(self.controller.state().get("state") or "starting")
        except Exception:
            return "starting"

    @property
    def music_playing(self) -> bool:
        with self.controller._lock:
            return bool(self.controller.controls.get("music_playing"))

    def _refresh(self) -> None:
        controller = self.controller
        desktop = controller._read_desktop()
        orb = normalize_orb_settings(desktop.get("orb"))
        with controller._lock:
            controls = dict(controller.controls)
        self.s = {
            **desktop,
            "orb": orb,
            "widget": bool(desktop.get("widget", True)),
            "widget_pos": desktop.get("pos"),
            "transparent_orb": bool(controls.get("white_orb")),
            "meeting_mode": bool(controls.get("meeting_mode")),
            "listening": bool(controls.get("listening", True)),
            "private_voice": bool(controls.get("private_voice")),
            "power_mode": normalize_choice(controls.get("power_mode")),
        }

    def _later(self, fn) -> None:
        threading.Thread(target=fn, daemon=True, name="ultron-orbit-ui").start()

    def toggle(self, key: str) -> None:
        self._later(
            lambda: self.controller.handle_command({"cmd": "toggle", "key": key})
        )

    def set_quick_control(self, key: str, value) -> None:
        if key not in ("meeting_mode", "transparent_orb", "listening", "private_voice"):
            return
        self._later(lambda: self.controller.set_control(key, bool(value)))

    def toggle_mute(self) -> bool:
        with self.controller._lock:
            controls = dict(self.controller.controls)
        muted = not bool(controls.get("meeting_mode"))

        def work() -> None:
            self.controller.set_control("meeting_mode", muted)
            self.controller.set_control("listening", not muted)

        self._later(work)
        return muted

    def set_power_mode(self, choice: str) -> None:
        self._later(lambda: self.controller.set_control("power_mode", choice))

    def set_orb_settings(self, partial: dict) -> None:
        self._later(
            lambda: self.controller.handle_command(
                {"cmd": "orb_settings", "orb": dict(partial or {})}
            )
        )

    def set_orb_visible(self, show: bool) -> None:
        self._later(
            lambda: self.controller.handle_command(
                {"cmd": "show_orb", "show": bool(show)}
            )
        )

    def toggle_widget(self) -> None:
        self._later(lambda: self.controller.handle_command({"cmd": "toggle_widget"}))

    def ask_async(self, text: str) -> None:
        text = str(text or "").strip()
        if text:
            self._later(
                lambda: self.controller.handle_command({"cmd": "ask", "text": text})
            )

    def open_settings(self) -> None:
        self._later(
            lambda: self.controller.handle_command({"cmd": "open_settings"})
        )

    def open_hud(self) -> None:
        self._later(lambda: self.controller.handle_command({"cmd": "open"}))

    def save_widget_position(self, pos: list[int]) -> None:
        self._later(
            lambda: self.controller.handle_command({"cmd": "move", "pos": list(pos)})
        )

    def quit(self) -> None:
        self.controller.stop()


class OrbitController:
    """Owns the standalone orb's state file, commands and backend quick controls."""

    def __init__(
        self,
        api: str | None = None,
        state_path: Path | None = None,
        cmd_path: Path | None = None,
        desktop_path: Path | None = None,
        open_url=None,
    ) -> None:
        self.api = (
            api
            or os.environ.get("ULTRON_API_URL")
            or API_DEFAULT
        ).rstrip("/")
        self.state_path = Path(state_path or STATE_FILE)
        self.cmd_path = Path(cmd_path or CMD_FILE)
        self.desktop_path = Path(desktop_path or DESKTOP_FILE)
        self._open = open_url or (lambda query: open_hud(query, self.api))
        self.controls: dict = {
            "meeting_mode": False,
            "white_orb": False,
            "listening": True,
            "private_voice": False,
            "power_mode": "auto",
            "on_battery": False,
            "music_playing": False,
        }
        self.done = threading.Event()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self.voice: _OrbitVoiceApp | None = None
        self.voice_state = "idle"
        self.audio_playing = False
        self.hud_listening = False
        self._events_at = 0.0

    # -- desktop.json (orb look, visibility, dragged position) -----------

    def _read_desktop(self) -> dict:
        data = migrate_settings(_read_json(self.desktop_path))
        data.setdefault("orb", normalize_orb_settings(data.get("orb")))
        data.setdefault("widget", True)
        return data

    def _write_desktop(self, data: dict) -> None:
        data["orb"] = normalize_orb_settings(data.get("orb"))
        _write_json(self.desktop_path, data)

    # -- real backend quick controls -------------------------------------

    def fetch_controls(self) -> dict | None:
        try:
            import httpx

            r = httpx.get(f"{self.api}/v1/ultron/quick_controls", timeout=2)
            if not r.is_success:
                return None
            data = r.json()
        except Exception:
            return None
        if not isinstance(data, dict):
            return None
        with self._lock:
            self.controls = dict(data)
            self.audio_playing = bool(
                data.get("audio_playing", data.get("music_playing"))
            )
        return data

    def set_control(self, key: str, value) -> dict | None:
        try:
            import httpx

            r = httpx.post(
                f"{self.api}/v1/ultron/quick_controls",
                json={"key": key, "value": value},
                timeout=4,
            )
            if not r.is_success:
                return None
            data = r.json()
        except Exception:
            return None
        if isinstance(data, dict):
            with self._lock:
                self.controls = dict(data)
            return data
        return None

    def toggle_mute(self) -> bool:
        """Toggle the real backend mute state and return the new muted value."""
        fresh = self.fetch_controls()
        controls = fresh if fresh is not None else self.controls
        next_muted = not bool(controls.get("meeting_mode"))
        self.set_control("meeting_mode", next_muted)
        self.set_control("listening", not next_muted)
        return next_muted

    # -- state written for the AppKit orb --------------------------------

    def state(self) -> dict:
        desktop = self._read_desktop()
        orb = normalize_orb_settings(desktop.get("orb"))
        # Keep the orb colour on the main Ultron accent shared through Quick controls.
        shared = desktop.get("accent")
        if not (isinstance(shared, str) and shared in ACCENTS):
            shared = "ultron"
        if orb["accent"] != "power":
            orb["accent"] = shared
        widget = bool(desktop.get("widget", True))
        with self._lock:
            controls = dict(self.controls)
        choice = normalize_choice(controls.get("power_mode"))
        on_battery = controls.get("on_battery")
        plugged = (not bool(on_battery)) if isinstance(on_battery, bool) else None
        effective = mode_for_choice(choice, plugged=plugged)
        listening = bool(controls.get("listening", True))
        meeting = bool(controls.get("meeting_mode"))
        return {
            "state": (self.voice_state or "idle")
            if (listening and not meeting)
            else "paused",
            "widget": widget,
            "pos": desktop.get("pos"),
            "power_mode": effective,
            "power_choice": choice,
            "transparent_orb": bool(controls.get("white_orb")),
            "meeting_mode": meeting,
            "listening": listening,
            "private_voice": bool(controls.get("private_voice")),
            "music_playing": bool(controls.get("music_playing")),
            "orb": orb,
            "api": self.api,
        }

    def write_state(self) -> None:
        _write_json(self.state_path, self.state())

    # -- commands from the orb -------------------------------------------

    def handle_command(self, data: dict) -> None:
        cmd = str(data.get("cmd") or "")
        if cmd == "quick_set":
            key = str(data.get("key") or "")
            if key:
                self.set_control(key, data.get("value"))
        elif cmd == "toggle_mute":
            self.toggle_mute()
        elif cmd == "toggle":
            key = str(data.get("key") or "")
            if key in ("meeting_mode", "listening", "transparent_orb", "private_voice"):
                if key == "transparent_orb":
                    current = bool(self.controls.get("white_orb"))
                else:
                    current = bool(self.controls.get(key))
                self.set_control(key, not current)
            elif key:
                desktop = self._read_desktop()
                desktop[key] = not bool(desktop.get(key))
                self._write_desktop(desktop)
        elif cmd == "power_mode":
            self.set_control("power_mode", data.get("mode"))
        elif cmd == "orb_settings":
            desktop = self._read_desktop()
            patch = dict(data.get("orb") or {})
            orb = normalize_orb_settings(
                {**normalize_orb_settings(desktop.get("orb")), **patch}
            )
            desktop["orb"] = orb
            if orb["accent"] in ACCENTS:
                desktop["accent"] = orb["accent"]
            self._write_desktop(desktop)
        elif cmd == "show_orb":
            desktop = self._read_desktop()
            desktop["widget"] = bool(data.get("show", True))
            self._write_desktop(desktop)
        elif cmd == "toggle_widget":
            desktop = self._read_desktop()
            desktop["widget"] = not bool(desktop.get("widget", True))
            self._write_desktop(desktop)
        elif cmd == "move":
            pos = data.get("pos")
            if isinstance(pos, (list, tuple)) and len(pos) == 2:
                desktop = self._read_desktop()
                desktop["pos"] = [pos[0], pos[1]]
                orb = normalize_orb_settings(desktop.get("orb"))
                orb["position"] = "free"
                desktop["orb"] = orb
                self._write_desktop(desktop)
        elif cmd == "open":
            self._open("")
        elif cmd == "open_settings":
            self._open("?settings=1")
        elif cmd == "ask":
            text = str(data.get("text") or "").strip()
            if text:
                self._open("?ask=" + quote(text))
            else:
                desktop = self._read_desktop()
                desktop["widget"] = False
                self._write_desktop(desktop)
        elif cmd == "text_input":
            self._open("?text=1")
        elif cmd == "quit":
            self.done.set()

    def handle_pending_commands(self) -> None:
        processing = self.cmd_path.with_suffix(".processing")
        try:
            os.replace(self.cmd_path, processing)
        except OSError:
            return
        try:
            raw = processing.read_text(encoding="utf-8")
        except OSError:
            raw = ""
        finally:
            try:
                processing.unlink(missing_ok=True)
            except OSError:
                pass
        try:
            data = json.loads(raw)
        except ValueError:
            return
        if isinstance(data, dict):
            try:
                self.handle_command(data)
            except Exception:
                log.warning("Orbit command failed: %s", data, exc_info=True)

    def _sync_voice(self) -> None:
        voice = self.voice
        if voice is None:
            return
        with self._lock:
            controls = dict(self.controls)
        voice.s["listening"] = bool(controls.get("listening", True))
        voice.s["meeting_mode"] = bool(controls.get("meeting_mode"))
        voice.hud_listening = self.hud_listening
        voice.audio_playing = self.audio_playing

    def _poll_events(self) -> None:
        voice = self.voice
        if voice is None:
            return
        now = time.monotonic()
        if now - self._events_at < 2.0:
            return
        self._events_at = now
        try:
            import httpx

            r = httpx.get(
                f"{self.api}/v1/ultron/events",
                params={"client": "orbit"},
                timeout=1.5,
            )
            if not r.is_success:
                return
            data = r.json()
        except Exception:
            return
        if not isinstance(data, dict):
            return
        self.hud_listening = bool(data.get("hud_listening"))
        for ev in data.get("events", []):
            if not isinstance(ev, dict):
                continue
            text = str(ev.get("text") or "").strip()
            if text and time.time() - float(ev.get("ts") or 0) < 600:
                voice.mouth.say(text)

    def poll_once(self) -> None:
        self.handle_pending_commands()
        self.fetch_controls()
        self._sync_voice()
        self._poll_events()
        self.write_state()

    def _mark_alive(self) -> None:
        from ultron.quick_controls import touch_native_orb

        if self._read_desktop().get("widget", True):
            touch_native_orb("orbit")

    def _run(self) -> None:
        while not self.done.is_set():
            try:
                self._mark_alive()
                self.poll_once()
            except Exception:
                log.warning("Orbit poll failed", exc_info=True)
            self.done.wait(0.35)

    def start(self) -> None:
        if self._thread is not None:
            return
        if not _desktop_app_running():
            try:
                self.voice = _OrbitVoiceApp(self)
                threading.Thread(
                    target=self.voice.ears.run,
                    daemon=True,
                    name="ultron-orbit-ears",
                ).start()
            except Exception:
                log.warning("Orbit voice listener unavailable", exc_info=True)
                self.voice = None
        else:
            log.info("Desktop app owns voice listening; Orbit voice loop is off")
        self._thread = threading.Thread(
            target=self._run, daemon=True, name="ultron-orbit-controller"
        )
        self._thread.start()

    def stop(self) -> None:
        self.done.set()


def _run_windows_orb(controller: OrbitController) -> int:
    """Run the standalone Windows orb with the same Tk orb as the desktop app."""
    from ultron.ultron_desktop import Widget

    try:
        import ctypes

        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass
    ui = _OrbitUiApp(controller)
    widget = Widget(ui)
    controller.start()
    try:
        widget.run()
    finally:
        controller.stop()
    return 0


def main() -> int:
    if sys.platform not in ("darwin", "win32"):
        print("The always-on-top Orbit desktop orb is available on macOS and Windows.")
        return 1

    config_dir = get_config_dir()
    config_dir.mkdir(parents=True, exist_ok=True)
    lock = None
    if sys.platform == "win32":
        if _desktop_app_running():
            print("The Ultron desktop app already shows the orb.")
            return 0
        try:
            import ctypes

            k32 = ctypes.windll.kernel32
            k32.CreateMutexW.argtypes = [
                ctypes.c_void_p,
                ctypes.c_int,
                ctypes.c_wchar_p,
            ]
            k32.CreateMutexW.restype = ctypes.c_void_p
            lock = k32.CreateMutexW(None, False, "Local\\UltronOrbit")
            if k32.GetLastError() == 183:
                print("The Orbit desktop orb is already running.")
                return 0
        except Exception:
            lock = None
    else:
        try:
            import fcntl

            lock = open(config_dir / "orbit.lock", "w")  # noqa: SIM115 -- held for life
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                print("The Orbit desktop orb is already running.")
                return 0
        except Exception:
            lock = None  # type: ignore[assignment]

    logging.basicConfig(
        filename=config_dir / "orbit.log",
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)

    from ultron.power_mode import reset_meeting_mode

    reset_meeting_mode()
    controller = OrbitController()
    try:
        controller.poll_once()
    except Exception:
        log.warning("Initial Orbit sync failed", exc_info=True)
    if sys.platform == "win32":
        return _run_windows_orb(controller)

    from ultron import ultron_orb

    ultron_orb.STATE = controller.state_path
    ultron_orb.CMD = controller.cmd_path

    from AppKit import (
        NSApplication,
        NSApplicationActivationPolicyAccessory,
        NSMenu,
        NSMenuItem,
    )

    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyAccessory)
    main_menu = NSMenu.alloc().init()
    app_item = NSMenuItem.alloc().init()
    main_menu.addItem_(app_item)
    app_menu = NSMenu.alloc().initWithTitle_("Ultron")
    app_menu.addItem_(
        NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
            "Quit Orbit", "terminate:", "q"
        )
    )
    app_item.setSubmenu_(app_menu)
    app.setMainMenu_(main_menu)

    orb = ultron_orb.start()
    orb.hover.on_dismiss = orb._on_orb_press
    controller.start()

    def on_quit(*_args) -> None:
        controller.stop()
        try:
            from PyObjCTools import AppHelper

            AppHelper.callAfter(app.terminate)
        except Exception:
            app.terminate()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, on_quit)
        except Exception:
            pass

    try:
        app.run()
    except KeyboardInterrupt:
        on_quit()
    finally:
        controller.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
