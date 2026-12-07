"""An out-of-tree parser plugin for ``Formula`` objects.

Built on ``sim_atlas_toolkit.plugin`` alone and registered as the ``formula``
entry point in this package's ``pyproject.toml``.
"""

import inspect
from collections.abc import Mapping
from typing import Any

from sim_atlas_models import ArtifactType, NodeRequest
from sim_atlas_toolkit.plugin import (
    Description,
    Enrichment,
    Identity,
    NodeDraft,
    ResolvedChild,
    apply_provenance,
    content_hash,
    parse_return_annotation,
    parse_signature,
)

from dummy_module.formulas import Formula


class FormulaParser:
    name = "formula"

    def identify(self, obj: Any) -> Identity | None:
        if not isinstance(obj, Formula):
            return None
        source = inspect.getsource(obj.func)
        return Identity(node_id=content_hash(source), data=source)

    def describe(
        self, obj: Any, identity: Identity, children: Mapping[str, ResolvedChild]
    ) -> Description:
        func = obj.func
        signature = inspect.signature(func)
        request = NodeRequest.model_construct(
            id=identity.node_id,
            hash=identity.node_id,
            artifact_type=ArtifactType.FUNCTION,
            name=f"{func.__module__}.{func.__qualname__}",
            python_import=f"{func.__module__}.{func.__qualname__}",
            category=func.__module__.replace(".", ">"),
            keywords=["formula"],
            source_code=identity.data,
            docstring=inspect.getdoc(func) or "",
            inputs=parse_signature(signature),
            outputs=parse_return_annotation(signature),
        )
        apply_provenance(request, func.__module__)
        return Description(node=NodeDraft(request, Enrichment.FUNCTION))
