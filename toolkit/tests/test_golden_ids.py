"""Golden node ids: a node's id is the sha256 of its source (ADR-0005).

A changed id makes every existing server re-ingest the node as a new one, so
each fixture's ids are pinned as literals. They were recorded when the legacy
parsers were deleted (#227), after parity tests had shown that the two-phase
parsers produce the legacy ids. The ids hash the fixtures' source: editing a
fixture below, or in a module it is imported from, changes them.
"""

import importlib
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from sim_atlas_toolkit.context import ParseContext
from sim_atlas_toolkit.parsers.flowrep_parser import FlowrepParser
from sim_atlas_toolkit.parsers.python_function import PythonFunctionParser
from sim_atlas_toolkit.parsers.python_workflow_definition import (
    PythonWorkflowDefinitionParser,
)
from sim_atlas_toolkit.pipeline import run_pipeline
from sim_atlas_toolkit.plugin import Parser
from sim_atlas_toolkit.settings import ToolkitSettings

from .mock_api import MockNodeStore
from .test_flowrep import (
    kinetic_energy,
    linear,
    outer,
    reused_twice,
    undecorated_add,
)
from .test_flowrep_dataclass import Point, x_of
from .test_flowrep_parser import run_linear


def documented(x: int, y: float = 1.0) -> str:
    """Add two numbers.

    Parameters
    ----------
    x : int
        The first value.
    y : float
        The second value.

    Returns
    -------
    str
        The sum as a string.
    """
    return str(x + y)


def undocumented(z: int) -> int:
    return z * 2


def _indented() -> Callable[[int], int]:
    # Defined one level deep: its source is indented, which the hash ignores
    # (dedent) but the stored source keeps.
    def inner(a: int) -> int:
        """Return *a*."""
        return a

    return inner


def _pwd_workflow() -> Any:
    models = pytest.importorskip("python_workflow_definition.models")
    return models.PythonWorkflowDefinitionWorkflow.model_validate(
        {
            "version": "0.1.0",
            "nodes": [
                {"id": 0, "type": "input", "name": "a", "value": 1},
                {"id": 1, "type": "function", "value": "tests.mod.double"},
                {"id": 2, "type": "output", "name": "result"},
            ],
            "edges": [
                {"source": 0, "sourcePort": None, "target": 1, "targetPort": "x"},
                {"source": 1, "sourcePort": None, "target": 2, "targetPort": None},
            ],
        }
    )


DUMMY_MODULE_SRC = Path(__file__).parents[2] / "e2e" / "dummy_module" / "src"


def _dummy_module_flowrep(name: str) -> Any:
    """*name* from the e2e ``dummy_module.flowrep``, which ``scripts/seed``
    uploads; it is not installed in the toolkit environment, so it is
    imported from source."""
    if str(DUMMY_MODULE_SRC) not in sys.path:
        sys.path.insert(0, str(DUMMY_MODULE_SRC))
    return getattr(importlib.import_module("dummy_module.flowrep"), name)


CASES: list[tuple[str, Callable[[], Parser], Callable[[], Any], dict[str, str]]] = [
    (
        "function",
        PythonFunctionParser,
        lambda: documented,
        {
            "tests.test_golden_ids.documented": "e82c25bca751ce2099813be09c636098be83afb86ae7bf7145fd444151db1281",
        },
    ),
    (
        "undocumented",
        PythonFunctionParser,
        lambda: undocumented,
        {
            "tests.test_golden_ids.undocumented": "58e30fa936c0ff9da8be4389f68d528954b6aae49538ab50f5eb91d058c51e6e",
        },
    ),
    (
        "indented",
        PythonFunctionParser,
        _indented,
        {
            "tests.test_golden_ids._indented.<locals>.inner": "fc1b92e97b014f0fa868d46af6f0f1bc488c1e33c98d55247149cea54b3db705",
        },
    ),
    (
        "builtin",
        PythonFunctionParser,
        lambda: len,
        {
            "builtins.len": "b1c61f300b595f8b7e028c40c2b9d718333ae8e9eef62ee3529eee1e33b0ef41",
        },
    ),
    (
        "pwd",
        PythonWorkflowDefinitionParser,
        _pwd_workflow,
        {
            "python_workflow_definition_workflow": "c2be1f4c08979510073b85ad52661edaa86408d329452e564bbbc48e0a523ff8",
        },
    ),
    (
        "flowrep_atomic",
        FlowrepParser,
        lambda: kinetic_energy,
        {
            "tests.test_flowrep.kinetic_energy": "25ec508a6e56e8813c6c097c984e72c8c7190e0b5312a370baaaeb09a036d14f",
        },
    ),
    (
        "flowrep_plain_function",
        FlowrepParser,
        lambda: undecorated_add,
        {
            "tests.test_flowrep.undecorated_add": "680fc21badf62b718ac72d9e3304b43ccdcf08d2118c9e1b55295b617e03d3f1",
        },
    ),
    (
        "flowrep_dataclass",
        FlowrepParser,
        lambda: Point,
        {
            "tests.test_flowrep_dataclass.Point": "73e2f4c370ea883c30935f0f707b9b33a59fe070286f0c1f811b08c8c3ab3f16",
        },
    ),
    (
        "flowrep_workflow",
        FlowrepParser,
        lambda: linear,
        {
            "tests.test_flowrep.mul": "f2e8ac4c735576b668740335ca494a4a29b146cc20b3fdd51ff798ae53d4786c",
            "tests.test_flowrep.add": "d3986e7f58560a6f730d8cf450630749a04bda9d8ec6c4709aabfd0c5a44222f",
            "tests.test_flowrep.linear": "0d5276c40c48caabd47328e0829a65b946569ef8ad6f2fcf802680331dc3771a",
        },
    ),
    (
        "flowrep_nested_workflow",
        FlowrepParser,
        lambda: outer,
        {
            "tests.test_flowrep.mul": "f2e8ac4c735576b668740335ca494a4a29b146cc20b3fdd51ff798ae53d4786c",
            "tests.test_flowrep.add": "d3986e7f58560a6f730d8cf450630749a04bda9d8ec6c4709aabfd0c5a44222f",
            "tests.test_flowrep.linear": "0d5276c40c48caabd47328e0829a65b946569ef8ad6f2fcf802680331dc3771a",
            "tests.test_flowrep.outer": "067d3fb564501d274b0dfb96e0dfbabd20571d07afba02510d7bb7388d286717",
        },
    ),
    (
        "flowrep_reused_child",
        FlowrepParser,
        lambda: reused_twice,
        {
            "tests.test_flowrep.mul": "f2e8ac4c735576b668740335ca494a4a29b146cc20b3fdd51ff798ae53d4786c",
            "tests.test_flowrep.reused_twice": "2f71ab1db8fe812054981f01cc6a326052a12de0e06cc5e9798635067dbbe089",
        },
    ),
    (
        "flowrep_constant",
        FlowrepParser,
        lambda: x_of,
        {
            "tests.test_flowrep_dataclass.Point": "73e2f4c370ea883c30935f0f707b9b33a59fe070286f0c1f811b08c8c3ab3f16",
            "flowrep.std.get_attr": "92c14355fcc74b7098be852dca0cd33a5214f868250fda5e2eca870997cb0d90",
            "tests.test_flowrep_dataclass.x_of": "77494ba8b0155fdad82a96a4db0fb87422c6d137068f41c11c015d7bb958934c",
        },
    ),
    (
        "dummy_module_atomic",
        FlowrepParser,
        lambda: _dummy_module_flowrep("add"),
        {
            "dummy_module.flowrep.add": "be47e7b8cc94ae42c64ade731c6dd806be77a9a0f8033bd3d3be4231e8cab2ce",
        },
    ),
    (
        "dummy_module_workflow",
        FlowrepParser,
        lambda: _dummy_module_flowrep("linear"),
        {
            "dummy_module.flowrep.mul": "71af747c1d3e76b20fec5f48e93282b8e987b92984b99ce4544ec9644e224b63",
            "dummy_module.flowrep.add": "be47e7b8cc94ae42c64ade731c6dd806be77a9a0f8033bd3d3be4231e8cab2ce",
            "dummy_module.flowrep.linear": "889bfaeb33f6cc82c791ddc46d93c38b11aa7d51255be4f78f7352dafd59c7fc",
        },
    ),
    (
        "flowrep_run",
        FlowrepParser,
        lambda: run_linear(2.0),
        {
            "tests.test_flowrep.mul": "f2e8ac4c735576b668740335ca494a4a29b146cc20b3fdd51ff798ae53d4786c",
            "tests.test_flowrep.add": "d3986e7f58560a6f730d8cf450630749a04bda9d8ec6c4709aabfd0c5a44222f",
            "tests.test_flowrep.linear": "0d5276c40c48caabd47328e0829a65b946569ef8ad6f2fcf802680331dc3771a",
        },
    ),
    (
        "dummy_module_run",
        FlowrepParser,
        lambda: _dummy_module_flowrep("run_1"),
        {
            "dummy_module.flowrep.mul": "71af747c1d3e76b20fec5f48e93282b8e987b92984b99ce4544ec9644e224b63",
            "dummy_module.flowrep.add": "be47e7b8cc94ae42c64ade731c6dd806be77a9a0f8033bd3d3be4231e8cab2ce",
            "dummy_module.flowrep.linear": "889bfaeb33f6cc82c791ddc46d93c38b11aa7d51255be4f78f7352dafd59c7fc",
        },
    ),
]
"""Case id, parser, fixture, and the id of every node it uploads, by name."""


@pytest.mark.parametrize(
    ("parser", "make", "expected"), [c[1:] for c in CASES], ids=[c[0] for c in CASES]
)
async def test_node_ids_are_unchanged(
    parser: Callable[[], Parser], make: Callable[[], Any], expected: dict[str, str]
) -> None:
    store = MockNodeStore()

    await run_pipeline(
        {"mod": [make()]},
        [parser()],
        ParseContext(ToolkitSettings(embed=False), store),
    )

    assert {n.name: n.id for n in store.uploaded} == expected


PARSERS = [FlowrepParser, PythonFunctionParser, PythonWorkflowDefinitionParser]


@pytest.mark.parametrize("parser", PARSERS, ids=[p.name for p in PARSERS])
@pytest.mark.parametrize("obj", [42, "text", None, object()], ids=repr)
def test_parsers_decline_foreign_objects(
    parser: Callable[[], Parser], obj: Any
) -> None:
    assert parser().identify(obj) is None
