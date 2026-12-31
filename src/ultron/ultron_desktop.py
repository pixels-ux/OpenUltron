"""Ultron desktop app: a tray icon that keeps Ultron running in the background
and always listening for "Ultron".

Run:  .venv\\Scripts\\pythonw.exe -m ultron.ultron_desktop
(the tray menu can also make it start with Windows).

Privacy by design:
- Microphone audio never leaves this PC. The wake word (openWakeWord) and
  speech-to-text (faster-whisper) both run locally. Only the sentence you say
  after "Ultron" is sent, as text, to the Ultron server on 127.0.0.1.
- After a reply Ultron listens for a follow-up for a few seconds only, so
  nearby conversation isn't transcribed and sent to the cloud.
- "Private voice" in the tray speaks with the offline Windows voice, so reply
  text isn't sent to Microsoft's online neural voice either.
- The mic pauses while the HUD page is listening (no double answers), and
  "Listening" in the tray turns it off completely.
"""

from __future__ import annotations

import collections
import ctypes
import json
import logging
import os
import queue
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

import httpx
import numpy as np

from ultron.core.paths import get_config_dir
from ultron.orb_render import (
    ACCENT_LABELS,
    ACCENTS,
    DEFAULT_ORB_SETTINGS,
    EDGE_SIZE,
    EDGE_SLIVER,
    ORB_ACTIVE,
    ORB_COLORS,
    ORB_FADE_S,
    ORB_MODE_LABELS,
    ORB_POSITION_LABELS,
    ORB_SIZE_CHOICES,
    classic_frames,
    colors_for_mode,
    demo_state,
    edge_frames,
    glow_overlay,
    music_glow_energy,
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
    DEFAULT_CHOICE,
    LABELS,
    SETTINGS_VERSION,
    meeting_mode,
    migrate_settings,
    mode_for_choice,
    normalize_choice,
    profile,
)
from ultron.quick_actions import SETTINGS_PROMPT, hover_actions

ROOT = Path(__file__).resolve().parents[2]
HOME_DIR = get_config_dir()
KEYS = HOME_DIR / "cloud-keys.env"
SETTINGS = HOME_DIR / "desktop.json"
_MAC = sys.platform == "darwin"
START_LABEL = "Start at login" if _MAC else "Start with Windows"
LAUNCH_AGENT = Path.home() / "Library" / "LaunchAgents" / "com.ultron.desktop.plist"
TRAY_STATE = HOME_DIR / "tray_state.json"
TRAY_CMD = HOME_DIR / "tray_cmd.json"
API = "http://127.0.0.1:8000"
HUD_PORT = 5173  # ensure_services moves API/HUD to free ports if other apps hold these
HUD = "http://localhost:5173/ultron"  # vite binds IPv6 localhost; 127.0.0.1 gives a network error
SR = 16000
CHUNK = 1280  # 80 ms, openWakeWord's frame size
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"

log = logging.getLogger("ultron.desktop")

_DEFAULTS = {
    "listening": True,
    "private_voice": False,
    "mic": "",
    "voice": "",  # "" = Ultron voice
    "wake_threshold": 0.5,
    "follow_up_s": 8,
    "pause_s": 1.1,
    "power_mode": DEFAULT_CHOICE,
    "accent": "ultron",
    "transparent_orb": False,
    "meeting_mode": False,
    "settings_version": SETTINGS_VERSION,
    "orb": dict(DEFAULT_ORB_SETTINGS),
}
_HALLUCINATION = re.compile(
    r"^\W*(thank you|thanks for watching|you|bye|\.+|okay)\W*$", re.I
)
_STOP = re.compile(
    r"^\W*(stop|wait|enough|quiet|shut up|cancel|ruko|bas|chup)\b\W*$", re.I
)
# ponytail: speech-to-text spellings of "Ultron"; add more here if it misses you.
_ULTRON = r"(ultron|ultrons|iron ?tron|iron throne|ultran|ultrin|altron|alltron|all tron|ul tron|ultra on|ultraon|old ron|ultrón)"
_WAKE_PREFIX = re.compile(r"^\W*(hey|hi|he|okay|ok)?\W*" + _ULTRON + r"\b\W*", re.I)
_WAKE_ANY = re.compile(
    r"\b" + _ULTRON + r"\b", re.I
)  # detection: "Ultron" anywhere in the burst
_STT_HINTS = "Ultron, bug bounty, recon, scope, findings, Telegram, Gmail, calendar, reminder, YouTube, Chrome."
_VIRTUAL = re.compile(
    r"virtual|oculus|vad|stereo mix|sound mapper|hands-free|cable|voicemeeter", re.I
)
# Keep wake listening on the built-in mic by default. Opening a Bluetooth
# headset mic switches it to call mode and lowers playback quality.
_WIRELESS_MIC = re.compile(
    r"airpods|bose|beats|bluetooth|wireless|earbud|buds|wh-|wf-|qc ultra|"
    r"jbl|sony|galaxy|pixel|freebuds|redmi|oneplus|soundcore|skullcandy|"
    r"sennheiser|momentum",
    re.I,
)
_BUILTIN_MIC = re.compile(
    r"built-in|builtin|internal|macbook|built in|realtek|conexant|"
    r"smart sound|microphone array|high definition audio|hd audio",
    re.I,
)


def _boost_audio(audio: np.ndarray) -> np.ndarray:
    """Raise quiet microphone speech to a clear level for Whisper."""
    if audio.size == 0:
        return audio
    peak = float(np.max(np.abs(audio)))
    if peak <= 0.004:
        return audio
    gain = min(0.9 / peak, 80.0)
    if gain <= 1.0:
        return audio
    return (audio * gain).astype(np.float32)


# -- settings / environment --------------------------------------------------------


def load_settings() -> dict:
    try:
        raw = json.loads(SETTINGS.read_text(encoding="utf-8"))
        migrated = migrate_settings(raw)
        s = {**_DEFAULTS, **migrated}
        if s["voice"] == "en-GB-RyanNeural":  # the old Ultron voice -> Ultron's
            s["voice"] = ""
        s["orb"] = normalize_orb_settings(s.get("orb"))
        if s.get("meeting_mode"):
            s["meeting_mode"] = False
            migrated = {**migrated, "meeting_mode": False}
        if migrated != raw:
            try:
                save_settings(s)
            except OSError:
                pass
        return s
    except (OSError, ValueError):
        return {**_DEFAULTS, "orb": dict(DEFAULT_ORB_SETTINGS)}


def _write_json_atomic(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(
        f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp"
    )
    try:
        tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def save_settings(s: dict) -> None:
    _write_json_atomic(SETTINGS, s)


def load_env() -> None:
    """Same environment as 'Start Ultron.cmd' (keys stay in memory, never logged)."""
    for k, v in {
        "OMNIROUTE_SERVER_HOST": "127.0.0.1",
        "ULTRON_NUM_CTX": "8192",
        "ULTRON_NUM_GPU": "999",
        "UV_NO_SYNC": "1",
    }.items():
        os.environ.setdefault(k, v)
    path_parts = [p for p in os.environ.get("PATH", "").split(os.pathsep) if p]

    def add_path(entry: str | Path) -> None:
        text = str(entry)
        if text and Path(text).is_dir() and text not in path_parts:
            path_parts.append(text)

    add_path(Path.home() / ".local" / "bin")
    if _MAC:
        # Finder and launchd start apps with a minimal PATH; add the usual
        # Homebrew, uv and Cargo locations so uv/npm/whisper helpers are found.
        for entry in ("/opt/homebrew/bin", "/usr/local/bin"):
            add_path(entry)
        add_path(Path.home() / ".cargo" / "bin")
    elif sys.platform == "win32":
        add_path(r"C:\Program Files\eSpeak NG")
        if os.environ.get("APPDATA"):
            add_path(Path(os.environ["APPDATA"]) / "npm")
    if path_parts:
        os.environ["PATH"] = os.pathsep.join(path_parts)
    try:
        for line in KEYS.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                if v.strip():
                    os.environ[k.strip()] = v.strip()
    except OSError:
        log.warning("No key file at %s", KEYS)


def _port_open(port: int) -> bool:
    # "localhost" resolves to both ::1 and 127.0.0.1, so this sees a server
    # bound to either family. Vite (the HUD) binds IPv6 localhost only, so a
    # 127.0.0.1-only check would wrongly report it down and open a dead URL.
    try:
        socket.create_connection(("localhost", port), 0.5).close()
        return True
    except OSError:
        return False


_CHILDREN: list[subprocess.Popen] = []


def _is_ultron(port: int) -> bool:
    try:
        return (
            "available"
            in httpx.get(f"http://127.0.0.1:{port}/v1/speech/health", timeout=2).json()
        )
    except (httpx.HTTPError, ValueError, TypeError):
        return False


def _api_ready(port: int) -> bool:
    try:
        return (
            httpx.get(f"http://127.0.0.1:{port}/health", timeout=2).status_code
            == 200
        )
    except httpx.HTTPError:
        return False


def _is_hud(port: int) -> bool:
    try:
        return (
            "<title>Ultron</title>"
            in httpx.get(f"http://localhost:{port}/", timeout=2).text
        )
    except httpx.HTTPError:
        return False


def _pick_port(first: int, ours, env: str) -> int:
    """`first`, unless another app already holds it: then the next free port. `env` pins it."""
    if os.environ.get(env, "").isdigit():
        return int(os.environ[env])
    for port in range(first, first + 10):
        if not _port_open(port) or ours(port):
            return port
    return first


def _api_port() -> int:
    return _pick_port(8000, _is_ultron, "ULTRON_API_PORT")


def _venv_cmd(name: str) -> Path:
    """Path of a command in the project's virtualenv, per platform."""
    if _MAC:
        return ROOT / ".venv" / "bin" / name
    return ROOT / ".venv" / "Scripts" / f"{name}.exe"


def _omniroute_cmd() -> str | None:
    found = shutil.which("omniroute")
    if found:
        return found
    if _MAC:
        return None
    candidate = Path(os.environ.get("APPDATA", "")) / "npm" / "omniroute.cmd"
    return str(candidate) if candidate.is_file() else None


def _has_static_hud() -> bool:
    return (
        Path(__file__).resolve().parent / "server" / "static" / "index.html"
    ).is_file()


def ensure_services() -> None:
    """Start the Ultron server and HUD (hidden) unless already running."""
    global API, HUD, HUD_PORT
    HOME_DIR.mkdir(parents=True, exist_ok=True)
    out = open(HOME_DIR / "desktop-services.log", "ab")  # noqa: SIM115 -- lives as long as the children
    if not _port_open(20128):
        omni = _omniroute_cmd()
        if omni:
            log.info("Starting OmniRoute on port 20128")
            omni_env = os.environ.copy()
            omni_env["PORT"] = "20128"
            omni_env.setdefault("OMNIROUTE_SERVER_HOST", "127.0.0.1")
            try:
                _CHILDREN.append(
                    subprocess.Popen(
                        [omni, "serve", "--port", "20128", "--no-open"],  # nosemgrep
                        cwd=Path.home(),
                        stdout=out,
                        stderr=out,
                        creationflags=NOWIN,
                        env=omni_env,
                    )
                )
            except OSError as exc:
                log.warning(
                    "Could not start OmniRoute (%s); using the local fallback", exc
                )
        else:
            log.info("OmniRoute is not installed; using the local fallback")
    port = _api_port()
    API = f"http://127.0.0.1:{port}"
    api_up = _port_open(port)
    has_node = bool(shutil.which("node") and shutil.which("npm"))
    use_static = (
        _has_static_hud()
        and (not api_up or _is_hud(port))
        and (
            not has_node
            or os.environ.get("ULTRON_HUD_STATIC", "").strip() == "1"
        )
    )
    service_proc = None
    if use_static:
        HUD_PORT = port
        HUD = f"http://localhost:{port}/ultron"
        if not api_up:
            log.info("Starting Ultron server with the built HUD on port %d", port)
            try:
                service_proc = subprocess.Popen(
                    [str(_venv_cmd("ultron")), "serve", "--port", str(port)],
                    cwd=ROOT,
                    stdout=out,
                    stderr=out,
                    creationflags=NOWIN,
                )
                _CHILDREN.append(service_proc)
            except OSError:
                log.exception("Could not start the Ultron server")
                return
    else:
        HUD_PORT = _pick_port(5173, _is_hud, "ULTRON_HUD_PORT")
        HUD = f"http://localhost:{HUD_PORT}/ultron"
        if (port, HUD_PORT) != (8000, 5173):
            log.info(
                "Default ports are used by another app; Ultron uses API %d, HUD %d",
                port,
                HUD_PORT,
            )
        if not api_up or not _is_hud(HUD_PORT):  # API up but HUD down: start HUD only
            log.info("Starting Ultron %s", "HUD" if api_up else "server")
            try:
                service_proc = subprocess.Popen(
                    [
                        str(_venv_cmd("ultron")),
                        "gui",
                        "--no-browser",
                        "--api-port",
                        str(port),
                        "--frontend-port",
                        str(HUD_PORT),
                    ]
                    + (["--no-server"] if api_up else []),
                    cwd=ROOT,
                    stdout=out,
                    stderr=out,
                    creationflags=NOWIN,
                )
                _CHILDREN.append(service_proc)
            except OSError:
                log.exception("Could not start the Ultron server and HUD")
                return
    for _ in range(120):
        if _port_open(port):
            return
        if service_proc is not None and service_proc.poll() is not None:
            log.warning(
                "Ultron services exited during startup (code %s). See %s",
                service_proc.returncode,
                HOME_DIR / "desktop-services.log",
            )
            return
        time.sleep(1)
    log.warning(
        "Ultron server did not start in time. See %s",
        HOME_DIR / "desktop-services.log",
    )


def stop_services() -> None:
    import psutil

    for p in _CHILDREN:
        try:
            for c in psutil.Process(p.pid).children(recursive=True):
                c.terminate()
            p.terminate()
        except psutil.Error:
            pass


def _mac_autostart(on: bool) -> None:
    if not on:
        LAUNCH_AGENT.unlink(missing_ok=True)
        return
    python = ROOT / ".venv" / "bin" / "python"
    LAUNCH_AGENT.parent.mkdir(parents=True, exist_ok=True)
    LAUNCH_AGENT.write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
        '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
        '<plist version="1.0"><dict>\n'
        "  <key>Label</key><string>com.ultron.desktop</string>\n"
        "  <key>ProgramArguments</key><array>\n"
        f"    <string>{python}</string>\n"
        "    <string>-m</string><string>ultron.ultron_desktop</string>\n"
        "  </array>\n"
        f"  <key>WorkingDirectory</key><string>{ROOT}</string>\n"
        "  <key>RunAtLoad</key><true/>\n"
        "</dict></plist>\n"
    )


def set_autostart(on: bool) -> None:
    if _MAC:
        _mac_autostart(on)
        return
    import winreg

    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
        if on:
            exe = ROOT / ".venv" / "Scripts" / "pythonw.exe"
            winreg.SetValueEx(
                k, "Ultron", 0, winreg.REG_SZ, f'"{exe}" -m ultron.ultron_desktop'
            )
        else:
            try:
                winreg.DeleteValue(k, "Ultron")
            except FileNotFoundError:
                pass


def autostart_on() -> bool:
    if _MAC:
        return LAUNCH_AGENT.exists()
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, "Ultron")
            return True
    except OSError:
        return False


# -- voice out ------------------------------------------------------------------------


class Mouth:
    """Speaks sentences in order on its own thread; stop() cuts it off at once."""

    def __init__(self, settings: dict):
        self.s = settings
        self.q: queue.Queue[tuple[int, str]] = queue.Queue()
        # Sentences are synthesized one ahead of playback, so there's no gap between them.
        self.ready: queue.Queue[tuple[int, str, object]] = queue.Queue()
        self.gen = 0
        self.busy = False
        self.last_spoke = 0.0
        self._sapi = None
        from ultron import ultron_voice

        ultron_voice.warm()  # so the first reply isn't held up by scipy's import
        threading.Thread(target=self._synth, daemon=True, name="ultron-voice").start()
        threading.Thread(target=self._loop, daemon=True, name="ultron-mouth").start()

    def say(self, text: str) -> None:
        if self.s.get("meeting_mode") or meeting_mode():
            return
        if re.search(r"[a-z0-9]", text, re.I):
            self.q.put((self.gen, text))

    def stop(self) -> None:
        import sounddevice as sd

        self.gen += 1
        sd.stop()
        sayer = getattr(self, "_say", None)
        if sayer is not None and sayer.poll() is None:
            sayer.terminate()
        if self._sapi is not None:
            try:
                self._sapi.Speak("", 3)  # SVSFlagsAsync | SVSFPurgeBeforeSpeak
            except Exception:
                pass

    @property
    def speaking(self) -> bool:
        return self.busy or not self.q.empty() or not self.ready.empty()

    def _edge(self, text: str) -> np.ndarray | None:
        from ultron import ultron_voice

        return ultron_voice.synth(text, self.s.get("voice") or None)

    def _local(self, text: str, gen: int) -> None:
        if _MAC:
            # The built-in macOS voice, so private replies never leave the Mac.
            self._say = subprocess.Popen(["say", text])  # noqa: S603, S607
            while gen == self.gen and self._say.poll() is None:
                time.sleep(0.05)
            return
        import comtypes.client

        if self._sapi is None:
            self._sapi = comtypes.client.CreateObject("SAPI.SpVoice")
        self._sapi.Speak(text, 1)  # async
        while gen == self.gen and not self._sapi.WaitUntilDone(100):
            pass

    def _synth(self) -> None:
        while True:
            gen, text = self.q.get()
            if gen != self.gen:
                continue
            audio = None
            if not self.s["private_voice"]:
                try:
                    audio = self._edge(text)
                except Exception as exc:
                    log.warning(
                        "Online voice failed (%s); using the offline voice",
                        type(exc).__name__,
                    )
            self.ready.put((gen, text, audio))

    def _loop(self) -> None:
        import sounddevice as sd

        if not _MAC:
            import comtypes

            comtypes.CoInitialize()
        while True:
            gen, text, audio = self.ready.get()
            if gen != self.gen:
                continue
            self.busy = True
            try:
                if gen == self.gen:
                    if audio is not None:
                        sd.play(*audio)
                        sd.wait()
                    else:
                        self._local(text, gen)
            except Exception:
                log.warning("Speaking failed", exc_info=True)
            finally:
                self.busy = False
                self.last_spoke = time.time()


# -- brain --------------------------------------------------------------------------------


def _persona(text: str) -> str:
    from ultron.engine.openai_compat_engines import OmniRouteEngine

    text = OmniRouteEngine._persona(text)
    creator = os.environ.get("ULTRON_CREATOR", "").strip()
    if creator:  # swapped in on this PC only, right before speaking
        text = re.sub(
            r"\bcreated by (my|your) creator\b",
            f"created by {creator}",
            text,
            flags=re.I,
        )
    return text


class Brain:
    SYSTEM = (
        "You are Ultron, the user's personal AI assistant, created by your creator. Address the user as 'sir'. "
        "Your manner is calm, confident, precise and a little dramatic, but always loyal and helpful to the user. "
        "You are speaking out loud: answer in one to three short sentences, no lists or markdown."
    )

    def __init__(self, mouth: Mouth):
        self.mouth = mouth
        self.history: list[dict] = []

    def ask(self, text: str, on_text=None) -> str:
        self.history.append({"role": "user", "content": text})
        messages = [
            {"role": "system", "content": self.SYSTEM},
            {"role": "user", "content": "Who are you, and are you made by NVIDIA?"},
            {
                "role": "assistant",
                "content": "I am Ultron, sir, an Artificial Intelligence created by your creator.",
            },
            *self.history[-12:],
        ]
        gen = self.mouth.gen
        full = pending = ""
        try:
            with httpx.stream(
                "POST",
                f"{API}/v1/ultron/reply/stream",
                timeout=180,
                json={"conversation_id": "desktop", "messages": messages},
            ) as r:
                r.raise_for_status()
                for delta in r.iter_text():
                    if gen != self.mouth.gen:  # interrupted
                        break
                    full += delta
                    pending += delta
                    while m := re.match(r"^([\s\S]*?[.!?…])(\s+)", pending):
                        self.mouth.say(_persona(m.group(1)))
                        pending = pending[m.end() :]
        except Exception as exc:
            log.warning("Brain request failed: %s", exc)
            full = full or "Sorry sir, I can't reach my brain right now."
            pending = pending or full
        if gen == self.mouth.gen:
            self.mouth.say(_persona(pending))
        # History goes back to the cloud, so it keeps "my creator" (no name).
        self.history.append({"role": "assistant", "content": full.strip()})
        return full


def _ask_text_api(text: str) -> str:
    """Ask the server for a text-only answer (used by the bottom text box)."""
    try:
        r = httpx.post(
            f"{API}/v1/ultron/reply",
            timeout=180,
            json={
                "conversation_id": "textbox",
                "messages": [{"role": "user", "content": text}],
            },
        )
        r.raise_for_status()
        data = r.json()
        return str(data.get("text") or "").strip() or "No reply."
    except Exception as exc:
        return f"Could not reach Ultron: {exc}"


# -- ears ------------------------------------------------------------------------------------


# MME is the Windows default. macOS uses Core Audio, Linux ALSA/PulseAudio.
_HOST_PREFS = ("Core Audio", "MME", "ALSA", "PulseAudio", "WASAPI", "DirectSound")


def _input_hostapi(sd) -> int | None:
    names = [h["name"] for h in sd.query_hostapis()]
    for want in _HOST_PREFS:
        if want in names:
            return names.index(want)
    return None


def pick_mic(wanted: str) -> int | None:
    import sounddevice as sd

    host = _input_hostapi(sd)
    mics = [
        (i, d["name"])
        for i, d in enumerate(sd.query_devices())
        if d["max_input_channels"] > 0 and (host is None or d["hostapi"] == host)
    ]
    if wanted:
        hit = next((i for i, n in mics if wanted.lower() in n.lower()), None)
        if hit is not None:
            return hit
    default = sd.default.device[0]
    if default is not None and default >= 0:
        default_name = sd.query_devices(default)["name"]
        if not _VIRTUAL.search(default_name):
            if _WIRELESS_MIC.search(default_name):
                builtin = next(
                    (i for i, n in mics if _BUILTIN_MIC.search(n)), None
                )
                if builtin is not None:
                    return builtin
            return default
    return next((i for i, n in mics if not _VIRTUAL.search(n)), None)


def list_mics() -> list[str]:
    import sounddevice as sd

    host = _input_hostapi(sd)
    return [
        d["name"]
        for d in sd.query_devices()
        if d["max_input_channels"] > 0
        and (host is None or d["hostapi"] == host)
        and not _VIRTUAL.search(d["name"])
    ]


class Ears:
    def __init__(self, app: UltronApp):
        self.app = app
        self.restart = threading.Event()
        self._uses_wireless_mic = False

    def _done(self) -> bool:
        done = getattr(self.app, "done", False)
        return done.is_set() if hasattr(done, "is_set") else bool(done)

    def _pause_state(self) -> str | None:
        """Why the microphone must stay closed, or None when it can listen.

        Closing the input stream releases the device, so other audio keeps its
        full quality. The stream reopens by itself when listening is needed.
        """
        s = self.app.s
        if (
            not s.get("listening", True)
            or s.get("meeting_mode")
            or meeting_mode()
            or getattr(self.app, "hud_listening", False)
        ):
            return "paused"
        mouth = getattr(self.app, "mouth", None)
        if mouth is not None and mouth.speaking:
            return "speaking"
        if getattr(self.app, "audio_playing", False) and self._uses_wireless_mic:
            return "paused"
        return None

    def _models(self):
        from faster_whisper import WhisperModel

        # No ready-made offline "Ultron" detector exists, so a tiny Whisper model checks the
        # first moment of every burst of speech (~0.3 s on an idle CPU), then base.en hears the rest.
        wake = WhisperModel("tiny.en", device="cpu", compute_type="int8", cpu_threads=2)
        stt = WhisperModel(
            os.environ.get("ULTRON_DESKTOP_STT", "base.en"),
            device="cpu",
            compute_type="int8",
        )
        return wake, stt

    @staticmethod
    def is_wake(wake, audio: np.ndarray) -> bool:
        audio = _boost_audio(audio)
        segs, _ = wake.transcribe(
            audio,
            language="en",
            beam_size=1,
            hotwords="Ultron",
            without_timestamps=True,
        )
        heard = " ".join(seg.text for seg in segs)
        hit = bool(_WAKE_ANY.search(heard))
        log.info("Wake check: %r -> %s", heard.strip()[:80], "WAKE" if hit else "no")
        return hit

    def run(self) -> None:
        import sounddevice as sd

        wake, stt = self._models()
        log.info("Ears ready")
        while not self._done():
            self.restart.clear()
            pause = self._pause_state()
            if pause:
                self.app.set_state(pause)
                time.sleep(0.2)
                continue
            dev = pick_mic(self.app.s["mic"])
            try:
                info = (
                    sd.query_devices(dev)
                    if dev is not None
                    else sd.query_devices(kind="input")
                )
                mic_name = str(info.get("name") or "")
            except Exception:
                mic_name = ""
            # A Bluetooth headset mic switches playback to call mode. Keep
            # listening during media with a built-in mic; pause for wireless.
            self._uses_wireless_mic = bool(_WIRELESS_MIC.search(mic_name))
            error = False
            try:
                with sd.InputStream(
                    samplerate=SR,
                    channels=1,
                    dtype="int16",
                    blocksize=CHUNK,
                    device=dev,
                ) as stream:
                    log.info("Listening on %s", mic_name or "default mic")
                    self._loop(stream, wake, stt)
            except Exception:
                log.warning("Microphone error; retrying in 5 s", exc_info=True)
                self.app.set_state("error")
                error = True
            if self._done():
                break
            time.sleep(5 if error else 0.15)

    def _loop(self, stream, wake, stt) -> None:
        s = self.app.s
        mouth = self.app.mouth
        noise = 300.0
        # The 0.4 s before the trigger: the soft start of "Ul-tron" is under the
        # loudness bar, and Whisper hears nothing without it.
        pre: collections.deque = collections.deque(maxlen=5)
        while not self.restart.is_set() and not self._done():
            pause = self._pause_state()
            if pause:
                self.app.set_state(pause)
                return
            chunk = stream.read(CHUNK)[0][:, 0]
            pause = self._pause_state()
            if pause:
                self.app.set_state(pause)
                return
            level = float(np.sqrt(np.mean(chunk.astype(np.float32) ** 2)))
            follow = (
                not mouth.speaking
                and time.time() - mouth.last_spoke < s["follow_up_s"]
                and self.app.conversing
            )
            # While Ultron talks its own voice reaches the mic, so only a much louder voice counts.
            loud = level > max(noise * (6 if mouth.speaking else 3), 500)
            if follow and loud:
                self.app.set_state("hearing")
                self._hear(stream, stt, [*pre, chunk], noise, wake_word=False)
                pre.clear()
            elif loud:
                frames, quiet, peak = [chunk], 0, level
                # Up to 1.6 s, or until 0.48 s of silence. Staying in needs a lower bar than
                # getting in: a quiet laptop mic dips below the trigger level mid-word.
                while len(frames) < 20 and quiet < 6:
                    if self._pause_state():
                        self.app.set_state(self._pause_state() or "paused")
                        return
                    c = stream.read(CHUNK)[0][:, 0]
                    frames.append(c)
                    lv = float(np.sqrt(np.mean(c.astype(np.float32) ** 2)))
                    peak = max(peak, lv)
                    quiet = quiet + 1 if lv < max(noise * 1.8, 250) else 0
                audio = np.concatenate([*pre, *frames]).astype(np.float32) / 32768.0
                audio = np.concatenate(
                    [audio, np.zeros(SR // 4, np.float32)]
                )  # Whisper mishears clipped endings
                log.info(
                    "Wake burst %.2fs, peak %.0f, noise %.0f",
                    len(audio) / SR,
                    peak,
                    noise,
                )
                frames = [*pre, *frames]
                pre.clear()
                if self.is_wake(wake, audio):
                    mouth.stop()
                    self.app.set_state("hearing")
                    self._hear(stream, stt, frames, noise, wake_word=True)
            else:
                pre.append(chunk)
                noise = noise * 0.98 + level * 0.02 if not mouth.speaking else noise
                self.app.set_state(
                    "speaking" if mouth.speaking else "follow" if follow else "idle"
                )

    def _hear(self, stream, stt, frames, noise, wake_word: bool) -> None:
        s = self.app.s
        start = last_voice = time.time()
        voiced = bool(frames)
        while time.time() - start < 20:
            pause = self._pause_state()
            if pause:
                self.app.set_state(pause)
                return
            chunk = stream.read(CHUNK)[0][:, 0]
            frames.append(chunk)
            if float(np.sqrt(np.mean(chunk.astype(np.float32) ** 2))) > max(
                noise * 2.5, 400
            ):
                last_voice, voiced = time.time(), True
            if voiced and time.time() - last_voice > s["pause_s"]:
                break
            if not voiced and time.time() - start > 5:
                self.app.set_state("idle")
                if wake_word:
                    self.app.mouth.say("Yes, sir?")
                    self.app.conversing = True
                return
        audio = np.concatenate(frames).astype(np.float32) / 32768.0
        audio = _boost_audio(audio)
        self.app.set_state("thinking")
        # beam 5 + the words Ultron hears most: as fast as greedy here, fewer mishearings
        # ("bug boundary"). For more accuracy set ULTRON_DESKTOP_STT=small (about 4x slower on CPU).
        segs, _ = stt.transcribe(
            audio,
            language="en",
            beam_size=5,
            vad_filter=True,
            initial_prompt=_STT_HINTS,
        )
        text = " ".join(seg.text for seg in segs).strip()
        text = _WAKE_PREFIX.sub("", text).strip()
        log.info("Heard: %s", text[:200])
        if not text or _HALLUCINATION.match(text):
            if wake_word:
                self.app.mouth.say("Yes, sir?")
                self.app.conversing = True
            return
        if _STOP.match(text):
            self.app.mouth.stop()
            self.app.conversing = False
            return
        self.app.conversing = True
        threading.Thread(target=self.app.brain.ask, args=(text,), daemon=True).start()


# -- HUD window + floating widget ------------------------------------------------------------------

EDGE = next(
    (
        p
        for p in (
            Path(os.environ.get("ProgramFiles(x86)", ""))
            / "Microsoft/Edge/Application/msedge.exe",
            Path(os.environ.get("ProgramFiles", ""))
            / "Microsoft/Edge/Application/msedge.exe",
        )
        if p.is_file()
    ),
    None,
)


def open_hud(listen: bool = False, settings: bool = False) -> None:
    """Open the HUD in its own app window (no tabs, no address bar) once the web server is up."""

    def go():
        # Wait for Ultron's own HUD. Another app (e.g. a different vite site) may hold
        # the default port, so check the page itself, not just that the port is open.
        params = []
        if listen:
            params.append("listen=1")
        if settings:
            params.append("settings=1")
        suffix = "?" + "&".join(params) if params else ""
        url = HUD + suffix
        found = None
        for _ in range(90):
            env = os.environ.get("ULTRON_HUD_PORT", "")
            ports = [int(env)] if env.isdigit() else list(range(5173, 5183))
            try:
                api_port = int(API.rsplit(":", 1)[1].split("/")[0])
            except (ValueError, IndexError):
                api_port = None
            if api_port is not None and api_port not in ports:
                ports.append(api_port)
            hud_port = globals().get("HUD_PORT")
            if isinstance(hud_port, int) and hud_port in ports:
                ports.remove(hud_port)
                ports.insert(0, hud_port)
            candidate = next((p for p in ports if _is_hud(p)), None)
            if candidate and (
                api_port is None
                or candidate == api_port
                or _api_ready(api_port)
            ):
                found = candidate
                url = f"http://localhost:{found}/ultron{suffix}"
                break
            time.sleep(1)
        if found is None:
            log.warning("Ultron HUD or server did not answer; opening %s", url)
        if not listen and not settings and _focus_hud():
            return
        if EDGE:  # fixed exe paths, arg lists, no shell (semgrep false positive)
            subprocess.Popen(
                [str(EDGE), f"--app={url}", "--window-size=1280,820"],  # nosemgrep
                creationflags=NOWIN,
            )
        else:
            webbrowser.open(url)

    threading.Thread(target=go, daemon=True, name="ultron-open-hud").start()


def _is_hud_title(title: str) -> bool:
    low = (title or "").strip().lower()
    return low == "ultron" or low.startswith(
        ("ultron - ", "ultron \u2014 ", "ultron | ")
    )


def _focus_hud_mac() -> bool:
    """Raise an open HUD browser window to the front on macOS."""
    script = """
 tell application "System Events"
   repeat with p in (application processes whose background only is false)
     try
       repeat with w in windows of p
         set n to name of w as text
         if n is "Ultron" or n starts with "Ultron - " or n starts with "Ultron \u2014 " or n starts with "Ultron | " then
           set frontmost of p to true
           try
             perform action "AXRaise" of w
           end try
           return "yes"
         end if
       end repeat
     end try
   end repeat
   return "no"
 end tell
 """
    try:
        r = subprocess.run(
            ["osascript", "-e", script], capture_output=True, text=True, timeout=3
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return r.returncode == 0 and "yes" in (r.stdout or "")


def _focus_hud_windows() -> bool:
    """Raise an open HUD browser window to the front on Windows."""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    found: list[int] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(hwnd, _lp):
        if not user32.IsWindowVisible(hwnd):
            return True
        n = user32.GetWindowTextLengthW(hwnd)
        if n <= 0:
            return True
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, buf, n + 1)
        if _is_hud_title(buf.value):
            found.append(hwnd)
            return False
        return True

    user32.EnumWindows(each, 0)
    if not found:
        return False
    from ultron.server.desktop_control import focus

    return focus(found[0])


def _focus_hud() -> bool:
    """Bring an already-open HUD to the front. Never opens another window."""
    try:
        if _MAC:
            return _focus_hud_mac()
        if sys.platform == "win32":
            return _focus_hud_windows()
    except Exception:
        log.warning("Could not focus the HUD", exc_info=True)
    return False


def _hotkey_loop(callback, text_callback=None) -> None:
    """Windows global shortcuts: Ctrl+Shift+Space = voice, Ctrl+Shift+U = text."""
    if sys.platform != "win32":
        return
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    hotkey_id = 0x554C
    text_hotkey_id = 0x554D
    mod_control, mod_shift, mod_norepeat = 0x0002, 0x0004, 0x4000
    vk_space = 0x20
    vk_u = 0x55
    user32.RegisterHotKey.argtypes = [
        wintypes.HWND,
        ctypes.c_int,
        wintypes.UINT,
        wintypes.UINT,
    ]
    user32.RegisterHotKey.restype = wintypes.BOOL
    user32.GetMessageW.argtypes = [
        ctypes.POINTER(wintypes.MSG),
        wintypes.HWND,
        wintypes.UINT,
        wintypes.UINT,
    ]
    user32.GetMessageW.restype = ctypes.c_int
    user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
    registered: list[int] = []
    if user32.RegisterHotKey(
        None, hotkey_id, mod_control | mod_shift | mod_norepeat, vk_space
    ):
        registered.append(hotkey_id)
    else:
        log.warning("Could not register Ctrl+Shift+Space")
    if text_callback is not None and user32.RegisterHotKey(
        None, text_hotkey_id, mod_control | mod_shift | mod_norepeat, vk_u
    ):
        registered.append(text_hotkey_id)
    elif text_callback is not None:
        log.warning("Could not register Ctrl+Shift+U")
    if not registered:
        return
    msg = wintypes.MSG()
    try:
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == 0x0312 and msg.wParam in registered:
                try:
                    if msg.wParam == hotkey_id:
                        callback()
                    elif text_callback is not None:
                        text_callback()
                except Exception:
                    log.warning("Global shortcut failed", exc_info=True)
    finally:
        for reg_id in registered:
            user32.UnregisterHotKey(None, reg_id)


class Widget:
    """Small always-on-top orb: dim when idle, bright while you talk to Ultron. Click = open Ultron, drag = move."""

    KEY = "#010203"  # this colour is see-through on Windows
    ALPHA = {
        "idle": 0.9,
        "follow": 1.0,
        "hearing": 1.0,
        "thinking": 1.0,
        "speaking": 1.0,
        "paused": 0.55,
        "error": 0.9,
        "starting": 0.6,
    }
    ACTIVE = ORB_ACTIVE
    SIZE = 96

    def __init__(self, app: UltronApp):
        import tkinter as tk

        self.app = app
        self.dpi_scale = (
            1.0 if _MAC else ctypes.windll.user32.GetDpiForSystem() / 96
        )  # same look at any display scale
        self.root = tk.Tk()
        self.root.withdraw()
        self.win = tk.Toplevel(self.root)
        self.win.overrideredirect(True)
        if _MAC:
            # macOS has no colour-key transparency; this makes the window's
            # background see-through and keeps the orb.
            self.win.configure(bg="systemTransparent")
            self.win.attributes("-topmost", True, "-alpha", 0.4)
            try:
                self.win.attributes("-transparent", True)
            except tk.TclError:
                pass
            bg = "systemTransparent"
        else:
            self.win.attributes(
                "-topmost", True, "-transparentcolor", self.KEY, "-alpha", 0.4
            )
            self.win.configure(bg=self.KEY)
            bg = self.KEY
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        orb = normalize_orb_settings(app.s.get("orb"))
        self.size_px = orb_pixel_size(orb["size"], sw, sh, self.dpi_scale)
        self.canvas = tk.Canvas(
            self.win,
            width=self.size_px,
            height=self.size_px,
            bg=bg,
            highlightthickness=0,
            bd=0,
        )
        self.canvas.pack()
        self.img = self.canvas.create_image(0, 0, anchor="nw")
        # Music glow sits over the orb and pulses on the beat, like macOS.
        self.glow_img = self.canvas.create_image(0, 0, anchor="nw")
        self.glow_shown = False
        x, y = app.s.get("widget_pos") or (0, 0)
        if orb["position"] != "free":
            x, y = orb_position(
                orb["position"], sw, sh, self.size_px, bottom_margin=90
            )
        self._clamp_pos(x, y, sw, sh)
        self._layout_key = (orb["position"], self.size_px)
        self.frames: dict[tuple[str, str], list] = {}
        self.edge_frames: dict[str, list] = {}
        self.tick, self.press, self.shown = 0, None, None
        self._img_bounce = False
        self._mode_key: str | None = None
        self._fade_from: str | None = None
        self._fade_start = 0.0
        self._fade_photo = None
        # Rendering one power mode takes a few seconds, so do it off the UI thread.
        self.render_states = (
            "idle",
            "starting",
            "paused",
            "hearing",
            "speaking",
            "thinking",
            "follow",
            "error",
        )
        self.pil: dict[tuple[str, str], list] = {}
        self.pil_edge: dict[tuple[str, str], list] = {}
        self.pil_glow: dict[str, list] = {}
        self._render_lock = threading.Lock()
        self._rendered_modes: set[str] = set()
        self.text_win = None
        self.text_reply = None
        self.text_entry = None
        self.text_visible = False
        self.text_queue: queue.Queue[tuple[int, str]] = queue.Queue()
        self.text_request_id = 0
        self.text_answered = 0
        self.text_poll_job = None
        self.transparent_var = tk.BooleanVar(value=bool(app.s.get("transparent_orb")))
        self.meeting_var = tk.BooleanVar(value=bool(app.s.get("meeting_mode")))
        self.orb_show_var = tk.BooleanVar(value=bool(app.s.get("widget", True)))
        self.orb_accent_var = tk.StringVar(value=ACCENT_LABELS[orb["accent"]])
        self.orb_mode_var = tk.StringVar(value=ORB_MODE_LABELS[orb["mode"]])
        self.orb_demo_var = tk.BooleanVar(value=bool(orb["demo"]))
        self.orb_position_var = tk.StringVar(value=ORB_POSITION_LABELS[orb["position"]])
        self.orb_size_var = tk.StringVar(value=size_label(orb["size"]))
        self.listening_var = tk.BooleanVar(value=bool(app.s.get("listening", True)))
        self.hover_power_var = tk.StringVar(
            value=LABELS[normalize_choice(app.s.get("power_mode"))]
        )
        self.hover_typing = False
        self.hover_entry = None
        self.hover_reply = None
        self.hover_mute_btn = None
        self.hover_queue: queue.Queue[tuple[int, str]] = queue.Queue()
        self.hover_request_id = 0
        self.hover_answered = 0
        self.hover_poll_job = None
        self._accent_hex = None
        self.menu = tk.Menu(self.win, tearoff=0)
        self.menu.add_command(label="Open Ultron", command=self._open_hud)
        self.menu.add_command(label="Text input", command=self.show_text_input)
        self.menu.add_checkbutton(
            label="White orb",
            variable=self.transparent_var,
            command=lambda: app.toggle("transparent_orb"),
        )
        self.menu.add_checkbutton(
            label="Meeting mode (text only)",
            variable=self.meeting_var,
            command=lambda: app.toggle("meeting_mode"),
        )
        self.menu.add_command(label="Hide this widget", command=app.toggle_widget)
        self.power_var = tk.StringVar(value=normalize_choice(app.s.get("power_mode")))
        self.power_menu = tk.Menu(self.menu, tearoff=0)
        for choice in CHOICES:
            self.power_menu.add_radiobutton(
                label=LABELS[choice],
                variable=self.power_var,
                value=choice,
                command=lambda c=choice: app.set_power_mode(c),
            )
        self.menu.add_cascade(label="Power mode", menu=self.power_menu)
        if getattr(app, "is_orbit_only", False):
            self.menu.add_separator()
            self.menu.add_command(label="Quit Orbit", command=app.quit)
        if _MAC:
            # No menu-bar icon on macOS, so the orb's menu holds the tray items.
            self.menu.add_command(
                label='Listening ("Ultron")', command=lambda: app.toggle("listening")
            )
            self.menu.add_command(
                label="Private voice (offline)",
                command=lambda: app.toggle("private_voice"),
            )
            self.menu.add_command(
                label=START_LABEL, command=lambda: set_autostart(not autostart_on())
            )
            self.menu.add_separator()
            self.menu.add_command(label="Quit Ultron", command=app.quit)
        for ev, fn in (
            ("<ButtonPress-1>", self._down),
            ("<B1-Motion>", self._drag),
            ("<ButtonRelease-1>", self._up),
            ("<Button-3>", self._right_click_mute),
            ("<Button-2>", self._popup_menu),
            ("<Control-Button-1>", self._popup_menu),
        ):
            self.canvas.bind(ev, fn)
        self._init_edge()
        self._init_hover()
        self._frame()

    def _clamp_pos(self, x: int, y: int, sw: int, sh: int) -> tuple[int, int]:
        if _MAC:
            x = min(max(0, x), max(0, sw - self.size_px))
            y = min(max(0, y), max(0, sh - self.size_px))
        else:
            # keep it on screen, counting every monitor (the virtual desktop)
            m = ctypes.windll.user32.GetSystemMetrics
            vx, vy, vw, vh = m(76), m(77), m(78), m(79)
            x = min(max(vx, x), vx + vw - self.size_px)
            y = min(max(vy, y), vy + vh - self.size_px)
        self.win.geometry(f"{self.size_px}x{self.size_px}+{x}+{y}")
        return x, y

    def _render_mode(
        self,
        key: str,
        mode: str,
        white: bool,
        accent: str,
        orb_mode: str,
        size_px: int,
    ) -> None:
        with self._render_lock:
            if key in self._rendered_modes:
                return
            self._rendered_modes.add(key)

        def render():
            try:
                colors = colors_for_mode(mode, white=white, accent=accent)
                make_frames = classic_frames if orb_mode == "classic" else orb_frames
                for st in self.render_states:
                    rgb = colors.get(st, colors["idle"])
                    active = st in self.ACTIVE
                    orb = make_frames(rgb, size_px, active=active)
                    edge = edge_frames(rgb, EDGE_SIZE, active=active)
                    with self._render_lock:
                        self.pil[(key, st)] = orb
                        self.pil_edge[(key, st)] = edge
                glow = glow_overlay(colors.get("idle", (255, 255, 255)), size_px)
                with self._render_lock:
                    self.pil_glow[key] = glow
            except Exception:
                log.exception("Orb rendering failed for %s", key)

        threading.Thread(target=render, daemon=True, name=f"ultron-orb-{key}").start()

    def _init_hover(self):
        """Show quick actions while the pointer rests on the orb."""
        self.hover = None
        self.hover_visible = False
        self.hover_show_job = None
        self.hover_hide_job = None
        self.hover_tab = "controls"
        self._hover_tab_hover = None
        self._hover_tab_jobs: list[str] = []
        self._hover_tab_token = 0
        self._hover_hot: dict[object, str] = {}
        self._hover_bg_jobs: dict[object, int] = {}
        self._hover_bg_gen = 0
        self._hover_fade_token = 0
        self.canvas.bind("<Enter>", self._hover_enter, add="+")
        self.canvas.bind("<Leave>", self._hover_leave, add="+")
        self.root.bind_all("<ButtonPress-1>", self._global_press, add="+")
        self.root.bind_all("<ButtonPress-3>", self._global_press, add="+")

    def _is_inside(self, widget, ancestor):
        while widget is not None:
            if widget is ancestor:
                return True
            widget = getattr(widget, "master", None)
        return False

    def _global_press(self, event):
        """Close the hover card when the mouse is pressed outside orb and card."""
        if not getattr(self, "hover_visible", False) or self.hover is None:
            return
        widget = getattr(event, "widget", None)
        if (
            self._is_inside(widget, self.hover)
            or self._is_inside(widget, self.canvas)
            or self._is_inside(widget, self.win)
        ):
            return
        self._hide_hover()

    def _hover_enter(self, _e=None):
        self._hover_cancel_hide()
        if self.hover_visible:
            return
        self._hover_cancel_show()
        self.hover_show_job = self.root.after(350, self._show_hover)

    def _hover_leave(self, _e=None):
        if getattr(self, "hover_typing", False):
            self._hover_cancel_hide()
            return
        self._hover_cancel_show()
        self._hover_schedule_hide()

    def _hover_cancel_show(self):
        if self.hover_show_job is not None:
            self.root.after_cancel(self.hover_show_job)
            self.hover_show_job = None

    def _hover_cancel_hide(self):
        if self.hover_hide_job is not None:
            self.root.after_cancel(self.hover_hide_job)
            self.hover_hide_job = None

    def _hover_schedule_hide(self):
        if getattr(self, "hover_typing", False):
            return
        self._hover_cancel_hide()
        self.hover_hide_job = self.root.after(350, self._hide_hover)

    def _accent_colors(self):
        """Hover tint and border colour that match the current orb accent."""
        orb = normalize_orb_settings(self.app.s.get("orb"))
        mode = getattr(self.app, "effective_mode", None) or mode_for_choice(
            normalize_choice(self.app.s.get("power_mode"))
        )
        rgb = orb_accent_rgb(
            orb["accent"],
            white=bool(self.app.s.get("transparent_orb")),
            mode=mode,
        )
        base = (23, 24, 28)
        hover = tuple(round(base[i] + (rgb[i] - base[i]) * 0.30) for i in range(3))
        return ("#%02x%02x%02x" % hover, "#%02x%02x%02x" % rgb)

    def _hover_bind(self, widget, base_bg):
        def enter(_e=None):
            # Read the live accent on each hover so the highlight follows main Ultron.
            hover_bg, _accent = self._accent_colors()
            self._hover_hot[widget] = base_bg
            try:
                start = str(widget.cget("bg"))
            except Exception:
                start = base_bg
            self._animate_hover_bg(widget, start, hover_bg)
            self._hover_enter()

        def leave(_e=None):
            self._hover_hot.pop(widget, None)
            try:
                start = str(widget.cget("bg"))
            except Exception:
                start = base_bg
            self._animate_hover_bg(widget, start, base_bg)
            self._hover_leave()

        widget.bind("<Enter>", enter, add="+")
        widget.bind("<Leave>", leave, add="+")

    def _tk_button(self, parent, text, command, anchor="w"):
        import tkinter as tk

        btn = tk.Button(
            parent,
            text=text,
            command=command,
            bg="#22242b",
            fg="#f2f2f4",
            activebackground="#2f313a",
            activeforeground="#ffffff",
            relief="flat",
            bd=0,
            highlightthickness=1,
            highlightbackground="#343640",
            highlightcolor="#343640",
            font=("Segoe UI", 9),
            cursor="hand2",
            padx=8,
            pady=3,
            anchor=anchor,
        )
        self._hover_bind(btn, "#22242b")
        return btn

    def _tk_check(self, parent, text, var, command):
        import tkinter as tk

        cb = tk.Checkbutton(
            parent,
            text=text,
            variable=var,
            command=command,
            bg="#17181c",
            fg="#f2f2f4",
            selectcolor="#22242b",
            activebackground="#2b2d35",
            activeforeground="#f2f2f4",
            font=("Segoe UI", 9),
            anchor="w",
            highlightthickness=0,
            bd=0,
            padx=4,
            pady=2,
            cursor="hand2",
        )
        self._hover_bind(cb, "#17181c")
        return cb

    def _tk_option(self, parent, row_label, var, values, command):
        import tkinter as tk

        bg = "#17181c"
        rowf = tk.Frame(parent, bg=bg)
        rowf.pack(fill="x", padx=4, pady=1)
        label = tk.Label(
            rowf,
            text=row_label,
            bg=bg,
            fg="#c9c9d1",
            font=("Segoe UI", 9),
            width=9,
            anchor="w",
        )
        label.pack(side="left")
        om = tk.OptionMenu(rowf, var, *values, command=command)
        om.configure(
            bg="#22242b",
            fg="#f2f2f4",
            activebackground="#2b2d35",
            activeforeground="#f2f2f4",
            highlightthickness=0,
            bd=0,
            font=("Segoe UI", 9),
            anchor="w",
        )
        om["menu"].configure(
            bg=bg,
            fg="#f2f2f4",
            activebackground="#2b2d35",
            activeforeground="#f2f2f4",
        )
        self._hover_bind(om, "#22242b")
        self._hover_bind(label, bg)
        om.pack(side="left", fill="x", expand=True)
        return om

    def _bind_hover_children(self, widget):
        for child in widget.winfo_children():
            child.bind("<Enter>", lambda _e: self._hover_enter(), add="+")
            child.bind("<Leave>", lambda _e: self._hover_leave(), add="+")
            self._bind_hover_children(child)

    def _hover_focus_in(self, _e=None):
        self.hover_typing = True
        self._hover_cancel_hide()
        self._hover_cancel_show()

    def _hover_focus_out(self, _e=None):
        self.hover_typing = False
        if not self.hover_visible or self.hover is None:
            return
        try:
            px, py = self.root.winfo_pointerx(), self.root.winfo_pointery()
            hx, hy = self.hover.winfo_rootx(), self.hover.winfo_rooty()
            inside = (
                hx <= px <= hx + self.hover.winfo_width()
                and hy <= py <= hy + self.hover.winfo_height()
            )
            if not inside:
                self._hover_schedule_hide()
        except Exception:
            pass

    def _hex_rgb(self, value):
        s = str(value or "").strip().lstrip("#")
        if len(s) == 3:
            s = "".join(ch * 2 for ch in s)
        if len(s) != 6:
            return None
        try:
            return tuple(int(s[i : i + 2], 16) for i in (0, 2, 4))
        except ValueError:
            return None

    def _mix_hex(self, start, end, ratio):
        a = self._hex_rgb(start)
        b = self._hex_rgb(end)
        if a is None or b is None:
            return end
        t = max(0.0, min(1.0, ratio))
        rgb = tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))
        return "#%02x%02x%02x" % rgb

    def _animate_hover_bg(self, widget, start_bg, end_bg, steps=4):
        if not hasattr(self, "_hover_bg_jobs"):
            self._hover_bg_jobs = {}
        if not hasattr(self, "_hover_bg_gen"):
            self._hover_bg_gen = 0
        if self._hex_rgb(start_bg) is None or self._hex_rgb(end_bg) is None:
            try:
                widget.configure(bg=end_bg)
            except Exception:
                pass
            return
        job = self._hover_bg_jobs.get(widget, 0) + 1
        self._hover_bg_jobs[widget] = job
        gen = self._hover_bg_gen
        if str(start_bg).lower() == str(end_bg).lower():
            try:
                widget.configure(bg=end_bg)
            except Exception:
                pass
            return

        def step(i):
            if self._hover_bg_gen != gen:
                return
            if self._hover_bg_jobs.get(widget) != job:
                return
            if self.hover is None or not self.hover.winfo_exists():
                return
            color = self._mix_hex(start_bg, end_bg, i / steps)
            try:
                widget.configure(bg=color)
            except Exception:
                return
            if i < steps:
                self.root.after(16, lambda: step(i + 1))

        step(1)

    def _style_hover_tabs(self):
        tabs = getattr(self, "hover_tab_buttons", {})
        if not tabs:
            return
        hover_bg, accent = self._accent_colors()
        base = "#22242b"
        active = getattr(self, "hover_tab", "controls")
        hovered = getattr(self, "_hover_tab_hover", None)
        for key, btn in tabs.items():
            if key == active:
                bg = self._mix_hex(base, accent, 0.40 if key == hovered else 0.25)
                border = accent
                fg = "#ffffff"
            elif key == hovered:
                bg = hover_bg
                border = accent
                fg = "#ffffff"
            else:
                bg = base
                border = "#343640"
                fg = "#c9c9d1"
            try:
                btn.configure(
                    bg=bg,
                    activebackground=bg,
                    fg=fg,
                    highlightbackground=border,
                    highlightcolor=border,
                )
            except Exception:
                pass

    def _hover_tab_enter(self, key):
        self._hover_tab_hover = key
        self._style_hover_tabs()
        self._hover_enter()

    def _hover_tab_leave(self, key):
        if getattr(self, "_hover_tab_hover", None) == key:
            self._hover_tab_hover = None
        self._style_hover_tabs()
        self._hover_leave()

    def _blur_hover_entry(self):
        self.hover_typing = False
        entry = getattr(self, "hover_entry", None)
        try:
            if entry is not None and self.root.focus_get() is entry:
                self.root.focus_set()
        except Exception:
            pass

    def _select_hover_tab(self, key, animate=True):
        sections = getattr(self, "hover_sections", {})
        if key not in sections:
            return
        self._blur_hover_entry()
        old = getattr(self, "hover_tab", "controls")
        self.hover_tab = key
        self._hover_tab_hover = None
        for job in list(getattr(self, "_hover_tab_jobs", [])):
            try:
                self.root.after_cancel(job)
            except Exception:
                pass
        self._hover_tab_jobs = []
        self._style_hover_tabs()
        for name, sec in sections.items():
            if name == key:
                x = 8 if animate and name != old else 0
                sec.place(x=x, y=0, relwidth=1, relheight=1)
                sec.lift()
            else:
                sec.place_forget()
        if not animate or key == old:
            return
        self._hover_tab_token = getattr(self, "_hover_tab_token", 0) + 1
        token = self._hover_tab_token

        def slide(step):
            if token != getattr(self, "_hover_tab_token", 0):
                return
            if self.hover is None or not self.hover.winfo_exists():
                return
            if not getattr(self, "hover_visible", False):
                return
            if key not in getattr(self, "hover_sections", {}):
                return
            p = min(1.0, step / 4)
            ease = 1.0 - (1.0 - p) ** 2
            x = round(8 * (1.0 - ease))
            try:
                sections[key].place(x=x, y=0, relwidth=1, relheight=1)
            except Exception:
                return
            if step < 4:
                job = self.root.after(16, lambda: slide(step + 1))
                self._hover_tab_jobs.append(job)

        slide(1)

    def _style_option(self, om):
        bg = "#17181c"
        om.configure(
            bg="#22242b",
            fg="#f2f2f4",
            activebackground="#2b2d35",
            activeforeground="#f2f2f4",
            highlightthickness=1,
            highlightbackground="#343640",
            highlightcolor="#343640",
            bd=0,
            font=("Segoe UI", 9),
            anchor="w",
        )
        om["menu"].configure(
            bg=bg,
            fg="#f2f2f4",
            activebackground="#2b2d35",
            activeforeground="#f2f2f4",
        )

    def _hover_in_step(self, step, token):
        if token != getattr(self, "_hover_fade_token", 0):
            return
        if not getattr(self, "hover_visible", False) or self.hover is None:
            return
        box = getattr(self, "_hover_box", None)
        if not box:
            return
        width, height, x, y = box
        steps = 5
        p = min(1.0, step / steps)
        ease = 1.0 - (1.0 - p) ** 2
        try:
            self.hover.attributes("-alpha", 0.96 * ease)
            self.hover.geometry(
                f"{width}x{height}+{x + round(8 * (1.0 - ease))}+{y}"
            )
        except Exception:
            return
        if step < steps:
            self.root.after(16, lambda: self._hover_in_step(step + 1, token))

    def _show_hover(self):
        import tkinter as tk

        self.hover_show_job = None
        if not self.app.s.get("widget", True) or self.hover_visible:
            return
        actions = hover_actions()
        if self.hover is not None and getattr(self, "hover_actions", None) != actions:
            self.hover.destroy()
            self.hover = None
        if self.hover is None:
            self._hover_hot = {}
            self._hover_bg_jobs = {}
            self._hover_bg_gen = getattr(self, "_hover_bg_gen", 0) + 1
            self._hover_tab_hover = None
            if getattr(self, "hover_tab", "controls") not in (
                "controls",
                "actions",
                "look",
            ):
                self.hover_tab = "controls"
            win = tk.Toplevel(self.root)
            win.withdraw()
            win.overrideredirect(True)
            win.attributes("-topmost", True, "-alpha", 0.96)
            bg = "#17181c"
            win.configure(bg=bg)
            card = tk.Frame(win, bg=bg, padx=14, pady=14)
            card.pack()
            _hover_bg, accent = self._accent_colors()
            self.hover_typing = False
            self.hover_entry = None
            self.hover_reply = None
            self.hover_mute_btn = None
            self.hover_dot = None
            self.hover_tab_buttons = {}
            self.hover_sections = {}
            self._sync_orb_vars(normalize_orb_settings(self.app.s.get("orb")))

            # Header
            head = tk.Frame(card, bg=bg)
            head.pack(fill="x")
            dot = tk.Label(
                head,
                text="\u25cf",
                bg=bg,
                fg=accent,
                font=("Segoe UI", 10),
            )
            dot.pack(side="left", padx=(0, 4))
            self.hover_dot = dot
            tk.Label(
                head,
                text="Orbit",
                bg=bg,
                fg="#f2f2f4",
                font=("Segoe UI", 10, "bold"),
                anchor="w",
            ).pack(side="left")
            tk.Label(
                head,
                text="quick settings",
                bg=bg,
                fg="#8f92a1",
                font=("Segoe UI", 8),
                anchor="w",
            ).pack(side="left", padx=(6, 0))
            done_btn = self._tk_button(
                head, "Done", self._hide_hover, anchor="center"
            )
            done_btn.configure(padx=9)
            done_btn.pack(side="right", padx=(4, 0))
            hide_btn = self._tk_button(
                head, "Hide orb", self._hide_orb_click, anchor="center"
            )
            hide_btn.configure(padx=9)
            hide_btn.pack(side="right")

            # Writing row and reply area
            write_row = tk.Frame(card, bg=bg)
            write_row.pack(fill="x", pady=(8, 2))
            entry = tk.Entry(
                write_row,
                bg="#0f1014",
                fg="#f2f2f4",
                insertbackground="#f2f2f4",
                relief="flat",
                font=("Segoe UI", 10),
                highlightthickness=1,
                highlightbackground="#343640",
                highlightcolor=accent,
            )
            entry.pack(side="left", fill="x", expand=True, ipady=4)
            send_btn = self._tk_button(
                write_row, "Send", self._submit_hover_write, anchor="center"
            )
            send_btn.configure(padx=10)
            send_btn.pack(side="left", padx=(6, 0))
            entry.bind("<Return>", self._submit_hover_write)
            entry.bind("<FocusIn>", self._hover_focus_in)
            entry.bind("<FocusOut>", self._hover_focus_out)
            self.hover_entry = entry
            reply = tk.Label(
                card,
                text="Type a message and press Enter",
                bg=bg,
                fg="#8f92a1",
                font=("Segoe UI", 9),
                justify="left",
                anchor="w",
                wraplength=332,
            )
            reply.pack(fill="x", pady=(0, 8))
            self.hover_reply = reply
            self._accent_hex = accent

            # Tab strip
            tab_row = tk.Frame(card, bg=bg)
            tab_row.pack(fill="x", pady=(0, 8))
            for i in range(3):
                tab_row.grid_columnconfigure(i, weight=1)
            tab_defs = (
                ("controls", "Controls"),
                ("actions", "Quick actions"),
                ("look", "Orb look"),
            )
            for i, (key, label) in enumerate(tab_defs):
                btn = tk.Button(
                    tab_row,
                    text=label,
                    command=lambda k=key: self._select_hover_tab(k),
                    bg="#22242b",
                    fg="#c9c9d1",
                    activebackground="#22242b",
                    activeforeground="#ffffff",
                    relief="flat",
                    bd=0,
                    highlightthickness=1,
                    highlightbackground="#343640",
                    highlightcolor="#343640",
                    font=("Segoe UI", 9, "bold"),
                    cursor="hand2",
                    padx=6,
                    pady=5,
                )
                btn.grid(
                    row=0,
                    column=i,
                    sticky="ew",
                    padx=(0 if i == 0 else 3, 0 if i == 2 else 3),
                )
                btn.bind(
                    "<Enter>",
                    lambda _e, k=key: self._hover_tab_enter(k),
                    add="+",
                )
                btn.bind(
                    "<Leave>",
                    lambda _e, k=key: self._hover_tab_leave(k),
                    add="+",
                )
                self.hover_tab_buttons[key] = btn

            # Page holder and section views
            holder = tk.Frame(card, bg=bg, width=332, height=10)
            holder.pack(fill="x")
            holder.pack_propagate(False)
            for key, _label in tab_defs:
                self.hover_sections[key] = tk.Frame(holder, bg=bg)

            # Controls section
            ctrl = self.hover_sections["controls"]
            top = tk.Frame(ctrl, bg=bg)
            top.pack(fill="x")
            top.grid_columnconfigure(0, weight=1, uniform="ctrl")
            top.grid_columnconfigure(1, weight=1, uniform="ctrl")
            cb_meeting = self._tk_check(
                top,
                "Meeting mode",
                self.meeting_var,
                lambda: self.app.set_quick_control(
                    "meeting_mode", bool(self.meeting_var.get())
                ),
            )
            cb_meeting.grid(
                row=0, column=0, sticky="ew", padx=(0, 3), pady=2
            )
            cb_white = self._tk_check(
                top,
                "White orb",
                self.transparent_var,
                lambda: self.app.set_quick_control(
                    "transparent_orb", bool(self.transparent_var.get())
                ),
            )
            cb_white.grid(row=0, column=1, sticky="ew", padx=(3, 0), pady=2)
            cb_listen = self._tk_check(
                top,
                'Listen for "Ultron"',
                self.listening_var,
                lambda: self.app.set_quick_control(
                    "listening", bool(self.listening_var.get())
                ),
            )
            cb_listen.grid(
                row=1, column=0, columnspan=2, sticky="ew", pady=2
            )
            power_row = tk.Frame(ctrl, bg=bg)
            power_row.pack(fill="x", pady=(6, 2))
            tk.Label(
                power_row,
                text="Power",
                bg=bg,
                fg="#c9c9d1",
                font=("Segoe UI", 9),
                width=6,
                anchor="w",
            ).pack(side="left")
            power_by_label = {LABELS[c]: c for c in CHOICES}
            power_opt = tk.OptionMenu(
                power_row,
                self.hover_power_var,
                *[LABELS[c] for c in CHOICES],
                command=lambda label: self.app.set_power_mode(
                    power_by_label.get(label, "auto")
                ),
            )
            self._style_option(power_opt)
            self._hover_bind(power_opt, "#22242b")
            power_opt.pack(side="left", fill="x", expand=True)
            btn_row = tk.Frame(ctrl, bg=bg)
            btn_row.pack(fill="x", pady=(8, 0))
            for i, weight in enumerate((3, 2, 2)):
                btn_row.grid_columnconfigure(i, weight=weight)
            type_btn = self._tk_button(
                btn_row, "Type a message", self._type_message_click, anchor="center"
            )
            type_btn.grid(row=0, column=0, sticky="ew", padx=(0, 1))
            mute_label = (
                "Unmute Ultron"
                if self.app.s.get("meeting_mode")
                else "Mute Ultron"
            )
            mute_btn = self._tk_button(
                btn_row, mute_label, self._toggle_mute_click, anchor="center"
            )
            mute_btn.grid(row=0, column=1, sticky="ew", padx=1)
            open_btn = self._tk_button(
                btn_row, "Open Ultron", self._open_ultron_click, anchor="center"
            )
            open_btn.grid(row=0, column=2, sticky="ew", padx=(1, 0))
            for compact_btn in (type_btn, mute_btn, open_btn):
                compact_btn.configure(
                    font=("Segoe UI", 8), padx=3, pady=3
                )
            self.hover_mute_btn = mute_btn

            # Quick actions section
            act = self.hover_sections["actions"]
            if actions:
                grid = tk.Frame(act, bg=bg)
                grid.pack(fill="x")
                grid.grid_columnconfigure(0, weight=1, uniform="act")
                grid.grid_columnconfigure(1, weight=1, uniform="act")
                for i, (label, prompt) in enumerate(actions):
                    btn = self._tk_button(
                        grid, label, lambda p=prompt: self._hover_action(p)
                    )
                    btn.grid(
                        row=i // 2,
                        column=i % 2,
                        sticky="ew",
                        padx=(0 if i % 2 == 0 else 3, 3 if i % 2 == 0 else 0),
                        pady=2,
                    )
            else:
                tk.Label(
                    act,
                    text="No quick actions are enabled.",
                    bg=bg,
                    fg="#8f92a1",
                    font=("Segoe UI", 9),
                ).pack(pady=12)

            # Orb look section: two-column grid
            look = self.hover_sections["look"]
            for i in range(2):
                look.grid_columnconfigure(i, weight=1, uniform="look")
            accent_by_label = {v: k for k, v in ACCENT_LABELS.items()}
            mode_by_label = {v: k for k, v in ORB_MODE_LABELS.items()}
            pos_by_label = {v: k for k, v in ORB_POSITION_LABELS.items()}

            def look_label(row, col, text):
                tk.Label(
                    look,
                    text=text,
                    bg=bg,
                    fg="#8f92a1",
                    font=("Segoe UI", 8, "bold"),
                    anchor="w",
                ).grid(
                    row=row,
                    column=col,
                    sticky="w",
                    padx=(0 if col == 0 else 6, 6 if col == 0 else 0),
                    pady=(4, 1),
                )

            def look_option(row, col, var, values, command):
                om = tk.OptionMenu(look, var, *values, command=command)
                self._style_option(om)
                self._hover_bind(om, "#22242b")
                om.grid(
                    row=row,
                    column=col,
                    sticky="ew",
                    padx=(0 if col == 0 else 6, 6 if col == 0 else 0),
                    pady=(0, 4),
                )

            look_label(0, 0, "Accent")
            look_option(
                0,
                0,
                self.orb_accent_var,
                list(ACCENT_LABELS.values()),
                lambda label: self._orb_setting(
                    accent=accent_by_label[label]
                ),
            )
            look_label(0, 1, "Orb style")
            look_option(
                0,
                1,
                self.orb_mode_var,
                list(ORB_MODE_LABELS.values()),
                lambda label: self._orb_setting(mode=mode_by_label[label]),
            )
            look_label(1, 0, "Position")
            look_option(
                1,
                0,
                self.orb_position_var,
                list(ORB_POSITION_LABELS.values()),
                lambda label: self._orb_setting(
                    position=pos_by_label[label]
                ),
            )
            look_label(1, 1, "Size")
            look_option(
                1,
                1,
                self.orb_size_var,
                [name for _value, name in ORB_SIZE_CHOICES],
                lambda label: self._orb_setting(size=size_value(label)),
            )
            look_label(2, 0, "Demo")
            demo_cb = self._tk_check(
                look,
                "Tour every state",
                self.orb_demo_var,
                lambda: self._orb_setting(
                    demo=bool(self.orb_demo_var.get())
                ),
            )
            demo_cb.grid(row=3, column=0, sticky="ew", padx=(0, 6), pady=(0, 2))
            look_label(2, 1, "Visible")
            show_cb = self._tk_check(
                look,
                "Show orb",
                self.orb_show_var,
                lambda: self.app.set_orb_visible(
                    bool(self.orb_show_var.get())
                ),
            )
            show_cb.grid(row=3, column=1, sticky="ew", padx=(6, 0), pady=(0, 2))

            win.update_idletasks()
            content_w = max(
                332,
                *(
                    sec.winfo_reqwidth()
                    for sec in self.hover_sections.values()
                ),
                head.winfo_reqwidth(),
                tab_row.winfo_reqwidth(),
                write_row.winfo_reqwidth(),
                reply.winfo_reqwidth(),
            )
            holder.configure(width=content_w)
            reply.configure(wraplength=content_w)
            win.update_idletasks()
            content_h = max(
                sec.winfo_reqheight() for sec in self.hover_sections.values()
            )
            holder.configure(height=max(content_h, 120))
            self._style_hover_tabs()
            self._select_hover_tab(self.hover_tab, animate=False)
            win.bind("<Enter>", self._hover_enter)
            win.bind("<Leave>", self._hover_leave)
            self._bind_hover_children(win)
            self.hover = win
            self.hover_actions = actions
        width = self.hover.winfo_reqwidth()
        height = self.hover.winfo_reqheight()
        wx, wy = self.win.winfo_x(), self.win.winfo_y()
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        x = wx - width - 10
        if x < 0:
            x = wx + self.size_px + 10
        x = min(max(0, x), max(0, sw - width))
        y = min(max(0, wy + (self.size_px - height) // 2), max(0, sh - height))
        self._hover_box = (width, height, x, y)
        self.hover.geometry(f"{width}x{height}+{x + 8}+{y}")
        try:
            self.hover.attributes("-alpha", 0.0)
        except Exception:
            pass
        self.hover.deiconify()
        self.hover_visible = True
        self._hover_fade_token = getattr(self, "_hover_fade_token", 0) + 1
        self._hover_in_step(0, self._hover_fade_token)

    def _hide_hover(self, *_args):
        self.hover_show_job = None
        self.hover_hide_job = None
        self.hover_typing = False
        self._hover_fade_token = getattr(self, "_hover_fade_token", 0) + 1
        self._hover_tab_token = getattr(self, "_hover_tab_token", 0) + 1
        self._hover_tab_hover = None
        for job in list(getattr(self, "_hover_tab_jobs", [])):
            try:
                self.root.after_cancel(job)
            except Exception:
                pass
        self._hover_tab_jobs = []
        self._hover_bg_gen = getattr(self, "_hover_bg_gen", 0) + 1
        self._hover_bg_jobs = {}
        for widget, base_bg in list(getattr(self, "_hover_hot", {}).items()):
            try:
                widget.configure(bg=base_bg)
            except Exception:
                pass
        if hasattr(self, "_hover_hot"):
            self._hover_hot.clear()
        self._style_hover_tabs()
        if self.hover is not None and self.hover_visible:
            self.hover.withdraw()
        self.hover_visible = False

    def _hide_orb_click(self):
        self._hide_hover()
        self.app.set_orb_visible(False)

    def _type_message_click(self):
        self._hide_hover()
        self.show_text_input()

    def _open_ultron_click(self):
        self._hide_hover()
        self._open_hud()

    def _toggle_mute_click(self):
        next_muted = self.app.toggle_mute()
        self.meeting_var.set(next_muted)
        self.listening_var.set(not next_muted)
        if self.hover_mute_btn is not None:
            try:
                self.hover_mute_btn.configure(
                    text="Unmute Ultron" if next_muted else "Mute Ultron"
                )
            except Exception:
                pass
        self._hover_enter()

    def _right_click_mute(self, _e=None):
        """Right-click on the orb mutes or unmutes in the real backend."""
        self._hover_cancel_show()
        self._hover_cancel_hide()
        self._hide_hover()
        self.app.toggle_mute()

    def _submit_hover_write(self, _e=None):
        if self.hover_entry is None:
            return "break"
        text = self.hover_entry.get().strip()
        if not text:
            return "break"
        self.hover_entry.delete(0, "end")
        self.hover_request_id += 1
        request_id = self.hover_request_id
        if self.hover_reply is not None:
            self.hover_reply.configure(text="Thinking…", fg="#c9c9d1")

        def work():
            self.hover_queue.put((request_id, _ask_text_api(text)))

        threading.Thread(target=work, daemon=True, name="ultron-orb-write").start()
        if self.hover_poll_job is None:
            self.hover_poll_job = self.root.after(100, self._poll_hover_reply)
        return "break"

    def _poll_hover_reply(self):
        """Apply writing-box replies on the Tk main thread."""
        self.hover_poll_job = None
        while True:
            try:
                request_id, answer = self.hover_queue.get_nowait()
            except queue.Empty:
                break
            if request_id == self.hover_request_id:
                self.hover_answered = request_id
                if self.hover_reply is not None:
                    try:
                        self.hover_reply.configure(text=answer, fg="#e9eaf2")
                    except Exception:
                        pass
        if self.hover_answered != self.hover_request_id or not self.hover_queue.empty():
            try:
                self.hover_poll_job = self.root.after(100, self._poll_hover_reply)
            except RuntimeError:
                self.hover_poll_job = None

    def _hover_action(self, prompt):
        self._hover_cancel_show()
        self._hover_cancel_hide()
        self._hide_hover()
        if prompt == SETTINGS_PROMPT:
            self.app.open_settings()
        elif prompt:
            self.app.ask_async(prompt)
        else:
            self.app.toggle_widget()

    def _orb_setting(self, **partial) -> None:
        self.app.set_orb_settings(partial)

    def _sync_orb_vars(self, orb: dict) -> None:
        """Keep the Quick settings controls in step with the saved orb look."""
        pairs = (
            (self.orb_accent_var, ACCENT_LABELS[orb["accent"]]),
            (self.orb_mode_var, ORB_MODE_LABELS[orb["mode"]]),
            (self.orb_position_var, ORB_POSITION_LABELS[orb["position"]]),
            (self.orb_size_var, size_label(orb["size"])),
        )
        for var, value in pairs:
            if var.get() != value:
                var.set(value)
        if bool(self.orb_demo_var.get()) != bool(orb["demo"]):
            self.orb_demo_var.set(bool(orb["demo"]))

    def toggle_text_input(self):
        if self.text_visible:
            self.hide_text_input()
        else:
            self.show_text_input()

    def show_text_input(self):
        """Show the bottom-of-screen text box for typing to Ultron."""
        import tkinter as tk

        if self.text_win is None:
            win = tk.Toplevel(self.root)
            win.withdraw()
            win.overrideredirect(True)
            win.attributes("-topmost", True, "-alpha", 0.97)
            win.configure(bg="#17181c")
            frame = tk.Frame(win, bg="#17181c", padx=12, pady=10)
            frame.pack(fill="both", expand=True)
            reply = tk.Label(
                frame,
                text="Type a message and press Enter.",
                bg="#17181c",
                fg="#c9c9d1",
                font=("Segoe UI", 11),
                justify="left",
                anchor="w",
                wraplength=600,
            )
            reply.pack(fill="x", pady=(0, 8))
            row = tk.Frame(frame, bg="#17181c")
            row.pack(fill="x")
            entry = tk.Entry(
                row,
                bg="#0f1014",
                fg="#f2f2f4",
                insertbackground="#f2f2f4",
                relief="flat",
                font=("Segoe UI", 14),
                highlightthickness=1,
                highlightbackground="#343640",
                highlightcolor=self._accent_colors()[1],
            )
            entry.pack(side="left", fill="x", expand=True, ipady=7)
            send_btn = self._tk_button(row, "Send", self._submit_text, anchor="center")
            send_btn.configure(padx=12, pady=7)
            send_btn.pack(side="left", padx=(6, 0))
            entry.bind("<Return>", self._submit_text)
            win.bind("<Escape>", lambda _e: self.hide_text_input())
            win.protocol("WM_DELETE_WINDOW", self.hide_text_input)
            self.text_win, self.text_reply, self.text_entry = win, reply, entry
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        width = min(640, max(320, sw - 80))
        self.text_win.geometry(f"{width}x120+{(sw - width) // 2}+{sh - 150}")
        self.text_win.deiconify()
        self.text_win.lift()
        self.text_win.focus_force()
        self.text_entry.focus_set()
        self.text_visible = True

    def hide_text_input(self):
        if self.text_win is not None and self.text_visible:
            self.text_win.withdraw()
        self.text_visible = False

    def _submit_text(self, _e=None):
        if self.text_entry is None:
            return "break"
        text = self.text_entry.get().strip()
        if not text:
            return "break"
        self.text_entry.delete(0, "end")
        self.text_reply.configure(text="Thinking…")
        self.text_request_id += 1
        request_id = self.text_request_id

        def work():
            # Only touch Tk on the main thread. The worker sends the answer
            # through the queue; _poll_text_reply applies it on the UI thread.
            self.text_queue.put((request_id, _ask_text_api(text)))

        threading.Thread(target=work, daemon=True, name="ultron-textbox").start()
        if self.text_poll_job is None:
            self.text_poll_job = self.root.after(100, self._poll_text_reply)
        return "break"

    def _poll_text_reply(self):
        """Main-thread poll for text box answers (Tk is not thread-safe)."""
        self.text_poll_job = None
        while True:
            try:
                request_id, answer = self.text_queue.get_nowait()
            except queue.Empty:
                break
            if request_id == self.text_request_id:
                self.text_answered = request_id
                if self.text_reply is not None:
                    try:
                        self.text_reply.configure(text=answer)
                    except Exception:
                        pass
        if self.text_answered != self.text_request_id or not self.text_queue.empty():
            try:
                self.text_poll_job = self.root.after(100, self._poll_text_reply)
            except RuntimeError:
                self.text_poll_job = None

    def _init_edge(self):
        """Build the small edge handle that shows while the orb is hidden."""
        import tkinter as tk

        self.edge = tk.Toplevel(self.root)
        self.edge.overrideredirect(True)
        self.edge.attributes(
            "-topmost", True, "-transparentcolor", self.KEY, "-alpha", 0.95
        )
        self.edge.configure(bg=self.KEY)
        self.edge_canvas = tk.Canvas(
            self.edge,
            width=EDGE_SIZE,
            height=EDGE_SIZE,
            bg=self.KEY,
            highlightthickness=0,
            bd=0,
        )
        self.edge_canvas.pack()
        self.edge_img = self.edge_canvas.create_image(0, 0, anchor="nw")
        self.edge_menu = tk.Menu(self.edge, tearoff=0)
        self.edge_menu.add_command(label="Open Ultron", command=self._open_hud)
        self.edge_menu.add_command(label="Text input", command=self.show_text_input)
        self.edge_menu.add_command(
            label="Show floating widget",
            command=lambda: (
                self.app.toggle_widget() if not self.app.s.get("widget", True) else None
            ),
        )
        self.edge_menu.add_separator()
        self.edge_menu.add_command(label="Quit Ultron", command=self.app.quit)
        self.edge_canvas.bind("<Button-1>", lambda _e: self._open_hud())
        self.edge_canvas.bind(
            "<Button-3>", lambda e: self.edge_menu.tk_popup(e.x_root, e.y_root)
        )
        self.edge_canvas.bind(
            "<Button-2>", lambda e: self.edge_menu.tk_popup(e.x_root, e.y_root)
        )
        self.edge.withdraw()
        self.edge_shown = False
        self.edge_open = 0.0
        self.edge_tick = 0
        self.edge_frames: dict[str, list] = {}

    def _open_hud(self):
        opener = getattr(self.app, "open_hud", None)
        if callable(opener):
            opener()
        else:
            open_hud()

    def _popup_menu(self, e):
        self._hover_cancel_show()
        self._hover_cancel_hide()
        self._hide_hover()
        self.menu.tk_popup(e.x_root, e.y_root)

    def _down(self, e):
        self._hover_cancel_show()
        self._hover_cancel_hide()
        self._hide_hover()
        self.press = [e.x_root, e.y_root, self.win.winfo_x(), self.win.winfo_y(), False]

    def _drag(self, e):
        x0, y0, wx, wy, moved = self.press
        dx, dy = e.x_root - x0, e.y_root - y0
        if moved or abs(dx) + abs(dy) > 4:
            self.press[4] = True
            self.win.geometry(f"+{wx + dx}+{wy + dy}")

    def _up(self, _e):
        if self.press and self.press[4]:
            pos = [self.win.winfo_x(), self.win.winfo_y()]
            self.app.s["widget_pos"] = pos
            orb = normalize_orb_settings(self.app.s.get("orb"))
            orb["position"] = "free"
            self.app.s["orb"] = orb
            saver = getattr(self.app, "save_widget_position", None)
            if callable(saver):
                saver(pos)
            else:
                save_settings(self.app.s)
        else:
            self._open_hud()
        self.press = None

    def _frame(self):
        if self.app.done:
            self.root.destroy()
            return
        state = self.app.state or "starting"
        choice = normalize_choice(self.app.s.get("power_mode"))
        if self.power_var.get() != choice:
            self.power_var.set(choice)
        transparent = bool(self.app.s.get("transparent_orb"))
        if self.transparent_var.get() != transparent:
            self.transparent_var.set(transparent)
        meeting = bool(self.app.s.get("meeting_mode"))
        if self.meeting_var.get() != meeting:
            self.meeting_var.set(meeting)
        listening = bool(self.app.s.get("listening", True))
        if self.listening_var.get() != listening:
            self.listening_var.set(listening)
        power_label = LABELS[choice]
        if self.hover_power_var.get() != power_label:
            self.hover_power_var.set(power_label)
        if self.hover_mute_btn is not None:
            mute_label = "Unmute Ultron" if meeting else "Mute Ultron"
            try:
                if str(self.hover_mute_btn.cget("text")) != mute_label:
                    self.hover_mute_btn.configure(text=mute_label)
            except Exception:
                pass
        hover_bg, accent_hex = self._accent_colors()
        if getattr(self, "_accent_hex", None) != accent_hex:
            self._accent_hex = accent_hex
            if self.hover_entry is not None:
                try:
                    self.hover_entry.configure(highlightcolor=accent_hex)
                except Exception:
                    pass
            if self.text_entry is not None:
                try:
                    self.text_entry.configure(highlightcolor=accent_hex)
                except Exception:
                    pass
            dot = getattr(self, "hover_dot", None)
            if dot is not None:
                try:
                    dot.configure(fg=accent_hex)
                except Exception:
                    pass
            self._style_hover_tabs()
            for widget in list(getattr(self, "_hover_hot", {})):
                try:
                    current = str(widget.cget("bg"))
                except Exception:
                    current = hover_bg
                self._animate_hover_bg(widget, current, hover_bg)
        orb = normalize_orb_settings(self.app.s.get("orb"))
        self._sync_orb_vars(orb)
        visible = bool(self.app.s.get("widget", True))
        if bool(self.orb_show_var.get()) != visible:
            self.orb_show_var.set(visible)
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        want_size = orb_pixel_size(orb["size"], sw, sh, self.dpi_scale)
        layout_key = (orb["position"], want_size)
        if layout_key != self._layout_key:
            resized = want_size != self.size_px
            self.size_px = want_size
            self.canvas.config(width=want_size, height=want_size)
            if resized:
                self.frames.clear()
                self.edge_frames.clear()
                self._fade_from = None
            if orb["position"] != "free":
                px, py = orb_position(
                    orb["position"], sw, sh, want_size, bottom_margin=90
                )
            else:
                px, py = self.win.winfo_x(), self.win.winfo_y()
            px, py = self._clamp_pos(px, py, sw, sh)
            self.app.s["widget_pos"] = [px, py]
            self._layout_key = layout_key
        target_mode = getattr(self.app, "effective_mode", None) or mode_for_choice(
            choice
        )
        target_key = orb_scene_key(
            target_mode, transparent, orb["accent"], orb["mode"], self.size_px
        )
        self._render_mode(
            target_key,
            target_mode,
            transparent,
            orb["accent"],
            orb["mode"],
            self.size_px,
        )
        if self._mode_key is None:
            self._mode_key = target_key
            mode_key = target_key
        elif target_key != self._mode_key:
            with self._render_lock:
                ready = (target_key, state) in self.pil or (
                    target_key,
                    "idle",
                ) in self.pil
            if ready:
                self._fade_from = self._mode_key
                self._fade_start = time.monotonic()
                self._mode_key = target_key
                mode_key = target_key
            else:
                mode_key = self._mode_key
        else:
            mode_key = self._mode_key
        demo = bool(orb["demo"])
        shown_state = demo_state(time.monotonic()) if demo else state
        music = bool(getattr(self.app, "music_playing", False)) and not demo
        visible = self.app.s.get("widget", True)
        if visible != self.shown:
            (self.win.deiconify if visible else self.win.withdraw)()
            self.shown = visible
            if not visible:
                self._hover_cancel_show()
                self._hover_cancel_hide()
                self._hide_hover()
        from PIL import Image, ImageTk

        if visible:
            self.win.attributes(
                "-topmost", True, "-alpha", 1.0 if demo else self.ALPHA[shown_state]
            )
            if self.edge_shown:
                self.edge.withdraw()
                self.edge_shown = False
                self.edge_open = 0.0
            for st in (
                shown_state,
                "idle",
            ):  # the idle look stands in until this state's frames are drawn
                if (mode_key, st) not in self.frames:
                    with self._render_lock:
                        pil = self.pil.get((mode_key, st))
                    if pil is not None:
                        self.frames[(mode_key, st)] = [
                            ImageTk.PhotoImage(f) for f in pil
                        ]
            frames = self.frames.get((mode_key, shown_state)) or self.frames.get(
                (mode_key, "idle")
            )
            if frames:
                self.tick += 1
                i = (
                    self.tick
                    if (shown_state in self.ACTIVE or music)
                    else self.tick // 2
                )  # calm states turn slowly
                blended = False
                if self._fade_from is not None:
                    elapsed = time.monotonic() - self._fade_start
                    if elapsed >= ORB_FADE_S:
                        self._fade_from = None
                        self._fade_photo = None
                    else:
                        old_mode = self._fade_from
                        with self._render_lock:
                            old_pil = self.pil.get(
                                (old_mode, shown_state)
                            ) or self.pil.get((old_mode, "idle"))
                            new_pil = self.pil.get(
                                (mode_key, shown_state)
                            ) or self.pil.get((mode_key, "idle"))
                        if old_pil and new_pil:
                            progress = elapsed / ORB_FADE_S
                            frame = Image.blend(
                                old_pil[i % len(old_pil)],
                                new_pil[i % len(new_pil)],
                                progress,
                            )
                            self._fade_photo = ImageTk.PhotoImage(frame)
                            self.canvas.itemconfigure(self.img, image=self._fade_photo)
                            blended = True
                if not blended:
                    self.canvas.itemconfigure(self.img, image=frames[i % len(frames)])
                if music:
                    if (mode_key, "glow") not in self.frames:
                        with self._render_lock:
                            pil_glow = self.pil_glow.get(mode_key)
                        if pil_glow:
                            self.frames[(mode_key, "glow")] = [
                                ImageTk.PhotoImage(f) for f in pil_glow
                            ]
                    glow_frames = self.frames.get((mode_key, "glow"))
                    if glow_frames:
                        energy = min(1.0, music_glow_energy(time.monotonic()) / 0.73)
                        level = min(
                            len(glow_frames) - 1,
                            int(round(energy * (len(glow_frames) - 1))),
                        )
                        self.canvas.itemconfigure(
                            self.glow_img, image=glow_frames[level]
                        )
                        self.glow_shown = True
                    if getattr(self, "_img_bounce", False):
                        self.canvas.coords(self.img, 0, 0)
                        self._img_bounce = False
                elif getattr(self, "glow_shown", False):
                    self.canvas.itemconfigure(self.glow_img, image="")
                    self.glow_shown = False
        else:
            # The orb is hidden: dock a small glowing handle at the right edge.
            # It slides out when the pointer comes close, and a click opens the HUD.
            for st in (shown_state, "idle"):
                if (mode_key, st) not in self.edge_frames:
                    with self._render_lock:
                        pil = self.pil_edge.get((mode_key, st))
                    if pil is not None:
                        self.edge_frames[(mode_key, st)] = [
                            ImageTk.PhotoImage(f) for f in pil
                        ]
            eframes = self.edge_frames.get(
                (mode_key, shown_state)
            ) or self.edge_frames.get((mode_key, "idle"))
            if eframes:
                self.edge_tick += 1
                ei = (
                    self.edge_tick if shown_state in self.ACTIVE else self.edge_tick // 2
                )
                self.edge_canvas.itemconfigure(
                    self.edge_img, image=eframes[ei % len(eframes)]
                )
                sw = self.root.winfo_screenwidth()
                sh = self.root.winfo_screenheight()
                cy = round(sh * 0.55)
                px, py = self.root.winfo_pointerx(), self.root.winfo_pointery()
                hot = px > sw - EDGE_SIZE - 28 and abs(py - cy) < EDGE_SIZE
                self.edge_open += ((1.0 if hot else 0.0) - self.edge_open) * 0.28
                x = round(
                    (sw - EDGE_SLIVER)
                    + (sw - EDGE_SIZE - 6 - (sw - EDGE_SLIVER)) * self.edge_open
                )
                self.edge.geometry(f"{EDGE_SIZE}x{EDGE_SIZE}+{x}+{cy - EDGE_SIZE // 2}")
                if not self.edge_shown:
                    self.edge.deiconify()
                    self.edge.attributes("-topmost", True)
                    self.edge_shown = True
        self.root.after(
            round(float(profile(target_mode)["orb_frame_s"]) * 1000), self._frame
        )

    def run(self):
        self.root.mainloop()


# -- tray app -----------------------------------------------------------------------------------


class UltronApp:
    COLORS = ORB_COLORS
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

    def __init__(self):
        self.s = load_settings()
        self.s["orb"] = normalize_orb_settings(self.s.get("orb"))
        self.mouth = Mouth(self.s)
        self.brain = Brain(self.mouth)
        self.ears = Ears(self)
        self.hud_listening = False
        self.conversing = False
        self.state = ""
        self.icon = None
        self.tray = None
        self.done = False
        self.s["power_mode"] = normalize_choice(self.s.get("power_mode"))
        self.effective_mode = mode_for_choice(self.s["power_mode"])
        self.music_playing = False
        self.audio_playing = False

    def _image(self, rgb):
        from PIL import Image, ImageDraw

        img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.ellipse((4, 4, 60, 60), outline=rgb + (255,), width=6)
        d.ellipse((22, 22, 42, 42), fill=rgb + (255,))
        return img

    def set_state(self, state: str) -> None:
        if state == self.state:
            return
        self.state = state
        if self.tray is not None:
            self._tray_state()
            return
        if self.icon is None:
            return
        self.icon.icon = self._image(self.COLORS[state])
        self.icon.title = self.TIPS[state]

    # -- macOS menu-bar icon (own process) ------------------------------------

    def _tray_state(self) -> None:
        """Tell the tray process what to show and tick in its menu."""
        if not _MAC:
            return
        try:
            _write_json_atomic(
                TRAY_STATE,
                {
                    "state": self.state or "starting",
                    "tip": self.TIPS.get(self.state or "starting", "Ultron"),
                    "widget": self.s.get("widget", True),
                    "listening": self.s["listening"],
                    "private_voice": self.s["private_voice"],
                    "mic": self.s.get("mic", ""),
                    "mics": list_mics(),
                    "autostart": autostart_on(),
                    "start_label": "Start at login"
                    if _MAC
                    else "Start with Windows",
                    "pos": self.s.get("widget_pos"),
                    "power_mode": self.effective_mode,
                    "power_choice": normalize_choice(self.s.get("power_mode")),
                    "transparent_orb": bool(self.s.get("transparent_orb")),
                    "meeting_mode": bool(self.s.get("meeting_mode")),
                    "music_playing": bool(getattr(self, "music_playing", False)),
                    "orb": normalize_orb_settings(self.s.get("orb")),
                    "api": API,
                },
            )
        except OSError:
            log.warning("Could not write the tray state", exc_info=True)

    def _tray_start(self) -> None:
        self._tray_state()
        self.tray = subprocess.Popen(  # noqa: S603
            [sys.executable, "-m", "ultron.ultron_tray"],
            cwd=ROOT,
            stdout=open(HOME_DIR / "desktop-tray.log", "ab"),  # noqa: SIM115
            stderr=subprocess.STDOUT,
            creationflags=NOWIN,
        )
        threading.Thread(
            target=self._tray_poll, daemon=True, name="ultron-tray"
        ).start()

    def _tray_poll(self) -> None:
        """Apply the menu item the user clicked in the tray process."""
        while not self.done:
            try:
                data = json.loads(TRAY_CMD.read_text())
                TRAY_CMD.unlink(missing_ok=True)
            except (OSError, ValueError):
                time.sleep(0.4)
                continue
            self._tray_handle(data)
            time.sleep(0.4)

    def _tray_handle(self, data: dict) -> None:
        """Apply one tray or orb command."""
        cmd = data.get("cmd")
        try:
            if cmd == "open":
                open_hud()
            elif cmd == "open_settings":
                self.open_settings()
            elif cmd == "toggle_widget":
                self.toggle_widget()
            elif cmd == "show_orb":
                self.set_orb_visible(bool(data.get("show", True)))
            elif cmd == "toggle":
                self.toggle(str(data.get("key", "")))
            elif cmd == "speaking_mode":
                self.speaking_mode()
            elif cmd == "power_mode":
                self.set_power_mode(str(data.get("mode", "")))
            elif cmd == "orb_settings":
                self.set_orb_settings(dict(data.get("orb") or {}))
            elif cmd == "ask":
                self.ask_async(str(data.get("text", "")).strip())
            elif cmd == "move":
                self.s["widget_pos"] = list(data.get("pos") or [])
                orb = normalize_orb_settings(self.s.get("orb"))
                orb["position"] = "free"
                self.s["orb"] = orb
                save_settings(self.s)
                self._tray_state()
            elif cmd == "mic":
                self.s["mic"] = str(data.get("name", ""))
                save_settings(self.s)
                self.ears.restart.set()
                self._tray_state()
            elif cmd == "autostart":
                set_autostart(not autostart_on())
                self._tray_state()
            elif cmd == "quit":
                self.quit()
        except Exception as exc:  # one bad click must not stop the tray
            log.warning("Tray action %s failed: %s", cmd, exc)

    def _events(self) -> None:
        """Speak reminders / morning brief and pause while the HUD listens."""
        while True:
            try:
                d = httpx.get(
                    f"{API}/v1/ultron/events", params={"client": "desktop"}, timeout=5
                ).json()
                self.hud_listening = bool(d.get("hud_listening"))
                if not self.hud_listening:
                    for ev in d.get("events", []):
                        if (
                            time.time() - ev.get("ts", 0) < 600
                        ):  # don't read out stale reminders
                            self.mouth.say(_persona(ev["text"]))
                            if self.icon is not None:
                                self.icon.notify(ev["text"][:250], "Ultron")
            except Exception:
                pass
            time.sleep(float(profile(self.effective_mode)["events_sleep_s"]))

    def _merge_shared_settings(self) -> None:
        """Pick up Quick settings changes written by the HUD/server."""
        try:
            disk = json.loads(SETTINGS.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(disk, dict):
            return
        changed = False
        for key in (
            "meeting_mode",
            "transparent_orb",
            "listening",
            "private_voice",
            "power_mode",
        ):
            if key not in disk:
                continue
            value = (
                normalize_choice(disk[key])
                if key == "power_mode"
                else bool(disk[key])
            )
            if self.s.get(key) != value:
                self.s[key] = value
                changed = True
        current_orb = normalize_orb_settings(self.s.get("orb"))
        new_orb = dict(current_orb)
        if isinstance(disk.get("orb"), dict):
            new_orb = normalize_orb_settings(disk.get("orb"))
        shared = disk.get("accent")
        if not (isinstance(shared, str) and shared in ACCENTS):
            shared = "ultron"
        if new_orb["accent"] != "power" and new_orb["accent"] != shared:
            new_orb["accent"] = shared
        if new_orb != current_orb:
            self.s["orb"] = new_orb
            changed = True
        if not changed:
            return
        if self.s.get("meeting_mode") or not self.s.get("listening"):
            self.mouth.stop()
        self.effective_mode = mode_for_choice(self.s.get("power_mode"))
        self._tray_state()

    def _set_music_playing(self, playing: bool) -> None:
        playing = bool(playing)
        if bool(getattr(self, "music_playing", False)) == playing:
            return
        self.music_playing = playing
        self._tray_state()

    def _sync_music_state(self) -> None:
        try:
            r = httpx.get(f"{API}/v1/ultron/quick_controls", timeout=2.5)
            if r.is_success:
                data = r.json()
                self._set_music_playing(bool(data.get("music_playing")))
                self.audio_playing = bool(
                    data.get("audio_playing", data.get("music_playing"))
                )
        except Exception:
            pass

    def _quick_sync(self) -> None:
        from ultron.quick_controls import touch_native_orb

        while not self.done:
            if self.s.get("widget", True):
                touch_native_orb("desktop")
            self._merge_shared_settings()
            self._sync_music_state()
            time.sleep(0.8)

    def _power_watch(self) -> None:
        """In Automatic mode, follow adapter and battery changes."""
        while not self.done:
            choice = normalize_choice(self.s.get("power_mode"))
            if choice == "auto":
                effective = mode_for_choice(choice)
                if effective != self.effective_mode:
                    self.effective_mode = effective
                    self._tray_state()
                    log.info("Power source changed: %s", effective)
                time.sleep(float(profile(effective)["power_check_s"]))
            else:
                time.sleep(10.0)

    def _quick_post(self, updates: list[tuple[str, object]]) -> None:
        """Send Quick settings changes to the real backend without blocking Tk."""

        def work():
            try:
                import httpx

                with httpx.Client(timeout=2) as client:
                    for key, value in updates:
                        client.post(
                            f"{API}/v1/ultron/quick_controls",
                            json={"key": key, "value": value},
                        )
            except Exception:
                log.debug("Quick control sync skipped", exc_info=True)

        threading.Thread(
            target=work, daemon=True, name="ultron-quick-post"
        ).start()

    def set_quick_control(self, key: str, value: bool) -> None:
        """Change one Quick settings switch locally and in the real backend."""
        if key not in self.s:
            return
        self.s[key] = bool(value)
        save_settings(self.s)
        if (key == "listening" and not self.s[key]) or (
            key == "meeting_mode" and self.s[key]
        ):
            self.mouth.stop()
        self._tray_state()
        self._quick_post([(key, bool(value))])

    def toggle_mute(self) -> bool:
        """Toggle the real backend mute state (Meeting mode + Listening)."""
        next_muted = not bool(self.s.get("meeting_mode"))
        self.s["meeting_mode"] = next_muted
        self.s["listening"] = not next_muted
        save_settings(self.s)
        if next_muted:
            self.mouth.stop()
        self._tray_state()
        self._quick_post(
            [("meeting_mode", next_muted), ("listening", not next_muted)]
        )
        return next_muted

    def set_orb_settings(self, partial: dict) -> None:
        """Save orb look changes from Quick settings and tell the orb."""
        patch = dict(partial or {})
        current = normalize_orb_settings(self.s.get("orb"))
        orb = normalize_orb_settings({**current, **patch})
        if orb == current:
            return
        self.s["orb"] = orb
        if "accent" in patch and orb["accent"] in ACCENTS:
            self.s["accent"] = orb["accent"]
        save_settings(self.s)
        self._tray_state()
        if "accent" in patch and orb["accent"] in ACCENTS:
            self._quick_post([("accent", orb["accent"])])

    def set_orb_visible(self, show: bool) -> None:
        """Show or hide the floating orb from Quick settings or the tray."""
        visible = bool(show)
        if bool(self.s.get("widget", True)) == visible:
            return
        self.s["widget"] = visible
        save_settings(self.s)
        self._tray_state()

    def set_power_mode(self, choice: str) -> None:
        """Save a power mode and tell the tray/orb about it."""
        choice = normalize_choice(choice)
        effective = mode_for_choice(choice)
        if (
            self.s.get("power_mode") == choice
            and getattr(self, "effective_mode", None) == effective
        ):
            return
        self.s["power_mode"] = choice
        self.effective_mode = effective
        save_settings(self.s)
        self._tray_state()
        self._quick_post([("power_mode", choice)])
        log.info("Power mode: %s (%s)", LABELS[choice], effective)

    def _toggle(self, key: str):
        def fn(_icon, _item):
            self.toggle(key)

        return fn

    def ask_async(self, text: str) -> None:
        """Start a quick action on a worker thread if the text is not empty."""
        if not text:
            return
        threading.Thread(
            target=self._quick_ask,
            args=(text,),
            daemon=True,
            name="ultron-quick-ask",
        ).start()

    def _quick_ask(self, text: str) -> None:
        """Run a hover-panel action: answer aloud without opening the HUD."""
        try:
            self.mouth.stop()
            self.set_state("thinking")
            self.brain.ask(text)
        except Exception:
            log.warning("Quick action failed", exc_info=True)

    def open_text_input(self) -> None:
        """Open the bottom text box (Windows keeps it inside the widget)."""
        widget = getattr(self, "widget", None)
        if widget is not None:
            widget.show_text_input()

    def open_settings(self) -> None:
        """Open the HUD Settings drawer at Quick settings."""
        ok = False
        try:
            r = httpx.post(f"{API}/v1/ultron/hud/settings", timeout=2)
            ok = bool(r.json().get("ok"))
        except Exception:
            pass
        if _focus_hud() or ok:
            return
        now = time.time()
        if now - getattr(self, "_hud_opening_at", 0.0) < 8:
            return
        self._hud_opening_at = now
        open_hud(settings=True)

    def speaking_mode(self) -> None:
        """Shortcut: turn the mic on and open voice mode with the mic live."""
        if self.s.get("meeting_mode"):
            if not _focus_hud():
                open_hud(listen=False)
            return
        if not self.s.get("listening"):
            self.s["listening"] = True
            save_settings(self.s)
            self._tray_state()
        ok = False
        try:
            r = httpx.post(f"{API}/v1/ultron/hud/listen", timeout=2)
            ok = bool(r.json().get("ok"))
        except Exception:
            pass
        if _focus_hud() or ok:
            return
        now = time.time()
        if now - getattr(self, "_hud_opening_at", 0.0) < 8:
            return
        self._hud_opening_at = now
        open_hud(listen=True)

    def toggle(self, key: str) -> None:
        """Flip a setting and act on it (used by both the tray and the orb menu)."""
        if key not in self.s:
            return
        self.set_quick_control(key, not self.s[key])

    def _set_mic(self, name: str):
        def fn(_icon, _item):
            self.s["mic"] = name
            save_settings(self.s)
            self.ears.restart.set()
            self._tray_state()

        return fn

    def menu(self):
        import pystray
        from pystray import MenuItem as Item

        mics = [
            Item(
                n,
                self._set_mic(n),
                checked=lambda _i, n=n: self.s["mic"] == n,
                radio=True,
            )
            for n in list_mics()
        ]
        return pystray.Menu(
            Item("Open Ultron", lambda *_: open_hud(), default=True),
            Item(
                "Floating widget",
                lambda *_: self.toggle_widget(),
                checked=lambda _i: self.s.get("widget", True),
            ),
            Item(
                'Listening ("Ultron")',
                self._toggle("listening"),
                checked=lambda _i: self.s["listening"],
            ),
            Item(
                "Private voice (offline, robotic)",
                self._toggle("private_voice"),
                checked=lambda _i: self.s["private_voice"],
            ),
            Item("Text input", lambda *_: self.open_text_input()),
            Item(
                "White orb",
                self._toggle("transparent_orb"),
                checked=lambda _i: bool(self.s.get("transparent_orb")),
            ),
            Item(
                "Meeting mode (text only)",
                self._toggle("meeting_mode"),
                checked=lambda _i: bool(self.s.get("meeting_mode")),
            ),
            Item("Microphone", pystray.Menu(*mics)),
            Item(
                "Power mode",
                pystray.Menu(
                    *[
                        Item(
                            LABELS[choice],
                            lambda *_, c=choice: self.set_power_mode(c),
                            checked=lambda _i, c=choice: (
                                normalize_choice(self.s.get("power_mode")) == c
                            ),
                            radio=True,
                        )
                        for choice in CHOICES
                    ]
                ),
            ),
            Item(
                START_LABEL,
                lambda *_: set_autostart(not autostart_on()),
                checked=lambda _i: autostart_on(),
            ),
            pystray.Menu.SEPARATOR,
            Item("Quit Ultron", self.quit),
        )

    def toggle_widget(self) -> None:
        self.s["widget"] = not self.s.get("widget", True)
        save_settings(self.s)
        self._tray_state()

    def quit(self, icon=None, _item=None) -> None:
        self.mouth.stop()
        stop_services()
        self.done = True
        if self.tray is not None:
            self.tray.terminate()
            self.tray = None
            for path in (TRAY_STATE, TRAY_CMD):
                path.unlink(missing_ok=True)
        if icon is not None:
            icon.stop()

    def _boot(self) -> None:
        self.set_state("starting")
        ensure_services()
        threading.Thread(target=self._events, daemon=True, name="ultron-events").start()
        threading.Thread(
            target=self._power_watch, daemon=True, name="ultron-power"
        ).start()
        threading.Thread(
            target=self._quick_sync, daemon=True, name="ultron-quick-sync"
        ).start()
        threading.Thread(target=self.ears.run, daemon=True, name="ultron-ears").start()
        self.mouth.say("Ultron online.")

    def run(self) -> None:
        if _MAC:
            # Same UI as Windows: menu-bar icon plus the orb. Tk and pystray
            # crash in one process here, so the tray gets its own process.
            self._tray_start()
            threading.Thread(target=self._boot, daemon=True, name="ultron-boot").start()
            try:
                while not self.done:  # the tray process owns the AppKit loop
                    time.sleep(0.5)
            except KeyboardInterrupt:
                pass
            finally:
                if self.tray is not None:
                    self.tray.terminate()
                    self.tray = None
            return
        import pystray

        self.icon = pystray.Icon(
            "ultron",
            self._image(self.COLORS["starting"]),
            "Ultron: starting up",
            self.menu(),
        )
        threading.Thread(target=self._boot, daemon=True, name="ultron-boot").start()
        self.icon.run_detached()  # tray runs in the background; the widget needs the main thread
        self.widget = Widget(self)
        threading.Thread(
            target=_hotkey_loop,
            args=(self.speaking_mode, self.widget.show_text_input),
            daemon=True,
            name="ultron-hotkey",
        ).start()
        self.widget.run()


def main() -> None:
    HOME_DIR.mkdir(exist_ok=True)
    logging.basicConfig(
        filename=HOME_DIR / "desktop.log",
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)  # no line per 4-second poll
    # One copy only (a second one would answer every question twice).
    lock = None
    if _MAC:
        import fcntl

        lock = open(HOME_DIR / "desktop.lock", "w")  # noqa: SIM115 -- held for life
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            already = True
        else:
            already = False
    else:
        ctypes.windll.kernel32.CreateMutexW(None, False, "Local\\UltronDesktop")
        already = ctypes.windll.kernel32.GetLastError() == 183  # ERROR_ALREADY_EXISTS
    if already:
        if "--open" in sys.argv:  # already running: the shortcut just opens the window
            open_hud()
            time.sleep(3)
        return
    if not _MAC:
        try:  # draw the orb at real pixels (sharp) instead of letting Windows stretch it
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            pass
    load_env()
    if "--open" in sys.argv:
        open_hud()
    try:
        UltronApp().run()
    except Exception:
        log.exception("Ultron desktop crashed")
        raise


if __name__ == "__main__":
    if "--check" in sys.argv:  # quick self-check, no mic or tray
        assert (
            _WAKE_PREFIX.sub("", "Hey Ultron, what's the time?").strip()
            == "what's the time?"
        )
        assert (
            _WAKE_PREFIX.match(" He Ultron")
            and _WAKE_PREFIX.match("Altron.")
            and not _WAKE_PREFIX.match("Ultraviolet light")
        )
        assert _HALLUCINATION.match("Thank you.") and not _HALLUCINATION.match(
            "thank you for the help"
        )
        assert _STOP.match("stop") and not _STOP.match("stop the music")
        print("mic:", pick_mic(""), list_mics())
        print("desktop checks ok")
    else:
        main()
