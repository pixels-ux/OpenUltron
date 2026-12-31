"""Ultron desktop control on macOS: real clicks and key presses in any app.

macOS exposes the same accessibility tree that Voice Control uses through
System Events. That lets Ultron list the buttons, links, menus and fields of an
app window, press one, type into a field and send shortcuts - the macOS
counterpart of ``desktop_control`` (Windows UI Automation).

Same interface as ``desktop_control``: TOOLS, NAMES, run(name, args, said) and
execute(action, args) for actions the user approved.

Safety (OWASP LLM06), the same rules as Windows:
- clicking anything that sounds destructive or outbound (delete, send, buy,
  install, ...) and risky key combos (Cmd+Q, Cmd+Delete, ...) are only
  *prepared* ({"confirm": ...}) and run after the user's "yes".
- password fields are refused unless Full access mode is on. In Full access
  mode desktop_type can type into a login field, and saved_password fills a
  password from the vault without showing it to the model.
- every macOS refusal (Accessibility permission, AppleScript error) is
  reported as a clear failure instead of a silent success.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import time
from typing import Any

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "desktop_elements",
            "description": "List the buttons, links, menus and fields visible in a desktop app window on the Mac. Use before desktop_click.",
            "parameters": {
                "type": "object",
                "properties": {
                    "app": {
                        "type": "string",
                        "description": "App name, e.g. Safari, Notes, Finder; empty = the frontmost app",
                    }
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "desktop_click",
            "description": "Really click (with the mouse) a button/link/menu item by its visible name in a desktop app window.",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "app": {"type": "string"},
                },
                "required": ["name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "desktop_type",
            "description": "Type text with the real keyboard into a field (by its name) or the focused field of a desktop app. To type a saved password, pass saved_password with its vault name instead of text; this needs Full access mode or the saved-logins permission and keeps the password hidden.",
            "parameters": {
                "type": "object",
                "properties": {
                    "text": {"type": "string"},
                    "field": {"type": "string"},
                    "app": {"type": "string"},
                    "saved_password": {"type": "string"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "desktop_keys",
            "description": "Press a real key or shortcut in a desktop app, e.g. 'f12', 'cmd+s', 'cmd+shift+i', 'return', 'alt+tab'.",
            "parameters": {
                "type": "object",
                "properties": {"keys": {"type": "string"}, "app": {"type": "string"}},
                "required": ["keys"],
            },
        },
    },
]
NAMES = {t["function"]["name"] for t in TOOLS}

_RISKY = re.compile(
    r"\b(delete|remove|erase|format|uninstall|install|send|post|publish|submit|buy|pay|purchase|order|"
    r"transfer|empty (trash|bin)|reset|sign out|log ?out|shut ?down|restart|turn off|allow|grant|accept|agree|"
    r"close|quit|minimi[sz]e)\b",
    re.I,
)
_RISKY_KEYS = {
    "cmd+q",
    "command+q",
    "cmd+w",
    "command+w",
    "cmd+shift+w",
    "cmd+delete",
    "cmd+backspace",
    "cmd+option+escape",
    "cmd+ctrl+q",
    "cmd+shift+delete",
    "ctrl+cmd+q",
    "ctrl+command+q",
    "control+command+q",
    "cmd+alt+escape",
    "delete",
    "backspace",
}

_MODS = {
    "cmd": "command down",
    "command": "command down",
    "ctrl": "control down",
    "control": "control down",
    "alt": "option down",
    "option": "option down",
    "shift": "shift down",
}
# System Events key codes for keys that have no printable character.
_KEY_CODES = {
    "return": 36,
    "enter": 36,
    "tab": 48,
    "space": 49,
    "delete": 51,
    "backspace": 51,
    "escape": 53,
    "esc": 53,
    "left": 123,
    "right": 124,
    "down": 125,
    "up": 126,
    "home": 115,
    "end": 119,
    "pageup": 116,
    "pagedown": 121,
    "f1": 122,
    "f2": 120,
    "f3": 99,
    "f4": 118,
    "f5": 96,
    "f6": 97,
    "f7": 98,
    "f8": 100,
    "f9": 101,
    "f10": 109,
    "f11": 103,
    "f12": 111,
}

_ACCESSIBILITY_MSG = (
    "macOS didn't allow it: Accessibility permission is off. Open System "
    "Settings > Privacy & Security > Accessibility, turn on the app that runs "
    "Ultron (Terminal or Ultron), then ask again."
)


# -- helpers -------------------------------------------------------------------


def _osa(script: str, timeout: int = 20) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["osascript", "-e", script],
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def _safe(name: str) -> str:
    """Keep a name inside an AppleScript string: no quotes, slashes or newlines."""
    return re.sub(r'["\\\\\r\n]', "", name)


def _failure(r: subprocess.CompletedProcess, what: str) -> str:
    """Turn an AppleScript error into a message the user can act on."""
    detail = (r.stderr or "").strip()
    low = detail.lower()
    if any(
        clue in low
        for clue in ("not authorized", "assistive access", "-1719", "-1743", "-25211")
    ):
        return f"macOS didn't {what}: {_ACCESSIBILITY_MSG}"
    return f"macOS didn't {what}" + (
        f": {detail.splitlines()[-1][:200]}" if detail else "."
    )


def _front_app() -> str | None:
    r = _osa(
        'tell application "System Events" to get name of first application process '
        "whose frontmost is true"
    )
    name = (r.stdout or "").strip()
    return name or None


def _app(app: str) -> str | None:
    """The process name to drive: the one asked for, else the frontmost app."""
    want = (app or "").strip()
    if not shutil.which("osascript"):
        return want or "active"
    if not want or want.lower() in {"active", "current", "this", "front"}:
        return _front_app()
    r = _osa(
        'tell application "System Events" to get name of every application process '
        "whose background only is false"
    )
    names = [n.strip() for n in (r.stdout or "").split(",") if n.strip()]
    hit = next((n for n in names if n.lower() == want.lower()), None)
    if hit:
        return hit
    hit = next((n for n in names if want.lower() in n.lower()), None)
    return hit or want


# Accessibility terms (UI elements, role, name, perform action) belong to System
# Events, so the handlers use "using terms from" or osascript reports
# "Expected end of line but found identifier". The loops are indexed on purpose:
# a reference from `repeat with c in kids` goes stale outside the loop and the
# recursion then silently returns nothing.
_LABEL = """
  on labelOf(c)
    set n to ""
    try
      set n to name of c as text
    end try
    if n is "missing value" then set n to ""
    if n is "" then
      try
        set n to description of c as text
      end try
      if n is "missing value" then set n to ""
    end if
    return n
  end labelOf
"""

_WALK = (
    """
using terms from application "System Events"
"""
    + _LABEL
    + """
  on walk(el, depth)
    set out to {}
    if depth > 6 then return out
    try
      set kids to UI elements of el
    on error
      return out
    end try
    repeat with i from 1 to count of kids
      set c to item i of kids
      try
        set r to role of c
        set n to my labelOf(c)
        if r is "AXWebArea" then set end of out to "__WEBCONTENT__"
        if n is not "" then
          if r is "AXButton" or r is "AXLink" or r is "AXMenuItem" or r is "AXCheckBox" or r is "AXRadioButton" or r is "AXTextField" or r is "AXTextArea" or r is "AXPopUpButton" or r is "AXTabGroup" or r is "AXRow" then
            set end of out to n
          end if
        end if
        set out to out & my walk(c, depth + 1)
      end try
    end repeat
    return out
  end walk
end using terms from
"""
)

_FIND = (
    """
using terms from application "System Events"
"""
    + _LABEL
    + """
  on findEl(el, want, depth)
    if depth > 6 then return missing value
    try
      set kids to UI elements of el
    on error
      return missing value
    end try
    repeat with i from 1 to count of kids
      set c to item i of kids
      try
        if my labelOf(c) is want then return c
      end try
      set hit to my findEl(c, want, depth + 1)
      if hit is not missing value then return hit
    end repeat
    return missing value
  end findEl
end using terms from
"""
)


def _names(app: str, limit: int = 200) -> tuple[list[str], str | None]:
    """Clickable element names in the app's front window."""
    script = (
        _WALK + 'tell application "System Events"\n'
        '  tell application process "%s"\n' % _safe(app) + "    try\n"
        "      set res to my walk(window 1, 0)\n"
        "    on error\n"
        "      set res to {}\n"
        "    end try\n"
        "  end tell\n"
        "end tell\n"
        "return res"
    )
    try:
        r = _osa(script)
    except subprocess.TimeoutExpired:
        return [], (
            f"{app}'s window is too big to read. Try a named window or a smaller app."
        )
    if r.returncode != 0:
        return [], _failure(r, f"read {app}'s window")
    seen: list[str] = []
    for name in (r.stdout or "").split(","):
        name = name.strip()
        if name and not name.startswith("__") and name not in seen:
            seen.append(name)
    return seen[:limit], None


def _focus(app: str) -> str | None:
    r = _osa(
        'tell application "System Events" to tell application process "%s" to set frontmost to true'
        % _safe(app)
    )
    time.sleep(0.2)
    return None if r.returncode == 0 else _failure(r, f"focus {app}")


_DIALOG_ROLES = {"axdialog", "axsheet", "axsystemdialog"}
# Text on the open/save panels' buttons and titles, so a panel that macOS
# reports as a plain window (TextEdit's file picker does) is still caught.
_PANEL_BUTTONS = {"open", "save", "save as", "save as…", "choose", "select"}
_CANCEL_BUTTONS = {"cancel"}
_PANEL_TITLES = {
    "open",
    "save",
    "save as",
    "open file",
    "choose file",
    "open a file",
    "open a document",
}

_DIALOG_PROBE = (
    _WALK
    + """
tell application "System Events"
  tell application process "%s"
    set titleText to ""
    set roleText to ""
    set subroleText to ""
    set labels to {}
    try
      set titleText to name of window 1 as text
    end try
    if titleText is "missing value" then set titleText to ""
    try
      set roleText to role of window 1 as text
    end try
    try
      set subroleText to subrole of window 1 as text
    end try
    try
      set labels to my walk(window 1, 0)
    end try
    set AppleScript's text item delimiters to "|"
    set flat to labels as text
    set AppleScript's text item delimiters to ""
    return roleText & "|" & subroleText & "|" & titleText & "|" & flat
  end tell
end tell
"""
)


def _dialog_probe(app: str) -> tuple[bool, str | None]:
    """Is the app's front window an open/save panel? (bool, error message)."""
    try:
        r = _osa(_DIALOG_PROBE % _safe(app), timeout=30)
    except subprocess.TimeoutExpired:
        return False, (
            f"I couldn't check {app}'s window in time, so I didn't type. "
            "Is a dialog open?"
        )
    if r.returncode != 0:
        return False, _failure(r, f"check {app}'s window")
    parts = (r.stdout or "").split("|", 3)
    role = parts[0].strip().lower() if parts else ""
    subrole = parts[1].strip().lower() if len(parts) > 1 else ""
    title = parts[2].strip().lower() if len(parts) > 2 else ""
    labels = {
        x.strip().lower() for x in (parts[3] if len(parts) > 3 else "").split("|")
    }
    if role in _DIALOG_ROLES or subrole in _DIALOG_ROLES:
        return True, None
    # A web page can have its own Cancel and Save buttons, so never judge the
    # buttons of web content: only the panel title counts there.
    if "__webcontent__" in labels:
        return title in _PANEL_TITLES and bool(labels & _CANCEL_BUTTONS), None
    if labels & _CANCEL_BUTTONS and labels & _PANEL_BUTTONS:
        return True, None
    return title in _PANEL_TITLES and bool(labels & _CANCEL_BUTTONS), None


def _focused_value(app: str) -> str | None:
    """Text now in the focused field, or None when macOS does not expose it."""
    r = _osa(
        'tell application "System Events" to tell application process "%s" '
        'to get value of (value of attribute "AXFocusedUIElement")' % _safe(app)
    )
    value = (r.stdout or "").strip()
    return None if value in ("", "missing value") else value


_TEXT_ROLES = {"AXTextField", "AXTextArea", "AXComboBox", "AXSearchField"}

_FOCUS_TEXT = """
using terms from application "System Events"
  on findText(el, depth)
    if depth > 6 then return missing value
    try
      set kids to UI elements of el
    on error
      return missing value
    end try
    repeat with i from 1 to count of kids
      set c to item i of kids
      try
        if role of c is "AXTextArea" then return c
      end try
      set hit to my findText(c, depth + 1)
      if hit is not missing value then return hit
    end repeat
    return missing value
  end findText
end using terms from
"""


def _focused_role(app: str) -> str | None:
    r = _osa(
        'tell application "System Events" to tell application process "%s" '
        'to get role of (value of attribute "AXFocusedUIElement")' % _safe(app)
    )
    return (r.stdout or "").strip() or None


def _focus_text_area(app: str) -> bool:
    """Put the caret in the app's first text area with no mouse click."""
    script = (
        _FOCUS_TEXT
        + 'tell application "System Events"\n  tell application process "%s"\n'
        % _safe(app)
        + "    try\n"
        "      set t to my findText(window 1, 0)\n"
        "    on error\n"
        '      return "missing"\n'
        "    end try\n"
        '    if t is missing value then return "missing"\n'
        "    try\n"
        "      set focused of t to true\n"
        "    on error\n"
        '      return "missing"\n'
        "    end try\n"
        "  end tell\n"
        "end tell\n"
        'return "focused"'
    )
    try:
        r = _osa(script)
    except subprocess.TimeoutExpired:
        return False
    return r.returncode == 0 and (r.stdout or "").strip() == "focused"


def _focus_element(app: str, name: str) -> bool:
    """Put the caret in a named element. AXPress often leaves a web field unfocused."""
    script = (
        _FIND
        + 'tell application "System Events"\n  tell application process "%s"\n'
        % _safe(app)
        + '    set t to my findEl(window 1, "%s", 0)\n' % _safe(name)
        + '    if t is missing value then return "missing"\n'
        "    try\n"
        "      set focused of t to true\n"
        "    on error\n"
        '      return "missing"\n'
        "    end try\n"
        "  end tell\n"
        "end tell\n"
        'return "focused"'
    )
    try:
        r = _osa(script)
    except subprocess.TimeoutExpired:
        return False
    return r.returncode == 0 and (r.stdout or "").strip() == "focused"


def _focused_subrole(app: str) -> str | None:
    r = _osa(
        'tell application "System Events" to tell application process "%s" '
        'to get subrole of (value of attribute "AXFocusedUIElement")' % _safe(app)
    )
    return (r.stdout or "").strip() or None


def _click_element(app: str, name: str) -> str:
    script = (
        _FIND + 'tell application "System Events"\n'
        '  tell application process "%s"\n'
        % _safe(app)
        + '    set t to my findEl(window 1, "%s", 0)\n' % _safe(name)
        + '    if t is missing value then return "missing"\n'
        "    try\n"
        '      perform action "AXPress" of t\n'
        "    on error\n"
        "      click t\n"
        "    end try\n"
        "  end tell\n"
        "end tell\n"
        'return "clicked"'
    )
    r = _osa(script)
    if r.returncode != 0:
        return _failure(r, f'click "{name}"')
    if (r.stdout or "").strip() == "missing":
        return f'I couldn\'t find "{name}" in {app}. Try desktop_elements to see what is there.'
    return f'Clicked "{name}" in {app}.'


def _press(combo: str) -> None:
    """Press a key or shortcut with real key events through System Events."""
    keys = [k.strip().lower() for k in combo.split("+") if k.strip()]
    if not keys:
        raise ValueError("no keys")
    *mods, last = keys
    events = []
    for mod in mods:
        if mod not in _MODS:
            raise ValueError(f"Unknown key: {mod}")
        events.append(_MODS[mod])
    using = "{" + ", ".join(events) + "}" if events else "{}"
    if last in _KEY_CODES:
        body = f"key code {_KEY_CODES[last]} using {using}"
    elif len(last) == 1:
        body = f'keystroke "{last}" using {using}'
    else:
        raise ValueError(f"Unknown key: {last}")
    r = _osa(f'tell application "System Events" to {body}')
    if r.returncode != 0:
        raise RuntimeError(_failure(r, f"press {combo}"))


# Characters osascript keystroke delivers correctly. Quotes, backslashes and
# anything outside plain ASCII arrive mangled ("hi" -> 'hi', café -> cafa), so
# those go through the clipboard instead.
_TYPEABLE = re.compile(r"^[\x20-\x7e\n]*$")


def _paste(text: str) -> str | None:
    """Paste text through the clipboard so every character arrives exactly."""
    old = subprocess.run(["pbpaste"], capture_output=True, text=True, timeout=5)
    keep = (old.stdout or "") if old.returncode == 0 else ""
    try:
        r = subprocess.run(["pbcopy"], input=text.encode("utf-8"), timeout=5)
        if r.returncode != 0:
            return "macOS didn't let me put the text on the clipboard."
        press = _osa(
            'tell application "System Events" to keystroke "v" using command down'
        )
        if press.returncode != 0:
            return _failure(press, "paste the text")
        time.sleep(0.3)
        return None
    finally:
        # Put the user's text clipboard back. An empty one is left alone, so an
        # image the user copied is not thrown away.
        if keep:
            subprocess.run(["pbcopy"], input=keep.encode("utf-8"), timeout=5)


_CARD_FIELD = re.compile(r"\bcvv\b|\bcvc\b|card ?number|\bcard no\b", re.I)
_SECRET_FIELD = re.compile(r"pass(word|code)?|\bpin\b|\botp\b|one[- ]time", re.I)


def _type(text: str) -> str | None:
    """Type text line by line; AppleScript keystroke has no newline character."""
    if not _TYPEABLE.match(text) or '"' in text or "\\" in text:
        return _paste(text)
    for number, line in enumerate(text.split("\n")):
        if number:
            r = _osa('tell application "System Events" to key code 36')
            if r.returncode != 0:
                return _failure(r, "type the text")
        if not line:
            continue
        safe = line.replace("\\", "").replace('"', "'")
        r = _osa(f'tell application "System Events" to keystroke "{safe}"')
        if r.returncode != 0:
            return _failure(r, "type the text")
    return None


# -- tools -------------------------------------------------------------------------


def run(name: str, args: dict[str, Any], said: str) -> Any:
    if name != "desktop_type" and not shutil.which("osascript"):
        return "macOS didn't allow it: osascript is missing."

    app = _app(str(args.get("app", "") or ""))
    if not app:
        return "I couldn't see an app window to work with."

    if name == "desktop_keys":
        combo = str(args.get("keys", "")).strip().lower().replace(" ", "")
        if not combo:
            return "Tell me which keys to press."
        if combo in _RISKY_KEYS:
            return {
                "confirm": f"I'm about to press {combo} in {app}. That can close or "
                "delete things. Say yes to press it, or cancel.",
                "action": "keys",
                "args": {"keys": combo, "app": app},
            }
        return execute("keys", {"keys": combo, "app": app})

    if name == "desktop_elements":
        elements, error = _names(app)
        if error:
            return error
        if not elements:
            return f"I couldn't find any buttons or fields in {app}. Is a window open?"
        return {
            "page": {"window": app, "elements": elements}
        }  # untrusted, like a web page

    if name == "desktop_click":
        target = str(args.get("name", "")).strip()[:100]
        if not target:
            return "Tell me what to click."
        elements, error = _names(app)
        if error:
            return error
        match = next(
            (n for n in elements if n.lower() == target.lower()), None
        ) or next((n for n in elements if target.lower() in n.lower()), None)
        if match is None:
            return f'I couldn\'t find "{target}" in {app}. Try desktop_elements first.'
        if _RISKY.search(match):
            return {
                "confirm": f'I\'m about to click "{match}" in {app}. That may delete, '
                "send, buy, install or change something. Say yes to click it, or cancel.",
                "action": "click",
                "args": {"name": match, "app": app},
            }
        return execute("click", {"name": match, "app": app})

    if name == "desktop_type":
        text = str(args.get("text", ""))[:2000]
        field = str(args.get("field", "") or "").strip()
        saved = " ".join(str(args.get("saved_password", "") or "").split())[:80]
        from ultron.server import full_access, tool_permissions

        saved_ok = full_access.is_enabled() or tool_permissions.enabled("passwords")
        full = full_access.is_enabled()
        if saved:
            if not saved_ok:
                return (
                    "Full access mode is off and the saved-logins permission is "
                    "off. Turn one on in Settings to type a saved password."
                )
            from ultron.core import vault

            if vault.is_locked():
                return (
                    "The vault is locked. Unlock it in Settings > Saved logins, "
                    "then try again."
                )
            vault.touch()
            try:
                secret = vault.vault_get(saved)
            except Exception as exc:
                return f"Could not read the vault: {exc}"
            if not secret:
                names = ", ".join(vault.vault_names()) or "none"
                return f"No saved password called {saved}. Saved names: {names}."
            text = secret
        if not text:
            return "There is nothing to type."
        is_secret = bool(saved) or bool(_SECRET_FIELD.search(field))
        if _CARD_FIELD.search(field) or (
            not saved and is_secret and not full
        ):
            return (
                "I don't type card numbers, CVV codes, passwords, PINs or codes "
                "unless Full access mode is on. Turn it on in Settings, or type "
                "that yourself."
            )
        if not shutil.which("osascript"):
            return "macOS didn't allow it: osascript is missing."
        error = _focus(app)
        if error:
            return error
        if field:
            elements, error = _names(app)
            if error:
                return error
            match = next(
                (n for n in elements if n.lower() == field.lower()), None
            ) or next((n for n in elements if field.lower() in n.lower()), None)
            if match is None:
                return (
                    f"I couldn't find a field called {field} in {app}. If it is "
                    "on a web page, click it first and ask me to type without "
                    "the field name."
                )
            else:
                clicked = _click_element(app, match)
                if not clicked.startswith("Clicked"):
                    return clicked
                if _focused_role(app) not in _TEXT_ROLES:
                    # Web fields often ignore AXPress; put the caret in by attribute.
                    _focus_element(app, match)
        secure = _focused_subrole(app) == "AXSecureTextField"
        if secure and not (full or saved):
            return "That's a password field, so I won't type into it. Please type it yourself."
        if not field:
            dialog, error = _dialog_probe(app)
            if error:
                return error
            if dialog:
                return (
                    f"The front window of {app} is an open or save dialog, so I "
                    "didn't type. Close the dialog, or tell me which field to use."
                )
        if not field and _focused_role(app) not in _TEXT_ROLES:
            # No field has the caret (Notes shows a note but focuses the list),
            # so put it in the window's text area before typing.
            _focus_text_area(app)
        error = _type(text)
        if error:
            return error
        if saved:
            from ultron.core import login_history

            login_history.record(saved, "", "filled", f"desktop app: {app}")
            return f"Typed the saved password for {saved} into {field or app}."
        if secure:
            # macOS hides password text, so the value check cannot work.
            return f"Typed into {field or app}."
        # Check that the text really landed, instead of trusting the keystroke.
        value = _focused_value(app)
        first_line = next((line for line in text.splitlines() if line.strip()), "")
        if value is not None and first_line and first_line not in value:
            return (
                f"I typed, but the text did not appear in the focused field of "
                f"{app}. Click the field first, or tell me its name."
            )
        if value is None:
            return (
                f"I sent the text to {app}, but macOS didn't show me the field's "
                "text, so I can't confirm it landed. Check the screen."
            )
        return f"Typed into {field or app}."

    return f"Unknown desktop tool {name}"


def execute(action: str, args: dict[str, Any]) -> str:
    app = _app(str(args.get("app", "") or ""))
    if not app:
        return "That window is gone."
    if action == "keys":
        error = _focus(app)
        if error:
            return error
        try:
            _press(args["keys"])
        except (ValueError, RuntimeError) as exc:
            return str(exc)
        return f"Pressed {args['keys']} in {app}."
    if action == "click":
        error = _focus(app)
        if error:
            return error
        return _click_element(app, str(args["name"]))
    return f"Unknown desktop action {action}"


if __name__ == "__main__":  # read-only self-check
    print("front app:", _front_app())
    print("tool names:", sorted(NAMES))
    print("risky cmd+q:", "cmd+q" in _RISKY_KEYS)
    print(
        "parse mods:", _MODS.get("cmd"), "| key code return:", _KEY_CODES.get("return")
    )
