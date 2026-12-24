"""Shared Quick settings state for the HUD and the desktop app.

The desktop app stores its switches in ``desktop.json``. Both the tray and the
web/HUD Quick settings panel read and write that one record, so Meeting mode,
White orb, listening, and power mode stay in step everywhere.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from typing import Any

from ultron import quick_actions
from ultron.core.paths import get_config_dir
from ultron.orb_render import ACCENTS, normalize_orb_settings
from ultron.power_mode import (
    CHOICES,
    LABELS,
    current_choice,
    meeting_mode,
    normalize_choice,
    on_battery,
)

SETTINGS = get_config_dir() / "desktop.json"
BOOL_KEYS = ("meeting_mode", "transparent_orb", "listening", "private_voice")

_MUSIC_TTL = 1.5
_music_lock = threading.Lock()
_music_cache: dict[str, Any] = {"at": 0.0, "playing": False}

_MUSIC_APP_IDS = {
    "com.spotify.client",
    "com.apple.music",
    "com.apple.itunes",
    "com.amazon.music",
    "com.amazon.amazonmusic",
    "com.tidal.desktop",
    "com.deezer.deezer-desktop",
    "com.soundcloud.desktop",
    "com.qobuz.qobuz",
    "com.pandora.pandora",
    "com.roon.roon",
    "com.plexamp.plexamp",
}
_MUSIC_APP_HINTS = (
    "spotify",
    "music",
    "itunes",
    "tidal",
    "deezer",
    "soundcloud",
    "pandora",
    "qobuz",
    "plexamp",
    "roon",
    "strawberry",
    "audacious",
    "rhythmbox",
    "clementine",
    "cmus",
    "elisa",
    "lollypop",
    "amberol",
    "tauon",
    "deadbeef",
    "mpd",
    "moc",
    "cantata",
)
_BROWSER_APP_HINTS = (
    "browser",
    "brave",
    "chrome",
    "chromium",
    "safari",
    "firefox",
    "edge",
    "opera",
    "vivaldi",
    "yandex",
    "arc",
)
_VIDEO_APP_HINTS = (
    "youtube",
    "netflix",
    "prime",
    "twitch",
    "vlc",
    "iina",
    "quicktime",
    "mpv",
    "video",
)


def _is_music_app(source: str) -> bool:
    """True for music players and music services, never browsers or video apps."""
    app = str(source or "").strip().lower()
    if not app:
        return False
    if any(hint in app for hint in _BROWSER_APP_HINTS):
        return False
    if any(hint in app for hint in _VIDEO_APP_HINTS):
        return False
    if app in _MUSIC_APP_IDS:
        return True
    return any(hint in app for hint in _MUSIC_APP_HINTS)


_WIN_MUSIC_PS = "\n".join(
    (
        "$ErrorActionPreference = 'SilentlyContinue'",
        "Add-Type -AssemblyName System.Runtime.WindowsRuntime",
        "$methods = [System.WindowsRuntimeSystemExtensions].GetMethods()",
        "$asTaskGeneric = ($methods | Where-Object {",
        "    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and",
        "    $_.GetParameters()[0].ParameterType.Name -eq "
        "'IAsyncOperation`1'",
        "})[0]",
        "function Await($WinRtTask, $ResultType) {",
        "    $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)",
        "    $netTask = $asTask.Invoke($null, @($WinRtTask))",
        "    $netTask.Wait(-1) | Out-Null",
        "    $netTask.Result",
        "}",
        "[Windows.Media.Control."
        "GlobalSystemMediaTransportControlsSessionManager, "
        "Windows.Media.Control, ContentType=WindowsRuntime] | Out-Null",
        "$mgr = Await ([Windows.Media.Control."
        "GlobalSystemMediaTransportControlsSessionManager]"
        ".RequestAsync()) ([Windows.Media.Control."
        "GlobalSystemMediaTransportControlsSessionManager])",
        "$session = $mgr.GetCurrentSession()",
        "$status = ''",
        "$source = ''",
        "if ($null -ne $session) {",
        "    $status = $session.GetPlaybackInfo().PlaybackStatus.ToString()",
        "    $source = [string]$session.SourceAppUserModelId",
        "}",
        "if ($status -eq 'Playing') { '1|' + $source } else { '0' }",
    )
)


def _run_text(cmd: list[str], timeout: float = 0.8) -> str:
    try:
        return subprocess.run(  # noqa: S603
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout.strip()
    except Exception:
        return ""


def _mac_music_playing() -> bool:
    cli = shutil.which("nowplaying-cli")
    if cli:
        raw = _run_text([cli, "get-raw"], 1.0)
        if raw:
            try:
                data = json.loads(raw)
                rate = data.get("kMRMediaRemoteNowPlayingInfoPlaybackRate")
                if rate is not None:
                    if abs(float(rate) - 1.0) >= 0.01:
                        return False
                    source = str(
                        data.get(
                            "kMRMediaRemoteNowPlayingInfoClientBundleIdentifier"
                        )
                        or ""
                    )
                    return _is_music_app(source)
            except (TypeError, ValueError):
                pass
    script = """
if application "Music" is running then
    tell application "Music"
        if player state is playing then return "1"
    end tell
end if
if application "Spotify" is running then
    tell application "Spotify"
        if player state is playing then return "1"
    end tell
end if
return "0"
"""
    return _run_text(["osascript", "-e", script], 0.9) == "1"


def _windows_music_playing() -> bool:
    shell = shutil.which("powershell") or shutil.which("powershell.exe")
    if not shell:
        return False
    out = _run_text(
        [
            shell,
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-Command",
            _WIN_MUSIC_PS,
        ],
        1.2,
    )
    lines = [line for line in out.strip().splitlines() if line.strip()]
    last = lines[-1] if lines else ""
    if not last.startswith("1|"):
        return False
    return _is_music_app(last[2:])


def _linux_music_playing() -> bool:
    cli = shutil.which("playerctl")
    if not cli:
        return False
    for args in (
        [
            "--all-players",
            "metadata",
            "--format",
            "{{status}}|{{playerName}}",
        ],
        ["metadata", "--format", "{{status}}|{{playerName}}"],
    ):
        out = _run_text([cli, *args], 0.7)
        for line in out.splitlines():
            status, sep, player = line.partition("|")
            if sep and status.strip().lower() == "playing":
                if _is_music_app(player):
                    return True
        if out:
            return False
    return False


def _detect_music() -> bool:
    if sys.platform == "darwin":
        return _mac_music_playing()
    if sys.platform == "win32":
        return _windows_music_playing()
    return _linux_music_playing()


def music_playing() -> bool:
    """True while a music app or music service is playing (cached briefly)."""
    with _music_lock:
        now = time.monotonic()
        if now - float(_music_cache.get("at", 0.0)) < _MUSIC_TTL:
            return bool(_music_cache.get("playing"))
        playing = _detect_music()
        _music_cache["at"] = time.monotonic()
        _music_cache["playing"] = playing
        return playing


def _read() -> dict[str, Any]:
    try:
        data = json.loads(SETTINGS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write(data: dict[str, Any]) -> None:
    SETTINGS.parent.mkdir(parents=True, exist_ok=True)
    tmp = SETTINGS.with_name(
        f".{SETTINGS.name}.{os.getpid()}.{threading.get_ident()}.tmp"
    )
    try:
        tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
        os.replace(tmp, SETTINGS)
    except OSError:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def current_accent(data: dict[str, Any] | None = None) -> str:
    """The one accent shared by main Ultron and every floating orb."""
    data = _read() if data is None else data
    accent = data.get("accent")
    return str(accent) if isinstance(accent, str) and accent in ACCENTS else "ultron"


def state() -> dict[str, Any]:
    """Everything the Quick settings card needs to draw itself."""
    data = _read()
    return {
        "meeting_mode": meeting_mode(),
        "white_orb": bool(data.get("transparent_orb")),
        "listening": bool(data.get("listening", True)),
        "private_voice": bool(data.get("private_voice")),
        "power_mode": current_choice(),
        "on_battery": on_battery(),
        "accent": current_accent(data),
        "music_playing": music_playing(),
        "power_modes": [{"value": c, "label": LABELS[c]} for c in CHOICES],
        # The Quick settings row is always shown, like on the desktop orb hover card.
        "actions": quick_actions.actions_for_hud()
        + [
            {
                "label": quick_actions.SETTINGS_ACTION[0],
                "prompt": quick_actions.SETTINGS_ACTION[1],
            }
        ],
        "enabled": quick_actions.load_enabled(),
    }


def set_control(key: str, value: Any) -> dict[str, Any]:
    """Change one Quick settings switch and return the new state."""
    if key not in (*BOOL_KEYS, "power_mode", "accent"):
        raise ValueError(f"unknown quick setting: {key}")
    data = _read()
    if key == "accent":
        accent = str(value)
        if accent not in ACCENTS:
            raise ValueError(f"unknown accent: {accent}")
        data["accent"] = accent
        orb = data.get("orb") if isinstance(data.get("orb"), dict) else {}
        data["orb"] = normalize_orb_settings({**orb, "accent": accent})
    elif key == "power_mode":
        data[key] = normalize_choice(value)
    else:
        data[key] = bool(value)
    _write(data)
    return state()
