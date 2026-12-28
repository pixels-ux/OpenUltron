# Full access mode

Full access mode lets Ultron work on this laptop without stopping to ask, and
lets it use passwords you save in Ultron's vault. It is off by default. You
turn it on yourself in **Settings > Full access mode**.

## What it can do while it is on

Read this list before you turn the mode on. The same list shows in Settings.

- **Terminal commands.** Ultron can run commands with the `run_shell` tool as
  your user. That includes installing or removing apps, changing settings,
  reading, changing or deleting any file your user can reach, and sending data
  over the network.
- **Risky laptop actions without asking.** Quitting apps, cleaning temporary
  files, changing startup apps, editing, renaming, moving and deleting files,
  and locking, sleeping, restarting or shutting down the laptop.
- **Saved passwords, local model only.** With a local Ollama model, Ultron
  can read passwords from the Ultron vault (`get_password`) and type them
  into apps and websites. It can also save a password with `save_password`,
  list names with `list_passwords`, and delete one with `delete_password`.
  With the cloud model these tools refuse to run, so saved passwords never
  go to the cloud model. Saved password values are also hidden from tool
  results and the action log.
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

## Saved passwords

Passwords live in an encrypted vault on this PC at `~/.openjarvis/vault.enc`.
The key is in `~/.openjarvis/.vault_key` with owner-only permissions. Add a
password in **Settings > Full access mode** under **Saved passwords**, or with
the CLI:

```bash
ultron vault set gmail
ultron vault list
ultron vault remove gmail
```

## Turn it off

- Click **Turn off** in Settings, or
- Say "turn off full access mode" (it works as a fast command, without the
  model).

When it is off, shell and password tools refuse to run, and risky actions ask
for a yes first.
