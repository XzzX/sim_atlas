"""``FlowrepParser`` driven through ``run_pipeline`` (ADR-0025, #224)."""

import json
import logging
from typing import Any

import flowrep as fr
import pytest
from sim_atlas_models import (
    ExecutionResultRequest,
    ExecutionResultResponse,
    NodeRequest,
    WfFunctionNode,
)

from sim_atlas_toolkit.context import ParseContext
from sim_atlas_toolkit.parsers import flowrep_parser
from sim_atlas_toolkit.parsers.flowrep_parser import FlowrepParser
from sim_atlas_toolkit.parsers.python_function import PythonFunctionParser
from sim_atlas_toolkit.pipeline import GroupResult, run_pipeline
from sim_atlas_toolkit.plugin import Parser
from sim_atlas_toolkit.settings import ToolkitSettings

from .mock_api import MockNodeStore
from .test_flowrep import linear, mul, undecorated_add, unsupported_varargs

MODULE = f"{__package__}.test_flowrep"


def _ctx(store: MockNodeStore) -> ParseContext:
    return ParseContext(ToolkitSettings(embed=False), store)


async def _run(
    store: MockNodeStore, *objs: Any, parsers: list[Parser] | None = None
) -> GroupResult:
    result = await run_pipeline(
        {"mod": list(objs)}, parsers or [FlowrepParser()], _ctx(store)
    )
    return result["mod"]


def _by_import(store: MockNodeStore) -> dict[str | None, NodeRequest]:
    return {n.python_import: n for n in store.uploaded}


async def test_workflow_references_its_children_by_id() -> None:
    store = MockNodeStore()

    result = await _run(store, linear)

    nodes = _by_import(store)
    workflow = nodes[f"{MODULE}.linear"]
    mul_id = nodes[f"{MODULE}.mul"].id
    add_id = nodes[f"{MODULE}.add"].id
    assert [(r.label, r.id) for r in workflow.uses] == [
        ("mul_0", mul_id),
        ("add_0", add_id),
    ]
    assert workflow.wf_definition is not None
    assert {
        n.node_id: n.atlas_id
        for n in workflow.wf_definition.nodes
        if isinstance(n, WfFunctionNode)
    } == {"mul_0": mul_id, "add_0": add_id}
    assert result == GroupResult(created=3, existing=0, errors=0, unparsed=0)


async def test_stored_child_is_referenced_but_not_uploaded_again() -> None:
    store = MockNodeStore()
    await _run(store, mul)
    [stored_mul] = store.uploaded
    store.uploaded.clear()

    result = await _run(store, linear)

    assert set(_by_import(store)) == {f"{MODULE}.add", f"{MODULE}.linear"}
    workflow = _by_import(store)[f"{MODULE}.linear"]
    assert workflow.uses[0].id == stored_mul.id
    assert result == GroupResult(created=2, existing=1, errors=0, unparsed=0)


async def test_stored_workflows_children_are_not_visited() -> None:
    store = MockNodeStore()
    await _run(store, linear)
    workflow_id = _by_import(store)[f"{MODULE}.linear"].id
    store.uploaded.clear()
    store.existing_ids_calls.clear()

    result = await _run(store, linear)

    assert store.uploaded == []
    assert store.existing_ids_calls == [{workflow_id}]
    assert result == GroupResult(created=0, existing=1, errors=0, unparsed=0)


def run_linear(x: float) -> Any:
    """A ``DagData`` run of ``linear``."""
    # flowrep.tools is untyped, and @fr.workflow attaches ``flowrep_recipe``
    # at runtime, which pyright cannot see.
    return fr.tools.run_recipe(  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
        linear.flowrep_recipe,  # pyright: ignore[reportFunctionMemberAccess]
        x=x,
        slope=3.0,
        intercept=1.0,
    )


class _OrderCheckingStore(MockNodeStore):
    """Fails an execution result whose workflow is not stored yet."""

    async def create_execution_result(
        self, execution_result: ExecutionResultRequest
    ) -> ExecutionResultResponse:
        assert await self.read_node(execution_result.artifact_id) is not None
        return await super().create_execution_result(execution_result)


async def test_run_stores_one_result_for_its_workflow_after_the_workflow() -> None:
    store = _OrderCheckingStore()

    result = await _run(store, run_linear(2.0))

    [execution_result] = store.uploaded_execution_results
    assert execution_result.artifact_id == _by_import(store)[f"{MODULE}.linear"].id
    assert {io.label: io.value for io in execution_result.inputs} == {
        "x": 2.0,
        "slope": 3.0,
        "intercept": 1.0,
    }
    assert json.loads(execution_result.outputs) == {"result": 7.0}
    assert result == GroupResult(created=3, existing=0, errors=0, unparsed=0)


async def test_runs_of_one_workflow_share_its_node() -> None:
    store = MockNodeStore()

    result = await _run(store, run_linear(1.0), run_linear(2.0), linear)

    assert len(store.uploaded) == 3  # noqa: PLR2004  (mul, add, linear)
    workflow_id = _by_import(store)[f"{MODULE}.linear"].id
    assert [r.artifact_id for r in store.uploaded_execution_results] == [
        workflow_id,
        workflow_id,
    ]
    assert result == GroupResult(created=3, existing=0, errors=0, unparsed=0)


async def test_run_of_unimportable_workflow_stores_nothing(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def no_import(module: str, qualname: str | None) -> Any | None:
        return None

    monkeypatch.setattr(flowrep_parser, "try_import", no_import)
    store = MockNodeStore()

    with caplog.at_level(logging.WARNING):
        result = await _run(store, run_linear(2.0))

    assert store.uploaded == []
    assert store.uploaded_execution_results == []
    assert "result is not stored" in caplog.text
    assert result == GroupResult(created=0, existing=0, errors=0, unparsed=0)


@pytest.mark.parametrize(
    ("parsers", "keyword"),
    [
        ([FlowrepParser(), PythonFunctionParser()], "flowrep"),
        ([PythonFunctionParser(), FlowrepParser()], "python"),
    ],
    ids=["flowrep-first", "python-first"],
)
async def test_parser_order_decides_who_parses_plain_functions(
    parsers: list[Parser], keyword: str
) -> None:
    store = MockNodeStore()

    result = await _run(store, undecorated_add, parsers=parsers)

    [node] = store.uploaded
    assert node.keywords == [keyword]
    assert result == GroupResult(created=1, existing=0, errors=0, unparsed=0)


async def test_function_flowrep_declines_falls_through_to_the_next_parser() -> None:
    store = MockNodeStore()

    result = await _run(
        store,
        unsupported_varargs,
        parsers=[FlowrepParser(), PythonFunctionParser()],
    )

    [node] = store.uploaded
    assert node.keywords == ["python"]
    assert result == GroupResult(created=1, existing=0, errors=0, unparsed=0)
