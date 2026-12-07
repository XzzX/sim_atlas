"""The two-phase parsers store exactly what their legacy ``parse`` stores.

Each fixture object is uploaded once through the legacy ``parse`` and once
through ``run_pipeline`` with the new parser, each into its own store. The
identified ids and every uploaded request must match. (#227 turns these into
golden values when the legacy code is deleted.)
"""

import importlib
import sys
import textwrap
from collections.abc import Awaitable, Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sim_atlas_models import NodeRequest

from sim_atlas_toolkit.context import ParseContext
from sim_atlas_toolkit.node_store import NodeResult
from sim_atlas_toolkit.parsers import (
    flowrep_parser,
    python_function,
    python_workflow_definition,
)
from sim_atlas_toolkit.pipeline import GroupResult, run_pipeline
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

LegacyParse = Callable[[ParseContext, Any], Awaitable[list[NodeResult]]]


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


CASES: list[tuple[str, LegacyParse, Callable[[], Parser], Callable[[], Any]]] = [
    (
        "function",
        python_function.parse,
        python_function.PythonFunctionParser,
        lambda: documented,
    ),
    (
        "undocumented",
        python_function.parse,
        python_function.PythonFunctionParser,
        lambda: undocumented,
    ),
    (
        "indented",
        python_function.parse,
        python_function.PythonFunctionParser,
        _indented,
    ),
    (
        "builtin",
        python_function.parse,
        python_function.PythonFunctionParser,
        lambda: len,
    ),
    (
        "pwd",
        python_workflow_definition.parse,
        python_workflow_definition.PythonWorkflowDefinitionParser,
        _pwd_workflow,
    ),
    (
        "flowrep_atomic",
        flowrep_parser.parse,
        flowrep_parser.FlowrepParser,
        lambda: kinetic_energy,
    ),
    (
        "flowrep_plain_function",
        flowrep_parser.parse,
        flowrep_parser.FlowrepParser,
        lambda: undecorated_add,
    ),
    (
        "flowrep_dataclass",
        flowrep_parser.parse,
        flowrep_parser.FlowrepParser,
        lambda: Point,
    ),
    (
        "flowrep_workflow",
        flowrep_parser.parse,
        flowrep_parser.FlowrepParser,
        lambda: linear,
    ),
    (
        "flowrep_nested_workflow",
        flowrep_parser.parse,
        flowrep_parser.FlowrepParser,
        lambda: outer,
    ),
    (
        "flowrep_reused_child",
        flowrep_parser.parse,
        flowrep_parser.FlowrepParser,
        lambda: reused_twice,
    ),
    (
        "flowrep_constant",
        flowrep_parser.parse,
        flowrep_parser.FlowrepParser,
        lambda: x_of,
    ),
    (
        "dummy_module_atomic",
        flowrep_parser.parse,
        flowrep_parser.FlowrepParser,
        lambda: _dummy_module_flowrep("add"),
    ),
    (
        "dummy_module_workflow",
        flowrep_parser.parse,
        flowrep_parser.FlowrepParser,
        lambda: _dummy_module_flowrep("linear"),
    ),
]

SETTINGS = {
    "plain": ToolkitSettings(embed=False),
    "llm+self-contained": ToolkitSettings(
        embed=False,
        llm_docstrings="missing",
        llm_url="http://llm",
        llm_key="k",
        llm_model="m",
        self_contained_source=True,
    ),
}


@pytest.fixture(autouse=True)
def _fake_llm(monkeypatch: pytest.MonkeyPatch) -> None:
    """A deterministic LLM, so both paths get the same generated docstring."""
    openai = pytest.importorskip("openai")

    class _Completions:
        async def create(self, **kwargs: Any) -> SimpleNamespace:
            content = textwrap.dedent(
                """\
                Do the thing.

                Parameters
                ----------
                z : int
                    Generated description.
                """
            )
            message = SimpleNamespace(content=content)
            return SimpleNamespace(choices=[SimpleNamespace(message=message)])

    class _AsyncOpenAI:
        def __init__(self, api_key: str, base_url: str) -> None:
            self.chat = SimpleNamespace(completions=_Completions())

    monkeypatch.setattr(openai, "AsyncOpenAI", _AsyncOpenAI)


def _dump(nodes: list[NodeRequest]) -> list[dict[str, Any]]:
    """Requests in id order: children are built concurrently by the pipeline
    but sequentially by the legacy ``parse``."""
    return sorted((n.model_dump(mode="json") for n in nodes), key=lambda n: n["id"])


@pytest.mark.parametrize("settings", SETTINGS.values(), ids=SETTINGS.keys())
@pytest.mark.parametrize(
    ("legacy", "new", "make"), [c[1:] for c in CASES], ids=[c[0] for c in CASES]
)
async def test_new_parser_stores_what_legacy_parse_stores(
    legacy: LegacyParse,
    new: Callable[[], Parser],
    make: Callable[[], Any],
    settings: ToolkitSettings,
) -> None:
    obj = make()
    legacy_store, new_store = MockNodeStore(), MockNodeStore()
    await legacy(ParseContext(settings, legacy_store), obj)
    parser = new()

    identity = parser.identify(obj)
    result = await run_pipeline(
        {"mod": [obj]}, [parser], ParseContext(settings, new_store)
    )

    # The legacy ``parse`` uploads an object's children before the object.
    assert identity is not None
    assert identity.node_id == legacy_store.uploaded[-1].id
    assert _dump(new_store.uploaded) == _dump(legacy_store.uploaded)
    created = len({n.id for n in legacy_store.uploaded})
    assert result["mod"] == GroupResult(
        created=created, existing=0, errors=0, unparsed=0
    )


@pytest.mark.parametrize(
    "new",
    [c[2] for c in CASES],
    ids=[c[0] for c in CASES],
)
@pytest.mark.parametrize("obj", [42, "text", None, object()], ids=repr)
def test_parsers_decline_foreign_objects(new: Callable[[], Parser], obj: Any) -> None:
    assert new().identify(obj) is None


RUNS: dict[str, Callable[[], Any]] = {
    "flowrep_run": lambda: run_linear(2.0),
    "dummy_module_run": lambda: _dummy_module_flowrep("run_1"),
}


@pytest.mark.parametrize("settings", SETTINGS.values(), ids=SETTINGS.keys())
@pytest.mark.parametrize("make", RUNS.values(), ids=RUNS.keys())
async def test_flowrep_run_stores_what_legacy_parse_stores(
    make: Callable[[], Any], settings: ToolkitSettings
) -> None:
    run = make()
    legacy_store, new_store = MockNodeStore(), MockNodeStore()
    await flowrep_parser.parse(ParseContext(settings, legacy_store), run)

    result = await run_pipeline(
        {"mod": [run]},
        [flowrep_parser.FlowrepParser()],
        ParseContext(settings, new_store),
    )

    assert _dump(new_store.uploaded) == _dump(legacy_store.uploaded)
    assert [r.model_dump() for r in new_store.uploaded_execution_results] == [
        r.model_dump() for r in legacy_store.uploaded_execution_results
    ]
    # The run is a container: only the workflow and its two children count.
    assert result["mod"] == GroupResult(created=3, existing=0, errors=0, unparsed=0)
