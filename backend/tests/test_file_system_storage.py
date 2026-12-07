"""Contract tests for FileSystemStorage."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from sim_atlas_models import (
    Annotation,
    AnnotationResponse,
    ArtifactType,
    IOValue,
    NodeResponse,
    ReferenceResponse,
    WfDefinition,
    WfEdge,
    WfFunctionNode,
)

import sim_atlas.storage.file_system_storage as fss
from sim_atlas.domain.records import ExecutionResultMetadata, NodeMetadata
from sim_atlas.search.embedding import EmbeddingConfig
from sim_atlas.search.queries import Filter, ScoredSearchResponse
from sim_atlas.storage.file_system_storage import FileSystemStorage
from sim_atlas.storage.storage_interface import (
    NodeAlreadyExistsError,
    NodeDuplicateError,
)

from .test_storage_interface import StorageContractTests, make_node, make_workflow


class TestFileSystemStorage(StorageContractTests):
    """Run the full StorageInterface contract against FileSystemStorage."""

    @pytest.fixture
    def storage(self) -> FileSystemStorage:
        s = FileSystemStorage(path=None)
        return s


# Storage only needs *a* config to run the semantic leg; `create_embedding` is
# stubbed in every test, so the provider package need not be installed.
_EMBEDDING = EmbeddingConfig("fastembed")


def test_search_hybrid_falls_back_to_keyword_without_embeddings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With no embedding provider, search_hybrid must keyword-search, never embed."""
    storage = FileSystemStorage(path=None)
    storage.create_node(make_node(name="special_fn", python_import="lib.special_fn"))

    async def _boom(*_args: Any, **_kwargs: Any) -> np.ndarray:
        raise AssertionError("create_embedding must not be called")

    monkeypatch.setattr(fss, "create_embedding", _boom)

    response = asyncio.run(storage.search_hybrid("special_fn"))
    names = [item.node.name for item in response.results.data]
    assert "special_fn" in names


def test_search_hybrid_without_embeddings_matches_a_sentence_shaped_query(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The keyword-only path must serve the full sentences the MCP tools ask for.

    Whole-query substring matching returned nothing here, which left a
    zero-config deployment with a catalog its agent could never see.
    """
    storage = FileSystemStorage(path=None)
    storage.create_node(
        make_node(
            name="gradient_on_mesh",
            python_import="mylib.mesh.gradient_on_mesh",
            brief_description="Gradient of a scalar field on an unstructured mesh.",
            source_code="def gradient_on_mesh(): pass",
        )
    )
    storage.create_node(
        make_node(
            name="get_temperature",
            python_import="ase.md.get_temperature",
            brief_description="Instantaneous temperature of an atomic structure.",
            source_code="def get_temperature(): pass",
        )
    )

    async def _boom(*_args: Any, **_kwargs: Any) -> np.ndarray:
        raise AssertionError("create_embedding must not be called")

    monkeypatch.setattr(fss, "create_embedding", _boom)

    response = asyncio.run(
        storage.search_hybrid(
            "compute the gradient of a temperature field on an unstructured mesh"
        )
    )

    assert [item.node.name for item in response.results.data][0] == "gradient_on_mesh"


def test_search_hybrid_without_embeddings_fuses_the_substring_leg(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A mid-token fragment only the substring leg can find still surfaces."""
    storage = FileSystemStorage(path=None)
    storage.create_node(
        make_node(
            name="buildmggrainboundary",
            python_import="lib.buildmggrainboundary",
            source_code="def a(): pass",
        )
    )
    storage.create_node(make_node(name="unrelated", source_code="def b(): pass"))

    assert storage.search("grain").results.total_items == 0
    response = asyncio.run(storage.search_hybrid("grain"))
    assert [i.node.name for i in response.results.data] == ["buildmggrainboundary"]


def test_search_hybrid_prefers_a_node_several_legs_agree_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Lexical and semantic agreement beats the semantic leg's top spot alone."""
    storage = FileSystemStorage(path=None, embedding_config=_EMBEDDING)
    storage.create_node(
        make_node(
            name="semantic_only",
            source_code="def a(): pass",
            embedding=np.array([1.0, 0.0, 0.0], dtype=np.float32),
        )
    )
    storage.create_node(
        make_node(
            name="get_temperature",
            source_code="def b(): pass",
            embedding=np.array([0.7, 0.7, 0.0], dtype=np.float32),
        )
    )

    monkeypatch.setattr(fss, "create_embedding", _embed_as([1.0, 0.0, 0.0]))

    response = asyncio.run(storage.search_hybrid("temperature"))
    assert [i.node.name for i in response.results.data] == [
        "get_temperature",
        "semantic_only",
    ]


def test_search_drop_unmatched_false_ranks_without_excluding() -> None:
    """A query must only order the filtered set, never shrink it.

    This is what find_by_signature needs: the annotation filters are the
    constraint, and a descriptive query is a tie-breaker on top of them.
    """
    storage = FileSystemStorage(path=None)
    storage.create_node(
        make_node(
            name="heat_capacity",
            source_code="def heat_capacity(): pass",
            outputs=[AnnotationResponse(label="c", datatype="float")],
        )
    )
    storage.create_node(
        make_node(
            name="lattice_constant",
            source_code="def lattice_constant(): pass",
            outputs=[AnnotationResponse(label="a", datatype="float")],
        )
    )
    float_outputs = Filter(datatypes=["float"], port_type="outputs")

    unqueried = storage.search(None, float_outputs)
    queried = storage.search(
        "the heat capacity of a solid", float_outputs, drop_unmatched=False
    )

    assert queried.results.total_items == unqueried.results.total_items == 2  # noqa: PLR2004
    assert queried.results.data[0].node.name == "heat_capacity"
    assert queried.results.data[1].score == 0.0


def test_search_hybrid_none_query_returns_filtered() -> None:
    """A missing query degrades to filter-only browse without touching embeddings."""
    storage = FileSystemStorage(path=None)
    storage.create_node(
        make_node(name="a", category="physics", source_code="def a(): pass")
    )
    storage.create_node(
        make_node(name="b", category="math", source_code="def b(): pass")
    )

    response = asyncio.run(storage.search_hybrid(None, Filter(category="physics")))
    names = [item.node.name for item in response.results.data]
    assert names == ["a"]


def test_used_by_shape_parity(monkeypatch: pytest.MonkeyPatch) -> None:
    """`used_by` is populated identically by the keyword and hybrid paths."""
    storage = FileSystemStorage(path=None, embedding_config=_EMBEDDING)
    fn = make_node(name="child_fn", source_code="def child_fn(): pass")
    storage.create_node(fn)
    wf = make_workflow(
        name="parent_wf", uses=[ReferenceResponse(label="child_fn", id=fn.id, count=1)]
    )
    storage.create_node(wf)

    keyword = storage.search("child_fn")
    kw_fn = next(
        i.node
        for i in keyword.results.data
        if i.node.artifact_type == ArtifactType.FUNCTION and i.node.name == "child_fn"
    )
    assert kw_fn.used_by is not None
    assert any(ref.id == wf.id for ref in kw_fn.used_by)
    assert next(ref for ref in kw_fn.used_by if ref.id == wf.id).artifact_type == (
        ArtifactType.WORKFLOW
    )

    async def _fake_embed(
        _config: EmbeddingConfig, documents: list[str], input_type: str = "document"
    ) -> np.ndarray:
        return np.ones((len(documents), 3))

    monkeypatch.setattr(fss, "create_embedding", _fake_embed)

    hybrid = asyncio.run(storage.search_hybrid("child_fn"))
    hy_fn = next(
        i.node
        for i in hybrid.results.data
        if i.node.artifact_type == ArtifactType.FUNCTION and i.node.name == "child_fn"
    )
    assert hy_fn.used_by is not None
    assert any(ref.id == wf.id for ref in hy_fn.used_by)


def test_used_by_count_reflects_usages_within_workflow() -> None:
    """`count` is how many times the function appears in that workflow's `uses`."""
    storage = FileSystemStorage(path=None)
    fn = make_node(name="child_fn", source_code="def child_fn(): pass")
    storage.create_node(fn)
    wf = make_workflow(
        name="parent_wf",
        uses=[
            ReferenceResponse(label="child_fn", id=fn.id, count=1),
            ReferenceResponse(label="child_fn", id=fn.id, count=1),
        ],
    )
    storage.create_node(wf)

    result = storage.search("child_fn")
    node = next(
        i.node
        for i in result.results.data
        if i.node.artifact_type == ArtifactType.FUNCTION and i.node.name == "child_fn"
    )
    assert node.used_by is not None
    ref = next(r for r in node.used_by if r.id == wf.id)
    assert ref.count == 2  # noqa: PLR2004
    assert ref.artifact_type == ArtifactType.WORKFLOW


def test_connections_lists_other_nodes_sorted_by_count() -> None:
    """`connections` lists the other nodes wired to a port, sorted by count."""
    storage = FileSystemStorage(path=None)
    fn_a = make_node(
        name="fn_a",
        source_code="def fn_a(): pass",
        outputs=[AnnotationResponse(label="out")],
    )
    fn_b = make_node(
        name="fn_b",
        source_code="def fn_b(): pass",
        inputs=[AnnotationResponse(label="in")],
    )
    fn_c = make_node(
        name="fn_c",
        source_code="def fn_c(): pass",
        inputs=[AnnotationResponse(label="in")],
    )
    storage.create_node(fn_a)
    storage.create_node(fn_b)
    storage.create_node(fn_c)

    def a_node(node_id: str) -> WfFunctionNode:
        return WfFunctionNode(
            node_id=node_id,
            atlas_id=fn_a.id,
            inputs=[],
            outputs=[Annotation(label="out")],
        )

    def sink_node(node_id: str, atlas_id: str) -> WfFunctionNode:
        return WfFunctionNode(
            node_id=node_id,
            atlas_id=atlas_id,
            inputs=[Annotation(label="in")],
            outputs=[],
        )

    wf1 = make_workflow(
        name="wf1",
        wf_definition=WfDefinition(
            nodes=[a_node("a1"), sink_node("b1", fn_b.id)],
            edges=[
                WfEdge(
                    source_node="a1",
                    source_port="out",
                    target_node="b1",
                    target_port="in",
                )
            ],
        ),
    )
    wf2 = make_workflow(
        name="wf2",
        wf_definition=WfDefinition(
            nodes=[a_node("a2"), sink_node("b2", fn_b.id), sink_node("c2", fn_c.id)],
            edges=[
                WfEdge(
                    source_node="a2",
                    source_port="out",
                    target_node="b2",
                    target_port="in",
                ),
                WfEdge(
                    source_node="a2",
                    source_port="out",
                    target_node="c2",
                    target_port="in",
                ),
            ],
        ),
    )
    storage.create_node(wf1)
    storage.create_node(wf2)

    result = storage.search("fn_a")
    node = next(
        i.node
        for i in result.results.data
        if i.node.artifact_type == ArtifactType.FUNCTION and i.node.name == "fn_a"
    )
    connections = node.outputs[0].connections
    assert connections is not None
    assert [(c.id, c.count) for c in connections] == [
        (fn_b.id, 2),
        (fn_c.id, 1),
    ]
    assert all(c.artifact_type == ArtifactType.FUNCTION for c in connections)


def test_read_node_populates_connections_and_used_by() -> None:
    """`read_node` (not just `search`) fills in `connections` and `used_by`."""
    storage = FileSystemStorage(path=None)
    fn_a = make_node(
        name="fn_a",
        source_code="def fn_a(): pass",
        outputs=[AnnotationResponse(label="out")],
    )
    fn_b = make_node(
        name="fn_b",
        source_code="def fn_b(): pass",
        inputs=[AnnotationResponse(label="in")],
    )
    storage.create_node(fn_a)
    storage.create_node(fn_b)

    wf = make_workflow(
        name="wf",
        uses=[ReferenceResponse(label="fn_a", id=fn_a.id, count=1)],
        wf_definition=WfDefinition(
            nodes=[
                WfFunctionNode(
                    node_id="a1",
                    atlas_id=fn_a.id,
                    inputs=[],
                    outputs=[Annotation(label="out")],
                ),
                WfFunctionNode(
                    node_id="b1",
                    atlas_id=fn_b.id,
                    inputs=[Annotation(label="in")],
                    outputs=[],
                ),
            ],
            edges=[
                WfEdge(
                    source_node="a1",
                    source_port="out",
                    target_node="b1",
                    target_port="in",
                )
            ],
        ),
    )
    storage.create_node(wf)

    node = storage.read_node(fn_a.id)
    assert node.artifact_type == ArtifactType.FUNCTION
    assert node.used_by is not None
    assert any(ref.id == wf.id for ref in node.used_by)

    connections = node.outputs[0].connections
    assert connections is not None
    assert [c.id for c in connections] == [fn_b.id]


def test_fill_connections_populates_workflow_ports() -> None:
    """A workflow's own ports get `connections` filled too, not just functions."""
    storage = FileSystemStorage(path=None)
    fn_sink = make_node(
        name="fn_sink",
        source_code="def fn_sink(): pass",
        inputs=[AnnotationResponse(label="in")],
    )
    storage.create_node(fn_sink)

    inner_wf = make_workflow(name="inner_wf", outputs=[AnnotationResponse(label="y")])
    storage.create_node(inner_wf)

    outer_wf = make_workflow(
        name="outer_wf",
        wf_definition=WfDefinition(
            nodes=[
                WfFunctionNode(
                    node_id="w1",
                    atlas_id=inner_wf.id,
                    inputs=[],
                    outputs=[Annotation(label="y")],
                ),
                WfFunctionNode(
                    node_id="s1",
                    atlas_id=fn_sink.id,
                    inputs=[Annotation(label="in")],
                    outputs=[],
                ),
            ],
            edges=[
                WfEdge(
                    source_node="w1",
                    source_port="y",
                    target_node="s1",
                    target_port="in",
                )
            ],
        ),
    )
    storage.create_node(outer_wf)

    node = storage.read_node(inner_wf.id)
    assert node.artifact_type == ArtifactType.WORKFLOW
    connections = node.outputs[0].connections
    assert connections is not None
    assert [c.id for c in connections] == [fn_sink.id]


# ---------------------------------------------------------------------------
# suggest: must stay cheap — no enrichment, no mutation
# ---------------------------------------------------------------------------


def test_suggest_does_not_enrich_or_touch_the_graph(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """suggest must not go through the used_by/connections hydration at all.

    This is the regression guard against someone "simplifying" suggest into a
    call to search: those enrichment steps are O(N·(V+E)) per port and are
    exactly what makes the hybrid path too slow to be the type-ahead path.
    """

    def _boom(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("suggest must not call this")

    storage = FileSystemStorage(path=None)
    storage.create_node(make_node(name="get_temperature", source_code="def a(): pass"))
    monkeypatch.setattr(FileSystemStorage, "_hydrate", _boom)

    results = storage.suggest("temp")
    assert [s.name for s in results] == ["get_temperature"]


def test_suggest_does_not_mutate_stored_nodes() -> None:
    """suggest must not stamp used_by/connections onto the stored objects."""
    storage = FileSystemStorage(path=None)
    fn = make_node(
        name="get_temperature",
        source_code="def a(): pass",
        inputs=[AnnotationResponse(label="atoms")],
    )
    storage.create_node(fn)
    wf = make_workflow(
        name="temperature_pipeline",
        uses=[ReferenceResponse(label="get_temperature", id=fn.id, count=1)],
    )
    storage.create_node(wf)

    storage.suggest("temp")

    stored = next(
        item.node for item in storage.filter(Filter()) if item.node.id == fn.id
    )
    assert stored.artifact_type == ArtifactType.FUNCTION
    assert stored.used_by is None
    assert stored.inputs[0].connections is None


def _wired_catalog(
    storage: FileSystemStorage,
) -> tuple[NodeMetadata, NodeMetadata, NodeMetadata]:
    """Store fn_a -> fn_b wired inside a workflow; return (fn_a, fn_b, wf)."""
    fn_a = make_node(
        name="fn_a",
        source_code="def fn_a(): pass",
        outputs=[AnnotationResponse(label="out")],
    )
    fn_b = make_node(
        name="fn_b",
        source_code="def fn_b(): pass",
        inputs=[AnnotationResponse(label="in")],
    )
    wf = make_workflow(
        name="wf",
        uses=[
            ReferenceResponse(label="fn_a", id=fn_a.id, count=1),
            ReferenceResponse(label="fn_b", id=fn_b.id, count=1),
        ],
        wf_definition=WfDefinition(
            nodes=[
                WfFunctionNode(
                    node_id="a1",
                    atlas_id=fn_a.id,
                    inputs=[],
                    outputs=[Annotation(label="out")],
                ),
                WfFunctionNode(
                    node_id="b1",
                    atlas_id=fn_b.id,
                    inputs=[Annotation(label="in")],
                    outputs=[],
                ),
            ],
            edges=[
                WfEdge(
                    source_node="a1",
                    source_port="out",
                    target_node="b1",
                    target_port="in",
                )
            ],
        ),
    )
    for node in (fn_a, fn_b, wf):
        storage.create_node(node)
    return fn_a, fn_b, wf


def _assert_no_derived_fields(storage: FileSystemStorage) -> None:
    for item in storage.filter(Filter()):
        assert item.node.used_by is None
        for port in item.node.inputs + item.node.outputs:
            assert port.connections is None
        for ref in item.node.uses + item.node.see_also:
            assert ref.artifact_type is None


def test_read_paths_do_not_mutate_stored_nodes() -> None:
    """read_node and search hand out hydrated copies; stored nodes stay bare."""
    storage = FileSystemStorage(path=None)
    fn_a, fn_b, _ = _wired_catalog(storage)

    assert storage.read_node(fn_a.id).used_by is not None
    hits = storage.search("fn_b").results.data
    assert any(i.node.id == fn_b.id and i.node.used_by for i in hits)

    _assert_no_derived_fields(storage)


def test_read_node_returns_an_independent_copy() -> None:
    """Mutating one read's result must not leak into the next read."""
    storage = FileSystemStorage(path=None)
    fn_a, fn_b, _ = _wired_catalog(storage)

    first = storage.read_node(fn_a.id)
    first.used_by = None
    first.outputs[0].connections = None

    second = storage.read_node(fn_a.id)
    assert second is not first
    assert second.used_by is not None
    connections = second.outputs[0].connections
    assert connections is not None
    assert [c.id for c in connections] == [fn_b.id]


def test_derived_fields_are_not_persisted(tmp_path: Path) -> None:
    """Reads followed by a write never put derived references on disk."""
    storage = FileSystemStorage(path=tmp_path)
    fn_a, _, _ = _wired_catalog(storage)
    storage.read_node(fn_a.id)
    storage.search("fn")
    storage.create_node(make_node(name="later", source_code="def later(): pass"))

    data = json.loads((tmp_path / FileSystemStorage.NODES_FILENAME).read_text())
    for node in data.values():
        assert node["used_by"] is None
        for port in node["inputs"] + node["outputs"]:
            assert port["connections"] is None
        for ref in node["uses"] + node["see_also"]:
            assert ref["artifact_type"] is None


def test_stale_derived_fields_on_disk_are_dropped_on_load(tmp_path: Path) -> None:
    """Older files may carry derived references; they must not be trusted."""
    storage = FileSystemStorage(path=tmp_path)
    fn = make_node(
        name="orphan",
        source_code="def orphan(): pass",
        inputs=[AnnotationResponse(label="x")],
    )
    storage.create_node(fn)

    nodes_file = tmp_path / FileSystemStorage.NODES_FILENAME
    data = json.loads(nodes_file.read_text())
    stale = {"label": "gone_wf", "id": "gone", "count": 1}
    data[fn.id]["used_by"] = [stale]
    data[fn.id]["inputs"][0]["connections"] = [stale]
    data[fn.id]["see_also"] = [stale | {"artifact_type": "workflow"}]
    nodes_file.write_text(json.dumps(data))

    storage.close()
    reloaded = FileSystemStorage(path=tmp_path)
    _assert_no_derived_fields(reloaded)
    node = reloaded.read_node(fn.id)
    assert node.used_by is None
    assert node.inputs[0].connections is None
    assert node.see_also[0].artifact_type is None  # "gone" is not in the catalog


def _raised_node(action: Callable[[], object]) -> NodeMetadata:
    """The node carried by the conflict error *action* raises."""
    with pytest.raises((NodeAlreadyExistsError, NodeDuplicateError)) as excinfo:
        action()
    return excinfo.value.node


# Every way a stored node leaves FileSystemStorage, given the catalog and the
# stored workflow ``wf`` (hash "parent-hash").
_NODE_EXITS: dict[str, Callable[[FileSystemStorage, NodeMetadata], NodeResponse]] = {
    "read_node": lambda st, wf: st.read_node(wf.id),
    "search": lambda st, wf: next(
        i.node for i in st.search("parent_wf").results.data if i.node.id == wf.id
    ),
    "update_node": lambda st, wf: st.update_node(wf.id, wf),
    "create_node: id conflict": lambda st, wf: _raised_node(lambda: st.create_node(wf)),
    "create_node: hash conflict": lambda st, wf: _raised_node(
        lambda: st.create_node(wf.model_copy(update={"id": "other-id"}))
    ),
}


@pytest.mark.parametrize("exit_path", _NODE_EXITS.values(), ids=_NODE_EXITS.keys())
def test_references_carry_the_artifact_type_of_the_referenced_node(
    exit_path: Callable[[FileSystemStorage, NodeMetadata], NodeResponse],
) -> None:
    """uses/see_also artifact_type is derived from the catalog wherever a node
    leaves storage; a dangling reference gets ``None``."""
    storage = FileSystemStorage(path=None)
    fn = make_node(name="child_fn", source_code="def child_fn(): pass")
    sub = make_workflow(name="sub_wf", source_code="sub")
    storage.create_node(fn)
    storage.create_node(sub)
    wf = make_workflow(
        name="parent_wf",
        source_code="parent",
        hash="parent-hash",
        uses=[
            ReferenceResponse(label="child_fn", id=fn.id, count=1),
            ReferenceResponse(label="sub_wf", id=sub.id, count=1),
            ReferenceResponse(label="missing", id="missing", count=1),
        ],
        see_also=[ReferenceResponse(label="child_fn", id=fn.id, count=1)],
    )
    created = storage.create_node(wf)

    for node in (created, exit_path(storage, wf)):
        assert [r.artifact_type for r in node.uses] == [
            ArtifactType.FUNCTION,
            ArtifactType.WORKFLOW,
            None,
        ]
        assert [r.artifact_type for r in node.see_also] == [ArtifactType.FUNCTION]
    _assert_no_derived_fields(storage)


def test_write_paths_never_store_derived_references() -> None:
    """A node handed to create/update with derived values set is stored bare."""
    storage = FileSystemStorage(path=None)
    fn_a, _, wf = _wired_catalog(storage)
    hydrated = storage.read_node(fn_a.id)
    assert hydrated.used_by  # the input really carries derived values

    storage.update_node(fn_a.id, hydrated)
    storage.create_node(hydrated.model_copy(update={"id": "copy", "hash": "copy-hash"}))
    storage.update_node(wf.id, storage.read_node(wf.id))

    _assert_no_derived_fields(storage)


# ---------------------------------------------------------------------------
# Semantic scoring
# ---------------------------------------------------------------------------


def _embed_as(vector: list[float]) -> Any:
    """Return a `create_embedding` stub that always embeds to *vector*."""

    async def _fake_embed(
        _config: EmbeddingConfig, documents: list[str], input_type: str = "document"
    ) -> np.ndarray:
        return np.vstack([np.array(vector, dtype=np.float32)] * len(documents))

    return _fake_embed


def test_search_semantic_ranks_by_cosine_similarity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Results are ordered by cosine similarity to the query embedding."""
    storage = FileSystemStorage(path=None, embedding_config=_EMBEDDING)
    storage.create_node(
        make_node(
            name="aligned",
            source_code="def aligned(): pass",
            embedding=np.array([1.0, 0.0, 0.0], dtype=np.float32),
        )
    )
    storage.create_node(
        make_node(
            name="diagonal",
            source_code="def diagonal(): pass",
            embedding=np.array([0.7, 0.7, 0.0], dtype=np.float32),
        )
    )
    storage.create_node(
        make_node(
            name="orthogonal",
            source_code="def orthogonal(): pass",
            embedding=np.array([0.0, 0.0, 1.0], dtype=np.float32),
        )
    )

    monkeypatch.setattr(fss, "create_embedding", _embed_as([1.0, 0.0, 0.0]))

    response = asyncio.run(storage.search_semantic("anything"))

    assert [item.node.name for item in response.results.data] == [
        "aligned",
        "diagonal",
        "orthogonal",
    ]
    scores = [item.score for item in response.results.data]
    assert scores[0] == pytest.approx(1.0, abs=1e-6)
    assert scores[1] == pytest.approx(0.70710678, abs=1e-6)
    assert scores[2] == pytest.approx(0.0, abs=1e-6)


def test_search_semantic_zero_norm_embedding_scores_zero(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A zero vector scores exactly 0.0 rather than NaN."""
    storage = FileSystemStorage(path=None, embedding_config=_EMBEDDING)
    storage.create_node(
        make_node(
            name="empty_vec",
            source_code="def empty_vec(): pass",
            embedding=np.zeros(3, dtype=np.float32),
        )
    )

    monkeypatch.setattr(fss, "create_embedding", _embed_as([1.0, 0.0, 0.0]))

    response = asyncio.run(storage.search_semantic("anything"))

    assert response.results.total_items == 1
    assert response.results.data[0].score == 0.0


def test_search_semantic_skips_unembedded_and_respects_filter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Nodes without an embedding stay invisible, and filters still apply."""
    storage = FileSystemStorage(path=None, embedding_config=_EMBEDDING)
    storage.create_node(
        make_node(
            name="embedded_physics",
            category="physics",
            source_code="def embedded_physics(): pass",
            embedding=np.array([1.0, 0.0, 0.0], dtype=np.float32),
        )
    )
    storage.create_node(
        make_node(
            name="embedded_math",
            category="math",
            source_code="def embedded_math(): pass",
            embedding=np.array([1.0, 0.0, 0.0], dtype=np.float32),
        )
    )
    storage.create_node(
        make_node(
            name="unembedded_physics",
            category="physics",
            source_code="def unembedded_physics(): pass",
        )
    )

    monkeypatch.setattr(fss, "create_embedding", _embed_as([1.0, 0.0, 0.0]))

    response = asyncio.run(
        storage.search_semantic("anything", Filter(category="physics"))
    )

    assert [item.node.name for item in response.results.data] == ["embedded_physics"]


def test_search_semantic_without_embedded_nodes_returns_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No embedded candidates yields an empty page, not a stacking error."""
    storage = FileSystemStorage(path=None, embedding_config=_EMBEDDING)
    storage.create_node(make_node(name="plain", source_code="def plain(): pass"))

    monkeypatch.setattr(fss, "create_embedding", _embed_as([1.0, 0.0, 0.0]))

    response = asyncio.run(storage.search_semantic("anything"))

    assert response.results.total_items == 0
    assert response.results.data == []
    assert response.results.total_pages == 0


def test_search_hybrid_semantic_rank_is_stable_on_ties(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Equally similar nodes keep their insertion order in the semantic rank."""
    storage = FileSystemStorage(path=None, embedding_config=_EMBEDDING)
    embedding = np.array([1.0, 0.0, 0.0], dtype=np.float32)
    for name in ("first_fn", "second_fn", "third_fn"):
        storage.create_node(
            make_node(
                name=name, source_code=f"def {name}(): pass", embedding=embedding.copy()
            )
        )

    monkeypatch.setattr(fss, "create_embedding", _embed_as([1.0, 0.0, 0.0]))

    # a query that matches no keyword text, so ordering comes from the semantic rank alone
    response = asyncio.run(storage.search_hybrid("qqqzzz"))

    assert [item.node.name for item in response.results.data] == [
        "first_fn",
        "second_fn",
        "third_fn",
    ]


# ---------------------------------------------------------------------------
# Persistence
# ---------------------------------------------------------------------------


def _execution_result(**kwargs: Any) -> ExecutionResultMetadata:
    defaults: dict[str, Any] = {
        "id": "run-1",
        "author_name": "Test Author",
        "author_email": "test@example.com",
        "creator_name": "Test Creator",
        "creator_email": "creator@example.com",
        "creation_timestamp": "2024-01-01T00:00:00",
        "artifact_id": "artifact-1",
        "inputs": [
            IOValue(label="text", value="abc"),
            IOValue(label="count", value=3),
            IOValue(label="ratio", value=1.5),
            IOValue(label="flag", value=True),
        ],
        "outputs": "{}",
        "hash": "run-1-hash",
    }
    defaults.update(kwargs)
    return ExecutionResultMetadata(**defaults)


def test_persistence_round_trip(tmp_path: Path) -> None:
    """Nodes and execution results survive a reload from disk."""
    storage = FileSystemStorage(path=tmp_path)
    fn = make_node(name="persisted_fn", source_code="def persisted_fn(): pass")
    wf = make_workflow(name="persisted_wf")
    embedding = np.array([0.25, 0.5, 0.75], dtype=np.float32)
    embedded = make_node(
        name="embedded_fn",
        source_code="def embedded_fn(): pass",
        embedding=embedding,
    )
    storage.create_node(fn)
    storage.create_node(wf)
    storage.create_node(embedded)
    storage.create_execution_result(_execution_result(artifact_id=fn.id))

    storage.close()
    reloaded = FileSystemStorage(path=tmp_path)

    assert reloaded.count() == 3  # noqa: PLR2004
    # compare via read_node on both sides so derived fields are filled alike
    assert reloaded.read_node(fn.id) == storage.read_node(fn.id)
    assert reloaded.read_node(wf.id) == storage.read_node(wf.id)
    assert reloaded.read_execution_result("run-1") == storage.read_execution_result(
        "run-1"
    )

    # embeddings must never be compared with ==; see the ndarray note in the plan
    reloaded_embedding = reloaded.read_node(embedded.id).embedding
    assert reloaded_embedding is not None
    assert np.array_equal(reloaded_embedding, embedding)


def test_write_leaves_no_temp_file(tmp_path: Path) -> None:
    """The temp file used for the atomic rename does not survive the write."""
    storage = FileSystemStorage(path=tmp_path)
    storage.create_node(make_node(source_code="def tmp_check(): pass"))
    storage.create_execution_result(_execution_result())

    assert (tmp_path / FileSystemStorage.NODES_FILENAME).exists()
    assert (tmp_path / FileSystemStorage.EXECUTION_RESULTS_FILENAME).exists()
    assert list(tmp_path.glob("*.tmp")) == []


def test_interrupted_write_leaves_previous_file_intact(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A write that fails mid-serialisation must not damage the stored file."""
    storage = FileSystemStorage(path=tmp_path)
    keeper = make_node(name="keeper", source_code="def keeper(): pass")
    storage.create_node(keeper)
    nodes_file = tmp_path / FileSystemStorage.NODES_FILENAME
    before = nodes_file.read_bytes()

    def _boom(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("serialisation failed")

    monkeypatch.setattr(fss.json, "dump", _boom)

    with pytest.raises(RuntimeError):
        storage.create_node(make_node(name="doomed", source_code="def doomed(): pass"))

    assert nodes_file.read_bytes() == before
    storage.close()
    reloaded = FileSystemStorage(path=tmp_path)
    assert reloaded.count() == 1
    assert reloaded.exists(keeper.id)


def test_corrupt_nodes_file_raises_instead_of_emptying_storage(
    tmp_path: Path,
) -> None:
    """A damaged file must fail loudly, never silently discard the catalog."""
    nodes_file = tmp_path / FileSystemStorage.NODES_FILENAME
    nodes_file.write_text("{ not json")

    with pytest.raises(json.JSONDecodeError):
        FileSystemStorage(path=tmp_path)

    assert nodes_file.read_text() == "{ not json"


# ---------------------------------------------------------------------------
# Search results hold the stored nodes, so serialisation must strip embeddings
# ---------------------------------------------------------------------------


def _search_all_methods(
    storage: FileSystemStorage, query: str
) -> dict[str, ScoredSearchResponse]:
    return {
        "search": storage.search(query),
        "search_semantic": asyncio.run(storage.search_semantic(query)),
        "search_hybrid": asyncio.run(storage.search_hybrid(query)),
    }


@pytest.mark.parametrize("method", ["search", "search_semantic", "search_hybrid"])
def test_search_responses_never_serialize_embeddings(
    method: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`ScoredSearchItem.node` is typed as the Response class, so embeddings are dropped."""
    storage = FileSystemStorage(path=None, embedding_config=_EMBEDDING)
    storage.create_node(
        make_node(
            name="embedded_fn",
            source_code="def embedded_fn(): pass",
            embedding=np.arange(16, dtype=np.float32),
        )
    )
    storage.create_node(
        make_workflow(name="embedded_wf", embedding=np.arange(16, dtype=np.float32))
    )

    monkeypatch.setattr(fss, "create_embedding", _embed_as([1.0] * 16))

    response = _search_all_methods(storage, "embedded")[method]

    assert response.results.total_items > 0
    payload = response.model_dump_json()
    assert "embedding" not in payload
    assert "dtype" not in payload


def test_search_semantic_populates_used_by_and_connections(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Parity with the keyword and hybrid paths (ADR-0018)."""
    storage = FileSystemStorage(path=None, embedding_config=_EMBEDDING)
    fn = make_node(
        name="child_fn",
        source_code="def child_fn(): pass",
        embedding=np.array([1.0, 0.0, 0.0], dtype=np.float32),
    )
    storage.create_node(fn)
    wf = make_workflow(
        name="parent_wf", uses=[ReferenceResponse(label="child_fn", id=fn.id, count=1)]
    )
    storage.create_node(wf)

    monkeypatch.setattr(fss, "create_embedding", _embed_as([1.0, 0.0, 0.0]))

    response = asyncio.run(storage.search_semantic("anything"))
    node = next(
        i.node
        for i in response.results.data
        if i.node.artifact_type == ArtifactType.FUNCTION and i.node.name == "child_fn"
    )
    assert node.used_by is not None
    assert [ref.id for ref in node.used_by] == [wf.id]


def test_search_semantic_does_not_return_stale_used_by(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Derived fields reflect the catalog at read time, not an earlier read."""
    storage = FileSystemStorage(path=None, embedding_config=_EMBEDDING)
    fn = make_node(
        name="child_fn",
        source_code="def child_fn(): pass",
        embedding=np.array([1.0, 0.0, 0.0], dtype=np.float32),
    )
    storage.create_node(fn)
    wf = make_workflow(
        name="parent_wf", uses=[ReferenceResponse(label="child_fn", id=fn.id, count=1)]
    )
    storage.create_node(wf)

    storage.search("child_fn")
    storage.delete_node(wf.id)

    monkeypatch.setattr(fss, "create_embedding", _embed_as([1.0, 0.0, 0.0]))

    response = asyncio.run(storage.search_semantic("anything"))
    node = next(
        i.node
        for i in response.results.data
        if i.node.artifact_type == ArtifactType.FUNCTION and i.node.name == "child_fn"
    )
    assert node.used_by is None


def test_search_substring_populates_used_by() -> None:
    """Parity with the other search paths (ADR-0018): pages are hydrated."""
    storage = FileSystemStorage(path=None)
    fn = make_node(name="child_fn", source_code="def child_fn(): pass")
    storage.create_node(fn)
    wf = make_workflow(
        name="parent_wf", uses=[ReferenceResponse(label="child_fn", id=fn.id, count=1)]
    )
    storage.create_node(wf)

    response = storage.search_substring("child")

    node = response.results.data[0].node
    assert node.used_by is not None
    assert [ref.id for ref in node.used_by] == [wf.id]


def test_second_instance_on_same_dir_is_refused(tmp_path: Path) -> None:
    """Only one process may own the data dir (single-worker constraint)."""
    first = FileSystemStorage(path=tmp_path)
    with pytest.raises(RuntimeError, match="single worker"):
        FileSystemStorage(path=tmp_path)

    first.close()
    FileSystemStorage(path=tmp_path).close()


def test_embed_missing_skips_nodes_without_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A node with no description or port text is never sent to the provider."""
    seen: list[list[str]] = []
    embed = _embed_as([1.0, 0.0, 0.0])

    async def _recording_embed(
        config: EmbeddingConfig, documents: list[str], input_type: str = "document"
    ) -> np.ndarray:
        seen.append(list(documents))
        return await embed(config, documents, input_type)

    monkeypatch.setattr(fss, "create_embedding", _recording_embed)
    storage = FileSystemStorage(path=None, embedding_config=_EMBEDDING)
    described = make_node(
        name="described", description="Does a thing", source_code="def a(): pass"
    )
    empty = make_node(name="empty", description=None, source_code="def b(): pass")
    storage.create_node(described)
    storage.create_node(empty)

    asyncio.run(storage.embed_missing())

    assert seen == [["Does a thing"]]
    assert storage.read_node(described.id).embedding is not None
    assert storage.read_node(empty.id).embedding is None
