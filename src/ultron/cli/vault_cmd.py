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
def vault_set(key: str, value: str) -> None:
    """Store a credential in the vault."""
    console = Console(stderr=True)
    try:
        data = vault_store.load_vault()
        data[key] = value
        vault_store.save_vault(data)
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
        table = Table(title="Vault Keys")
        table.add_column("Key", style="cyan")
        table.add_column("Value Preview", style="dim")
        for k, v in sorted(data.items()):
            preview = v[:4] + "****" if len(v) > 4 else "****"
            table.add_row(k, preview)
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
