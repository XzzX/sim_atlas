"""Parser lookup through the ``sim_atlas_toolkit.parsers`` entry points (ADR-0026)."""

import pytest

from sim_atlas_toolkit.parser_registry import (
    ParserLoadError,
    available_parsers,
    load_parser,
)
from sim_atlas_toolkit.parsers.flowrep_parser import FlowrepParser

from . import entry_points


class NamedParser:
    name = "named"


class MisnamedParser:
    name = "something_else"


@pytest.fixture
def fake_entry_points(monkeypatch: pytest.MonkeyPatch) -> None:
    entry_points.install(
        monkeypatch,
        named=f"{__name__}:NamedParser",
        misnamed=f"{__name__}:MisnamedParser",
        broken="tests.no_such_module:Parser",
    )


def test_built_in_parsers_are_registered() -> None:
    assert set(available_parsers()) == {
        "flowrep",
        "python_function",
        "python_workflow_definition",
    }


def test_load_parser_returns_an_instance_of_the_registered_parser() -> None:
    parser = load_parser("flowrep")

    assert isinstance(parser, FlowrepParser)
    assert parser.name == "flowrep"


@pytest.mark.usefixtures("fake_entry_points")
def test_unknown_parser_lists_the_available_ones() -> None:
    with pytest.raises(
        ParserLoadError,
        match=r"unknown parser 'nope'; available parsers: broken, misnamed, named",
    ):
        load_parser("nope")


@pytest.mark.usefixtures("fake_entry_points")
def test_unloadable_parser_reports_why() -> None:
    with pytest.raises(
        ParserLoadError,
        match=r"parser 'broken' is installed but cannot be loaded: "
        r"No module named 'tests.no_such_module'",
    ):
        load_parser("broken")


@pytest.mark.usefixtures("fake_entry_points")
def test_entry_point_name_must_match_the_parser_name() -> None:
    with pytest.raises(ParserLoadError, match=r"'misnamed'.*'something_else'"):
        load_parser("misnamed")


@pytest.mark.usefixtures("fake_entry_points")
def test_entry_point_names_a_zero_argument_callable() -> None:
    assert isinstance(load_parser("named"), NamedParser)
