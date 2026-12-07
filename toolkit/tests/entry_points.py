"""Fake ``sim_atlas_toolkit.parsers`` entry points for registry and CLI tests."""

from importlib.metadata import EntryPoint

import pytest

from sim_atlas_toolkit import parser_registry
from sim_atlas_toolkit.parser_registry import GROUP


def install(monkeypatch: pytest.MonkeyPatch, **values: str) -> None:
    """Make the registry see exactly *values* (entry point name -> value)."""
    eps = tuple(
        EntryPoint(name=name, value=value, group=GROUP)
        for name, value in values.items()
    )

    def fake(group: str) -> tuple[EntryPoint, ...]:
        return eps if group == GROUP else ()

    monkeypatch.setattr(parser_registry, "entry_points", fake)
