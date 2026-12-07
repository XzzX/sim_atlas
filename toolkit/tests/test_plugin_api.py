"""The built-in parsers use only the public plugin API (ADR-0026, #228)."""

import ast
import asyncio
import importlib.util
from pathlib import Path

import pytest

from sim_atlas_toolkit import plugin
from sim_atlas_toolkit.context import ParseContext
from sim_atlas_toolkit.parser_registry import available_parsers
from sim_atlas_toolkit.pipeline import GroupResult, run_pipeline
from sim_atlas_toolkit.settings import ToolkitSettings
from sim_atlas_toolkit.testing import check_parser

from . import e2e_fixture
from .mock_api import MockNodeStore

BUILT_IN_MODULES = sorted(
    {
        ep.module
        for ep in available_parsers().values()
        if ep.module.startswith("sim_atlas_toolkit.")
    }
)


def _toolkit_imports(module: str) -> set[str]:
    spec = importlib.util.find_spec(module)
    assert spec is not None
    assert spec.origin is not None
    tree = ast.parse(Path(spec.origin).read_text())
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
        elif isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
    return {name for name in imported if name.startswith("sim_atlas_toolkit")}


def test_every_built_in_parser_module_is_checked() -> None:
    assert BUILT_IN_MODULES == [
        "sim_atlas_toolkit.parsers.flowrep_parser",
        "sim_atlas_toolkit.parsers.python_function",
        "sim_atlas_toolkit.parsers.python_workflow_definition",
    ]


@pytest.mark.parametrize("module", BUILT_IN_MODULES)
def test_built_in_parser_imports_only_the_plugin_api(module: str) -> None:
    assert _toolkit_imports(module) <= {"sim_atlas_toolkit.plugin"}


def test_plugin_api_exports_everything_it_names() -> None:
    assert all(hasattr(plugin, name) for name in plugin.__all__)


def test_out_of_tree_plugin_built_on_the_plugin_api_alone() -> None:
    """``dummy_module``'s own parser, registered through its own entry point
    when installed (see ``scripts/seed``), passes the contract checker and
    uploads its node."""
    formulas = e2e_fixture.load("formulas")
    parser = e2e_fixture.load("plugin").FormulaParser()
    store = MockNodeStore()

    check_parser(parser, formulas.kinetic_energy)
    result = asyncio.run(
        run_pipeline(
            {"mod": [formulas.kinetic_energy]},
            [parser],
            ParseContext(ToolkitSettings(embed=False), store),
        )
    )

    [node] = store.uploaded
    assert node.name == "dummy_module.formulas.kinetic_energy"
    assert node.keywords == ["formula"]
    assert [(a.label, a.datatype) for a in node.inputs] == [
        ("mass", "float"),
        ("velocity", "float"),
    ]
    assert result["mod"] == GroupResult(created=1, existing=0, errors=0, unparsed=0)
    assert _toolkit_imports("dummy_module.plugin") == {"sim_atlas_toolkit.plugin"}
