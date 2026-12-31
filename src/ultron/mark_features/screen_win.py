"""Minimal window list used by window_control (Windows only; [] elsewhere)."""
from __future__ import annotations

import platform


def taskbar_windows() -> list[dict]:
    if platform.system() != "Windows":
        return []
    out: list[dict] = []
    try:
        import ctypes
        from ctypes import wintypes
        import psutil
        from .appidentity import own_pids

        user32 = ctypes.WinDLL("user32")
        try:
            dwm = ctypes.WinDLL("dwmapi")
        except Exception:
            dwm = None
        GWL_EXSTYLE, WS_EX_TOOLWINDOW, WS_EX_APPWINDOW, GW_OWNER = -20, 0x80, 0x40000, 4
        own = own_pids()
        order = []
        cb = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

        def visit(hwnd, _param):
            order.append(hwnd)
            return True

        user32.EnumWindows(cb(visit), 0)
        for hwnd in order:
            try:
                if not user32.IsWindowVisible(hwnd):
                    continue
                ex = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
                owned = bool(user32.GetWindow(hwnd, GW_OWNER))
                if (owned or ex & WS_EX_TOOLWINDOW) and not ex & WS_EX_APPWINDOW:
                    continue
                if dwm is not None:
                    cloaked = wintypes.DWORD(0)
                    dwm.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
                    if cloaked.value:
                        continue
                length = user32.GetWindowTextLengthW(hwnd)
                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buf, length + 1)
                title = buf.value or ""
                pid = wintypes.DWORD(0)
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                pid = int(pid.value)
                if not title.strip() or not pid or pid in own:
                    continue
                try:
                    proc = psutil.Process(pid)
                    name = proc.name()
                    product = (proc.info.get("name") if proc.info else name) or ""
                except Exception:
                    name = product = ""
                out.append({"hwnd": int(hwnd), "pid": pid, "process": name, "title": title,
                            "product": name, "minimized": bool(user32.IsIconic(hwnd))})
            except Exception:
                continue
    except Exception:
        return out
    return out
