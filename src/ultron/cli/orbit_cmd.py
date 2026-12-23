"""``ultron orbit`` — run the always-on-top Orbit desktop orb (macOS)."""

from __future__ import annotations

import click


@click.command(
    "orbit",
    help="Run the always-on-top Orbit desktop orb on macOS.",
)
def orbit() -> None:
    from ultron.ultron_orbit import main

    raise SystemExit(main())
