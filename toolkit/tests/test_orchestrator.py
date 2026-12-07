import asyncio
import contextlib
import json
from http import HTTPStatus

import httpx2
import pytest

from sim_atlas_toolkit import orchestrator
from sim_atlas_toolkit.http_node_store import HttpNodeStore
from sim_atlas_toolkit.orchestrator import ModuleUploadResult, upload_modules
from sim_atlas_toolkit.parser_registry import ParserLoadError
from sim_atlas_toolkit.parsers.flowrep_parser import FlowrepParser
from sim_atlas_toolkit.parsers.python_function import PythonFunctionParser
from sim_atlas_toolkit.settings import ToolkitSettings

from .http_backend import http_backend
from .mock_api import MockNodeStore

PARSERS = ["python_function"]


def simple(x: int, y: float) -> str:
    """A simple function."""
    return str(x + y)


def test_upload_modules_triggers_embed_by_default() -> None:
    store = MockNodeStore()

    upload_modules(
        ToolkitSettings(),
        modules=["tests.test_orchestrator"],
        parsers=PARSERS,
        store=store,
    )

    assert store.embed_triggers == 1


def test_upload_modules_embed_disabled_skips_trigger() -> None:
    store = MockNodeStore()

    upload_modules(
        ToolkitSettings(embed=False),
        modules=["tests.test_orchestrator"],
        parsers=PARSERS,
        store=store,
    )

    assert store.embed_triggers == 0


def test_upload_modules_embed_not_configured_does_not_raise() -> None:
    store = MockNodeStore()
    store.embed_available = False

    upload_modules(
        ToolkitSettings(),
        modules=["tests.test_orchestrator"],
        parsers=PARSERS,
        store=store,
    )

    assert store.embed_triggers == 0


def test_upload_modules_reports_existing_not_errors() -> None:
    """Regression test for the dedup-counted-as-error bug: uploading the same
    module twice must report the second pass's hits as ``existing``, not
    ``errors``."""
    store = MockNodeStore()

    first = upload_modules(
        ToolkitSettings(),
        modules=["tests.test_orchestrator"],
        parsers=PARSERS,
        store=store,
    )
    second = upload_modules(
        ToolkitSettings(),
        modules=["tests.test_orchestrator"],
        parsers=PARSERS,
        store=store,
    )

    assert first[0].created > 0
    assert first[0].errors == 0
    assert second[0].created == 0
    assert second[0].existing == first[0].created
    assert second[0].errors == 0


class _ClosingMockNodeStore(MockNodeStore):
    def __init__(self) -> None:
        super().__init__()
        self.closed = False

    async def aclose(self) -> None:
        self.closed = True


def test_upload_modules_caller_supplied_store_is_reusable() -> None:
    """A store passed in stays usable across ``upload_modules`` calls, each of
    which runs on its own event loop, over real connections.

    """
    with http_backend() as api_url:
        store = HttpNodeStore(api_url, "secret")

        first, second = (
            upload_modules(
                ToolkitSettings(),
                modules=["tests.concurrency_module"],
                parsers=PARSERS,
                store=store,
            )
            for _ in range(2)
        )

    assert [(r.created, r.existing, r.errors) for r in first] == [(3, 0, 0)]
    assert [(r.created, r.existing, r.errors) for r in second] == [(0, 3, 0)]


def test_upload_modules_closes_store_it_created(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created: list[_ClosingMockNodeStore] = []

    def make_store(api_url: str, api_key: str) -> _ClosingMockNodeStore:
        created.append(store := _ClosingMockNodeStore())
        return store

    monkeypatch.setattr(orchestrator, "HttpNodeStore", make_store)

    upload_modules(
        ToolkitSettings(), modules=["tests.test_orchestrator"], parsers=PARSERS
    )

    (store,) = created
    assert store.uploaded
    assert store.closed


def test_upload_modules_runs_store_requests_concurrently() -> None:
    """With ``concurrency=N`` the objects of a module are uploaded in
    parallel: N creates are in flight at the same time over HTTP (the one
    batched existence check before them is answered at once)."""
    n = 3
    in_flight = 0
    peak = 0
    all_in_flight = asyncio.Event()

    async def handler(request: httpx2.Request) -> httpx2.Response:
        nonlocal in_flight, peak
        if request.url.path.endswith("/nodes/exists"):
            return httpx2.Response(HTTPStatus.OK, json={"existing": []})
        in_flight += 1
        peak = max(peak, in_flight)
        if in_flight == n:
            all_in_flight.set()
        try:
            # Hold each request open until N overlap. A store that serialises
            # requests never gets there; the timeout only keeps it from hanging.
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(all_in_flight.wait(), timeout=1)
        finally:
            in_flight -= 1
        if request.method == "GET":
            return httpx2.Response(HTTPStatus.NOT_FOUND)
        body = json.loads(request.content)
        return httpx2.Response(
            HTTPStatus.CREATED,
            json={
                **body,
                "id": body.get("id") or body["hash"],
                "creator_name": "test",
                "creator_email": "test@example.com",
                "creation_timestamp": "2026-01-01T00:00:00+00:00",
            },
        )

    store = HttpNodeStore(
        "http://atlas.test/api", "secret", transport=httpx2.MockTransport(handler)
    )

    [summary] = upload_modules(
        ToolkitSettings(embed=False),
        modules=["tests.concurrency_module"],
        parsers=PARSERS,
        concurrency=n,
        store=store,
    )

    assert peak == n
    assert summary.errors == 0
    assert summary.created == n


def test_upload_modules_resolves_parser_names_and_takes_instances() -> None:
    by_name, by_instance = MockNodeStore(), MockNodeStore()

    named = upload_modules(
        ToolkitSettings(embed=False),
        modules=["tests.concurrency_module"],
        parsers=["python_function"],
        store=by_name,
    )
    instances = upload_modules(
        ToolkitSettings(embed=False),
        modules=["tests.concurrency_module"],
        parsers=[PythonFunctionParser()],
        store=by_instance,
    )

    assert named == instances
    assert [n.id for n in by_name.uploaded] == [n.id for n in by_instance.uploaded]


def test_upload_modules_requires_a_parser() -> None:
    with pytest.raises(ValueError, match="at least one parser"):
        upload_modules(
            ToolkitSettings(embed=False),
            modules=["tests.concurrency_module"],
            parsers=[],
            store=MockNodeStore(),
        )


def test_upload_modules_rejects_an_unknown_parser_name() -> None:
    with pytest.raises(ParserLoadError, match="unknown parser 'nope'"):
        upload_modules(
            ToolkitSettings(embed=False),
            modules=["tests.concurrency_module"],
            parsers=["python_function", "nope"],
            store=MockNodeStore(),
        )


def test_child_shared_across_modules_is_uploaded_and_counted_once() -> None:
    store = MockNodeStore()

    summaries = upload_modules(
        ToolkitSettings(embed=False),
        modules=["tests.shared_child.first", "tests.shared_child.second"],
        parsers=[FlowrepParser()],
        store=store,
    )

    assert sorted(str(n.python_import) for n in store.uploaded) == [
        "tests.shared_child.common.double",
        "tests.shared_child.first.quadruple",
        "tests.shared_child.second.doubled",
    ]
    # ``double`` counts in the first module that reached it; the plain class
    # in ``first`` has no parser.
    assert summaries == [
        ModuleUploadResult(
            "tests.shared_child.first", created=2, existing=0, errors=0, unparsed=1
        ),
        ModuleUploadResult(
            "tests.shared_child.second", created=1, existing=0, errors=0, unparsed=0
        ),
    ]
