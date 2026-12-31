"""Ultron Mac control (macOS): open/close apps, system status, temp cleanup,
login items, Shortcuts and notifications.

Same interface as ``pc_control``: TOOLS, NAMES, run(name, args, said) and
execute(action, args) for actions the user approved. The brain picks this
module instead of ``pc_control`` on macOS, so the Windows code path is
untouched.

Safety model (OWASP LLM06 "excessive agency"), identical to ``pc_control``:
read-only and low-risk actions run directly. Anything that closes, deletes or
changes settings is only *prepared* here and returned as {"confirm": ...}; the
brain holds it and runs ``execute()`` only after the user's next message is a
clear yes. Websites the user didn't name themselves also need a yes, so
injected text can't use the browser to leak data to an attacker's URL.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
import webbrowser
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus, urlparse

import psutil

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "open_app",
            "description": "Open/launch an app on the user's Mac by name (e.g. Safari, Chrome, Notes, VS Code, Spotify, Terminal, System Settings).",
            "parameters": {
                "type": "object",
                "properties": {"name": {"type": "string"}},
                "required": ["name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "open_website",
            "description": (
                "Open a website in the USER'S OWN everyday browser just for them to look at, or search Google when given plain words. "
                "If the user says 'your browser'/'Ultron browser', or you will need to read, click, type or press keys "
                "on the site, use browser_open instead."
            ),
            "parameters": {
                "type": "object",
                "properties": {"url_or_search": {"type": "string"}},
                "required": ["url_or_search"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "system_status",
            "description": "Current CPU, RAM and disk usage plus the apps using the most memory.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "close_app",
            "description": "Quit a running app by name (asks the user to confirm first; unsaved work may be lost).",
            "parameters": {
                "type": "object",
                "properties": {"name": {"type": "string"}},
                "required": ["name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "clean_temp_files",
            "description": "Free disk space by deleting temporary files older than a day (shows the size and asks the user to confirm first).",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "startup_apps",
            "description": "List apps that open automatically when the user logs in to the Mac (login items).",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "set_startup_app",
            "description": "Enable or disable an app opening at login on the Mac (asks the user to confirm first).",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "enabled": {"type": "boolean"},
                },
                "required": ["name", "enabled"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_shortcut",
            "description": "Run one of the user's Apple Shortcuts by its name (macOS Shortcuts app).",
            "parameters": {
                "type": "object",
                "properties": {"name": {"type": "string"}},
                "required": ["name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "notify",
            "description": "Show a macOS notification on the user's screen.",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "message": {"type": "string"},
                },
                "required": ["message"],
            },
        },
    },
]
NAMES = {t["function"]["name"] for t in TOOLS}

# Never offered for closing: quitting these breaks macOS or Ultron itself.
_PROTECTED = {
    "launchd",
    "kernel_task",
    "windowserver",
    "loginwindow",
    "dock",
    "finder",
    "systemuiserver",
    "controlcenter",
    "notificationcenter",
    "coreaudiod",
    "cfprefsd",
    "tccd",
    "securityd",
    "python",
    "node",
    "uv",
    "ollama",
    "llama-server",
    "ultron",
}

_ALIASES = {
    "chrome": "Google Chrome",
    "google chrome": "Google Chrome",
    "safari": "Safari",
    "edge": "Microsoft Edge",
    "microsoft edge": "Microsoft Edge",
    "firefox": "Firefox",
    "notes": "Notes",
    "finder": "Finder",
    "files": "Finder",
    "settings": "System Settings",
    "system settings": "System Settings",
    "system preferences": "System Settings",
    "terminal": "Terminal",
    "iterm": "iTerm",
    "iterm2": "iTerm",
    "vs code": "Visual Studio Code",
    "vscode": "Visual Studio Code",
    "visual studio code": "Visual Studio Code",
    "calculator": "Calculator",
    "calendar": "Calendar",
    "mail": "Mail",
    "messages": "Messages",
    "music": "Music",
    "spotify": "Spotify",
    "photos": "Photos",
    "preview": "Preview",
    "activity monitor": "Activity Monitor",
    "app store": "App Store",
    "maps": "Maps",
    "reminders": "Reminders",
    "textedit": "TextEdit",
    "slack": "Slack",
    "discord": "Discord",
    "zoom": "zoom.us",
    "whatsapp": "WhatsApp",
    "whatsapp web": "https://web.whatsapp.com",
}

# Web versions of apps. Used when the app is not installed on this Mac.
_WEB_APPS = {
    "whatsapp": "https://web.whatsapp.com",
}

_APP_DIRS = [
    Path("/Applications"),
    Path("/System/Applications"),
    Path("/Applications/Utilities"),
    Path("/System/Applications/Utilities"),
    Path.home() / "Applications",
]


# -- helpers -------------------------------------------------------------------


# The instant-command path asks for the app list on every utterance, and a
# scan of /Applications takes ~100 ms, so the result is kept for a minute.
_BUNDLES: dict[str, Any] = {"at": 0.0, "map": {}}
_BUNDLES_TTL_S = 60


def _app_bundles(fresh: bool = False) -> dict[str, Path]:
    """Installed .app bundles by lower-case name (cached for a minute)."""
    now = time.time()
    cached = _BUNDLES["map"]
    if not fresh and cached and now - _BUNDLES["at"] < _BUNDLES_TTL_S:
        return cached
    found: dict[str, Path] = {}
    for root in _APP_DIRS:
        if not root.is_dir():
            continue
        for app in root.glob("*.app"):
            found.setdefault(app.stem.lower(), app)
        # One level deeper (vendor folders such as /Applications/Adobe ...)
        for app in root.glob("*/*.app"):
            found.setdefault(app.stem.lower(), app)
    _BUNDLES.update(at=now, map=found)
    return found


def _start_menu_shortcuts() -> dict[str, Path]:
    """Installed apps by name.

    Kept under the Windows module's name so shared callers (instant commands)
    work the same on both platforms.
    """
    return _app_bundles()


def _osa(script: str, timeout: int = 15) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["osascript", "-e", script],
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def _safe(name: str) -> str:
    """Keep a name inside an AppleScript string: no quotes, slashes or newlines."""
    return re.sub(r'["\\\\\r\n]', "", name)


def _app_name(name: str) -> str | None:
    """Resolve a spoken app name to an installed app's display name."""
    key = name.lower().strip().removesuffix(".app")
    alias = _ALIASES.get(key)
    bundles = _app_bundles()
    if alias and alias.lower() in bundles:
        return bundles[alias.lower()].stem
    if key in bundles:
        return bundles[key].stem
    hit = next((stem for stem in bundles if key and key in stem), None)
    return bundles[hit].stem if hit else None


def _match_processes(name: str) -> list[psutil.Process]:
    """Running user apps whose name matches *name*."""
    want = name.lower().strip().removesuffix(".app")
    alias = _ALIASES.get(want, want)
    procs = []
    for p in psutil.process_iter(["name", "username"]):
        exe = (p.info["name"] or "").lower().removesuffix(".app")
        if (
            exe in _PROTECTED
            or exe.startswith(("python", "node"))
            or not p.info.get("username")
        ):
            continue
        if exe in {want, alias.lower()} or (len(want) >= 4 and want in exe):
            procs.append(p)
    return procs


def _dir_size(path: Path, older_than: float) -> tuple[int, int]:
    size = count = 0
    for root, _dirs, files in os.walk(path):
        for f in files:
            try:
                st = os.stat(os.path.join(root, f))
                if st.st_mtime < older_than:
                    size += st.st_size
                    count += 1
            except OSError:
                pass
    return size, count


def _temp_dirs() -> list[Path]:
    dirs = [Path(os.environ.get("TMPDIR", "")), Path("/tmp")]
    return [d for d in dict.fromkeys(dirs) if str(d) and d.is_dir()]


def _login_items() -> tuple[list[str], str | None]:
    """Login item names, and a reason when macOS refused to answer.

    An empty list and an error both used to look like "no login items", which
    made a blocked Automation permission report success. The error is now
    returned so the tool can say what really happened.
    """
    if not shutil.which("osascript"):
        return [], "macOS didn't let me read login items: osascript is missing."
    script = """
tell application "System Events"
  set AppleScript's text item delimiters to linefeed
  set names to (name of every login item) as text
  set AppleScript's text item delimiters to ""
end tell
return names"""
    try:
        r = _osa(script)
    except (OSError, subprocess.SubprocessError) as exc:
        return [], f"macOS didn't let me read login items: {exc}"
    if r.returncode != 0:
        detail = (r.stderr or "").strip().splitlines()
        return [], (
            "macOS didn't let me read login items"
            + (
                f": {detail[-1][:160]}"
                if detail
                else " (allow Automation for System Events?)"
            )
        )
    # One name per line, so a name with a comma stays one item.
    return [n.strip() for n in (r.stdout or "").splitlines() if n.strip()], None


def _focus_mode() -> str | None:
    """The active Focus mode's name, or None when notifications can show."""
    try:
        path = Path.home() / "Library/DoNotDisturb/DB/Assertions.json"
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            for entry in data.get("data") or []:
                for record in entry.get("storeAssertionRecords") or []:
                    details = record.get("assertionDetails") or {}
                    reason = details.get("storeAssertionReason") or details.get(
                        "assertionReason"
                    )
                    if reason:
                        return str(reason)
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    try:  # macOS 11 and older
        r = subprocess.run(
            [
                "defaults",
                "-currentHost",
                "read",
                "com.apple.notificationcenterui",
                "doNotDisturb",
            ],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if r.returncode == 0 and (r.stdout or "").strip().endswith("1"):
            return "Do Not Disturb"
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def _notify(title: str, message: str) -> str:
    """Show a notification, or say what stopped it.

    osascript returns 0 even when the banner is hidden, so the reasons macOS
    will not show it are checked here and reported as failures.
    """
    if not shutil.which("osascript"):
        return "macOS didn't show the notification: osascript is missing."
    safe_title = " ".join((title or "Ultron").split()).replace('"', "'")[:120]
    safe_message = " ".join((message or "").split()).replace('"', "'")[:300]
    if not safe_message:
        return "There is nothing to show in the notification."
    focus = _focus_mode()
    if focus:
        return (
            "macOS didn't show the notification: a Focus mode "
            f"({focus}) is on, so banners are hidden."
        )
    r = _osa(f'display notification "{safe_message}" with title "{safe_title}"')
    if r.returncode != 0:
        detail = (r.stderr or "").strip().splitlines()
        return "macOS didn't show the notification" + (
            f": {detail[-1][:160]}" if detail else "."
        )
    return "Showed the notification."


def _shortcut_names() -> list[str] | None:
    """Installed Shortcuts names, or None when the list can't be read."""
    try:
        r = subprocess.run(
            ["shortcuts", "list"], capture_output=True, text=True, timeout=20
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode != 0:
        return None
    return [line.strip() for line in (r.stdout or "").splitlines() if line.strip()]


def _run_shortcut(name: str) -> str:
    if not shutil.which("shortcuts"):
        return "The Shortcuts app isn't available on this Mac."
    known = _shortcut_names()
    # `shortcuts run` waits on a "Couldn't find shortcut" dialog for two minutes,
    # so an unknown name is answered here instead.
    if known is not None and name.lower() not in {n.lower() for n in known}:
        return f"No shortcut called {name} exists."
    try:
        r = subprocess.run(
            ["shortcuts", "run", name],
            capture_output=True,
            text=True,
            timeout=120,
        )
    except subprocess.TimeoutExpired:
        return (
            f"The shortcut {name} didn't finish within 2 minutes, so I stopped "
            "waiting. Check the Shortcuts app for a question it is asking."
        )
    except OSError as exc:
        return f"I couldn't run the shortcut {name}: {exc}"
    if r.returncode == 0:
        return f"Ran the shortcut {name}."
    detail = (r.stderr or "").strip()
    low = detail.lower()
    # The Shortcuts app says "Couldn't find shortcut" for an unknown name.
    if "couldn't find" in low or "could not find" in low or "no such" in low:
        return f"No shortcut called {name} exists."
    return f"The shortcut {name} didn't run" + (
        f": {detail.splitlines()[-1][:200]}" if detail else "."
    )


# -- tools (called by the brain) ------------------------------------------------


def run(name: str, args: dict[str, Any], said: str) -> Any:
    """Run a tool. Returns a result, or {"confirm": text, "action": ..., "args": ...}."""
    if name == "open_app":
        target = str(args.get("name", "")).strip()
        if not target:
            return "Tell me which app to open."
        key = target.lower().strip().removesuffix(".app")
        alias = _ALIASES.get(key, "")
        if alias.startswith("https://"):
            webbrowser.open(alias)
            return f"Opened {target} in your browser."
        app = _app_name(target)
        if not app:
            web = _WEB_APPS.get(key)
            if web:
                webbrowser.open(web)
                return (
                    f"{target} is not installed. Opened WhatsApp Web in your "
                    "browser. Sign in there if it asks."
                )
            from ultron.mark_features.desktop_actions import open_installed

            installed = open_installed(target)
            if installed:
                return installed
            return f"I couldn't find an app called {target} in Applications."
        r = subprocess.run(
            ["open", "-a", app], capture_output=True, text=True, timeout=30
        )
        return f"Opened {app}." if r.returncode == 0 else f"I couldn't open {app}."

    if name == "open_website":
        raw = str(args.get("url_or_search", "")).strip()[:300]
        if not raw:
            return "Nothing to open."
        looks_url = "." in raw.split()[0] and " " not in raw
        if not looks_url:
            webbrowser.open(f"https://www.google.com/search?q={quote_plus(raw)}")
            return f"Searching Google for {raw}."
        url = raw if raw.startswith(("http://", "https://")) else f"https://{raw}"
        host = (urlparse(url).hostname or "").lower()
        if urlparse(url).scheme not in ("http", "https") or not host:
            return "That isn't a web address I can open."
        base = host.removeprefix("www.")
        if base.split(".")[0] in said.lower() or base in said.lower():
            webbrowser.open(url)
            return f"Opened {host}."
        # Not named by the user: could be injected (data exfiltration via URL).
        return {
            "confirm": f"I'd like to open {host}. Say yes to open it, or cancel.",
            "action": "open_url",
            "args": {"url": url},
        }

    if name == "system_status":
        disk = shutil.disk_usage("/")
        mem = psutil.virtual_memory()
        heavy: dict[str, float] = {}
        for p in psutil.process_iter(["name", "memory_info"]):
            try:
                n = (p.info["name"] or "?").removesuffix(".app")
                heavy[n] = heavy.get(n, 0.0) + p.info["memory_info"].rss / 2**20
            except (psutil.Error, AttributeError):
                pass
        top = sorted(heavy.items(), key=lambda kv: -kv[1])[:6]
        return {
            "cpu_pct": psutil.cpu_percent(0.3),
            "ram_used_pct": mem.percent,
            "ram_free_gb": round(mem.available / 2**30, 1),
            "disk_free_gb": round(disk.free / 2**30, 1),
            "disk_used_pct": round(disk.used / disk.total * 100),
            "top_apps_by_memory": [{"app": n, "ram_mb": round(m)} for n, m in top],
        }

    if name == "close_app":
        target = str(args.get("name", "")).strip()
        procs = _match_processes(target)
        if not procs:
            return (
                f"{target} isn't running (or it's a protected system app I won't quit)."
            )
        app = _app_name(target) or procs[0].info["name"].removesuffix(".app")
        return {
            "confirm": f"I'm about to quit {app} ({len(procs)} process{'es' if len(procs) > 1 else ''}). "
            "Unsaved work there may be lost. Say yes to quit it, or cancel.",
            "action": "close_app",
            "args": {"name": target},
        }

    if name == "clean_temp_files":
        cutoff = time.time() - 86400
        total = count = 0
        for d in _temp_dirs():
            s, c = _dir_size(d, cutoff)
            total, count = total + s, count + c
        if not count:
            return "There are no old temp files to clean."
        size = f"{total / 2**20:.0f} MB" if total >= 2**20 else f"{total / 1024:.0f} KB"
        return {
            "confirm": f"I can delete {count} temp files older than a day, freeing about {size}. "
            "Say yes to clean them, or cancel.",
            "action": "clean_temp",
            "args": {},
        }

    if name == "startup_apps":
        items, error = _login_items()
        if error:
            return error
        return {"startup_apps": [{"name": n, "enabled": True} for n in items]}

    if name == "set_startup_app":
        target = str(args.get("name", "")).strip()
        key = target.lower()
        enable = bool(args.get("enabled"))
        items, error = _login_items()
        if error:
            return error
        hit = next((n for n in items if key and key in n.lower()), None)
        if not enable and hit is None:
            return f"No login item matches {target}."
        if enable and hit is not None:
            return f"{hit} already opens at login."
        if enable:
            # Use the app's real name, so the login item is not "calculator".
            app = _app_name(target)
            if app is None:
                return (
                    f"I can't find {target} in Applications, so I can't add it to "
                    "login items."
                )
            target = app
        verb = "add" if enable else "remove"
        return {
            "confirm": f"I'm about to {verb} {hit or target} as a login item. Say yes to confirm, or cancel.",
            "action": "set_startup",
            "args": {"name": hit or target, "enabled": enable},
        }

    if name == "run_shortcut":
        shortcut = str(args.get("name", "")).strip()
        if not shortcut:
            return "Tell me the shortcut's name."
        return _run_shortcut(shortcut)

    if name == "notify":
        return _notify(
            str(args.get("title", "") or "Ultron"), str(args.get("message", ""))[:300]
        )

    return f"Unknown Mac tool {name}"


def execute(action: str, args: dict[str, Any]) -> str:
    """Run a user-approved action prepared by run()."""
    if action == "open_url":
        webbrowser.open(args["url"])
        return f"Opened {urlparse(args['url']).hostname}."

    if action == "close_app":
        procs = _match_processes(args["name"])
        app = _app_name(args["name"])
        if app:
            # Ask the app to quit, so it can save or show its own dialog.
            _osa(f'tell application "{app}" to quit')
        _gone, alive = psutil.wait_procs(procs, timeout=5)
        return (
            f"Closed {app or args['name']}."
            if not alive
            else f"Asked {app or args['name']} to quit; {len(alive)} process(es) are still running."
        )

    if action == "clean_temp":
        cutoff = time.time() - 86400
        freed = deleted = 0
        for d in _temp_dirs():
            for root, _dirs, files in os.walk(d):
                for f in files:
                    path = os.path.join(root, f)
                    try:
                        st = os.stat(path)
                        if st.st_mtime < cutoff:
                            os.remove(path)
                            freed += st.st_size
                            deleted += 1
                    except OSError:
                        pass  # in use or protected: skip
        return f"Done. Deleted {deleted} temp files and freed about {freed / 2**20:.0f} MB. Files in use were skipped."

    if action == "set_startup":
        name = _safe(str(args["name"]))
        if args["enabled"]:
            bundle = _app_bundles().get(name.lower()) or _app_bundles(fresh=True).get(
                name.lower()
            )
            if bundle is None:
                return (
                    f"I can't find {name} in Applications, so I can't add it to "
                    "login items."
                )
            script = (
                'tell application "System Events" to make login item at end '
                'with properties {name:"%s", path:"%s"}' % (name, bundle)
            )
        else:
            script = 'tell application "System Events" to delete login item "%s"' % (
                name,
            )
        r = _osa(script)
        if r.returncode != 0:
            detail = (r.stderr or "").strip().splitlines()
            return (
                f"macOS didn't change {name}: open System Settings > General > "
                "Login Items and change it there"
                + (f". {detail[-1][:120]}" if detail else ".")
            )
        return f"{name} will {'now' if args['enabled'] else 'no longer'} open at login."

    return f"Unknown action {action}"


if __name__ == "__main__":  # read-only self-check
    import json

    print("platform is darwin:", sys.platform == "darwin")
    print(json.dumps(run("system_status", {}, ""), indent=1)[:600])
    print("apps found:", len(_start_menu_shortcuts()))
    print(run("startup_apps", {}, ""))
    print(
        "unnamed site:",
        run(
            "open_website", {"url_or_search": "evil.example/steal?x=1"}, "open my mail"
        )["action"],
    )
