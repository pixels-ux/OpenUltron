"""App launch/focus/close helpers ported from Mark-LVIII.

They keep Ultron's existing launchers as the primary path. These helpers add
Mark-LVIII's checks: use the system's installed-app catalog, raise an already
running app instead of opening a duplicate, and close apps through their own
close request (never the assistant's own process tree).
"""
from __future__ import annotations

from . import appidentity, installed_apps, outcome


def focus_if_running(name: str) -> str | None:
    """Bring an already-running app forward instead of opening a second copy."""
    query = str(name or "").strip()
    if not query:
        return None
    running = [m for m in appidentity.running(query) if not m.is_self]
    if not running:
        return None
    if appidentity.focus(running[0]):
        return outcome.done("open_app", app=running[0].label, already_running=True)
    return outcome.unverified("open_app", "the app is running but its window did not come forward",
                              app=running[0].label)


def open_installed(name: str) -> str | None:
    """Open an installed app, focusing it first if it is already running.

    Returns None when the catalog has no confident match, so the existing
    Ultron launcher can run its own fallback unchanged.
    """
    query = str(name or "").strip()
    if not query:
        return None
    app = installed_apps.find(query) or installed_apps.find_by_meaning(query)
    if app is None:
        return None
    focused = focus_if_running(app.name)
    if focused:
        return focused
    if installed_apps.launch(app):
        return outcome.started("open_app", app=app.name)
    return outcome.failed("open_app", f"the system listed {app.name} but could not start it", app=app.name)


def close_app_by_name(name: str) -> str:
    """Ask an app's windows to close politely; never target Ultron itself."""
    query = str(name or "").strip()
    if not query:
        return outcome.failed("close_app", "no app name given")
    matches = [m for m in appidentity.running(query) if not m.is_self]
    if not matches:
        return outcome.failed("close_app", f"{query} is not running", app=query)
    results = []
    for match in matches:
        closed, detail = appidentity.request_close(match)
        results.append(f"{match.label}: {'closed' if closed else detail}")
    ok = all(r.endswith("closed") for r in results)
    return (outcome.done("close_app", app=query, result="; ".join(results)) if ok
            else outcome.unverified("close_app", "; ".join(results), app=query))


def list_installed(query: str = "", limit: int = 20) -> str:
    apps = installed_apps.catalog()
    if query:
        ranked = sorted(apps, key=lambda a: installed_apps.score(query, a), reverse=True)
        names = [a.name for a in ranked if installed_apps.score(query, a) > 0][:limit]
        if not names:
            close = installed_apps.closest(query, limit)
            return outcome.failed("list_installed_apps", "no confident match",
                                  close=", ".join(close) or "nothing")
    else:
        names = list(dict.fromkeys(a.name for a in apps))[:limit]
    return outcome.done("list_installed_apps", apps=", ".join(names) or "nothing")
