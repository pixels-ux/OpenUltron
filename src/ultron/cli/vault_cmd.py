"""``ultron vault`` — encrypted credential store."""

from __future__ import annotations

import sys

import click
from rich.console import Console
from rich.table import Table

from ultron.core import vault as vault_store


@click.group()
def vault() -> None:
    """Manage encrypted credentials."""


@vault.command("set")
@click.argument("key")
@click.argument("value")
@click.option(
    "--username",
    "username",
    default="",
    help="Email or username for this login.",
)
@click.option("--site", "site", default="", help="Website address for this login.")
def vault_set(key: str, value: str, username: str, site: str) -> None:
    """Store a credential in the vault."""
    console = Console(stderr=True)
    try:
        vault_store.vault_set_login(key, username.strip(), value, site.strip())
        console.print(f"[green]Stored credential: {key}[/green]")
    except (ImportError, RuntimeError) as exc:
        console.print(f"[red]{exc}[/red]")
        sys.exit(1)


@vault.command("get")
@click.argument("key")
def vault_get(key: str) -> None:
    """Retrieve a credential from the vault."""
    console = Console(stderr=True)
    try:
        data = vault_store.load_vault()
        if key in data:
            console.print(data[key])
        else:
            console.print(f"[yellow]Key not found: {key}[/yellow]")
    except (ImportError, RuntimeError) as exc:
        console.print(f"[red]{exc}[/red]")
        sys.exit(1)


@vault.command("list")
def vault_list() -> None:
    """List all stored credential keys."""
    console = Console(stderr=True)
    try:
        data = vault_store.load_vault()
        if not data:
            console.print("[dim]Vault is empty.[/dim]")
            return
        table = Table(title="Vault Logins")
        table.add_column("Name", style="cyan")
        table.add_column("Email or username", style="dim")
        table.add_column("Value Preview", style="dim")
        for entry in vault_store.vault_entries():
            password = data.get(entry["name"], "")
            preview = password[:4] + "****" if len(password) > 4 else "****"
            table.add_row(entry["name"], entry["username"], preview)
        console.print(table)
    except (ImportError, RuntimeError) as exc:
        console.print(f"[red]{exc}[/red]")


@vault.command("remove")
@click.argument("key")
def vault_remove(key: str) -> None:
    """Remove a credential from the vault."""
    console = Console(stderr=True)
    try:
        if vault_store.vault_delete(key):
            console.print(f"[green]Removed: {key}[/green]")
        else:
            console.print(f"[yellow]Key not found: {key}[/yellow]")
    except (ImportError, RuntimeError) as exc:
        console.print(f"[red]{exc}[/red]")
        sys.exit(1)


__all__ = ["vault"]
