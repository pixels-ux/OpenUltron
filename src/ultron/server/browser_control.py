"""Ultron browser control: a visible, separate "Ultron browser" (own profile).

The user can sign in to sites by hand in this window, or let Ultron log in
when Full access mode is on: browser_type_password fills a saved vault
password into the page without showing the password to the model. Without
Full access mode, password fields are refused in code. Ultron never touches
the user's everyday browser profile.

Safety (OWASP LLM01/LLM06): page text is untrusted. Opening a site the user
didn't name, and clicking anything that looks like buy/pay/send/delete/submit,
is only *prepared* ({"confirm": ...}) and runs after the user's "yes".

Playwright's sync API is bound to one thread, so a single worker thread owns
the browser and other threads hand it jobs through a queue.
"""

from __future__ import annotations

import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

from ultron.core.paths import get_config_dir

PROFILE_DIR = get_config_dir() / "ultron-edge-profile"

# Edge ships with Windows, so Ultron drives it there. macOS has no Edge unless
# the user installed it, so use the first Chromium build that is installed.
_MAC_CHANNELS = (
    ("/Applications/Google Chrome.app", "chrome"),
    ("/Applications/Microsoft Edge.app", "msedge"),
    ("/Applications/Brave Browser.app", "brave"),
    ("/Applications/Chromium.app", "chromium"),
)


def _browser_channel() -> str | None:
    """Which Chromium build to drive; None = Playwright's own Chromium."""
    if sys.platform == "win32":
        return "msedge"
    for path, channel in _MAC_CHANNELS:
        if Path(path).exists():
            return channel
    return None


TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "browser_open",
            "description": (
                "Open a URL in Ultron's own visible browser window. Use this whenever the user says 'your browser' or "
                "'Ultron browser' (or 'Ultron browser'), or when you'll read, click, type or press keys (F12) on the site afterwards. "
                "The user signs in to sites there once, by hand."
            ),
            "parameters": {
                "type": "object",
                "properties": {"url": {"type": "string"}},
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "browser_read",
            "description": "Read the current page in Ultron's browser: title, URL, visible text and the clickable buttons/links.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "browser_click",
            "description": "Click a button or link on the current page by its visible text.",
            "parameters": {
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "browser_type",
            "description": "Type text into a field on the current page, found by its label or placeholder; optionally press Enter after. For a saved password, use browser_type_password instead so the password stays hidden.",
            "parameters": {
                "type": "object",
                "properties": {
                    "field": {"type": "string"},
                    "text": {"type": "string"},
                    "press_enter": {"type": "boolean"},
                },
                "required": ["field", "text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "browser_type_password",
            "description": (
                "Type a saved password from Ultron's vault into the password field of the current page. "
                "Works when Full access mode or the saved-logins permission is on. The password is never shown to you or written to logs. "
                "Use list_passwords to see saved names. Pass field to pick a field by its label, or leave it out to use the password box."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "field": {"type": "string"},
                    "press_enter": {"type": "boolean"},
                },
                "required": ["name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "browser_login",
            "description": (
                "Fill a saved login on the current sign-in page: type the saved email or username and the saved password. "
                "If the page asks for the email first, it fills the email, clicks Next or Continue, then fills the password on the next page. "
                "Works when Full access mode or the saved-logins permission is on. The password is never shown to you or written to logs. "
                "Use list_passwords to see saved names. Pass username_field and password_field if their labels are unusual."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "username_field": {"type": "string"},
                    "password_field": {"type": "string"},
                    "press_enter": {"type": "boolean"},
                },
                "required": ["name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "browser_sign_in",
            "description": (
                "Open a normal Chrome window with Ultron's browser profile for a sign-in by hand. "
                "Use this when Google says 'This browser or app may not be secure', or when a site refuses "
                "an automated sign-in. Google blocks passwords typed by an automated browser, so the user "
                "must finish the sign-in in this normal window. After the user closes it, call "
                "browser_check_login to confirm the login, then continue with browser_open; the login "
                "stays in the profile."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string"},
                    "name": {"type": "string"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "browser_check_login",
            "description": (
                "Open a site in the Ultron browser and check if the user is signed in. Use this after the "
                "user closes the browser_sign_in window, or to test a saved login. It never types a password. "
                "Pass url (and name from list_passwords so the login history records it)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string"},
                    "name": {"type": "string"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "browser_key",
            "description": "Press a key in the page, e.g. Enter, Tab, Escape, PageDown, PageUp, ArrowDown.",
            "parameters": {
                "type": "object",
                "properties": {"key": {"type": "string"}},
                "required": ["key"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "browser_devtools",
            "description": "Open the browser developer tools (F12) for the current page.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
]
NAMES = {t["function"]["name"] for t in TOOLS}

_RISKY_CLICK = re.compile(
    r"\b(buy|pay|purchase|order|checkout|place order|book|donate|subscribe|send|post|publish|submit|"
    r"delete|remove|transfer|confirm|accept|agree|sign out|log ?out|unsubscribe|withdraw|deposit)\b",
    re.I,
)
_KEYS = {
    "enter",
    "tab",
    "escape",
    "pagedown",
    "pageup",
    "arrowdown",
    "arrowup",
    "arrowleft",
    "arrowright",
    "home",
    "end",
    "backspace",
    "space",
    "f5",
}


class _Worker:
    """Owns Playwright + the persistent browser context on one thread."""

    def __init__(self) -> None:
        self._jobs: queue.Queue = queue.Queue()
        self._ctx: Any = None
        self._devtools = False
        threading.Thread(target=self._loop, name="ultron-browser", daemon=True).start()

    def call(self, fn: Callable[[Any], Any], timeout: float = 60) -> Any:
        done: queue.Queue = queue.Queue(maxsize=1)
        self._jobs.put((fn, done))
        ok, value = done.get(timeout=timeout)
        if not ok:
            raise value
        return value

    def _launch(self, channel: str | None, devtools: bool) -> Any:
        kwargs: dict[str, Any] = {
            "headless": False,
            "no_viewport": True,
            # Keep the Chromium sandbox ON (Playwright disables it by default):
            # this browser visits untrusted pages.
            "chromium_sandbox": True,
            # Google and other sites refuse sign-in when the browser says it is
            # automated. Hide that flag so the user can log in here. Keep the OS
            # keychain and password store: browser_sign_in uses normal Chrome,
            # so both windows must read the same saved cookies.
            "ignore_default_args": [
                "--enable-automation",
                "--password-store=basic",
                "--use-mock-keychain",
            ],
            # No "Restore pages" bubble after an unclean exit: it's a separate
            # window that can steal keys meant for the page.
            "args": [
                "--start-maximized",
                "--hide-crash-restore-bubble",
                "--disable-blink-features=AutomationControlled",
            ]
            + (["--auto-open-devtools-for-tabs"] if devtools else []),
        }
        if channel:
            kwargs["channel"] = channel
        return self._pw.chromium.launch_persistent_context(str(PROFILE_DIR), **kwargs)

    def _page(self, devtools: bool = False) -> Any:
        from playwright.sync_api import sync_playwright

        alive = False
        if self._ctx is not None:
            try:
                alive = bool(self._ctx.pages) or self._ctx.new_page() is not None
            except Exception:
                alive = False
        if not alive or (devtools and not self._devtools):
            if self._ctx is not None:
                try:
                    self._ctx.close()
                except Exception:
                    pass
            if not hasattr(self, "_pw"):
                self._pw = sync_playwright().start()
            PROFILE_DIR.mkdir(parents=True, exist_ok=True)
            channel = _browser_channel()
            try:
                self._ctx = self._launch(channel, devtools)
            except Exception:
                if channel is None:
                    raise
                # The chosen browser is gone; try Playwright's own Chromium.
                self._ctx = self._launch(None, devtools)
            self._devtools = devtools
            # One clean tab: drop tabs restored from the last session so Ultron
            # never acts on a tab the user can't see.
            for extra in self._ctx.pages[1:]:
                extra.close()
            self._active = (
                self._ctx.pages[0] if self._ctx.pages else self._ctx.new_page()
            )
            # Links that open a new tab become the tab Ultron works on.
            self._ctx.on("page", lambda p: setattr(self, "_active", p))
        active = getattr(self, "_active", None)
        if active is None or active.is_closed():
            pages = self._ctx.pages
            active = self._active = pages[-1] if pages else self._ctx.new_page()
        return active

    def _loop(self) -> None:
        while True:
            fn, done = self._jobs.get()
            try:
                done.put((True, fn(self)))
            except Exception as exc:  # report back, keep the worker alive
                done.put((False, exc))


_worker: _Worker | None = None
_wlock = threading.Lock()
_last_f12 = 0.0
_manual: subprocess.Popen[Any] | None = None


def _w() -> _Worker:
    global _worker
    with _wlock:
        if _worker is None:
            _worker = _Worker()
        return _worker


def _ultron_edge_hwnd() -> int | None:
    """Top-level window of the Ultron Edge (the msedge process using PROFILE_DIR)."""
    import ctypes
    import ctypes.wintypes as w

    import psutil

    user32 = ctypes.windll.user32
    profile = str(PROFILE_DIR).lower()
    pids = set()
    for p in psutil.process_iter(["name", "cmdline"]):
        try:
            if (p.info["name"] or "").lower() == "msedge.exe" and profile in " ".join(
                p.info["cmdline"] or []
            ).lower():
                pids.add(p.pid)
        except psutil.Error:
            pass
    found: list[int] = []

    @ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    def each(hwnd: int, _lp: int) -> bool:
        pid = w.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if (
            pid.value in pids
            and user32.IsWindowVisible(hwnd)
            and user32.GetWindowTextLengthW(hwnd)
        ):
            n = user32.GetWindowTextLengthW(hwnd)
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            # The main browser window's title ends in "Microsoft Edge"; pop-ups
            # (restore bubble, prompts) don't. Prefer the main window.
            (
                found.insert(0, hwnd)
                if "edge" in buf.value.lower()
                else found.append(hwnd)
            )
        return True

    user32.EnumWindows(each, 0)
    return found[0] if found else None


def _confirm_f12_prompt() -> None:
    """Edge asks "Open DevTools?" the first time F12 is pressed in a profile.

    The user asked Ultron to press F12, so answer Edge's own prompt for them
    with real clicks: tick "Remember my decision" (so it never asks again in
    the Ultron profile) and click "Open DevTools". Only this exact prompt.
    """
    import time

    import uiautomation as auto

    from ultron.server import desktop_control as d

    with auto.UIAutomationInitializerInThread():
        for _ in range(10):  # the prompt takes a moment to appear
            time.sleep(0.2)
            win = auto.ControlFromHandle(d._user32.GetForegroundWindow())
            els = (
                {e.name.lower(): e for e in d._snapshot(win, fresh=True)} if win else {}
            )
            if "open devtools" in els:
                if "remember my decision" in els:
                    d.click_at(
                        els["remember my decision"].x, els["remember my decision"].y
                    )
                    time.sleep(0.15)
                d.click_at(els["open devtools"].x, els["open devtools"].y)
                return


_CARD_FIELD = re.compile(r"\bcvv\b|\bcvc\b|card ?number|\bcard no\b", re.I)
_SECRET_FIELD = re.compile(r"pass(word|code)?|\bpin\b|\botp\b|one[- ]time", re.I)


def _full_access_on() -> bool:
    from ultron.server import full_access

    return full_access.is_enabled()


def _saved_login_allowed() -> bool:
    """Full access mode, or the user's saved-logins tool permission."""
    from ultron.server import full_access, tool_permissions

    return full_access.is_enabled() or tool_permissions.enabled("passwords")


def _signin_browser() -> str | None:
    """A normal Chrome, Edge or Chromium to open by hand for a sign-in."""
    override = os.environ.get("ULTRON_SIGNIN_BROWSER", "").strip()
    if override and Path(override).exists():
        return override
    if sys.platform == "win32":
        paths = (
            Path(os.environ.get("ProgramFiles", ""))
            / "Google/Chrome/Application/chrome.exe",
            Path(os.environ.get("ProgramFiles(x86)", ""))
            / "Google/Chrome/Application/chrome.exe",
            Path(os.environ.get("ProgramFiles", ""))
            / "Microsoft/Edge/Application/msedge.exe",
            Path(os.environ.get("ProgramFiles(x86)", ""))
            / "Microsoft/Edge/Application/msedge.exe",
        )
    elif sys.platform == "darwin":
        paths = (
            Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
            Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
            Path("/Applications/Brave Browser.app/Contents/MacOS/Brave Browser"),
            Path("/Applications/Chromium.app/Contents/MacOS/Chromium"),
        )
    else:
        paths = (
            Path("/usr/bin/google-chrome"),
            Path("/usr/bin/chromium"),
            Path("/usr/bin/chromium-browser"),
        )
    for path in paths:
        if path.is_file():
            return str(path)
    for name in ("google-chrome", "chrome", "msedge", "chromium"):
        found = shutil.which(name)
        if found:
            return found
    return None


def _manual_open() -> bool:
    """True while the user's sign-in window is still open."""
    global _manual
    if _manual is not None and _manual.poll() is None:
        return True
    _manual = None
    return False


def _close_playwright() -> None:
    """Let the normal sign-in window use the profile alone."""
    worker = _worker
    if worker is None:
        return
    try:
        worker.call(
            lambda w: w._ctx.close() if w._ctx is not None else None, timeout=15
        )
    except Exception:  # closing is best effort; the next call relaunches
        pass


def _named_by_user(host: str, said: str) -> bool:
    base = host.lower().removeprefix("www.")
    return bool(base) and (base in said.lower() or base.split(".")[0] in said.lower())


def _locate(page: Any, text: str) -> Any:
    pat = re.compile(re.escape(text), re.I)
    for loc in (
        page.get_by_role("button", name=pat),
        page.get_by_role("link", name=pat),
        page.get_by_role("menuitem", name=pat),
        page.get_by_role("tab", name=pat),
        page.get_by_text(pat),
    ):
        if loc.count():
            return loc.first
    return None


# -- tools ------------------------------------------------------------------------


_NEXT_BUTTON = re.compile(
    r"^\s*(next|continue|go on|proceed)(\s*[→>›»])?\s*$", re.I
)


def _find_username_field(page: Any, username_field: str, recipe: Any) -> Any:
    """Find the email or username box; accept explicit labels and recipes."""
    patterns: list[re.Pattern[str]] = []
    if username_field:
        patterns.append(re.compile(re.escape(username_field), re.I))
    else:
        patterns.append(
            re.compile(r"e[- ]?mail|username|user id|phone|login", re.I)
        )
        if recipe:
            patterns += [
                re.compile(re.escape(label), re.I)
                for label in recipe.get("username_labels", [])
            ]
    for pat in patterns:
        for cand in (
            page.get_by_label(pat),
            page.get_by_placeholder(pat),
            page.get_by_role("textbox", name=pat),
            page.get_by_role("combobox", name=pat),
        ):
            if cand.count():
                return cand.first
    if not username_field:
        for cand in (
            page.locator('input[type="email"]'),
            page.locator('input[autocomplete="username"]'),
        ):
            if cand.count():
                return cand.first
    return None


def _find_password_field(page: Any, password_field: str, recipe: Any) -> Any:
    """Find the visible password box on the current page."""
    if password_field:
        pat = re.compile(re.escape(password_field), re.I)
        for cand in (
            page.get_by_label(pat),
            page.get_by_placeholder(pat),
            page.get_by_role("textbox", name=pat),
        ):
            if cand.count():
                return cand.first
    elif recipe:
        for label in recipe.get("password_labels", []):
            pat = re.compile(re.escape(label), re.I)
            for cand in (
                page.get_by_label(pat),
                page.get_by_placeholder(pat),
            ):
                if cand.count():
                    return cand.first
    box = page.locator('input[type="password"]:visible')
    if box.count():
        return box.first
    return None


def _find_next_button(page: Any) -> Any:
    """Find an exact Next/Continue button, never a social sign-in button."""
    for role in ("button", "link"):
        try:
            loc = page.get_by_role(role, name=_NEXT_BUTTON)
            if loc.count():
                return loc.first
        except Exception:
            continue
    return None


def _wait_after_next(page: Any) -> None:
    try:
        page.wait_for_load_state("domcontentloaded", timeout=15000)
    except Exception:
        pass


def _wait_for_login_field(
    page: Any, finder: Callable[[], Any], timeout: float = 10.0
) -> Any:
    """Wait for the next step to show its field (navigation or in-page swap)."""
    end = time.monotonic() + timeout
    while True:
        try:
            found = finder()
        except Exception:
            found = None
        if found is not None:
            return found
        if time.monotonic() >= end:
            return None
        try:
            page.wait_for_timeout(200)
        except Exception:
            time.sleep(0.2)


def _error(exc: Exception) -> str:
    """A clear reply for a browser failure instead of a crash."""
    lines = str(exc).strip().splitlines()
    first = lines[0][:200] if lines else exc.__class__.__name__
    return f"The Ultron browser couldn't do that: {first}"


def run(name: str, args: dict[str, Any], said: str) -> Any:
    try:
        return _run(name, args, said)
    except Exception as exc:  # noqa: BLE001 - report it, never crash the server
        return _error(exc)


def _run(name: str, args: dict[str, Any], said: str) -> Any:
    if name == "browser_sign_in":
        global _manual
        if _manual_open():
            return (
                "The sign-in window is still open. Finish signing in there and "
                "close it, then ask me to continue."
            )
        exe = _signin_browser()
        if not exe:
            return (
                "I couldn't find Chrome, Edge or Chromium to open a normal "
                "sign-in window."
            )
        raw = str(args.get("url") or "").strip()[:500]
        url = (
            raw
            if raw.startswith(("http://", "https://"))
            else (f"https://{raw}" if raw else "https://accounts.google.com/")
        )
        _close_playwright()
        PROFILE_DIR.mkdir(parents=True, exist_ok=True)
        try:
            _manual = subprocess.Popen(
                [
                    exe,
                    f"--user-data-dir={PROFILE_DIR}",
                    "--no-first-run",
                    "--no-default-browser-check",
                    url,
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError as exc:
            return f"I couldn't open the sign-in window: {exc}"
        from ultron.core import login_history

        name = str(args.get("name") or urlparse(url).hostname or "sign-in")
        login_history.record(name, url, "window opened", "normal Chrome window")
        return (
            "Opened a normal Chrome window for sign-in. Google allows sign-in "
            "there because the window is not controlled by software. Sign in by "
            "hand, close the window, then ask me to continue. The login stays in "
            "the Ultron browser profile."
        )

    if _manual_open():
        return (
            "The sign-in window is still open. Finish signing in there and close "
            "it, then ask me to continue."
        )

    if name == "browser_check_login":
        raw = str(args.get("url") or "").strip()[:500]
        cleaned = {**args}
        if raw:
            url = raw if raw.startswith(("http://", "https://")) else f"https://{raw}"
            host = urlparse(url).hostname or ""
            if (
                urlparse(url).scheme not in ("http", "https")
                or not host
                or not re.fullmatch(r"[A-Za-z0-9.\-]+", host)
            ):
                return "That isn't a web address I can check."
            cleaned["url"] = url
            if not _named_by_user(host, said):
                return {
                    "confirm": f"I'd like to open {host} and check if you are signed in. Say yes to check it, or cancel.",
                    "action": "browser_check_login",
                    "args": cleaned,
                }
        return execute("browser_check_login", cleaned)

    if name == "browser_open":
        raw = str(args.get("url", "")).strip()[:500]
        url = raw if raw.startswith(("http://", "https://")) else f"https://{raw}"
        host = urlparse(url).hostname or ""
        if (
            urlparse(url).scheme not in ("http", "https")
            or not host
            or not re.fullmatch(r"[A-Za-z0-9.\-]+", host)
        ):
            return "That isn't a web address I can open."
        if not _named_by_user(host, said):
            return {
                "confirm": f"I'd like to open {host} in the Ultron browser. Say yes to open it, or cancel.",
                "action": "browser_goto",
                "args": {"url": url},
            }
        return execute("browser_goto", {"url": url})

    if name == "browser_read":

        def read(w: _Worker) -> dict[str, Any]:
            page = w._page()
            text = (
                page.inner_text("body", timeout=10000)
                if page.url != "about:blank"
                else ""
            )
            clickable = page.eval_on_selector_all(
                "a, button, [role=button], input[type=submit]",
                "els => els.filter(e => e.offsetParent !== null)"
                ".map(e => (e.innerText || e.value || e.getAttribute('aria-label') || '').trim())"
                ".filter(t => t && t.length < 60).slice(0, 40)",
            )
            return {
                "title": page.title(),
                "url": page.url,
                "text": re.sub(r"\s+", " ", text)[:3000],
                "clickable": list(dict.fromkeys(clickable)),
            }

        return {"page": _w().call(read)}

    if name == "browser_click":
        target = str(args.get("text", "")).strip()[:100]
        if not target:
            return "What should I click?"
        if _RISKY_CLICK.search(target):
            return {
                "confirm": f"I'm about to click “{target}” in the Ultron browser. That may buy, send, submit or "
                "change something. Say yes to click it, or cancel.",
                "action": "browser_click",
                "args": {"text": target},
            }
        return execute("browser_click", {"text": target})

    if name == "browser_type":
        field, text = (
            str(args.get("field", "")).strip()[:100],
            str(args.get("text", ""))[:2000],
        )
        # Saved passwords use browser_login / browser_type_password. Raw
        # secret text typed into a password field still needs Full access mode.
        allow_secret = _full_access_on()
        if _CARD_FIELD.search(field) or (
            not allow_secret and _SECRET_FIELD.search(field)
        ):
            return (
                "I don't type card numbers, CVV codes, passwords, PINs or codes "
                "unless Full access mode is on. Turn it on in Settings, or type "
                "that yourself."
            )

        def type_(w: _Worker) -> str:
            page = w._page()
            pat = re.compile(re.escape(field), re.I)
            loc = None
            for cand in (
                page.get_by_label(pat),
                page.get_by_placeholder(pat),
                page.get_by_role("textbox", name=pat),
                page.get_by_role("searchbox", name=pat),
                page.get_by_role("combobox", name=pat),
            ):
                if cand.count():
                    loc = cand.first
                    break
            if loc is None:
                return f"I couldn't find a field called {field} on this page."
            if (
                (loc.get_attribute("type") or "").lower() == "password"
                or _SECRET_FIELD.search(field)
            ) and not allow_secret:
                return (
                    "I don't type passwords, PINs or codes unless Full access "
                    "mode is on. Please type that one yourself in the Ultron "
                    "browser."
                )
            loc.fill(text)
            if args.get("press_enter"):
                loc.press("Enter")
            return f"Typed into {field}."

        return _w().call(type_)

    if name == "browser_type_password":
        if not _saved_login_allowed():
            return (
                "Full access mode is off and the saved-logins permission is off. "
                "Turn one on in Settings to let me type saved passwords."
            )
        from ultron.core import login_history, vault

        key = " ".join(str(args.get("name", "")).split())[:80]
        if not key:
            return "Which saved password? Give its name, like 'gmail'."
        try:
            secret = vault.vault_get(key)
        except Exception as exc:
            return f"Could not read the vault: {exc}"
        if not secret:
            names = ", ".join(vault.vault_names()) or "none"
            return f"No saved password called {key}. Saved names: {names}."
        field = str(args.get("field", "") or "").strip()[:100]
        press_enter = bool(args.get("press_enter"))

        def fill(w: _Worker) -> str:
            page = w._page()
            loc = None
            if field:
                pat = re.compile(re.escape(field), re.I)
                for cand in (
                    page.get_by_label(pat),
                    page.get_by_placeholder(pat),
                    page.get_by_role("textbox", name=pat),
                ):
                    if cand.count():
                        loc = cand.first
                        break
            if loc is None:
                pw = page.locator('input[type="password"]')
                if pw.count():
                    loc = pw.first
            if loc is None:
                return (
                    "I couldn't find the password field on this page. Open the "
                    "sign-in page first, or click the password field, then try "
                    "again."
                )
            loc.fill(secret)
            if press_enter:
                loc.press("Enter")
            login_history.record(
                key, getattr(page, "url", "") or "", "filled", "password typed"
            )
            return f"Typed the saved password for {key} into the password field."

        return _w().call(fill)

    if name == "browser_login":
        if not _saved_login_allowed():
            return (
                "Full access mode is off and the saved-logins permission is off. "
                "Turn one on in Settings to let me fill saved logins."
            )
        from ultron.core import login_history, vault

        key = " ".join(str(args.get("name", "")).split())[:80]
        if not key:
            return "Which saved login? Give its name, like 'gmail'."
        try:
            entry = vault.vault_entry(key)
        except Exception as exc:
            return f"Could not read the vault: {exc}"
        if entry is None:
            names = ", ".join(vault.vault_names()) or "none"
            return f"No saved login called {key}. Saved names: {names}."
        secret = entry["password"]
        username = entry["username"]
        username_field = str(args.get("username_field", "") or "").strip()[:100]
        password_field = str(args.get("password_field", "") or "").strip()[:100]
        press_enter = bool(args.get("press_enter"))
        site = entry.get("site", "")

        def login(w: _Worker) -> str:
            page = w._page()
            page_url = getattr(page, "url", "") or site
            from ultron.server import login_recipes

            recipe = login_recipes.for_site(page_url, key, site)
            if (
                recipe
                and recipe.get("manual_only")
                and re.search(
                    r"accounts\.google\.com|/signin|ServiceLogin", page_url, re.I
                )
            ):
                login_history.record(
                    key,
                    page_url,
                    "blocked",
                    "site blocks automated sign-in; use browser_sign_in",
                )
                return (
                    "Google blocks automated password fill on this page. Use "
                    "browser_sign_in to open a normal Chrome window, then call "
                    "browser_check_login after the user closes it."
                )
            pw = _find_password_field(page, password_field, recipe)
            email = (
                _find_username_field(page, username_field, recipe)
                if username
                else None
            )
            if pw is not None:
                if email is not None:
                    email.fill(username)
                pw.fill(secret)
                if press_enter:
                    pw.press("Enter")
                if username and email is None:
                    login_history.record(
                        key, page_url, "partial", "email box not found"
                    )
                    return (
                        f"Typed the saved password for {key}. I couldn't find the "
                        "email box, so fill your email yourself."
                    )
                if username:
                    login_history.record(
                        key, page_url, "filled", "email and password"
                    )
                    return f"Filled the saved email and password for {key}."
                login_history.record(key, page_url, "filled", "password")
                return f"Typed the saved password for {key}."

            # Two-step sign-in: fill the email, click Next, then find the
            # password box on the next page.
            if not username or email is None:
                return (
                    "I couldn't find the password field on this page. Open the "
                    "sign-in page first, then try again."
                )
            email.fill(username)
            next_button = _find_next_button(page)
            if next_button is None:
                login_history.record(
                    key, page_url, "partial", "email filled; Next button not found"
                )
                return (
                    f"Filled the saved email for {key}, but I couldn't find a "
                    "Next button on this page. Click Next yourself, then ask me "
                    "to fill the password."
                )
            next_button.click(timeout=10000)
            _wait_after_next(page)
            pw = _wait_for_login_field(
                page, lambda: _find_password_field(page, password_field, recipe)
            )
            final_url = getattr(page, "url", "") or page_url
            if pw is None:
                login_history.record(
                    key,
                    final_url,
                    "partial",
                    "email filled; password box not found after Next",
                )
                return (
                    f"Filled the saved email for {key} and clicked Next, but I "
                    "couldn't find the password box on the next page. Finish "
                    "that step yourself, or pass password_field."
                )
            pw.fill(secret)
            if press_enter:
                pw.press("Enter")
            login_history.record(
                key, final_url, "filled", "email, Next and password"
            )
            return (
                f"Filled the saved email for {key}, clicked Next, and filled "
                "the saved password on the next page."
            )

        return _w().call(login)

    if name == "browser_key":
        key = str(args.get("key", "")).strip().lower().replace(" ", "")
        key = {"esc": "escape"}.get(key, key)
        if key == "f12":
            return execute("browser_devtools", {})
        if key not in _KEYS:
            return f"I can press {', '.join(sorted(_KEYS))}."
        canon = {
            "pagedown": "PageDown",
            "pageup": "PageUp",
            "arrowdown": "ArrowDown",
            "arrowup": "ArrowUp",
            "arrowleft": "ArrowLeft",
            "arrowright": "ArrowRight",
        }.get(key, key.capitalize())
        return _w().call(
            lambda w: (w._page().keyboard.press(canon), f"Pressed {canon}.")[1]
        )

    if name == "browser_devtools":
        return execute("browser_devtools", {})

    return f"Unknown browser tool {name}"


def execute(action: str, args: dict[str, Any]) -> str:
    try:
        return _execute(action, args)
    except Exception as exc:  # noqa: BLE001 - report it, never crash the server
        return _error(exc)


def _execute(action: str, args: dict[str, Any]) -> str:
    if action == "browser_check_login":

        def check(w: _Worker) -> str:
            page = w._page()
            raw = str(args.get("url") or "").strip()
            if raw:
                page.goto(raw, wait_until="domcontentloaded", timeout=30000)
                page.bring_to_front()
            url = getattr(page, "url", "") or raw
            if not url or url == "about:blank":
                return (
                    "No page is open. Open the site in the Ultron browser first, "
                    "or pass url, then try again."
                )
            host = urlparse(url).hostname or ""
            title = ""
            text = ""
            pw_fields = 0
            try:
                title = page.title()
            except Exception:
                title = ""
            try:
                pw_fields = page.locator('input[type="password"]:visible').count()
            except Exception:
                pw_fields = 0
            try:
                text = page.inner_text("body", timeout=10000)[:1200]
            except Exception:
                text = ""
            signed_out = bool(
                re.search(
                    r"accounts\.google\.com|login\.(live|microsoftonline)\.com"
                    r"|appleid\.apple\.com|/(login|signin|sign-in|auth)([/?#]|$)",
                    url,
                    re.I,
                )
            ) or pw_fields > 0 or bool(
                re.search(
                    r"sign in to (continue|your account)|choose an account",
                    text,
                    re.I,
                )
            )
            from ultron.core import login_history

            name = str(args.get("name") or "").strip()[:80] or host or "login check"
            if signed_out:
                login_history.record(name, url or host, "sign-in needed", title[:120])
                return (
                    f"Not signed in: {host or 'this site'} still needs a sign-in "
                    f"(url: {url}, title: {title or 'none'}). If Google blocked it, "
                    "use browser_sign_in and ask the user to finish in the normal "
                    "window."
                )
            login_history.record(name, url or host, "signed in", title[:120])
            return (
                f"Signed in to {host or 'the site'} (url: {url}, title: "
                f"{title or 'none'}). Continue with the task."
            )

        return _w().call(check)

    if action == "browser_goto" and _manual_open():
        return (
            "The sign-in window is still open. Finish signing in there and close "
            "it, then ask me to continue."
        )
    if action == "browser_goto":

        def go(w: _Worker) -> str:
            page = w._page()
            page.goto(args["url"], wait_until="domcontentloaded", timeout=30000)
            page.bring_to_front()
            return f"Opened {page.title() or urlparse(args['url']).hostname} in the Ultron browser."

        return _w().call(go)

    if action == "browser_click":

        def click(w: _Worker) -> str:
            page = w._page()
            loc = _locate(page, args["text"])
            if loc is None:
                return f"I couldn't find “{args['text']}” on this page."
            loc.click(timeout=10000)
            page.wait_for_load_state("domcontentloaded", timeout=15000)
            return f"Clicked “{args['text']}”. Now on: {page.title()}."

        return _w().call(click)

    if action == "browser_devtools":
        # Real F12: bring the Ultron browser to the front and press F12 at the OS
        # level (instant, keeps the page and its state).
        import sys
        import time

        # F12 toggles: if the model fires two F12-ish tools in one go, the
        # second would close DevTools again. Ignore repeats within 3 s.
        global _last_f12
        if time.monotonic() - _last_f12 < 3:
            return "Developer tools are already open in the Ultron browser."
        _last_f12 = time.monotonic()
        _w().call(lambda w: w._page().bring_to_front())
        # desktop_control drives Windows UI Automation only; macOS takes the
        # relaunch fallback below.
        hwnd = _ultron_edge_hwnd() if sys.platform == "win32" else None
        if hwnd:
            from ultron.server import desktop_control

            if desktop_control.focus(hwnd):
                desktop_control.press("f12")
                _confirm_f12_prompt()
                return "Pressed F12: developer tools toggled in the Ultron browser."
        # Rare: Windows refused focus, so relaunch with DevTools on instead.

        # Fallback: relaunch the Ultron browser with DevTools on (same logins).
        def dev(w: _Worker) -> str:
            url = w._page().url if w._ctx is not None else "about:blank"
            page = w._page(devtools=True)
            if url and url != "about:blank":
                page.goto(url, wait_until="domcontentloaded", timeout=30000)
            return "Developer tools are open in the Ultron browser."

        return _w().call(dev, timeout=90)

    return f"Unknown browser action {action}"
