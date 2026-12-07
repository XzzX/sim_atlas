"""Test helpers for parser plugin authors."""

from collections.abc import Mapping
from typing import Any

from pydantic import ValidationError
from sim_atlas_models import NodeRequest

from sim_atlas_toolkit.plugin import Description, Parser, ResolvedChild


def check_parser(
    parser: Parser, obj: Any, children: Mapping[str, ResolvedChild] | None = None
) -> Description:
    """Check that *parser* keeps the parser contract for *obj*.

    Raises ``AssertionError`` unless *parser* identifies *obj*, does so
    deterministically, describes it under the identified id (no node for a
    container), and the draft validates as a ``NodeRequest`` exactly as the
    pipeline validates it. *children* are passed to ``describe``; by default
    none resolve, which a parser must tolerate. Returns the description for
    further assertions.
    """
    identity = parser.identify(obj)
    if identity is None:
        raise AssertionError(f"{parser.name} does not identify {obj!r}")
    again = parser.identify(obj)
    if again is None or (again.node_id, list(again.children)) != (
        identity.node_id,
        list(identity.children),
    ):
        raise AssertionError(
            f"{parser.name}.identify is not deterministic for {obj!r}: "
            f"{identity} != {again}"
        )

    description = parser.describe(obj, identity, children or {})
    draft = description.node
    if identity.node_id is None:
        if draft is not None:
            raise AssertionError(
                f"{parser.name} identified {obj!r} as a container "
                f"(node_id=None) but described node {draft.request.id}"
            )
        return description
    if draft is None or draft.request.id != identity.node_id:
        described = None if draft is None else draft.request.id
        raise AssertionError(
            f"{parser.name} described id {described}, "
            f"but identified id {identity.node_id}"
        )
    try:
        # As the pipeline does: dump nested values by their runtime type, so
        # a response-side value inside the draft is rejected, not dropped.
        NodeRequest.model_validate(draft.request.model_dump(serialize_as_any=True))
    except ValidationError as exc:
        raise AssertionError(
            f"{parser.name}'s draft for {obj!r} is not a valid NodeRequest: {exc}"
        ) from exc
    return description
