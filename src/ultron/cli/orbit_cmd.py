"""``ultron orbit`` — run the always-on-top Orbit desktop orb (macOS and Windows)."""

from __future__ import annotations

import click


@click.command(
    "orbit",
    help="Run the always-on-top Orbit desktop orb on macOS or Windows.",
)
def orbit() -> None:
    from ultron.ultron_orbit import main

    raise SystemExit(main())
