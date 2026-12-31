"""Shared Quick settings state for the HUD and the desktop app.

The desktop app stores its switches in ``desktop.json``. Both the tray and the
web/HUD Quick settings panel read and write that one record, so Meeting mode,
White orb, listening, and power mode stay in step everywhere.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from typing import Any
from urllib.parse import urlparse

from ultron import quick_actions
from ultron.core.paths import get_config_dir
from ultron.orb_render import ACCENTS, normalize_orb_settings
from ultron.power_mode import (
    CHOICES,
    LABELS,
    current_choice,
    meeting_mode,
    migrate_settings,
    normalize_choice,
    on_battery,
)

SETTINGS = get_config_dir() / "desktop.json"
NATIVE_ORB_FILE = get_config_dir() / "native_orb.json"
_NATIVE_ORB_TTL = 5.0
BOOL_KEYS = ("meeting_mode", "transparent_orb", "listening", "private_voice")

_MUSIC_TTL = 1.5
_AUDIO_TTL = 1.0
_browser_active_at: dict[str, float] = {}
_BROWSER_GRACE_S = 3.0
_music_lock = threading.Lock()
_music_cache: dict[str, Any] = {"at": 0.0, "playing": False}
_audio_cache: dict[str, Any] = {"at": 0.0, "playing": False}
_WIN_MEDIA_TTL = 1.0
_win_media_cache: dict[str, Any] = {"at": 0.0, "info": {}, "last": ""}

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

# Music services that can play in a browser. Subdomains of these hosts count.
_MUSIC_SERVICE_HOSTS = (
    "spotify.com",
    "music.apple.com",
    "itunes.apple.com",
    "soundcloud.com",
    "tidal.com",
    "deezer.com",
    "music.youtube.com",
    "pandora.com",
    "qobuz.com",
    "iheart.com",
    "audiomack.com",
    "mixcloud.com",
    "bandcamp.com",
)
_VIDEO_SERVICE_HOSTS = (
    "youtube.com",
    "youtu.be",
    "netflix.com",
    "twitch.tv",
    "hulu.com",
    "primevideo.com",
    "disneyplus.com",
    "hotstar.com",
    "vimeo.com",
    "dailymotion.com",
    "sonyliv.com",
    "zee5.com",
)
# Tab titles name the service when a browser does not give us the tab URL
# (Windows UI Automation gives the URL only for the active tab).
_MUSIC_SERVICE_TITLE_HINTS = (
    "youtube music",
    "spotify",
    "soundcloud",
    "tidal",
    "deezer",
    "apple music",
    "pandora",
    "qobuz",
    "bandcamp",
    "mixcloud",
    "audiomack",
    "iheart",
)
_VIDEO_SERVICE_TITLE_HINTS = (
    "youtube",
    "netflix",
    "twitch",
    "hulu",
    "prime video",
    "disney+",
    "hotstar",
    "vimeo",
    "dailymotion",
    "sonyliv",
    "zee5",
)


def _is_music_service_url(url: str) -> bool:
    """True for a web page of a music service, not a video page."""
    try:
        host = (urlparse(str(url or "")).hostname or "").lower()
    except ValueError:
        return False
    if not host:
        return False
    if host.startswith("music.amazon."):
        return True
    host = host.removeprefix("www.").removeprefix("m.")
    return any(
        host == domain or host.endswith("." + domain)
        for domain in _MUSIC_SERVICE_HOSTS
    )


def _is_video_service_url(url: str) -> bool:
    """True for a video page. Music YouTube counts as music, not video."""
    if _is_music_service_url(url):
        return False
    try:
        host = (urlparse(str(url or "")).hostname or "").lower()
    except ValueError:
        return False
    if not host:
        return False
    host = host.removeprefix("www.").removeprefix("m.")
    return any(
        host == domain or host.endswith("." + domain)
        for domain in _VIDEO_SERVICE_HOSTS
    )


def _tab_service_kind(url: str, title: str = "") -> str:
    """Return 'music', 'video' or '' for one browser tab.

    A tab URL is checked first. When the browser only gives a tab title
    (Windows background tabs), known music and video service names decide.
    """
    if _is_music_service_url(url):
        return "music"
    if _is_video_service_url(url):
        return "video"
    if str(url or "").strip():
        return ""
    low = " ".join(str(title or "").lower().split())
    if not low:
        return ""
    if any(hint in low for hint in _MUSIC_SERVICE_TITLE_HINTS):
        return "music"
    if any(hint in low for hint in _VIDEO_SERVICE_TITLE_HINTS):
        return "video"
    return ""


def _browser_app_name(source: str) -> str | None:
    """Return the AppleScript name of a browser, or None for another app."""
    app = str(source or "").strip().lower()
    if not app:
        return None
    if "brave" in app:
        return "Brave Browser"
    if "chromium" in app:
        return "Chromium"
    if "chrome" in app:
        return "Google Chrome"
    if "edg" in app or "microsoft edge" in app:
        return "Microsoft Edge"
    if "vivaldi" in app:
        return "Vivaldi"
    if "thebrowser" in app or "arc" in app:
        return "Arc"
    if "yandex" in app:
        return "Yandex"
    if "opera" in app:
        return "Opera"
    if "safari" in app:
        return "Safari"
    return None


def _browser_tabs_script(app: str) -> str:
    title_prop = "name" if app == "Safari" else "title"
    active_expr = (
        "current tab of frontWin" if app == "Safari" else "active tab of frontWin"
    )
    return "\n".join(
        (
            "set sep to tab",
            'set out to ""',
            f'tell application "{app}"',
            "    try",
            "        set frontWin to front window",
            f"        set frontTab to {active_expr}",
            '        set out to out & "ACTIVE" & sep & (URL of frontTab as text)',
            f"        set out to out & sep & ({title_prop} of frontTab as text)"
            " & linefeed",
            "    end try",
            "    repeat with tabWin in windows",
            "        try",
            "            repeat with tabItem in tabs of tabWin",
            '                set out to out & "TAB" & sep & (URL of tabItem as text)',
            f"                set out to out & sep & ({title_prop} of tabItem as text)"
            " & linefeed",
            "            end repeat",
            "        end try",
            "    end repeat",
            "    return out",
            "end tell",
        )
    )


def _browser_tab_entries(
    app: str,
) -> tuple[tuple[str, str] | None, list[tuple[str, str]]]:
    """Read the active tab and all tabs of a browser with AppleScript."""
    out = _run_text(["osascript", "-e", _browser_tabs_script(app)], 1.2)
    active: tuple[str, str] | None = None
    tabs: list[tuple[str, str]] = []
    for raw in out.splitlines():
        kind, sep, rest = raw.partition("\t")
        if not sep:
            continue
        url, sep, title = rest.partition("\t")
        if not sep:
            title = ""
        entry = (url.strip(), title.strip())
        if kind.strip() == "ACTIVE":
            active = entry
        elif kind.strip() == "TAB":
            tabs.append(entry)
    return active, tabs


def _tab_title_score(play_title: str, play_artist: str, tab_title: str) -> int:
    """Small score for how well a playing title matches one tab title."""
    tab = " ".join(re.findall(r"[a-z0-9]+", tab_title.lower()))
    if not tab:
        return 0
    query = " ".join(re.findall(r"[a-z0-9]+", play_title.lower()))
    score = 0
    if len(query) >= 3 and (query in tab or (len(tab) >= 6 and tab in query)):
        score += 10
    title_tokens = [
        t for t in re.findall(r"[a-z0-9]+", play_title.lower()) if len(t) >= 3
    ]
    if title_tokens:
        hits = sum(1 for token in title_tokens if token in tab)
        if hits == len(title_tokens):
            score += 6
        elif hits * 2 >= len(title_tokens):
            score += 3
    artist_tokens = [
        t for t in re.findall(r"[a-z0-9]+", play_artist.lower()) if len(t) >= 3
    ]
    if artist_tokens:
        score += min(3, sum(1 for token in artist_tokens if token in tab))
    return score


def _browser_tab_decision(
    tabs: list[tuple[str, str]],
    active_url: str,
    play_title: str,
    play_artist: str,
) -> bool:
    """Decide if a browser playing sound is a music service.

    A browser can hold many tabs. Match the playing title to a tab first. If
    that is not clear, use the active tab. A browser with only music tabs and
    no video tabs is also music.
    """
    kinds = [_tab_service_kind(url, title) for url, title in tabs]
    music_tabs = [kind == "music" for kind in kinds]
    video_tabs = [kind == "video" for kind in kinds]

    scored = [
        (_tab_title_score(play_title, play_artist, title), (url, kind))
        for (url, title), kind in zip(tabs, kinds)
    ]
    best_score = max((score for score, _entry in scored), default=0)
    if best_score >= 4:
        best = [entry for score, entry in scored if score == best_score]
        if active_url and any(url == active_url for url, _kind in best):
            active_kind = next(kind for url, kind in best if url == active_url)
            if active_kind:
                return active_kind == "music"
        if any(kind == "music" for _url, kind in best):
            return True
        if any(kind == "video" for _url, kind in best):
            return False

    active_kind = _tab_service_kind(active_url)
    if active_kind:
        return active_kind == "music"
    return any(music_tabs) and not any(video_tabs)


def _browser_music_playing(source: str, title: str, artist: str) -> bool:
    """Check browser tabs when a browser is the current audio source (macOS)."""
    app = _browser_app_name(source)
    if not app:
        return False
    active, tabs = _browser_tab_entries(app)
    if not tabs:
        return False
    return _browser_tab_decision(
        tabs,
        active[0] if active else "",
        title,
        artist,
    )


def _windows_browser_label(source: str) -> str | None:
    """Browser label for a Windows media-session source, or None."""
    app = str(source or "").strip().lower()
    if not app:
        return None
    if "brave" in app:
        return "Brave Browser"
    if "vivaldi" in app:
        return "Vivaldi"
    if "yandex" in app:
        return "Yandex"
    if "opera" in app:
        return "Opera"
    if "edge" in app:
        return "Microsoft Edge"
    if "chrome" in app:
        return "Google Chrome"
    if "chromium" in app:
        return "Chromium"
    if "firefox" in app:
        return "Firefox"
    if "thebrowser" in app or app == "arc" or app.startswith("arc."):
        return "Arc"
    return None


_WINDOWS_BROWSER_PROCESSES: dict[str, tuple[str, ...]] = {
    "Brave Browser": ("brave",),
    "Google Chrome": ("chrome", "chromium"),
    "Chromium": ("chromium", "chrome"),
    "Microsoft Edge": ("msedge", "edge"),
    "Vivaldi": ("vivaldi",),
    "Opera": ("opera",),
    "Yandex": ("yandex",),
    "Firefox": ("firefox",),
    "Arc": ("arc",),
}


def _windows_browser_tabs(
    label: str,
) -> tuple[tuple[str, str] | None, list[tuple[str, str]]]:
    """Read the active tab and all tabs of a Windows browser with UI Automation.

    The address bar gives the active tab URL. Other tabs only give their title.
    """
    active: tuple[str, str] | None = None
    tabs: list[tuple[str, str]] = []
    names = _WINDOWS_BROWSER_PROCESSES.get(label, ())
    if sys.platform != "win32" or not names:
        return active, tabs
    try:
        import ctypes

        import psutil
        import uiautomation as auto
    except Exception:
        return active, tabs
    try:
        with auto.UIAutomationInitializerInThread():
            for win in auto.GetRootControl().GetChildren():
                try:
                    if win.ControlTypeName != "WindowControl":
                        continue
                    pid = ctypes.c_ulong(0)
                    ctypes.windll.user32.GetWindowThreadProcessId(
                        ctypes.c_void_p(win.NativeWindowHandle),
                        ctypes.byref(pid),
                    )
                    proc = (
                        psutil.Process(int(pid.value))
                        .name()
                        .lower()
                        .removesuffix(".exe")
                    )
                except Exception:
                    continue
                if proc not in names:
                    continue
                try:
                    rect = win.BoundingRectangle
                    top_limit = rect.top + max(
                        140, int((rect.bottom - rect.top) * 0.25)
                    )
                except Exception:
                    top_limit = None
                titles: list[str] = []
                active_title = ""
                active_url = ""
                visited = 0
                try:
                    for ctrl, _depth in auto.WalkControl(win, maxDepth=14):
                        visited += 1
                        if visited > 1500:
                            break
                        kind = ctrl.ControlTypeName
                        if kind not in ("TabItemControl", "EditControl"):
                            continue
                        try:
                            r = ctrl.BoundingRectangle
                            if top_limit is not None and r.top > top_limit:
                                continue
                        except Exception:
                            pass
                        if kind == "TabItemControl":
                            title = (ctrl.Name or "").strip()
                            if not title:
                                continue
                            if title not in titles:
                                titles.append(title)
                            try:
                                if ctrl.GetSelectionItemPattern().IsSelected:
                                    active_title = title
                            except Exception:
                                pass
                        else:
                            cname = (ctrl.Name or "").lower()
                            if cname and not any(
                                word in cname
                                for word in ("address", "search", "omnibox")
                            ):
                                continue
                            try:
                                value = str(
                                    ctrl.GetValuePattern().Value or ""
                                ).strip()
                            except Exception:
                                continue
                            if value.lower().startswith(("http://", "https://")):
                                active_url = value
                        if len(titles) >= 80 and active_url:
                            break
                except Exception:
                    pass
                if titles:
                    for title in titles:
                        tabs.append(
                            (active_url if title == active_title else "", title)
                        )
                    if active_title:
                        active = (active_url, active_title)
                    return active, tabs
    except Exception:
        pass
    return active, tabs


def _windows_browser_music_playing(
    source: str, title: str, artist: str
) -> bool:
    """Check Windows browser tabs when a browser is the audio source."""
    label = _windows_browser_label(source)
    if not label:
        return False
    active, tabs = _windows_browser_tabs(label)
    if not tabs:
        return False
    return _browser_tab_decision(
        tabs,
        active[0] if active else "",
        title,
        artist,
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
        "$title = ''",
        "$artist = ''",
        "if ($null -ne $session) {",
        "    $status = $session.GetPlaybackInfo().PlaybackStatus.ToString()",
        "    $source = [string]$session.SourceAppUserModelId",
        "    try {",
        "        [Windows.Media.Control."
        "GlobalSystemMediaTransportControlsSessionMediaProperties, "
        "Windows.Media.Control, ContentType=WindowsRuntime] | Out-Null",
        "        $props = Await ($session.TryGetMediaPropertiesAsync()) "
        "([Windows.Media.Control."
        "GlobalSystemMediaTransportControlsSessionMediaProperties])",
        "        if ($null -ne $props) {",
        "            $title = [string]$props.Title",
        "            $artist = [string]$props.Artist",
        "        }",
        "    } catch {}",
        "}",
        "@{ status = $status; source = $source; title = $title; "
        "artist = $artist } | ConvertTo-Json -Compress",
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


def _browser_audio_active(source: str, rate: float | None) -> bool:
    """True while a browser sends audio.

    Chromium browsers sometimes report a playback rate of 0 for a moment when
    a new track starts. Keep the last playing time for a short grace, so the
    orb does not flicker on a track change.
    """
    now = time.monotonic()
    if rate is not None and float(rate) >= 0.5:
        _browser_active_at[source] = now
        return True
    last = float(_browser_active_at.get(source, 0.0))
    return (now - last) <= _BROWSER_GRACE_S


def _mac_music_playing() -> bool:
    cli = shutil.which("nowplaying-cli")
    if cli:
        raw = _run_text([cli, "get-raw"], 1.0)
        if raw:
            try:
                data = json.loads(raw)
                rate = data.get("kMRMediaRemoteNowPlayingInfoPlaybackRate")
                if rate is not None:
                    source = str(
                        data.get(
                            "kMRMediaRemoteNowPlayingInfoClientBundleIdentifier"
                        )
                        or ""
                    )
                    if _browser_app_name(source):
                        # Chromium browsers keep a now-playing entry only while
                        # a tab sends audio. Use the tabs to tell music from video.
                        if not _browser_audio_active(source, rate):
                            return False
                        title = str(
                            data.get("kMRMediaRemoteNowPlayingInfoTitle") or ""
                        )
                        artist = str(
                            data.get("kMRMediaRemoteNowPlayingInfoArtist") or ""
                        )
                        return _browser_music_playing(source, title, artist)
                    if abs(float(rate) - 1.0) >= 0.01:
                        return False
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


def _windows_media_info() -> tuple[dict[str, Any], str]:
    shell = shutil.which("powershell") or shutil.which("powershell.exe")
    if not shell:
        return {}, ""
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
        1.5,
    )
    lines = [line.strip() for line in out.strip().splitlines() if line.strip()]
    for line in reversed(lines):
        if not line.startswith("{"):
            continue
        try:
            parsed = json.loads(line)
        except ValueError:
            continue
        if isinstance(parsed, dict):
            return parsed, ""
    return {}, (lines[-1] if lines else "")


def _windows_media_info_cached() -> tuple[dict[str, Any], str]:
    """Reuse one PowerShell media query for both music and any-audio checks."""
    now = time.monotonic()
    if now - float(_win_media_cache.get("at", 0.0)) < _WIN_MEDIA_TTL:
        return (
            dict(_win_media_cache.get("info") or {}),
            str(_win_media_cache.get("last") or ""),
        )
    info, last = _windows_media_info()
    _win_media_cache["at"] = time.monotonic()
    _win_media_cache["info"] = info
    _win_media_cache["last"] = last
    return info, last


def _windows_music_result(info: dict[str, Any], last: str) -> bool:
    if info:
        if str(info.get("status") or "").lower() != "playing":
            return False
        source = str(info.get("source") or "")
        if _windows_browser_label(source):
            return _windows_browser_music_playing(
                source,
                str(info.get("title") or ""),
                str(info.get("artist") or ""),
            )
        return _is_music_app(source)
    # A fallback line from an older PowerShell without media properties.
    if not last.startswith("1|"):
        return False
    source = last[2:]
    if _windows_browser_label(source):
        return _windows_browser_music_playing(source, "", "")
    return _is_music_app(source)


def _windows_audio_result(info: dict[str, Any], last: str) -> bool:
    if info:
        return str(info.get("status") or "").lower() == "playing"
    return last.startswith("1|")


def _windows_music_playing() -> bool:
    return _windows_music_result(*_windows_media_info())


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
        return _windows_music_result(*_windows_media_info_cached())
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


def _detect_audio_playing() -> bool:
    """True while any media is playing, not only music apps."""
    if sys.platform == "darwin":
        cli = shutil.which("nowplaying-cli")
        if cli:
            raw = _run_text([cli, "get-raw"], 1.0)
            if raw:
                try:
                    data = json.loads(raw)
                    if isinstance(data, dict):
                        rate = data.get("kMRMediaRemoteNowPlayingInfoPlaybackRate")
                        if rate is not None:
                            return abs(float(rate)) >= 0.5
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
    if sys.platform == "win32":
        return _windows_audio_result(*_windows_media_info_cached())
    cli = shutil.which("playerctl")
    if not cli:
        return False
    for args in (
        ["--all-players", "metadata", "--format", "{{status}}|{{playerName}}"],
        ["metadata", "--format", "{{status}}|{{playerName}}"],
    ):
        out = _run_text([cli, *args], 0.7)
        if out:
            return any(
                line.partition("|")[0].strip().lower() == "playing"
                for line in out.splitlines()
                if "|" in line
            )
    return False


def audio_playing() -> bool:
    """True while any app or browser is playing audio (cached briefly)."""
    with _music_lock:
        now = time.monotonic()
        if now - float(_audio_cache.get("at", 0.0)) < _AUDIO_TTL:
            return bool(_audio_cache.get("playing"))
        playing = _detect_audio_playing()
        _audio_cache["at"] = time.monotonic()
        _audio_cache["playing"] = playing
        return playing


def touch_native_orb(source: str = "desktop") -> None:
    """Mark that a native desktop orb is on screen, so the web orb hides."""
    try:
        NATIVE_ORB_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = NATIVE_ORB_FILE.with_name(
            f".{NATIVE_ORB_FILE.name}.{os.getpid()}.{threading.get_ident()}.tmp"
        )
        tmp.write_text(
            json.dumps({"source": source, "at": time.time()}), encoding="utf-8"
        )
        os.replace(tmp, NATIVE_ORB_FILE)
    except OSError:
        pass


def native_orb_active() -> bool:
    try:
        data = json.loads(NATIVE_ORB_FILE.read_text(encoding="utf-8"))
        at = float(data.get("at", 0.0)) if isinstance(data, dict) else 0.0
    except (OSError, ValueError, TypeError):
        return False
    return time.time() - at < _NATIVE_ORB_TTL


def _read() -> dict[str, Any]:
    try:
        data = json.loads(SETTINGS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    return migrate_settings(data)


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
        "meeting_mode": bool(data.get("meeting_mode")),
        "white_orb": bool(data.get("transparent_orb")),
        "listening": bool(data.get("listening", True)),
        "private_voice": bool(data.get("private_voice")),
        "power_mode": current_choice(),
        "on_battery": on_battery(),
        "accent": current_accent(data),
        "music_playing": music_playing(),
        "audio_playing": audio_playing(),
        "native_orb": native_orb_active(),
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
