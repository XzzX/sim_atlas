"""The parser plugin API: the only toolkit module a parser imports.

A parser turns one Python object into at most one node in two synchronous,
pure steps (ADR-0025): ``identify`` (cheap: which node would this object
yield, and which objects does it reference) and ``describe`` (the full node
request, given the already-resolved children). All I/O — existence checks,
LLM enrichment, storing — lives in ``sim_atlas_toolkit.pipeline``. Parsers
are registered as ``sim_atlas_toolkit.parsers`` entry points (ADR-0026).

The wire models (``NodeRequest``, ``Annotation``, ...) come from
``sim_atlas_models``. This API is provisional while the toolkit is 0.x:
breaking changes are announced in the release notes.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Protocol

from sim_atlas_models import (
    Annotation,
    ArtifactType,
    ExecutionResultRequest,
    NodeRequest,
)

from sim_atlas_toolkit.parsers.metadata import (
    content_hash,
    parse_annotation,
    parse_return_annotation,
    parse_signature,
    try_import,
    type_to_str,
)
from sim_atlas_toolkit.provenance import apply_provenance

__all__ = [
    "Description",
    "Enrichment",
    "Identity",
    "NodeDraft",
    "Parser",
    "ResolvedChild",
    "apply_provenance",
    "content_hash",
    "parse_annotation",
    "parse_return_annotation",
    "parse_signature",
    "try_import",
    "type_to_str",
]


@dataclass(frozen=True, slots=True)
class Identity:
    """What ``identify`` knows about an object before describing it."""

    node_id: str | None
    """Content hash (= id) of the one node this object yields; ``None`` marks
    a container that yields no node of its own. An object that stands for
    several nodes is a container whose children are those nodes."""

    children: Mapping[str, Any] = field(default_factory=dict[str, Any])
    """Label -> object referenced by this one; processed before it."""

    data: Any = None
    """Parser-private, handed back to ``describe`` to avoid recomputation."""


@dataclass(frozen=True, slots=True)
class ResolvedChild:
    """What a parent may know about a child node."""

    id: str
    artifact_type: ArtifactType
    name: str
    docstring: str | None
    brief_description: str | None
    description: str | None
    inputs: list[Annotation]
    outputs: list[Annotation]


class Enrichment(StrEnum):
    """Which enrichment the pipeline runs on a draft before storing it."""

    FUNCTION = "function"
    """``generate_docstring`` + ``enrich_from_docstring``."""
    WORKFLOW = "workflow"
    """``generate_workflow_docstring`` + ``enrich_from_docstring``."""
    NONE = "none"


@dataclass(slots=True)
class NodeDraft:
    """A node as ``describe`` produced it, before enrichment and validation."""

    request: NodeRequest
    """May be built with ``model_construct``; the pipeline validates it."""

    enrichment: Enrichment

    source_obj: Any | None = None
    """If set, ``self_contain_source(settings, source_obj, source)`` runs
    after enrichment."""


@dataclass(slots=True)
class Description:
    """Everything ``describe`` produced for one object."""

    node: NodeDraft | None
    """The object's node; ``None`` exactly when ``Identity.node_id`` is."""

    execution_results: list[ExecutionResultRequest] = field(
        default_factory=list[ExecutionResultRequest]
    )


class Parser(Protocol):
    """A two-phase parser. Both methods are synchronous and pure: no store,
    no settings, no network."""

    name: str

    def identify(self, obj: Any) -> Identity | None:
        """Return ``None`` if *obj* is not this parser's.

        Must be cheap: no LLM, no griffe, no I/O beyond imports.
        """
        ...

    def describe(
        self, obj: Any, identity: Identity, children: Mapping[str, ResolvedChild]
    ) -> Description:
        """Describe *obj*. ``children`` holds only the labels that resolved;
        a missing label must be tolerated (omit the reference)."""
        ...
