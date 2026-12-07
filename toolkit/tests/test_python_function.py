import inspect
from typing import Any

import pytest
from sim_atlas_models import ArtifactType, NodeRequest, PackageRef

from sim_atlas_toolkit.context import ParseContext
from sim_atlas_toolkit.parsers import python_function
from sim_atlas_toolkit.parsers.python_function import PythonFunctionParser
from sim_atlas_toolkit.pipeline import GroupResult, run_pipeline
from sim_atlas_toolkit.settings import ToolkitSettings

from .mock_api import MockNodeStore


async def parse(ctx: ParseContext, obj: Any) -> GroupResult:
    """Store *obj* through the pipeline with only this parser."""
    result = await run_pipeline({"mod": [obj]}, [PythonFunctionParser()], ctx)
    return result["mod"]


def _stub_provenance(*refs: PackageRef):
    """Replace the real environment lookup with fixed packages."""

    def apply(metadata: NodeRequest, _module_name: str | None) -> None:
        metadata.packages = list(refs)

    return apply


def simple(x: int, y: float) -> str:
    """A simple function.

    Parameters
    ----------
    x : int
        The first value.
    y : float
        The second value.

    Returns
    -------
    str
        The sum of ``x`` and ``y`` converted to a string.
    """
    return str(x + y)


async def test_parse_simple_function() -> None:
    # Parse the function
    store = MockNodeStore()
    result = await parse(ParseContext(ToolkitSettings(embed=False), store), simple)
    assert result == GroupResult(created=1, existing=0, errors=0, unparsed=0)
    assert len(store.uploaded) == 1
    node = store.uploaded[0]

    assert node.artifact_type == ArtifactType.FUNCTION

    assert node.name == "tests.test_python_function.simple"
    # enrich_from_docstring parsed the existing NumPy docstring.
    assert node.brief_description == "A simple function."
    assert node.inputs[0].description == "The first value."


def _double(z: int) -> int:
    return z * 2


def calls_helper(x: int) -> int:
    """Calls a module-level helper.

    Parameters
    ----------
    x : int
        The value to double.
    """
    return _double(x)


def references_missing_name(x: int) -> int:
    """Uses a name that resolves to nothing.

    Parameters
    ----------
    x : int
        The value to offset.
    """
    return x + undefined_global  # noqa: F821  # pyright: ignore[reportUndefinedVariable, reportUnknownVariableType] -- deliberately unresolved, to exercise the extractor's fallback


async def test_parse_self_contained_source_inlines_helper():
    store = MockNodeStore()
    settings = ToolkitSettings(self_contained_source=True)

    await parse(ParseContext(settings, store), calls_helper)

    artifact = store.uploaded[0]
    assert "def _double" in artifact.source_code
    assert "def calls_helper" in artifact.source_code
    # Docstring generation still ran off the plain (non-inlined) source.
    assert artifact.brief_description == "Calls a module-level helper."


async def test_parse_self_contained_source_falls_back_when_incomplete():
    store = MockNodeStore()
    settings = ToolkitSettings(self_contained_source=True)

    await parse(ParseContext(settings, store), references_missing_name)

    artifact = store.uploaded[0]
    # Falls back to the plain function source rather than emitting incomplete code.
    assert artifact.source_code == inspect.getsource(references_missing_name)


async def test_parse_attaches_package_provenance(monkeypatch: pytest.MonkeyPatch):
    """The parser records which distribution the function came from."""
    ref = PackageRef(
        ecosystem="conda", name="demo", version="1.0", channel="conda-forge"
    )
    monkeypatch.setattr(
        python_function, "apply_provenance", _stub_provenance(ref), raising=True
    )
    store = MockNodeStore()

    await parse(ParseContext(ToolkitSettings(), store), simple)

    assert store.uploaded[0].packages == [ref]
