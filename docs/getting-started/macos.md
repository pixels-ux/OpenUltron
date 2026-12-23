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
| `media_control` | Play/pause, next and previous for whatever is playing (Music, Spotify, VLC, Brave, Chrome, Safari), plus system volume |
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

### Music playing in a browser

macOS shows only one "Now Playing" item. Ultron reads and controls it with
[`nowplaying-cli`](https://github.com/kirtan-shah/nowplaying-cli), so the same
commands work for Music, Spotify, VLC and browser players:

```bash
brew install nowplaying-cli
```

Without it, Ultron scripts Music, Spotify and VLC directly, and tells you that a
browser cannot be controlled this way.

This works with every app that tells macOS what it is playing: Music, Spotify,
VLC, Brave, Chrome, Edge and other browsers. Tested on this Mac with Brave and
with Chrome.

Every media command is checked. Ultron reads the track before and after the
command and reports what really happened:

- `Paused Mann Mera - Original Version.`
- `Now playing Sanam Re.`
- `I sent next to …, but it is still the same track.` (the player had nothing queued)

Volume, mute and stop work without nowplaying-cli. `set_volume` and mute read
the setting back, so the reply shows the real level and whether the sound is on
(`Muted.` / `Sound on.`). macOS has no stop for the system player, so `stop`
pauses the track and says `Stopped <song>.`

### Ultron's own browser

`browser_open`, `browser_read`, `browser_click`, `browser_type`, `browser_key`
and `browser_devtools` drive a separate browser window that Ultron owns, with its
own profile. On Windows that is Microsoft Edge. On a Mac it is the first one
found in `/Applications`: Google Chrome, then Microsoft Edge, then Brave, then
Chromium. If none is installed, Ultron uses Playwright's own Chromium
(`playwright install chromium`).

The tools say "Ultron browser", not the name of a browser, because the browser
depends on the machine. `browser_devtools` relaunches the Ultron browser with
the developer tools open and keeps the page you were on.

`browser_key` presses Enter, Tab, Escape (or `esc`), PageDown, PageUp, the arrow
keys, Home, End, Backspace, Space and F5. F12 opens the developer tools. Any
other key is refused with the list of keys Ultron can press.

### Typing into app windows

`desktop_type` puts the caret in the window's text area when no field has it, so
Notes and TextEdit get the text. Before typing it checks the front window: if an
open or save dialog is showing (TextEdit shows one on its first launch), it does
not type and asks you to close the dialog or name a field. After typing it reads
the field back and says when the text did not land.

Safari gives its web page fields to macOS, so `desktop_elements` and
`desktop_type` work on them. Brave and Chrome hide page contents unless you turn
on web accessibility at `brave://accessibility` or `chrome://accessibility`;
Ultron then says it could not find the field, and you can click it yourself.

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

### The desktop orb

The same floating orb as on Windows runs on macOS. It is drawn with AppKit, so
it is truly see-through: only the orb and the ULTRON label show, with no box
behind them. Only the desktop extra is needed:

```bash
uv sync --extra desktop --group desktop-native --extra ultron-desktop
.venv/bin/python -m ultron.ultron_desktop --open
```

Or double-click **`Start Ultron.command`** in the project folder, the macOS twin
of `Start Ultron.cmd`.

The orb sits on top of every window, dims while paused and brightens while it
hears, thinks and speaks. Drag it to move it, click it to open the HUD, and
right-click it to mute or unmute Ultron. Hover it for the same Quick settings
card as the web Orbit: write to Ultron, Quick actions, Meeting mode, White orb,
Listening, Power, Mute, Orb look, Position, and Size. Press **Cmd+Shift+Space**
to turn the mic on and open voice mode.

To run only the always-on-top orb (no tray icon, microphone, or voice loop):

```bash
.venv/bin/python -m ultron.ultron_orbit
# or: .venv/bin/ultron orbit
```

Or double-click **`Start Ultron Orb.command`** in the project folder. The orb
reads and writes Quick settings through the real Ultron backend at
`/v1/ultron/quick_controls`, so mute, Meeting mode, White orb, Listening, and
Power stay in step with the web HUD and the tray app.

The menu-bar icon and the orb run in one small child process (`ultron_tray.py`,
which also draws the AppKit orb), and the assistant itself runs in the desktop
process. They exchange two files in `~/.openjarvis`: `tray_state.json` and
`tray_cmd.json`. Clicking a menu item changes the running app, and the app
updates the icon and the orb.

Private voice uses the built-in macOS `say` voice, so private replies never
leave the Mac.

### Not available on macOS yet

- The HUD in the browser works (`uv run ultron gui`, then
  `http://localhost:5173/ultron`). The release workflow also builds the Tauri
  window for macOS (`macos-15`, universal), but I have not tested that window on
  a Mac; the orb is the tested desktop UI.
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
