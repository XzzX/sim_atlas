"""Search and type-ahead requests and their results."""

from typing import Literal

from pydantic import BaseModel, Field
from sim_atlas_models import ArtifactType, NodeResponse


class Filter(BaseModel):
    category: str | None = None
    artifact_type: list[ArtifactType] | None = None
    author: list[str] | None = None
    keywords: list[str] | None = None
    datatypes: list[str] | None = None
    units: list[str] | None = None
    quantities: list[str] | None = None
    port_type: Literal["inputs", "outputs", "both"] | None = None


class FilterOptions(BaseModel):
    category: dict[str, list[str]]
    artifact_type: list[ArtifactType]
    author: list[str]
    keywords: list[str]
    datatypes: list[str]
    units: list[str]
    quantities: list[str]


class ScoredSearchItem(BaseModel):
    score: float
    node: NodeResponse


class SearchResults(BaseModel):
    data: list[ScoredSearchItem]
    page: int
    limit: int
    total_items: int
    total_pages: int


class ScoredSearchResponse(BaseModel):
    results: SearchResults
    aggregations: dict[str, dict[str, int]] | None = None


type SearchMode = Literal["keyword", "substring", "semantic", "hybrid"]


class SearchRequest(BaseModel):
    query: str | None = None
    filter: Filter | None = None
    semantic: bool | None = None
    # Takes precedence over ``semantic``. When omitted, ``semantic=false``
    # means keyword and anything else means hybrid.
    mode: SearchMode | None = None
    page: int = Field(default=1, ge=1)
    limit: int = Field(default=10, ge=1, le=100)


class Suggestion(BaseModel):
    """A single type-ahead hit: enough to render a row and navigate to it."""

    id: str
    name: str
    python_import: str | None = None
    artifact_type: ArtifactType
    short_description: str | None = None
    keywords: list[str]


class SuggestRequest(BaseModel):
    query: str
    filter: Filter | None = None
    limit: int = Field(default=10, ge=1, le=25)
