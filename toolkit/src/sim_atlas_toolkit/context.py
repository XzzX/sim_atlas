from dataclasses import dataclass

from sim_atlas_toolkit.node_store import NodeStore
from sim_atlas_toolkit.settings import ToolkitSettings


@dataclass(frozen=True, slots=True)
class ParseContext:
    """What the pipeline works with: configuration plus the node store.

    Parsers never receive it; they stay pure (ADR-0025)."""

    settings: ToolkitSettings
    store: NodeStore
