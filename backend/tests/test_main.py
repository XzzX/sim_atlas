"""HTTP-level tests for the main FastAPI app."""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import Callable, Generator
from importlib.metadata import version
from math import ceil
from typing import Any, Protocol, cast, get_args, get_origin

import httpx2
import numpy as np
import pytest
from fastapi import status
from fastapi.testclient import TestClient
from fastmcp import Client
from fastmcp.exceptions import ToolError
from pydantic import BaseModel
from sim_atlas_models import (
    NODE_EXISTS_MAX_IDS,
    Annotation,
    ArtifactType,
    ExecutionResultRequest,
    ExecutionResultResponse,
    NodeRequest,
    NodeResponse,
    WfDefinition,
    WfEdge,
    WfInputNode,
    WfOutputNode,
)

from sim_atlas.search.embedding import EmbeddingConfig
from sim_atlas.search.queries import ScoredSearchResponse, SearchResults
from sim_atlas.server import app
from sim_atlas.server.api.execution_results import compose_execution_result
from sim_atlas.server.api.nodes import compose_node
from sim_atlas.server.mcp import mcp
from sim_atlas.server.security import Creator, get_current_user
from sim_atlas.server.static_files import is_asset_path
from sim_atlas.storage.file_system_storage import FileSystemStorage

from .test_storage_interface import make_node

# ---------------------------------------------------------------------------
# Shared test data
# ---------------------------------------------------------------------------

TEST_CREATOR = Creator(name="Test User", email="test@example.com")


class ApiClient(Protocol):
    def get(self, url: str, **kwargs: Any) -> httpx2.Response: ...
    def post(self, url: str, **kwargs: Any) -> httpx2.Response: ...
    def put(self, url: str, **kwargs: Any) -> httpx2.Response: ...
    def delete(self, url: str, **kwargs: Any) -> httpx2.Response: ...


# ---------------------------------------------------------------------------
# Request body factories
# ---------------------------------------------------------------------------


def make_function_request_body(**kwargs: Any) -> dict[str, Any]:
    """Return a JSON-serialisable dict for a function NodeRequest with sensible defaults."""
    defaults: dict[str, Any] = {
        "artifact_type": "function",
        "author_name": "Alice",
        "author_email": "alice@example.com",
        "name": "add_numbers",
        "category": "math",
        "keywords": ["add", "math"],
        "python_import": "mylib.add_numbers",
        "source_code": "def add_numbers(a, b):\n    return a + b\n",
        "docstring": "Adds two numbers.",
        "inputs": [{"label": "a"}, {"label": "b"}],
        "outputs": [{"label": "result"}],
    }
    defaults.update(kwargs)
    return defaults


def make_workflow_request_body(**kwargs: Any) -> dict[str, Any]:
    """Return a JSON-serialisable dict for a workflow NodeRequest with sensible defaults."""
    defaults: dict[str, Any] = {
        "artifact_type": "workflow",
        "author_name": "Bob",
        "author_email": "bob@example.com",
        "name": "my_workflow",
        "category": "analysis",
        "keywords": ["workflow"],
        "source_code": "",
        "docstring": "A test workflow.",
        "inputs": [{"label": "x"}],
        "outputs": [{"label": "y"}],
        "wf_definition": {
            "nodes": [
                {"node_id": "i1", "type": "input", "outputs": [{"label": "x"}]},
                {"node_id": "o1", "type": "output", "inputs": [{"label": "y"}]},
            ],
            "edges": [
                {
                    "source_node": "i1",
                    "source_port": "x",
                    "target_node": "o1",
                    "target_port": "y",
                }
            ],
        },
    }
    defaults.update(kwargs)
    return defaults


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def storage() -> FileSystemStorage:
    return FileSystemStorage(path=None)


@pytest.fixture
def client(
    storage: FileSystemStorage, monkeypatch: pytest.MonkeyPatch
) -> Generator[ApiClient]:
    def _create_storage(*_args: object) -> FileSystemStorage:
        return storage

    monkeypatch.setattr("sim_atlas.server.main.create_storage", _create_storage)
    app.dependency_overrides[get_current_user] = lambda: TEST_CREATOR
    with TestClient(app) as c:
        yield cast(ApiClient, c)
    app.dependency_overrides.clear()


@pytest.fixture
def unauthed_client(
    storage: FileSystemStorage, monkeypatch: pytest.MonkeyPatch
) -> Generator[ApiClient]:
    def _create_storage(*_args: object) -> FileSystemStorage:
        return storage

    monkeypatch.setattr("sim_atlas.server.main.create_storage", _create_storage)
    with TestClient(app) as c:
        yield cast(ApiClient, c)
    app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# Auth endpoint
# ---------------------------------------------------------------------------


def test_me_returns_creator(client: ApiClient) -> None:
    response = client.get("/api/v1/me")
    assert response.status_code == status.HTTP_200_OK
    body = response.json()
    assert body["name"] == TEST_CREATOR.name
    assert body["email"] == TEST_CREATOR.email


def test_capabilities_reports_only_embeddings(client: ApiClient) -> None:
    response = client.get("/api/v1/capabilities")
    assert response.status_code == status.HTTP_200_OK
    assert set(response.json()) == {"embeddings_enabled"}


def test_me_unauthenticated_returns_401(unauthed_client: ApiClient) -> None:
    response = unauthed_client.get("/api/v1/me")
    assert response.status_code == status.HTTP_401_UNAUTHORIZED


# ---------------------------------------------------------------------------
# Node CRUD — create
# ---------------------------------------------------------------------------


def test_create_function_node_returns_201(client: ApiClient) -> None:
    response = client.post("/api/v1/nodes", json=make_function_request_body())
    assert response.status_code == status.HTTP_201_CREATED
    node_id = response.json()["id"]
    assert isinstance(node_id, str)
    assert len(node_id) > 0


def test_create_workflow_node_returns_201(client: ApiClient) -> None:
    response = client.post("/api/v1/nodes", json=make_workflow_request_body())
    assert response.status_code == status.HTTP_201_CREATED
    node_id = response.json()["id"]
    assert isinstance(node_id, str)


def test_create_duplicate_node_returns_409(client: ApiClient) -> None:
    body = make_function_request_body()
    client.post("/api/v1/nodes", json=body)
    response = client.post("/api/v1/nodes", json=body)
    assert response.status_code == status.HTTP_409_CONFLICT


def test_create_node_unauthenticated_returns_401(
    unauthed_client: ApiClient,
) -> None:
    response = unauthed_client.post("/api/v1/nodes", json=make_function_request_body())
    assert response.status_code == status.HTTP_401_UNAUTHORIZED


# ---------------------------------------------------------------------------
# Node CRUD — read
# ---------------------------------------------------------------------------


def test_read_node_returns_200(client: ApiClient) -> None:
    node_id = client.post("/api/v1/nodes", json=make_function_request_body()).json()[
        "id"
    ]
    response = client.get(f"/api/v1/nodes/{node_id}")
    assert response.status_code == status.HTTP_200_OK
    body = response.json()
    assert body["name"] == "add_numbers"
    assert body["artifact_type"] == ArtifactType.FUNCTION


def test_read_node_not_found_returns_404(client: ApiClient) -> None:
    response = client.get("/api/v1/nodes/does-not-exist")
    assert response.status_code == status.HTTP_404_NOT_FOUND


# ---------------------------------------------------------------------------
# Node existence (batched)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("ids", "existing"),
    [
        ([], []),
        (["b", "a"], ["b", "a"]),
        (["x", "y"], []),
        (["x", "b", "a", "b", "x", "a"], ["b", "a"]),
    ],
    ids=["empty", "all-present", "none-present", "duplicates-keep-input-order"],
)
def test_nodes_exists_returns_stored_ids_in_input_order(
    unauthed_client: ApiClient,
    storage: FileSystemStorage,
    ids: list[str],
    existing: list[str],
) -> None:
    storage.create_node(make_node(id="a", source_code="def a(): pass"))
    storage.create_node(make_node(id="b", source_code="def b(): pass"))
    response = unauthed_client.post("/api/v1/nodes/exists", json={"ids": ids})
    assert response.status_code == status.HTTP_200_OK
    assert response.json() == {"existing": existing}


@pytest.mark.parametrize(
    ("count", "expected_status"),
    [
        (NODE_EXISTS_MAX_IDS, status.HTTP_200_OK),
        (NODE_EXISTS_MAX_IDS + 1, status.HTTP_422_UNPROCESSABLE_CONTENT),
    ],
)
def test_nodes_exists_caps_the_batch_size(
    client: ApiClient, count: int, expected_status: int
) -> None:
    ids = [f"id-{i}" for i in range(count)]
    response = client.post("/api/v1/nodes/exists", json={"ids": ids})
    assert response.status_code == expected_status


def test_nodes_exists_rejects_unknown_fields(client: ApiClient) -> None:
    response = client.post("/api/v1/nodes/exists", json={"ids": [], "hashes": []})
    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT


def test_node_with_id_exists_is_still_readable(
    client: ApiClient, storage: FileSystemStorage
) -> None:
    storage.create_node(make_node(id="exists"))
    response = client.get("/api/v1/nodes/exists")
    assert response.status_code == status.HTTP_200_OK
    assert response.json()["id"] == "exists"


# ---------------------------------------------------------------------------
# Node CRUD — update
# ---------------------------------------------------------------------------


def test_update_node_changes_metadata_and_keeps_id(client: ApiClient) -> None:
    created = client.post("/api/v1/nodes", json=make_function_request_body()).json()
    node_id = created["id"]
    updated_body = make_function_request_body(
        name="renamed_function", description="Better description."
    )
    response = client.put(f"/api/v1/nodes/{node_id}", json=updated_body)
    assert response.status_code == status.HTTP_200_OK
    assert response.json()["id"] == node_id
    assert response.json()["creation_timestamp"] == created["creation_timestamp"]
    fetched = client.get(f"/api/v1/nodes/{node_id}")
    assert fetched.status_code == status.HTTP_200_OK
    assert fetched.json()["id"] == node_id
    assert fetched.json()["name"] == "renamed_function"
    assert fetched.json()["description"] == "Better description."


def test_update_node_with_changed_source_returns_422(client: ApiClient) -> None:
    created = client.post("/api/v1/nodes", json=make_function_request_body()).json()
    node_id = created["id"]
    response = client.put(
        f"/api/v1/nodes/{node_id}",
        json=make_function_request_body(source_code="def other(): pass"),
    )
    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert client.get(f"/api/v1/nodes/{node_id}").json() == created


def test_update_node_with_different_id_returns_422(client: ApiClient) -> None:
    node_id = client.post("/api/v1/nodes", json=make_function_request_body()).json()[
        "id"
    ]
    response = client.put(
        f"/api/v1/nodes/{node_id}",
        json=make_function_request_body(id="another-id"),
    )
    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert (
        client.get("/api/v1/nodes/another-id").status_code == status.HTTP_404_NOT_FOUND
    )


def test_update_node_not_found_returns_404(client: ApiClient) -> None:
    response = client.put(
        "/api/v1/nodes/does-not-exist", json=make_function_request_body()
    )
    assert response.status_code == status.HTTP_404_NOT_FOUND


def test_update_node_unauthenticated_returns_401(
    unauthed_client: ApiClient,
) -> None:
    response = unauthed_client.put(
        "/api/v1/nodes/some-id", json=make_function_request_body()
    )
    assert response.status_code == status.HTTP_401_UNAUTHORIZED


# ---------------------------------------------------------------------------
# Node CRUD — delete
# ---------------------------------------------------------------------------


def test_delete_node_returns_200_and_removes_node(client: ApiClient) -> None:
    node_id = client.post("/api/v1/nodes", json=make_function_request_body()).json()[
        "id"
    ]
    response = client.delete(f"/api/v1/nodes/{node_id}")
    assert response.status_code == status.HTTP_200_OK
    assert "deleted" in response.json()["detail"].lower()
    assert (
        client.get(f"/api/v1/nodes/{node_id}").status_code == status.HTTP_404_NOT_FOUND
    )


def test_delete_node_not_found_returns_404(client: ApiClient) -> None:
    response = client.delete("/api/v1/nodes/does-not-exist")
    assert response.status_code == status.HTTP_404_NOT_FOUND


def test_delete_node_unauthenticated_returns_401(
    unauthed_client: ApiClient,
) -> None:
    response = unauthed_client.delete("/api/v1/nodes/some-id")
    assert response.status_code == status.HTTP_401_UNAUTHORIZED


# ---------------------------------------------------------------------------
# Filter options
# ---------------------------------------------------------------------------


def test_filter_options_empty_storage(client: ApiClient) -> None:
    response = client.get("/api/v1/filter_options")
    assert response.status_code == status.HTTP_200_OK
    body = response.json()
    assert body["author"] == []
    assert body["keywords"] == []


def test_filter_options_populated_after_creating_node(client: ApiClient) -> None:
    client.post(
        "/api/v1/nodes",
        json=make_function_request_body(
            keywords=["unique-kw"], author_name="UniqueAuthor"
        ),
    )
    response = client.get("/api/v1/filter_options")
    assert response.status_code == status.HTTP_200_OK
    body = response.json()
    assert "UniqueAuthor" in body["author"]
    assert "unique-kw" in body["keywords"]


# ---------------------------------------------------------------------------
# Search
# ---------------------------------------------------------------------------


def test_search_with_no_query_returns_200(client: ApiClient) -> None:
    response = client.post("/api/v1/search", json={})
    assert response.status_code == status.HTTP_200_OK
    assert "results" in response.json()


def test_search_with_query_finds_matching_node(client: ApiClient) -> None:
    client.post("/api/v1/nodes", json=make_function_request_body(name="special_fn"))
    response = client.post("/api/v1/search", json={"query": "special_fn"})
    assert response.status_code == status.HTTP_200_OK
    names = [item["node"]["name"] for item in response.json()["results"]["data"]]
    assert "special_fn" in names


def test_search_with_filter_returns_filtered_results(client: ApiClient) -> None:
    client.post(
        "/api/v1/nodes",
        json=make_function_request_body(category="unique-cat"),
    )
    response = client.post(
        "/api/v1/search", json={"filter": {"category": "unique-cat"}}
    )
    assert response.status_code == status.HTTP_200_OK
    assert response.json()["results"]["total_items"] >= 1


def test_search_pagination_fields_are_correct(client: ApiClient) -> None:
    page_size = 2
    total_nodes = 3
    for i in range(total_nodes):
        client.post(
            "/api/v1/nodes",
            json=make_function_request_body(
                name=f"fn_{i}",
                source_code=f"def fn_{i}(): pass",
            ),
        )
    response = client.post("/api/v1/search", json={"page": 1, "limit": page_size})
    assert response.status_code == status.HTTP_200_OK
    results = response.json()["results"]
    assert results["page"] == 1
    assert results["limit"] == page_size
    assert results["total_items"] == total_nodes
    assert results["total_pages"] == ceil(total_nodes / page_size)
    assert len(results["data"]) == page_size


def test_search_limit_above_cap_returns_422(client: ApiClient) -> None:
    response = client.post("/api/v1/search", json={"limit": 9999})
    assert response.status_code == 422  # noqa: PLR2004


def test_search_does_not_leak_embedding(
    client: ApiClient, storage: FileSystemStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Search items hold the stored nodes; the response model must strip embeddings."""
    dim = 16
    storage.create_node(
        make_node(
            name="embedded_fn",
            source_code="def embedded_fn(): pass",
            embedding=np.arange(dim, dtype=np.float32),
        )
    )

    async def _fake_embed(
        _config: EmbeddingConfig, documents: list[str], input_type: str = "document"
    ) -> np.ndarray:
        return np.ones((len(documents), dim), dtype=np.float32)

    monkeypatch.setattr(storage, "_embedding_config", EmbeddingConfig("fastembed"))
    monkeypatch.setattr(
        "sim_atlas.storage.file_system_storage.create_embedding", _fake_embed
    )

    response = client.post("/api/v1/search", json={"query": "embedded_fn"})

    assert response.status_code == 200  # noqa: PLR2004
    assert response.json()["results"]["total_items"] == 1
    assert "embedding" not in response.text


def test_search_matches_a_partial_word(client: ApiClient) -> None:
    """The keyword-only path must already match mid-word, not just whole tokens."""
    client.post(
        "/api/v1/nodes", json=make_function_request_body(name="get_temperature")
    )
    response = client.post("/api/v1/search", json={"query": "temp"})
    assert response.status_code == status.HTTP_200_OK
    names = [item["node"]["name"] for item in response.json()["results"]["data"]]
    assert "get_temperature" in names


# ---------------------------------------------------------------------------
# Suggest: the fast type-ahead lookup
# ---------------------------------------------------------------------------


def test_suggest_returns_matching_names_with_ids(client: ApiClient) -> None:
    response = client.post(
        "/api/v1/nodes", json=make_function_request_body(name="special_fn")
    )
    node_id = response.json()["id"]

    response = client.post("/api/v1/suggest", json={"query": "spec"})

    assert response.status_code == status.HTTP_200_OK
    body = response.json()
    assert len(body) == 1
    assert body[0]["id"] == node_id
    assert body[0]["name"] == "special_fn"


def test_suggest_matches_a_partial_word(client: ApiClient) -> None:
    """The reported regression, end to end: 'temp' must find 'get_temperature'."""
    client.post(
        "/api/v1/nodes", json=make_function_request_body(name="get_temperature")
    )
    response = client.post("/api/v1/suggest", json={"query": "temp"})
    assert response.status_code == status.HTTP_200_OK
    names = [item["name"] for item in response.json()]
    assert "get_temperature" in names


def test_suggest_honours_filter(client: ApiClient) -> None:
    client.post(
        "/api/v1/nodes",
        json=make_function_request_body(name="calc_physics", category="physics"),
    )
    client.post(
        "/api/v1/nodes",
        json=make_function_request_body(
            name="calc_chemistry",
            category="chemistry",
            source_code="def calc_chemistry(): pass",
        ),
    )
    response = client.post(
        "/api/v1/suggest",
        json={"query": "calc", "filter": {"category": "physics"}},
    )
    assert response.status_code == status.HTTP_200_OK
    names = [item["name"] for item in response.json()]
    assert names == ["calc_physics"]


def test_suggest_honours_limit(client: ApiClient) -> None:
    for i in range(3):
        client.post(
            "/api/v1/nodes",
            json=make_function_request_body(
                name=f"calc_{i}", source_code=f"def calc_{i}(): pass"
            ),
        )
    response = client.post("/api/v1/suggest", json={"query": "calc", "limit": 2})
    assert response.status_code == status.HTTP_200_OK
    assert len(response.json()) == 2  # noqa: PLR2004


def test_suggest_limit_above_cap_returns_422(client: ApiClient) -> None:
    response = client.post("/api/v1/suggest", json={"query": "a", "limit": 9999})
    assert response.status_code == 422  # noqa: PLR2004


def test_suggest_missing_query_returns_422(client: ApiClient) -> None:
    response = client.post("/api/v1/suggest", json={})
    assert response.status_code == 422  # noqa: PLR2004


def test_suggest_empty_query_returns_empty(client: ApiClient) -> None:
    client.post("/api/v1/nodes", json=make_function_request_body(name="special_fn"))
    response = client.post("/api/v1/suggest", json={"query": "   "})
    assert response.status_code == status.HTTP_200_OK
    assert response.json() == []


def test_suggest_is_public(unauthed_client: ApiClient) -> None:
    response = unauthed_client.post("/api/v1/suggest", json={"query": "anything"})
    assert response.status_code == status.HTTP_200_OK


def test_suggest_returns_only_the_suggestion_fields(client: ApiClient) -> None:
    """The response model must strip everything but the type-ahead fields."""
    client.post("/api/v1/nodes", json=make_function_request_body(name="special_fn"))
    response = client.post("/api/v1/suggest", json={"query": "special"})
    assert response.status_code == status.HTTP_200_OK
    body = response.json()
    assert len(body) == 1
    assert set(body[0]) == {
        "id",
        "name",
        "python_import",
        "artifact_type",
        "short_description",
        "keywords",
    }


# ---------------------------------------------------------------------------
# Hybrid vs. forced-keyword routing (storage.search_hybrid monkeypatched)
# ---------------------------------------------------------------------------


def _empty_search_response() -> ScoredSearchResponse:
    return ScoredSearchResponse(
        results=SearchResults(data=[], page=1, limit=10, total_items=0, total_pages=0)
    )


def test_search_with_query_uses_hybrid(
    client: ApiClient,
    storage: FileSystemStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    called = False

    async def mock_search_hybrid(*args: Any, **kwargs: Any) -> ScoredSearchResponse:
        nonlocal called
        called = True
        return _empty_search_response()

    monkeypatch.setattr(storage, "search_hybrid", mock_search_hybrid)
    response = client.post("/api/v1/search", json={"query": "test"})
    assert response.status_code == status.HTTP_200_OK
    assert called


def test_search_semantic_false_forces_keyword(
    client: ApiClient,
    storage: FileSystemStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def boom(*args: Any, **kwargs: Any) -> ScoredSearchResponse:
        raise AssertionError("search_hybrid must not run when semantic=false")

    monkeypatch.setattr(storage, "search_hybrid", boom)
    response = client.post("/api/v1/search", json={"query": "test", "semantic": False})
    assert response.status_code == status.HTTP_200_OK
    assert "results" in response.json()


def test_search_mode_overrides_semantic_flag(
    client: ApiClient,
    storage: FileSystemStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def boom(*args: Any, **kwargs: Any) -> ScoredSearchResponse:
        raise AssertionError("search_hybrid must not run for mode=keyword")

    monkeypatch.setattr(storage, "search_hybrid", boom)
    response = client.post(
        "/api/v1/search", json={"query": "test", "semantic": True, "mode": "keyword"}
    )
    assert response.status_code == status.HTTP_200_OK


def test_search_mode_substring_matches_a_mid_token_fragment(
    client: ApiClient,
) -> None:
    client.post(
        "/api/v1/nodes", json=make_function_request_body(name="buildgrainboundary")
    )
    keyword = client.post(
        "/api/v1/search", json={"query": "grain", "mode": "keyword"}
    ).json()
    substring = client.post(
        "/api/v1/search", json={"query": "grain", "mode": "substring"}
    ).json()
    assert keyword["results"]["total_items"] == 0
    assert [i["node"]["name"] for i in substring["results"]["data"]] == [
        "buildgrainboundary"
    ]
    assert substring["results"]["data"][0]["node"]["keywords"] == ["add", "math"]


def test_search_mode_semantic_routes_to_search_semantic(
    client: ApiClient,
    storage: FileSystemStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    called = False

    async def mock_search_semantic(*args: Any, **kwargs: Any) -> ScoredSearchResponse:
        nonlocal called
        called = True
        return _empty_search_response()

    monkeypatch.setattr(storage, "search_semantic", mock_search_semantic)
    response = client.post("/api/v1/search", json={"query": "q", "mode": "semantic"})
    assert response.status_code == status.HTTP_200_OK
    assert called


def test_search_mode_semantic_without_query_returns_422(client: ApiClient) -> None:
    response = client.post("/api/v1/search", json={"mode": "semantic"})
    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT


def test_search_unknown_mode_returns_422(client: ApiClient) -> None:
    response = client.post("/api/v1/search", json={"query": "q", "mode": "fuzzy"})
    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT


# ---------------------------------------------------------------------------
# MCP tool surface (ADR-0019)
# ---------------------------------------------------------------------------

MCP_TOOL_NAMES = [
    "find_by_signature",
    "get_function",
    "get_workflow_source",
    "search_functions",
]


def _call_mcp(name: str, args: dict[str, Any]) -> str:
    async def run() -> str:
        async with Client(mcp) as c:
            return cast(str, (await c.call_tool(name, args)).data)

    return asyncio.run(run())


def _seed_function(client: ApiClient, **kwargs: Any) -> str:
    response = client.post("/api/v1/nodes", json=make_function_request_body(**kwargs))
    return cast(str, response.json()["id"])


def _seed_workflow(client: ApiClient, **kwargs: Any) -> str:
    response = client.post("/api/v1/nodes", json=make_workflow_request_body(**kwargs))
    return cast(str, response.json()["id"])


def test_mcp_lists_the_python_tool_surface(client: ApiClient) -> None:
    """The surface is exactly four read-only tools; no write tool may appear."""

    async def run() -> list[tuple[str, str | None, Any]]:
        async with Client(mcp) as c:
            return [
                (t.name, t.description, t.annotations) for t in await c.list_tools()
            ]

    tools = asyncio.run(run())

    assert sorted(name for name, _, _ in tools) == MCP_TOOL_NAMES
    for _, description, hints in tools:
        assert description
        assert hints is not None
        assert hints.read_only_hint is True


def test_mcp_search_functions_returns_a_signature_and_import(client: ApiClient) -> None:
    _seed_function(
        client,
        python_import="mylib.math.add_numbers",
        inputs=[
            {"label": "a", "datatype": "float", "unit": "m", "quantity": "length"},
            {"label": "b", "datatype": "float"},
        ],
        outputs=[{"label": "result", "datatype": "float"}],
    )

    text = _call_mcp("search_functions", {"query": "add_numbers"})

    assert "def add_numbers(a: float, b: float) -> float" in text
    assert "from mylib.math import add_numbers" in text
    assert "# id:" in text
    assert "unit: m" in text
    assert "quantity: length" in text


def test_mcp_search_functions_caps_results_at_five(client: ApiClient) -> None:
    for i in range(8):
        _seed_function(
            client, name=f"mcp_fn_{i}", source_code=f"def mcp_fn_{i}(): pass"
        )

    text = _call_mcp("search_functions", {"query": "mcp_fn"})

    assert text.count("# id:") == 5  # noqa: PLR2004


def test_mcp_search_functions_omits_source_code(client: ApiClient) -> None:
    """Search output must stay small: import the function, do not copy it."""
    _seed_function(
        client, source_code="def add_numbers():\n    return 'SOURCE_MARKER'\n"
    )

    text = _call_mcp("search_functions", {"query": "add_numbers"})

    assert "SOURCE_MARKER" not in text


def test_mcp_search_functions_kind_workflow_returns_only_workflows(
    client: ApiClient,
) -> None:
    _seed_function(client, name="shared_topic_function")
    _seed_workflow(client, name="shared_topic_workflow", source_code="def wf(): pass")

    text = _call_mcp("search_functions", {"query": "shared_topic", "kind": "workflow"})

    assert "shared_topic_workflow" in text or "(workflow)" in text
    assert "shared_topic_function" not in text


def test_mcp_search_functions_without_matches_suggests_giving_up(
    client: ApiClient,
) -> None:
    text = _call_mcp("search_functions", {"query": "zzz_no_such_thing"})

    assert "No matches" in text
    assert "find_by_signature" in text
    assert "write the code yourself" in text


def test_mcp_search_functions_matches_a_sentence_shaped_query(
    client: ApiClient,
) -> None:
    """The query schema demands full sentences, so a full sentence must work.

    With no embedding provider configured this runs the keyword-only path,
    which is exactly how a zero-config deployment serves a coding agent.
    """
    _seed_function(
        client,
        name="gradient_on_mesh",
        python_import="mylib.mesh.gradient_on_mesh",
        source_code="def gradient_on_mesh(field): pass",
        docstring="Gradient of a scalar field on an unstructured mesh.",
    )
    _seed_function(
        client,
        name="add_numbers",
        python_import="mylib.add_numbers",
        source_code="def add_numbers(a, b): pass",
        docstring="Adds two numbers.",
    )

    text = _call_mcp(
        "search_functions",
        {
            "query": "compute the gradient of a temperature field on an unstructured mesh"
        },
    )

    assert "from mylib.mesh import gradient_on_mesh" in text
    assert "No matches" not in text


def test_mcp_find_by_signature_filters_on_a_parameter_unit(client: ApiClient) -> None:
    _seed_function(
        client,
        name="takes_kelvin",
        source_code="def takes_kelvin(t): pass",
        python_import="mylib.takes_kelvin",
        inputs=[{"label": "t", "datatype": "float", "unit": "K"}],
    )
    _seed_function(
        client,
        name="takes_metres",
        source_code="def takes_metres(d): pass",
        python_import="mylib.takes_metres",
        inputs=[{"label": "d", "datatype": "float", "unit": "m"}],
    )

    text = _call_mcp("find_by_signature", {"unit": "K", "match": "parameter"})

    assert "takes_kelvin" in text
    assert "takes_metres" not in text


def test_mcp_find_by_signature_match_return_uses_output_ports(
    client: ApiClient,
) -> None:
    _seed_function(
        client,
        name="produces_temperature",
        source_code="def produces_temperature(): pass",
        python_import="mylib.produces_temperature",
        inputs=[{"label": "x"}],
        outputs=[{"label": "t", "datatype": "float", "quantity": "temperature"}],
    )

    found = _call_mcp(
        "find_by_signature", {"quantity": "temperature", "match": "return"}
    )
    not_found = _call_mcp(
        "find_by_signature", {"quantity": "temperature", "match": "parameter"}
    )

    assert "produces_temperature" in found
    assert "No matches" in not_found


def test_mcp_find_by_signature_without_criteria_raises(client: ApiClient) -> None:
    with pytest.raises(ToolError) as exc:
        _call_mcp("find_by_signature", {"query": "anything"})

    assert "search_functions" in str(exc.value)


def test_mcp_find_by_signature_query_ranks_but_never_excludes(
    client: ApiClient,
) -> None:
    """The annotation filters constrain; the optional query only orders them.

    Passing a helpful description used to drop every result, so the tool
    punished an agent for filling in the optional field.
    """
    _seed_function(
        client,
        name="takes_kelvin",
        source_code="def takes_kelvin(t): pass",
        python_import="mylib.takes_kelvin",
        docstring="Accepts a temperature.",
        inputs=[{"label": "t", "datatype": "float", "unit": "K"}],
    )
    _seed_function(
        client,
        name="also_takes_kelvin",
        source_code="def also_takes_kelvin(t): pass",
        python_import="mylib.also_takes_kelvin",
        docstring="Something else entirely.",
        inputs=[{"label": "t", "datatype": "float", "unit": "K"}],
    )

    unqueried = _call_mcp("find_by_signature", {"unit": "K"})
    queried = _call_mcp(
        "find_by_signature",
        {"unit": "K", "query": "accepts a temperature in kelvin"},
    )

    # "takes_kelvin" is a substring of "also_takes_kelvin", so anchor on the
    # rendered signature line to tell the two entries apart.
    for text in (unqueried, queried):
        assert "def takes_kelvin(" in text
        assert "def also_takes_kelvin(" in text
    # The query decides the order without removing the weaker match.
    assert queried.index("def takes_kelvin(") < queried.index("def also_takes_kelvin(")


def test_mcp_get_function_returns_full_docstring_and_parameters(
    client: ApiClient,
) -> None:
    node_id = _seed_function(
        client,
        docstring="Adds two numbers.\n\nWith a longer explanation.",
        inputs=[{"label": "a", "datatype": "float"}],
    )

    text = _call_mcp("get_function", {"id": node_id})

    assert "With a longer explanation." in text
    assert "Parameters:" in text
    assert "from mylib import add_numbers" in text


def test_mcp_get_function_with_unknown_id_raises(client: ApiClient) -> None:
    with pytest.raises(ToolError) as exc:
        _call_mcp("get_function", {"id": "no-such-id"})

    assert "no-such-id" in str(exc.value)


def test_mcp_get_workflow_source_returns_stored_python(client: ApiClient) -> None:
    node_id = _seed_workflow(
        client,
        python_import="mylib.flows.linear",
        source_code="def linear(x):\n    return 2 * x\n",
    )

    text = _call_mcp("get_workflow_source", {"id": node_id})

    assert "return 2 * x" in text
    assert "from mylib.flows import linear" in text


def test_mcp_get_workflow_source_labels_a_json_workflow_definition(
    client: ApiClient,
) -> None:
    node_id = _seed_workflow(client, source_code='{"nodes": [], "edges": []}')

    text = _call_mcp("get_workflow_source", {"id": node_id})

    assert "not executable Python" in text


def test_mcp_get_workflow_source_rejects_a_function_id(client: ApiClient) -> None:
    node_id = _seed_function(client)

    with pytest.raises(ToolError) as exc:
        _call_mcp("get_workflow_source", {"id": node_id})

    assert "get_function" in str(exc.value)


def test_mcp_tools_never_leak_embeddings(
    client: ApiClient, storage: FileSystemStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The renderers read declared fields only; embeddings must never appear."""
    dim = 16
    node = make_node(
        name="embedded_fn",
        source_code="def embedded_fn(): pass",
        embedding=np.arange(dim, dtype=np.float32),
    )
    storage.create_node(node)

    async def _fake_embed(
        _config: EmbeddingConfig, documents: list[str], input_type: str = "document"
    ) -> np.ndarray:
        return np.ones((len(documents), dim), dtype=np.float32)

    monkeypatch.setattr(storage, "_embedding_config", EmbeddingConfig("fastembed"))
    monkeypatch.setattr(
        "sim_atlas.storage.file_system_storage.create_embedding", _fake_embed
    )

    search_text = _call_mcp("search_functions", {"query": "embedded_fn"})
    detail_text = _call_mcp("get_function", {"id": node.id})

    assert "embedding" not in search_text
    assert "embedding" not in detail_text


def test_mcp_install_hint_uses_recorded_packages(client: ApiClient) -> None:
    _seed_function(
        client,
        packages=[
            {
                "ecosystem": "conda",
                "name": "mylib",
                "version": "1.4.0",
                "channel": "conda-forge",
            },
            {"ecosystem": "pypi", "name": "mylib", "version": "1.4.0"},
        ],
    )

    text = _call_mcp("search_functions", {"query": "add_numbers"})

    assert "# install: conda install -c conda-forge mylib=1.4.0" in text
    assert '# install: pip install "mylib==1.4.0"' in text


# ---------------------------------------------------------------------------
# compose_node unit tests
# ---------------------------------------------------------------------------


def test_compose_node_function_sets_expected_fields() -> None:
    request = NodeRequest(
        artifact_type=ArtifactType.FUNCTION,
        author_name="Alice",
        author_email="alice@example.com",
        name="my_fn",
        category="science",
        keywords=["test"],
        python_import="mylib.my_fn",
        source_code="def my_fn(): pass",
        docstring="Does something.",
        inputs=[],
        outputs=[],
    )
    creator = Creator(name="Dev", email="dev@example.com")

    node = compose_node(request, creator)

    assert node.creator_name == "Dev"
    assert node.creator_email == "dev@example.com"
    assert len(node.id) > 0
    assert node.creation_timestamp != ""
    expected_hash = hashlib.sha256(request.source_code.encode()).hexdigest()
    assert node.hash == expected_hash


def test_compose_node_workflow_sets_expected_fields() -> None:
    wf_definition = WfDefinition(
        nodes=[
            WfInputNode(node_id="i1", outputs=[Annotation(label="i1")]),
            WfOutputNode(node_id="o1", inputs=[Annotation(label="o1")]),
        ],
        edges=[WfEdge(source_node="i1", target_node="o1")],
    )
    request = NodeRequest(
        artifact_type=ArtifactType.WORKFLOW,
        name="my_wf",
        category="pipeline",
        keywords=["wf"],
        source_code=wf_definition.model_dump_json(),
        docstring="A workflow.",
        inputs=[Annotation(label="i1")],
        outputs=[Annotation(label="o1")],
        wf_definition=wf_definition,
    )
    creator = Creator(name="Dev", email="dev@example.com")

    node = compose_node(request, creator)

    assert node.creator_name == "Dev"
    assert len(node.id) > 0
    expected_hash = hashlib.sha256(
        request.wf_definition.model_dump_json(by_alias=False).encode()
    ).hexdigest()
    assert node.hash == expected_hash


def test_create_node_with_invalid_artifact_type_returns_422(
    client: ApiClient,
) -> None:
    """An unrecognised ``artifact_type`` is rejected by request validation,
    before ``compose_node`` ever sees it — there is only one node schema
    now, so it's the ``artifact_type`` enum itself that gatekeeps this."""
    body = make_function_request_body(artifact_type="not-a-real-type")
    response = client.post("/api/v1/nodes", json=body)
    assert response.status_code == 422  # noqa: PLR2004


def _full_node_request() -> NodeRequest:
    return NodeRequest.model_validate(
        make_workflow_request_body(
            id="custom-id",
            hash="custom-hash",
            homepage_url="https://home",
            documentation_url="https://docs",
            source_url="https://src",
            python_import="lib.wf",
            dependencies=["numpy"],
            packages=[{"ecosystem": "pypi", "name": "lib", "version": "1"}],
            brief_description="brief",
            description="long",
            see_also=[{"label": "a", "id": "a-id", "count": 1}],
            uses=[{"label": "b", "id": "b-id", "count": 2}],
        )
    )


def _full_execution_result_request() -> ExecutionResultRequest:
    return ExecutionResultRequest.model_validate(make_execution_result_request_body())


@pytest.mark.parametrize(
    ("make_request", "compose"),
    [
        pytest.param(_full_node_request, compose_node, id="node"),
        pytest.param(
            _full_execution_result_request,
            compose_execution_result,
            id="execution_result",
        ),
    ],
)
def test_compose_keeps_every_client_owned_field(
    make_request: Callable[[], BaseModel],
    compose: Callable[[Any, Creator], BaseModel],
) -> None:
    """Every field a client sends reaches the stored record unchanged (ADR-0024)."""
    request = make_request()
    stored = compose(request, TEST_CREATOR).model_dump()

    def client_owned(value: Any, sent: Any) -> Any:
        """*value* reduced to the keys of *sent* (nested responses add keys)."""
        if isinstance(sent, list) and sent and isinstance(sent[0], dict):
            keys = cast(dict[str, Any], sent[0]).keys()
            return [{k: item[k] for k in keys} for item in value]
        return value

    for field, sent in request.model_dump().items():
        assert client_owned(stored[field], sent) == sent, field


def _list_item_model(annotation: Any) -> type[BaseModel] | None:
    """``X`` for an annotation ``list[X]`` where ``X`` is a model, else None."""
    args = get_args(annotation)
    if get_origin(annotation) is list and args:
        item = args[0]
        if isinstance(item, type) and issubclass(item, BaseModel):
            return item
    return None


def _server_owned_paths(
    request: type[BaseModel], response: type[BaseModel]
) -> list[str]:
    """Dotted paths of the fields only *response* has, list items included.

    Derived from the models, so a newly added server-owned field is covered
    without touching the tests (ADR-0024).
    """
    paths = sorted(set(response.model_fields) - set(request.model_fields))
    for name, field in request.model_fields.items():
        request_item = _list_item_model(field.annotation)
        response_item = _list_item_model(response.model_fields[name].annotation)
        if request_item and response_item and request_item is not response_item:
            paths += [
                f"{name}.{sub}"
                for sub in _server_owned_paths(request_item, response_item)
            ]
    return paths


def _with_server_value(
    body: dict[str, Any], served: dict[str, Any], path: str
) -> dict[str, Any]:
    """*body* plus the value the server returned at *path* (``field`` or
    ``list_field.item_field``), copied into the request."""
    field, _, sub = path.partition(".")
    if not sub:
        return body | {field: served[field]}
    request_keys = body[field][0].keys() if body[field] else served[field][0].keys()
    item = {k: v for k, v in served[field][0].items() if k in request_keys or k == sub}
    return body | {field: [item]}


def _workflow_body_with_references(client: ApiClient) -> dict[str, Any]:
    fn_id = client.post("/api/v1/nodes", json=make_function_request_body()).json()["id"]
    ref = {"label": "add_numbers", "id": fn_id, "count": 1}
    return make_workflow_request_body(uses=[ref], see_also=[ref])


_NODE_SERVER_OWNED = _server_owned_paths(NodeRequest, NodeResponse)
_EXECUTION_RESULT_SERVER_OWNED = _server_owned_paths(
    ExecutionResultRequest, ExecutionResultResponse
)


def test_server_owned_paths_cover_nested_items() -> None:
    assert {"used_by", "inputs.connections", "uses.artifact_type"} <= set(
        _NODE_SERVER_OWNED
    )


@pytest.mark.parametrize("path", _NODE_SERVER_OWNED)
@pytest.mark.parametrize("method", ["post", "put"])
def test_node_writes_reject_server_owned_fields(
    client: ApiClient, method: str, path: str
) -> None:
    body = _workflow_body_with_references(client)
    served = client.post("/api/v1/nodes", json=body).json()
    url = "/api/v1/nodes" if method == "post" else f"/api/v1/nodes/{served['id']}"

    response = getattr(client, method)(url, json=_with_server_value(body, served, path))
    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert response.json()["detail"][0]["type"] == "extra_forbidden"


@pytest.mark.parametrize("path", _EXECUTION_RESULT_SERVER_OWNED)
def test_execution_result_write_rejects_server_owned_fields(
    client: ApiClient, path: str
) -> None:
    body = make_execution_result_request_body()
    served = client.post("/api/v1/execution_results", json=body).json()

    response = client.post(
        "/api/v1/execution_results", json=_with_server_value(body, served, path)
    )
    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert response.json()["detail"][0]["type"] == "extra_forbidden"


def test_every_node_response_fills_artifact_type_of_references(
    client: ApiClient,
) -> None:
    """POST (201 and 409), PUT and GET all return server-derived reference types."""
    fn_id = client.post("/api/v1/nodes", json=make_function_request_body()).json()["id"]
    ref = {"label": "add_numbers", "id": fn_id, "count": 1}
    body = make_workflow_request_body(uses=[ref], see_also=[ref])

    created = client.post("/api/v1/nodes", json=body)
    wf_id = created.json()["id"]
    responses = {
        "POST 201": created,
        "POST 409": client.post("/api/v1/nodes", json=body),
        "PUT": client.put(f"/api/v1/nodes/{wf_id}", json=body),
        "GET": client.get(f"/api/v1/nodes/{wf_id}"),
    }

    assert responses["POST 409"].status_code == status.HTTP_409_CONFLICT
    for name, response in responses.items():
        node = response.json()
        assert [r["artifact_type"] for r in node["uses"]] == ["function"], name
        assert [r["artifact_type"] for r in node["see_also"]] == ["function"], name


# ---------------------------------------------------------------------------
# Execution Results — request body factory
# ---------------------------------------------------------------------------


def make_execution_result_request_body(**kwargs: Any) -> dict[str, Any]:
    """Return a JSON-serialisable dict for an ExecutionResultRequest with sensible defaults."""
    defaults: dict[str, Any] = {
        "author_name": "Alice",
        "author_email": "alice@example.com",
        "artifact_id": "some-artifact-id",
        "inputs": [{"label": "a", "value": 1}, {"label": "b", "value": 2}],
        "outputs": "3",
    }
    defaults.update(kwargs)
    return defaults


# ---------------------------------------------------------------------------
# Execution Results CRUD — create
# ---------------------------------------------------------------------------


def test_create_execution_result_returns_201(client: ApiClient) -> None:
    response = client.post(
        "/api/v1/execution_results", json=make_execution_result_request_body()
    )
    assert response.status_code == status.HTTP_201_CREATED
    result_id = response.json()["id"]
    assert isinstance(result_id, str)
    assert len(result_id) > 0


def test_create_duplicate_execution_result_returns_409(client: ApiClient) -> None:
    body = make_execution_result_request_body()
    client.post("/api/v1/execution_results", json=body)
    response = client.post("/api/v1/execution_results", json=body)
    assert response.status_code == status.HTTP_409_CONFLICT


def test_create_execution_result_unauthenticated_returns_401(
    unauthed_client: ApiClient,
) -> None:
    response = unauthed_client.post(
        "/api/v1/execution_results", json=make_execution_result_request_body()
    )
    assert response.status_code == status.HTTP_401_UNAUTHORIZED


# ---------------------------------------------------------------------------
# Execution Results CRUD — read
# ---------------------------------------------------------------------------


def test_read_execution_result_returns_200(client: ApiClient) -> None:
    result_id = client.post(
        "/api/v1/execution_results", json=make_execution_result_request_body()
    ).json()["id"]
    response = client.get(f"/api/v1/execution_results/{result_id}")
    assert response.status_code == status.HTTP_200_OK
    body = response.json()
    assert body["artifact_id"] == "some-artifact-id"
    assert body["creator_name"] == TEST_CREATOR.name


def test_read_execution_result_not_found_returns_404(client: ApiClient) -> None:
    response = client.get("/api/v1/execution_results/does-not-exist")
    assert response.status_code == status.HTTP_404_NOT_FOUND


# ---------------------------------------------------------------------------
# Execution Results CRUD — update
# ---------------------------------------------------------------------------


def test_update_execution_result_returns_updated_data(client: ApiClient) -> None:
    result_id = client.post(
        "/api/v1/execution_results", json=make_execution_result_request_body()
    ).json()["id"]
    updated_body = make_execution_result_request_body(outputs="99")
    response = client.put(f"/api/v1/execution_results/{result_id}", json=updated_body)
    assert response.status_code == status.HTTP_200_OK
    assert response.json()["outputs"] == "99"


def test_update_execution_result_not_found_returns_404(client: ApiClient) -> None:
    response = client.put(
        "/api/v1/execution_results/does-not-exist",
        json=make_execution_result_request_body(),
    )
    assert response.status_code == status.HTTP_404_NOT_FOUND


def test_update_execution_result_unauthenticated_returns_401(
    unauthed_client: ApiClient,
) -> None:
    response = unauthed_client.put(
        "/api/v1/execution_results/some-id",
        json=make_execution_result_request_body(),
    )
    assert response.status_code == status.HTTP_401_UNAUTHORIZED


# ---------------------------------------------------------------------------
# Execution Results CRUD — delete
# ---------------------------------------------------------------------------


def test_delete_execution_result_returns_200_and_removes_result(
    client: ApiClient,
) -> None:
    result_id = client.post(
        "/api/v1/execution_results", json=make_execution_result_request_body()
    ).json()["id"]
    response = client.delete(f"/api/v1/execution_results/{result_id}")
    assert response.status_code == status.HTTP_200_OK
    assert "deleted" in response.json()["detail"].lower()
    assert (
        client.get(f"/api/v1/execution_results/{result_id}").status_code
        == status.HTTP_404_NOT_FOUND
    )


def test_delete_execution_result_not_found_returns_404(client: ApiClient) -> None:
    response = client.delete("/api/v1/execution_results/does-not-exist")
    assert response.status_code == status.HTTP_404_NOT_FOUND


def test_delete_execution_result_unauthenticated_returns_401(
    unauthed_client: ApiClient,
) -> None:
    response = unauthed_client.delete("/api/v1/execution_results/some-id")
    assert response.status_code == status.HTTP_401_UNAUTHORIZED


# ---------------------------------------------------------------------------
# Execution Results — list by node
# ---------------------------------------------------------------------------


def test_list_execution_results_by_node_returns_matching_results(
    client: ApiClient,
) -> None:
    client.post(
        "/api/v1/execution_results",
        json=make_execution_result_request_body(artifact_id="artifact-a"),
    )
    client.post(
        "/api/v1/execution_results",
        json=make_execution_result_request_body(
            artifact_id="artifact-b", inputs=[{"label": "x", "value": 5}]
        ),
    )
    response = client.get("/api/v1/nodes/artifact-a/execution_results")
    assert response.status_code == status.HTTP_200_OK
    results = response.json()
    assert len(results) == 1
    assert results[0]["artifact_id"] == "artifact-a"


def test_list_execution_results_by_node_returns_empty_for_unknown(
    client: ApiClient,
) -> None:
    response = client.get("/api/v1/nodes/unknown-artifact/execution_results")
    assert response.status_code == status.HTTP_200_OK
    assert response.json() == []


# ---------------------------------------------------------------------------
# SPA fallback
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("/favicon.ico", True),
        ("/assets/index-abc123.js", True),
        ("/background.svg", True),
        ("/", False),
        ("/node/" + "a" * 64, False),
        ("/some/client/route", False),
    ],
)
def test_is_asset_path(path: str, expected: bool) -> None:
    assert is_asset_path(path) is expected


def test_missing_asset_404s_instead_of_serving_the_app_shell(
    client: ApiClient,
) -> None:
    """A missing asset must 404 honestly; answering 200 with index.html hides
    broken asset paths and makes browsers re-request /favicon.ico endlessly."""
    response = client.get("/favicon.ico")
    assert response.status_code == status.HTTP_404_NOT_FOUND
    assert "text/html" not in response.headers.get("content-type", "")


def test_openapi_version_matches_installed_package(client: ApiClient) -> None:
    response = client.get("/openapi.json")
    assert response.json()["info"]["version"] == version("sim-atlas")
