"""``check_parser``: the contract checker plugin authors call in their tests."""

import itertools
from collections.abc import Mapping
from typing import Any

import pytest
from sim_atlas_models import (
    AnnotationResponse,
    ArtifactType,
    NodeRequest,
)

from sim_atlas_toolkit.parsers.flowrep_parser import FlowrepParser
from sim_atlas_toolkit.parsers.python_function import PythonFunctionParser
from sim_atlas_toolkit.parsers.python_workflow_definition import (
    PythonWorkflowDefinitionParser,
)
from sim_atlas_toolkit.plugin import (
    Description,
    Enrichment,
    Identity,
    NodeDraft,
    Parser,
    ResolvedChild,
    content_hash,
)
from sim_atlas_toolkit.testing import check_parser

from .test_flowrep import linear
from .test_flowrep_parser import run_linear

# Reuse the golden-id fixtures; _pwd_workflow is module-private there.
from .test_golden_ids import (
    _pwd_workflow,  # pyright: ignore[reportPrivateUsage]
    documented,
)


class Thing:
    def __init__(self, source: str) -> None:
        self.source = source


def _request(node_id: str | None, **overrides: Any) -> NodeRequest:
    fields: dict[str, Any] = {
        "id": node_id,
        "hash": node_id,
        "artifact_type": ArtifactType.FUNCTION,
        "name": "thing",
        "category": "test",
        "keywords": [],
        "source_code": "src",
        "docstring": "",
        "inputs": [],
        "outputs": [],
    }
    return NodeRequest.model_construct(**(fields | overrides))


class GoodParser:
    name = "good"

    def identify(self, obj: Any) -> Identity | None:
        if not isinstance(obj, Thing):
            return None
        return Identity(node_id=content_hash(obj.source))

    def describe(
        self, obj: Any, identity: Identity, children: Mapping[str, ResolvedChild]
    ) -> Description:
        return Description(node=NodeDraft(_request(identity.node_id), Enrichment.NONE))


class UnstableParser(GoodParser):
    """Hashes something that changes between calls."""

    def __init__(self) -> None:
        self._calls = itertools.count()

    def identify(self, obj: Any) -> Identity | None:
        return Identity(node_id=content_hash(f"{obj.source}{next(self._calls)}"))


class MislabellingParser(GoodParser):
    def describe(
        self, obj: Any, identity: Identity, children: Mapping[str, ResolvedChild]
    ) -> Description:
        return Description(node=NodeDraft(_request("other-id"), Enrichment.NONE))


class ContainerWithNodeParser(GoodParser):
    def identify(self, obj: Any) -> Identity | None:
        return Identity(node_id=None)

    def describe(
        self, obj: Any, identity: Identity, children: Mapping[str, ResolvedChild]
    ) -> Description:
        return Description(node=NodeDraft(_request("some-id"), Enrichment.NONE))


class LeakyParser(GoodParser):
    """Copies a stored node's port, with its server-derived ``connections``."""

    def describe(
        self, obj: Any, identity: Identity, children: Mapping[str, ResolvedChild]
    ) -> Description:
        port = AnnotationResponse(label="x", connections=[])
        request = _request(identity.node_id, inputs=[port])
        return Description(node=NodeDraft(request, Enrichment.NONE))


def test_a_conforming_parser_passes_and_returns_its_description() -> None:
    description = check_parser(GoodParser(), Thing("a"))

    assert description.node is not None
    assert description.node.request.id == content_hash("a")


def test_a_parser_must_identify_the_object() -> None:
    with pytest.raises(AssertionError, match="does not identify"):
        check_parser(GoodParser(), 42)


def test_identify_must_be_deterministic() -> None:
    with pytest.raises(AssertionError, match="not deterministic"):
        check_parser(UnstableParser(), Thing("a"))


def test_the_described_id_must_be_the_identified_one() -> None:
    with pytest.raises(AssertionError, match="other-id"):
        check_parser(MislabellingParser(), Thing("a"))


def test_a_container_describes_no_node() -> None:
    with pytest.raises(AssertionError, match="container"):
        check_parser(ContainerWithNodeParser(), Thing("a"))


def test_the_draft_must_validate_as_a_request() -> None:
    with pytest.raises(AssertionError, match="connections"):
        check_parser(LeakyParser(), Thing("a"))


@pytest.mark.parametrize(
    ("parser", "make"),
    [
        (PythonFunctionParser(), lambda: documented),
        (PythonWorkflowDefinitionParser(), _pwd_workflow),
        (FlowrepParser(), lambda: linear),
        (FlowrepParser(), lambda: run_linear(2.0)),
    ],
    ids=["python_function", "python_workflow_definition", "flowrep", "flowrep_run"],
)
def test_built_in_parsers_pass(parser: Parser, make: Any) -> None:
    check_parser(parser, make())
