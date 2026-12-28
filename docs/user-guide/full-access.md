# Full access mode

Full access mode lets Ultron work on this laptop without stopping to ask, and
lets it use passwords you save in Ultron's vault. It is off by default. You
turn it on yourself in **Settings > Full access mode**. It works on macOS and
Windows.

## What it can do while it is on

Read this list before you turn the mode on. The same list shows in Settings.

- **Terminal commands.** Ultron can run commands with the `run_shell` tool as
  your user. That includes installing or removing apps, changing settings,
  reading, changing or deleting any file your user can reach, and sending data
  over the network.
- **Risky laptop actions without asking.** Quitting apps, cleaning temporary
  files, changing startup apps, editing, renaming, moving and deleting files,
  and locking, sleeping, restarting or shutting down the laptop.
- **Login anywhere.** Ultron logs in for you with the passwords you save in
  the Ultron vault, on websites like Gmail and Google Classroom and in desktop
  apps. It types the saved password into the login page for you with
  `browser_type_password` (Ultron browser) or `desktop_type` with
  `saved_password` (desktop apps and your normal browser). The password value
  stays hidden: it is never sent to the cloud model and never written to the
  action log. This works with any model. `get_password` shows the password
  text and works only with a local Ollama model. It can save a password with
  `save_password`, list names with `list_passwords`, and delete one with
  `delete_password`.
- **Your open apps and browser.** Ultron acts in the logged-in apps and in the
  Ultron browser, so it can use accounts that are already signed in.
- **The AI model sees more.** Command output and files go to the model that
  answers. With a cloud model (OpenRouter), that text goes to the model
  provider. With a local Ollama model, it stays on this laptop. Saved
  passwords are never sent to the cloud model.
- **Hidden instructions.** Web pages, emails and documents can hold hidden
  instructions. In this mode Ultron can carry them out. Use sources you trust.
- **Still protected.** Ultron still asks before it sends email, places orders
  or makes payments. Every action is still written to the local action log.
  Passwords are never written to that log.

## Turn it on

1. Open **Settings > Full access mode**.
2. Read the warning list.
3. Tick **I read the warnings and I understand**.
4. Click **Turn on Full access mode**.

The model cannot turn the mode on by itself. Only you can, in Settings.

## Log in to a website or class

Add the login in **Saved logins** first: a name (for example `gmail`), the email
or username, and the password. You can add Gmail, Outlook, Yahoo or any other
mail account and any website. Then ask, for example: "Open Google Classroom, log
in with my Gmail account, find the latest assignment and summarize it." With
Full access mode on, Ultron opens the site, fills your saved email and password
with `browser_login`, clicks sign in, reads the page and gives you the summary.
If Google asks for a code, captcha or passkey, Ultron stops and asks you to
finish that step.

### If Google blocks the login

Google blocks passwords typed by software-controlled browsers. It shows
"This browser or app may not be secure". Ultron cannot change that rule.

When this happens, Ultron uses `browser_sign_in` to open a normal Chrome
window with the same Ultron profile. Google allows sign-in there because no
debugging connection controls the window. Ultron can try to fill the saved
email and password with real keyboard input (`desktop_type` with
`saved_password`). If Google still blocks, or asks for a code, captcha or
passkey, finish it by hand. Then close the window and ask Ultron to continue.
The login stays in the Ultron browser, so Ultron can open Google Classroom and
read the page without signing in again.

## Saved logins

Logins live in an encrypted vault on this PC at `~/.openjarvis/vault.enc`.
The key is in `~/.openjarvis/.vault_key` with owner-only permissions. Each
login stores the name, the email or username, the password and an optional
site. Add them in **Settings > Full access mode** under **Saved logins**, or
with the CLI:

```bash
ultron vault set gmail --username you@gmail.com
ultron vault set outlook --username you@outlook.com
ultron vault list
ultron vault get gmail
ultron vault remove gmail
```

Old entries that have only a password still work. Add an email or username to
them by saving the entry again.

## Turn it off

- Click **Turn off** in Settings, or
- Say "turn off full access mode" (it works as a fast command, without the
  model).

When it is off, shell and password tools refuse to run, and risky actions ask
for a yes first.
