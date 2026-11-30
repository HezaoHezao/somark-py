"""Request overrides shared by the CLI commands. Does not import command modules."""

from __future__ import annotations

from typing import Optional

import typer

from somark import SoMark
from somark.cli._output import print_error

api_key: Optional[str] = None
base_url: Optional[str] = None
timeout: Optional[float] = None


def make_client() -> SoMark:
    try:
        return SoMark(api_key=api_key, base_url=base_url, timeout=timeout)
    except ValueError as exc:
        print_error(str(exc))
        raise typer.Exit(1)
