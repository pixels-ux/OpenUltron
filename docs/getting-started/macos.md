# macOS

```bash
curl -fsSL https://pixels-ux.github.io/OpenUltron/install.sh | bash
```

Works on Intel and Apple Silicon. The installer auto-detects your CPU/GPU.

## Prerequisites

If you've never run `git` or `curl` on this Mac, macOS will prompt you to install the Xcode Command Line Tools the first time you run them. Accept the prompt; that gives you both.

If you'd rather pre-install:

```bash
xcode-select --install
```

## What Ultron can do on a Mac

The assistant picks a macOS backend by itself. The Windows backend is not used,
and nothing changes on Windows.

| Tool | What it does on macOS |
|---|---|
| `open_app` | Opens an app from `/Applications`, `/System/Applications` or `~/Applications` |
| `close_app` | Quits an app (asks you first) |
| `system_status` | CPU, memory and disk use, and the apps that use the most memory |
| `clean_temp_files` | Deletes old files in `$TMPDIR` and `/tmp` (asks you first) |
| `startup_apps` | Lists your login items |
| `set_startup_app` | Adds or removes a login item (asks you first) |
| `run_shortcut` | Runs an Apple Shortcut by name |
| `notify` | Shows a macOS notification |
| `media_control` | Music play/pause and next/previous, plus system volume |
| `set_brightness` | Sets screen brightness (needs `brew install brightness`) |
| `read_clipboard` | Reads the clipboard with `pbpaste` |
| `lock_pc` | Locks the Mac (Control + Command + Q) |
| `power` | Sleep, restart or shut down (asks you first) |
| `read_screen` | Reads the screen with the local vision model |
| `desktop_elements` | Lists the buttons, links, menus and fields in an app window |
| `desktop_click` | Clicks a button or link by its name (asks you before risky ones) |
| `desktop_type` | Types into a field (never into password fields) |
| `desktop_keys` | Presses a key or shortcut, e.g. `cmd+s` (asks you before risky ones) |

The app-usage tracker ("what apps did I use today?") also works on macOS. It
reads the frontmost app with AppleScript and uses `ioreg` to see if you are
away.

### macOS permissions

macOS asks for these the first time Ultron uses the related feature:

- **Screen Recording** for `read_screen`.
- **Accessibility** for locking the Mac and for app control with AppleScript.
- **Automation** for each app Ultron controls (for example Music).

Open **System Settings → Privacy & Security** and tick `Terminal` (or the app
that runs Ultron) if a tool says macOS refused the action.

Each tool says what is missing, for example:

- `read_screen` says *"I can't read the screen: Screen Recording permission is off"*
  and names the setting to change.
- `notify` says when a Focus mode hides the banner, or shows the AppleScript error.
- `startup_apps` says *"macOS didn't let me read login items"* when Automation is
  refused, instead of reporting an empty list.
- `desktop_click` and `desktop_keys` name the missing Accessibility permission.

### Not available on macOS yet

- The floating desktop orb and the tray app are Windows-only. The HUD in the
  browser (`uv run ultron gui`, then `http://localhost:5173/ultron`) works.
- Exact brightness needs `brew install brightness`. Without it, Ultron steps the
  brightness keys, which is approximate. If a step fails, Ultron puts the screen
  back to full brightness so it is never left dark.
- Some apps do not give their buttons to macOS. Ultron then says it could not
  find the button, and you can still click it yourself.

## Apple Silicon notes

- The installer picks `mlx` as the recommended engine via the standard hardware-detect path, but the foreground default is still Ollama for compatibility. Switch later with `ultron init --force` and pick `mlx` if you've installed `mlx-lm`.
- Unified memory is reported as "VRAM" by the installer — that's intentional; on Apple Silicon, system RAM is what GPU-accelerated models can use.

## See also

- [Full installer reference](install.md)
